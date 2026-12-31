//! Loopback-only HTTP/1.1 reverse proxy for the docked localhost Workbench preview.
//! Binds strictly to 127.0.0.1:0 on demand, rejects non-loopback targets, validates Host
//! and Origin headers, serves a token-scoped same-origin DOM/console/network bridge script,
//! tunnels WebSocket upgrades for dev-server HMR, and enforces strict I/O and concurrency caps.
use serde_json::{json, Value};
use std::{
    io::{self, Read, Write},
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, TcpListener, TcpStream},
    sync::{
        atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering},
        Arc, Mutex, RwLock,
    },
    thread::{self, JoinHandle},
    time::Duration,
};
use tauri::{AppHandle, Manager, Url};

const BRIDGE_JS: &str = include_str!("preview_bridge.js");
const BRIDGE_PREFIX: &str = "/__omh_preview_bridge__/";
const MAX_CONNS: usize = 32;
const MAX_HEADER_BYTES: usize = 32 * 1024;
const MAX_REQ_LINE: usize = 8 * 1024;
const MAX_REQ_BODY: usize = 4 * 1024 * 1024;
const MAX_HTML_BYTES: usize = 4 * 1024 * 1024;
const IO_TIMEOUT: Duration = Duration::from_secs(10);
const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
const WS_POLL_TIMEOUT: Duration = Duration::from_millis(500);
const INVALID_LOCAL: &str =
    "Enter a local HTTP development server address (http://localhost:<port>, http://127.0.0.1:<port>, or http://[::1]:<port>).";

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct LocalTarget {
    pub(crate) host: String,
    pub(crate) port: u16,
    pub(crate) initial_path: String,
}

impl LocalTarget {
    pub(crate) fn origin(&self) -> String {
        if self.port == 80 {
            format!("http://{}", self.host)
        } else {
            format!("http://{}:{}", self.host, self.port)
        }
    }

    pub(crate) fn host_header(&self) -> String {
        if self.port == 80 {
            self.host.clone()
        } else {
            format!("{}:{}", self.host, self.port)
        }
    }

    pub(crate) fn full_url(&self) -> String {
        format!("{}{}", self.origin(), self.initial_path)
    }

    fn matches_origin(&self, url: &Url) -> bool {
        if url.scheme() != "http"
            || !url.username().is_empty()
            || url.password().is_some()
            || url.port_or_known_default() != Some(self.port)
        {
            return false;
        }
        matches!(
            url.host_str().map(|h| h.trim_end_matches('.')),
            Some("localhost" | "127.0.0.1" | "[::1]")
        )
    }
}

#[derive(Clone)]
struct ActiveSession {
    target: LocalTarget,
    token: String,
    session_id: u64,
}

struct RunningProxy {
    port: u16,
    running: Arc<AtomicBool>,
    active: Arc<RwLock<Option<ActiveSession>>>,
    thread: Option<JoinHandle<()>>,
}

#[derive(Default)]
pub struct PreviewState {
    inner: Mutex<Option<RunningProxy>>,
    next_session: AtomicU64,
}

impl PreviewState {
    pub fn shutdown(&self) {
        let proxy = self
            .inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .take();
        if let Some(mut proxy) = proxy {
            proxy.running.store(false, Ordering::Release);
            if let Ok(mut active) = proxy.active.write() {
                *active = None;
            }
            // Wake the blocking accept() call cleanly on all platforms.
            let _ = TcpStream::connect_timeout(
                &SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), proxy.port),
                Duration::from_millis(200),
            );
            if let Some(handle) = proxy.thread.take() {
                let _ = handle.join();
            }
        }
    }

    fn start_session(&self, raw_url: &str) -> Result<Value, String> {
        let target = parse_local_target(raw_url).map_err(str::to_string)?;
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(existing) = guard.as_ref() {
            if target.port == existing.port {
                return Err("Cannot preview the proxy's own listening port.".into());
            }
        } else {
            let listener = TcpListener::bind(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 0))
                .map_err(|_| "Could not start the local preview proxy.")?;
            let port = listener
                .local_addr()
                .map_err(|_| "Could not read local preview port.")?
                .port();
            if target.port == port {
                return Err("Cannot preview the proxy's own listening port.".into());
            }
            let running = Arc::new(AtomicBool::new(true));
            let active = Arc::new(RwLock::new(None));
            let active_conns = Arc::new(AtomicUsize::new(0));
            let t_running = running.clone();
            let t_active = active.clone();
            let handle = thread::Builder::new()
                .name("omh-preview-proxy".into())
                .spawn(move || {
                    accept_loop(listener, port, t_running, t_active, active_conns);
                })
                .map_err(|_| "Could not spawn the local preview proxy thread.")?;
            *guard = Some(RunningProxy {
                port,
                running,
                active,
                thread: Some(handle),
            });
        }

        let proxy = guard.as_ref().ok_or("Preview proxy unavailable.")?;
        let token = generate_token().map_err(|_| "Could not generate preview session token.")?;
        let session_id = self.next_session.fetch_add(1, Ordering::AcqRel) + 1;
        let session = ActiveSession {
            target: target.clone(),
            token: token.clone(),
            session_id,
        };
        if let Ok(mut slot) = proxy.active.write() {
            *slot = Some(session);
        }
        let proxy_origin = format!("http://127.0.0.1:{}", proxy.port);
        let proxy_url = format!("{proxy_origin}{}", target.initial_path);
        Ok(json!({
            "ok": true,
            "proxyOrigin": proxy_origin,
            "proxyUrl": proxy_url,
            "targetOrigin": target.origin(),
            "targetUrl": target.full_url(),
            "token": token,
            "sessionId": session_id,
        }))
    }

    fn status(&self) -> Value {
        let guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let Some(proxy) = guard.as_ref() else {
            return json!({ "active": false });
        };
        let active = proxy
            .active
            .read()
            .ok()
            .and_then(|slot| slot.clone());
        match active {
            Some(sess) => {
                let proxy_origin = format!("http://127.0.0.1:{}", proxy.port);
                json!({
                    "active": true,
                    "proxyOrigin": proxy_origin,
                    "proxyUrl": format!("{proxy_origin}{}", sess.target.initial_path),
                    "targetOrigin": sess.target.origin(),
                    "targetUrl": sess.target.full_url(),
                    "sessionId": sess.session_id,
                })
            }
            None => json!({ "active": false }),
        }
    }
}

pub(crate) fn parse_local_target(raw: &str) -> Result<LocalTarget, &'static str> {
    let trimmed = raw.trim();
    if trimmed.is_empty()
        || trimmed.len() > 8192
        || trimmed.contains(['\\', ' '])
        || trimmed.chars().any(char::is_control)
    {
        return Err(INVALID_LOCAL);
    }
    let (scheme_raw, rest) = trimmed.split_once("://").ok_or(INVALID_LOCAL)?;
    if !scheme_raw.eq_ignore_ascii_case("http") {
        return Err(INVALID_LOCAL);
    }
    let authority = rest.split(['/', '?', '#']).next().ok_or(INVALID_LOCAL)?;
    if authority.is_empty() || authority.contains('@') {
        return Err(INVALID_LOCAL);
    }
    let url = Url::parse(trimmed).map_err(|_| INVALID_LOCAL)?;
    if url.scheme() != "http"
        || !url.username().is_empty()
        || url.password().is_some()
        || url.port() == Some(0)
    {
        return Err(INVALID_LOCAL);
    }
    let host = url.host_str().ok_or(INVALID_LOCAL)?;
    if !matches!(host, "localhost" | "127.0.0.1" | "[::1]") {
        return Err(INVALID_LOCAL);
    }
    let authority_lower = authority.to_ascii_lowercase();
    if authority_lower != host && !authority_lower.starts_with(&format!("{host}:")) {
        return Err(INVALID_LOCAL);
    }
    let port = url.port_or_known_default().ok_or(INVALID_LOCAL)?;
    if port == 0 {
        return Err(INVALID_LOCAL);
    }
    let mut initial_path = url.path().to_string();
    if initial_path.is_empty() {
        initial_path.push('/');
    }
    if let Some(q) = url.query() {
        initial_path.push('?');
        initial_path.push_str(q);
    }
    if let Some(f) = url.fragment() {
        initial_path.push('#');
        initial_path.push_str(f);
    }
    Ok(LocalTarget {
        host: host.to_string(),
        port,
        initial_path,
    })
}

fn generate_token() -> io::Result<String> {
    let mut bytes = [0u8; 32];
    fill_random(&mut bytes)?;
    let mut hex = String::with_capacity(64);
    for b in bytes {
        use std::fmt::Write as _;
        let _ = write!(&mut hex, "{b:02x}");
    }
    Ok(hex)
}

#[cfg(unix)]
fn fill_random(buf: &mut [u8]) -> io::Result<()> {
    let mut f = std::fs::File::open("/dev/urandom")?;
    f.read_exact(buf)
}

#[cfg(windows)]
fn fill_random(buf: &mut [u8]) -> io::Result<()> {
    #[link(name = "bcrypt")]
    extern "system" {
        fn BCryptGenRandom(
            algorithm: *mut std::ffi::c_void,
            buffer: *mut u8,
            len: u32,
            flags: u32,
        ) -> i32;
    }
    const BCRYPT_USE_SYSTEM_PREFERRED_RNG: u32 = 0x0000_0002;
    // SAFETY: `buf` is a valid writable byte slice of length `buf.len()` (32 bytes).
    let status = unsafe {
        BCryptGenRandom(
            std::ptr::null_mut(),
            buf.as_mut_ptr(),
            buf.len() as u32,
            BCRYPT_USE_SYSTEM_PREFERRED_RNG,
        )
    };
    if status == 0 {
        Ok(())
    } else {
        Err(io::Error::other("BCryptGenRandom failed"))
    }
}

#[cfg(not(any(unix, windows)))]
fn fill_random(_buf: &mut [u8]) -> io::Result<()> {
    Err(io::Error::other("OS random generator unavailable"))
}

struct ConnGuard(Arc<AtomicUsize>);

impl Drop for ConnGuard {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::AcqRel);
    }
}

fn accept_loop(
    listener: TcpListener,
    proxy_port: u16,
    running: Arc<AtomicBool>,
    active: Arc<RwLock<Option<ActiveSession>>>,
    active_conns: Arc<AtomicUsize>,
) {
    for incoming in listener.incoming() {
        if !running.load(Ordering::Acquire) {
            break;
        }
        let Ok(mut stream) = incoming else {
            continue;
        };
        let prev = active_conns.fetch_add(1, Ordering::AcqRel);
        if prev >= MAX_CONNS {
            active_conns.fetch_sub(1, Ordering::AcqRel);
            let _ = write_error_page(
                &mut stream,
                503,
                "Service Unavailable",
                "Too many concurrent preview requests.",
            );
            continue;
        }
        let guard = ConnGuard(active_conns.clone());
        let c_running = running.clone();
        let c_active = active.clone();
        let spawned = thread::Builder::new()
            .name("omh-preview-conn".into())
            .spawn(move || {
                let _guard = guard;
                handle_connection(stream, proxy_port, c_running, c_active);
            });
        if spawned.is_err() {
            // `guard` dropped here if spawn fails? No, moved into closure only on success;
            // on error, `spawn` returns Err and the closure is dropped, decrementing `active_conns`.
        }
    }
}

fn read_http_head(stream: &mut TcpStream) -> Result<(Vec<u8>, Vec<u8>), &'static str> {
    let mut buf = Vec::with_capacity(4096);
    let mut chunk = [0u8; 4096];
    loop {
        if let Some(pos) = find_subslice(&buf, b"\r\n\r\n") {
            let head = buf[..pos + 4].to_vec();
            let rest = buf[pos + 4..].to_vec();
            return Ok((head, rest));
        }
        if buf.len() >= MAX_HEADER_BYTES {
            return Err("HTTP header block too large.");
        }
        let n = stream.read(&mut chunk).map_err(|_| "Failed reading HTTP headers.")?;
        if n == 0 {
            return Err("Connection closed before HTTP headers completed.");
        }
        let allowed = MAX_HEADER_BYTES.saturating_sub(buf.len()).min(n);
        buf.extend_from_slice(&chunk[..allowed]);
    }
}

fn find_subslice(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack.windows(needle.len()).position(|w| w == needle)
}

type HttpHeaders = Vec<(String, String)>;

fn parse_headers(head: &[u8]) -> Result<(String, HttpHeaders), &'static str> {
    let text = std::str::from_utf8(head).map_err(|_| "Invalid UTF-8 in HTTP headers.")?;
    let mut lines = text.split("\r\n");
    let first = lines.next().ok_or("Empty HTTP request.")?;
    if first.is_empty() || first.len() > MAX_REQ_LINE {
        return Err("Invalid HTTP start line.");
    }
    let mut headers = Vec::new();
    for line in lines {
        if line.is_empty() {
            break;
        }
        if let Some((name, value)) = line.split_once(':') {
            headers.push((name.trim().to_string(), value.trim().to_string()));
        }
    }
    Ok((first.to_string(), headers))
}

fn constant_time_eq(a: &str, b: &str) -> bool {
    let ab = a.as_bytes();
    let bb = b.as_bytes();
    if ab.len() != bb.len() {
        return false;
    }
    let mut diff = 0u8;
    for (x, y) in ab.iter().zip(bb.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

fn allowed_origin(origin: &str, proxy_port: u16) -> bool {
    let o = origin.trim();
    o.eq_ignore_ascii_case("null")
        || o.eq_ignore_ascii_case("tauri://localhost")
        || o.eq_ignore_ascii_case("http://tauri.localhost")
        || o.eq_ignore_ascii_case("https://tauri.localhost")
        || o.eq_ignore_ascii_case(&format!("http://127.0.0.1:{proxy_port}"))
}

fn handle_connection(
    mut client: TcpStream,
    proxy_port: u16,
    running: Arc<AtomicBool>,
    active: Arc<RwLock<Option<ActiveSession>>>,
) {
    let _ = client.set_read_timeout(Some(IO_TIMEOUT));
    let _ = client.set_write_timeout(Some(IO_TIMEOUT));

    let Ok((req_head, req_rest)) = read_http_head(&mut client) else {
        return;
    };
    let Ok((req_line, req_headers)) = parse_headers(&req_head) else {
        let _ = write_error_page(&mut client, 400, "Bad Request", "Malformed HTTP request.");
        return;
    };
    let mut parts = req_line.split_whitespace();
    let (Some(method), Some(raw_path), Some(version)) = (parts.next(), parts.next(), parts.next())
    else {
        let _ = write_error_page(&mut client, 400, "Bad Request", "Invalid HTTP request line.");
        return;
    };
    if !version.starts_with("HTTP/1.") || !raw_path.starts_with('/') {
        let _ = write_error_page(&mut client, 400, "Bad Request", "Unsupported HTTP request.");
        return;
    }

    // Enforce exact loopback Host header to defeat DNS rebinding.
    let expected_host = format!("127.0.0.1:{proxy_port}");
    let host_ok = req_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("host"))
        .is_some_and(|(_, v)| v.eq_ignore_ascii_case(&expected_host));
    if !host_ok {
        let _ = write_error_page(&mut client, 403, "Forbidden", "Host header mismatch.");
        return;
    }

    // Reject cross-origin requests from arbitrary external sites.
    if let Some((_, origin)) = req_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("origin"))
    {
        if !allowed_origin(origin, proxy_port) {
            let _ = write_error_page(&mut client, 403, "Forbidden", "Origin not permitted.");
            return;
        }
    }

    let Some(session) = active.read().ok().and_then(|slot| slot.clone()) else {
        let _ = write_error_page(
            &mut client,
            410,
            "Preview Stopped",
            "No active local preview session.",
        );
        return;
    };

    // Serve the same-origin preview bridge script on its token-authenticated path.
    if let Some(rest) = raw_path.strip_prefix(BRIDGE_PREFIX) {
        if method.eq_ignore_ascii_case("GET") {
            let token_part = rest.strip_suffix(".js").unwrap_or("");
            if constant_time_eq(token_part, &session.token) {
                let cfg = json!({
                    "token": session.token,
                    "targetOrigin": session.target.origin(),
                    "proxyOrigin": format!("http://127.0.0.1:{proxy_port}"),
                });
                let body = format!("var __OMH_CFG__ = {};\n{}", cfg, BRIDGE_JS);
                let resp = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/javascript; charset=utf-8\r\n\
                     Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n\
                     Content-Length: {}\r\nConnection: close\r\n\r\n",
                    body.len()
                );
                let _ = client.write_all(resp.as_bytes());
                let _ = client.write_all(body.as_bytes());
                return;
            }
        }
        let _ = write_error_page(&mut client, 404, "Not Found", "Bridge resource not found.");
        return;
    }

    let is_upgrade = req_headers.iter().any(|(k, v)| {
        k.eq_ignore_ascii_case("upgrade") && v.eq_ignore_ascii_case("websocket")
    });

    // Check request body length before connecting upstream.
    let req_content_len: Option<usize> = req_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-length"))
        .and_then(|(_, v)| v.parse::<usize>().ok());
    if req_content_len.is_some_and(|len| len > MAX_REQ_BODY) {
        let _ = write_error_page(
            &mut client,
            413,
            "Payload Too Large",
            "Request body exceeds 4 MiB preview limit.",
        );
        return;
    }
    let req_chunked = req_headers.iter().any(|(k, v)| {
        k.eq_ignore_ascii_case("transfer-encoding")
            && v.to_ascii_lowercase().contains("chunked")
    });

    let mut upstream = match connect_loopback(&session.target) {
        Ok(s) => s,
        Err(_) => {
            let _ = write_error_page(
                &mut client,
                502,
                "Local server unreachable",
                &format!(
                    "Could not connect to {}. Start your local development server and click Reload.",
                    session.target.origin()
                ),
            );
            return;
        }
    };
    let _ = upstream.set_read_timeout(Some(IO_TIMEOUT));
    let _ = upstream.set_write_timeout(Some(IO_TIMEOUT));

    // Build sanitized upstream request headers.
    let proxy_origin = format!("http://127.0.0.1:{proxy_port}");
    let target_origin = session.target.origin();
    let mut out_req = format!("{method} {raw_path} HTTP/1.1\r\n");
    out_req.push_str(&format!("Host: {}\r\n", session.target.host_header()));
    for (k, v) in &req_headers {
        let lower = k.to_ascii_lowercase();
        if matches!(
            lower.as_str(),
            "host" | "accept-encoding" | "connection" | "keep-alive" | "proxy-connection"
        ) {
            continue;
        }
        if lower == "origin" && v.eq_ignore_ascii_case(&proxy_origin) {
            out_req.push_str(&format!("Origin: {target_origin}\r\n"));
            continue;
        }
        if lower == "referer" {
            if let Some(tail) = v.strip_prefix(&proxy_origin) {
                out_req.push_str(&format!("Referer: {target_origin}{tail}\r\n"));
                continue;
            }
        }
        out_req.push_str(&format!("{k}: {v}\r\n"));
    }
    if is_upgrade {
        out_req.push_str("Connection: Upgrade\r\n");
    } else {
        out_req.push_str("Accept-Encoding: identity\r\nConnection: close\r\n");
    }
    out_req.push_str("\r\n");

    if upstream.write_all(out_req.as_bytes()).is_err() {
        let _ = write_error_page(&mut client, 502, "Bad Gateway", "Upstream write failed.");
        return;
    }

    // Forward bounded request body if present.
    if let Some(total) = req_content_len {
        if forward_exact(&mut client, &mut upstream, &req_rest, total).is_err() {
            return;
        }
    } else if req_chunked {
        if forward_chunked_request(&mut client, &mut upstream, &req_rest, MAX_REQ_BODY).is_err() {
            let _ = write_error_page(&mut client, 413, "Payload Too Large", "Chunked request exceeded limit.");
            return;
        }
    } else if !req_rest.is_empty() && is_upgrade {
        let _ = upstream.write_all(&req_rest);
    }

    let Ok((resp_head, resp_rest)) = read_http_head(&mut upstream) else {
        let _ = write_error_page(
            &mut client,
            502,
            "Bad Gateway",
            "Local server closed the connection without a valid HTTP response.",
        );
        return;
    };
    let Ok((status_line, resp_headers)) = parse_headers(&resp_head) else {
        let _ = write_error_page(&mut client, 502, "Bad Gateway", "Invalid upstream response.");
        return;
    };
    let status_code: u16 = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(502);

    // WebSocket upgrade (e.g. Vite HMR / Next.js Fast Refresh) — raw bidirectional splice.
    if is_upgrade && status_code == 101 {
        if client.write_all(&resp_head).is_err() {
            return;
        }
        if !resp_rest.is_empty() && client.write_all(&resp_rest).is_err() {
            return;
        }
        tunnel_websocket(client, upstream, running, active, session.session_id);
        return;
    }

    // Check redirect containment on 3xx Location headers.
    if (300..400).contains(&status_code) {
        if let Some((_, loc)) = resp_headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case("location"))
        {
            if rewrite_location(loc, &session.target, proxy_port).is_none() {
                let _ = write_error_page(
                    &mut client,
                    200,
                    "Navigation kept on localhost",
                    &format!(
                        "Blocked redirect from {} to {}. Open external sites in the browser instead.",
                        session.target.origin(),
                        loc
                    ),
                );
                return;
            }
        }
    }

    let content_type = resp_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-type"))
        .map(|(_, v)| v.to_ascii_lowercase())
        .unwrap_or_default();
    let content_encoding = resp_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-encoding"))
        .map(|(_, v)| v.to_ascii_lowercase())
        .unwrap_or_default();
    let resp_chunked = resp_headers.iter().any(|(k, v)| {
        k.eq_ignore_ascii_case("transfer-encoding")
            && v.to_ascii_lowercase().contains("chunked")
    });
    let resp_len: Option<usize> = resp_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-length"))
        .and_then(|(_, v)| v.parse::<usize>().ok());

    let should_inject_html = !method.eq_ignore_ascii_case("HEAD")
        && !(100..200).contains(&status_code)
        && status_code != 204
        && status_code != 304
        && content_type.starts_with("text/html")
        && (content_encoding.is_empty() || content_encoding == "identity")
        && resp_len.is_none_or(|n| n <= MAX_HTML_BYTES);

    let sanitized = sanitize_response_headers(&resp_headers, &session.target, proxy_port);

    if should_inject_html {
        let body = if resp_chunked {
            read_chunked_bounded(&mut upstream, &resp_rest, MAX_HTML_BYTES)
        } else {
            read_body_bounded(&mut upstream, &resp_rest, resp_len, MAX_HTML_BYTES)
        };
        if let Ok(raw_html) = body {
            let tag = format!(
                "<script src=\"{BRIDGE_PREFIX}{}.js\" data-omh-preview=\"1\"></script>",
                session.token
            );
            let injected = inject_bridge_script(&raw_html, &tag);
            let mut out = format!("{status_line}\r\n");
            for (k, v) in sanitized {
                if k.eq_ignore_ascii_case("content-length")
                    || k.eq_ignore_ascii_case("transfer-encoding")
                {
                    continue;
                }
                out.push_str(&format!("{k}: {v}\r\n"));
            }
            out.push_str(&format!(
                "Content-Length: {}\r\nConnection: close\r\n\r\n",
                injected.len()
            ));
            let _ = client.write_all(out.as_bytes());
            let _ = client.write_all(&injected);
            return;
        }
        // HTML exceeded 4 MiB cap — fail safely without truncating corrupted bytes.
        let _ = write_error_page(
            &mut client,
            502,
            "Page too large",
            "HTML document exceeded the 4 MiB preview inspection limit.",
        );
        return;
    }

    // Stream non-HTML responses directly with zero full-body buffering.
    let mut out = format!("{status_line}\r\n");
    for (k, v) in sanitized {
        out.push_str(&format!("{k}: {v}\r\n"));
    }
    out.push_str("Connection: close\r\n\r\n");
    if client.write_all(out.as_bytes()).is_err() {
        return;
    }
    if !resp_rest.is_empty() && client.write_all(&resp_rest).is_err() {
        return;
    }
    if method.eq_ignore_ascii_case("HEAD") || status_code == 204 || status_code == 304 {
        return;
    }
    let mut buf = [0u8; 16 * 1024];
    loop {
        match upstream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                if client.write_all(&buf[..n]).is_err() {
                    break;
                }
            }
            Err(_) => break,
        }
    }
}

fn connect_loopback(target: &LocalTarget) -> io::Result<TcpStream> {
    if target.host == "[::1]" {
        return TcpStream::connect_timeout(
            &SocketAddr::new(IpAddr::V6(Ipv6Addr::LOCALHOST), target.port),
            CONNECT_TIMEOUT,
        );
    }
    let v4 = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), target.port);
    match TcpStream::connect_timeout(&v4, CONNECT_TIMEOUT) {
        Ok(stream) => Ok(stream),
        Err(err) if target.host == "localhost" => {
            let v6 = SocketAddr::new(IpAddr::V6(Ipv6Addr::LOCALHOST), target.port);
            TcpStream::connect_timeout(&v6, CONNECT_TIMEOUT).or(Err(err))
        }
        Err(err) => Err(err),
    }
}

fn forward_exact(
    client: &mut TcpStream,
    upstream: &mut TcpStream,
    initial: &[u8],
    total: usize,
) -> io::Result<()> {
    let take_init = initial.len().min(total);
    if take_init > 0 {
        upstream.write_all(&initial[..take_init])?;
    }
    let mut remaining = total - take_init;
    let mut buf = [0u8; 16 * 1024];
    while remaining > 0 {
        let want = remaining.min(buf.len());
        let n = client.read(&mut buf[..want])?;
        if n == 0 {
            return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "short body"));
        }
        upstream.write_all(&buf[..n])?;
        remaining -= n;
    }
    Ok(())
}

fn forward_chunked_request(
    client: &mut TcpStream,
    upstream: &mut TcpStream,
    initial: &[u8],
    limit: usize,
) -> io::Result<()> {
    let mut raw = initial.to_vec();
    let mut total_forwarded = 0usize;
    let mut buf = [0u8; 8192];
    loop {
        if let Some(end) = find_subslice(&raw, b"0\r\n\r\n") {
            let slice = &raw[..end + 5];
            total_forwarded += slice.len();
            if total_forwarded > limit {
                return Err(io::Error::other("limit"));
            }
            upstream.write_all(slice)?;
            return Ok(());
        }
        if raw.len() > limit {
            return Err(io::Error::other("limit"));
        }
        let n = client.read(&mut buf)?;
        if n == 0 {
            if !raw.is_empty() {
                upstream.write_all(&raw)?;
            }
            return Ok(());
        }
        raw.extend_from_slice(&buf[..n]);
    }
}

fn read_body_bounded(
    stream: &mut TcpStream,
    initial: &[u8],
    expected: Option<usize>,
    limit: usize,
) -> io::Result<Vec<u8>> {
    if let Some(len) = expected {
        if len > limit {
            return Err(io::Error::other("too large"));
        }
        let mut out = Vec::with_capacity(len.min(64 * 1024));
        let take = initial.len().min(len);
        out.extend_from_slice(&initial[..take]);
        let mut buf = [0u8; 16 * 1024];
        while out.len() < len {
            let want = (len - out.len()).min(buf.len());
            let n = stream.read(&mut buf[..want])?;
            if n == 0 {
                break;
            }
            out.extend_from_slice(&buf[..n]);
        }
        return Ok(out);
    }
    let mut out = Vec::with_capacity(initial.len().min(64 * 1024));
    if initial.len() > limit {
        return Err(io::Error::other("too large"));
    }
    out.extend_from_slice(initial);
    let mut buf = [0u8; 16 * 1024];
    loop {
        let n = stream.read(&mut buf)?;
        if n == 0 {
            break;
        }
        if out.len() + n > limit {
            return Err(io::Error::other("too large"));
        }
        out.extend_from_slice(&buf[..n]);
    }
    Ok(out)
}

fn read_chunked_bounded(
    stream: &mut TcpStream,
    initial: &[u8],
    limit: usize,
) -> io::Result<Vec<u8>> {
    let mut raw = initial.to_vec();
    let mut out = Vec::new();
    let mut pos = 0usize;
    let mut tmp = [0u8; 16 * 1024];
    loop {
        while find_subslice(&raw[pos..], b"\r\n").is_none() {
            let n = stream.read(&mut tmp)?;
            if n == 0 {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "eof in chunk size"));
            }
            raw.extend_from_slice(&tmp[..n]);
            if raw.len().saturating_sub(pos) > MAX_HEADER_BYTES {
                return Err(io::Error::other("chunk header too large"));
            }
        }
        let rel = find_subslice(&raw[pos..], b"\r\n").unwrap();
        let size_line = std::str::from_utf8(&raw[pos..pos + rel])
            .map_err(|_| io::Error::other("invalid chunk size"))?;
        let hex_part = size_line.split(';').next().unwrap_or("").trim();
        let chunk_size = usize::from_str_radix(hex_part, 16)
            .map_err(|_| io::Error::other("bad chunk hex"))?;
        pos += rel + 2;
        if chunk_size == 0 {
            return Ok(out);
        }
        if out.len().saturating_add(chunk_size) > limit {
            return Err(io::Error::other("chunked body exceeds limit"));
        }
        while raw.len() < pos + chunk_size + 2 {
            let n = stream.read(&mut tmp)?;
            if n == 0 {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "eof in chunk data"));
            }
            raw.extend_from_slice(&tmp[..n]);
        }
        out.extend_from_slice(&raw[pos..pos + chunk_size]);
        pos += chunk_size + 2;
        if pos > 65536 {
            raw.drain(..pos);
            pos = 0;
        }
    }
}

fn ws_alive(
    running: &AtomicBool,
    active: &RwLock<Option<ActiveSession>>,
    stop: &AtomicBool,
    session_id: u64,
) -> bool {
    !stop.load(Ordering::Acquire)
        && running.load(Ordering::Acquire)
        && active
            .read()
            .ok()
            .and_then(|slot| slot.as_ref().map(|x| x.session_id == session_id))
            .unwrap_or(false)
}

fn tunnel_websocket(
    client: TcpStream,
    upstream: TcpStream,
    running: Arc<AtomicBool>,
    active: Arc<RwLock<Option<ActiveSession>>>,
    session_id: u64,
) {
    let Ok(mut c_read) = client.try_clone() else { return };
    let Ok(mut u_write) = upstream.try_clone() else { return };
    let mut u_read = upstream;
    let mut c_write = client;
    let _ = c_read.set_read_timeout(Some(WS_POLL_TIMEOUT));
    let _ = u_read.set_read_timeout(Some(WS_POLL_TIMEOUT));
    let stop = Arc::new(AtomicBool::new(false));

    let s1 = stop.clone();
    let r1 = running.clone();
    let a1 = active.clone();
    let pump = thread::spawn(move || {
        let mut buf = [0u8; 8192];
        while ws_alive(&r1, &a1, &s1, session_id) {
            match u_read.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => {
                    if c_write.write_all(&buf[..n]).is_err() {
                        break;
                    }
                }
                Err(e) if matches!(e.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut) => {
                    continue
                }
                Err(_) => break,
            }
        }
        s1.store(true, Ordering::Release);
    });

    let mut buf = [0u8; 8192];
    while ws_alive(&running, &active, &stop, session_id) {
        match c_read.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                if u_write.write_all(&buf[..n]).is_err() {
                    break;
                }
            }
            Err(e) if matches!(e.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut) => {
                continue
            }
            Err(_) => break,
        }
    }
    stop.store(true, Ordering::Release);
    let _ = pump.join();
}

pub(crate) fn sanitize_csp(value: &str) -> Option<String> {
    let kept: Vec<&str> = value
        .split(';')
        .map(str::trim)
        .filter(|dir| {
            if dir.is_empty() {
                return false;
            }
            let name = dir.split_whitespace().next().unwrap_or("");
            !name.eq_ignore_ascii_case("frame-ancestors")
                && !name.eq_ignore_ascii_case("upgrade-insecure-requests")
        })
        .collect();
    (!kept.is_empty()).then(|| kept.join("; "))
}

pub(crate) fn rewrite_location(
    loc: &str,
    target: &LocalTarget,
    proxy_port: u16,
) -> Option<String> {
    let trimmed = loc.trim();
    if trimmed.is_empty() || trimmed.chars().any(char::is_control) {
        return None;
    }
    if trimmed.starts_with('/') && !trimmed.starts_with("//") {
        return Some(trimmed.to_string());
    }
    if !trimmed.contains("://") && !trimmed.starts_with("//") {
        return Some(trimmed.to_string());
    }
    let parsed = Url::parse(trimmed).ok()?;
    if !target.matches_origin(&parsed) {
        return None;
    }
    let mut out = format!("http://127.0.0.1:{proxy_port}{}", parsed.path());
    if let Some(q) = parsed.query() {
        out.push('?');
        out.push_str(q);
    }
    if let Some(f) = parsed.fragment() {
        out.push('#');
        out.push_str(f);
    }
    Some(out)
}

fn sanitize_response_headers(
    headers: &[(String, String)],
    target: &LocalTarget,
    proxy_port: u16,
) -> Vec<(String, String)> {
    let mut out = Vec::with_capacity(headers.len());
    for (k, v) in headers {
        let lower = k.to_ascii_lowercase();
        if matches!(
            lower.as_str(),
            "x-frame-options"
                | "content-security-policy-report-only"
                | "connection"
                | "keep-alive"
                | "proxy-connection"
        ) {
            continue;
        }
        if lower == "content-security-policy" {
            if let Some(clean) = sanitize_csp(v) {
                out.push((k.clone(), clean));
            }
            continue;
        }
        if lower == "location" {
            if let Some(rewritten) = rewrite_location(v, target, proxy_port) {
                out.push((k.clone(), rewritten));
            }
            continue;
        }
        if lower == "set-cookie" {
            let clean: Vec<&str> = v
                .split(';')
                .map(str::trim)
                .filter(|attr| {
                    !attr.eq_ignore_ascii_case("secure")
                        && !attr.to_ascii_lowercase().starts_with("domain=")
                })
                .collect();
            if !clean.is_empty() {
                out.push((k.clone(), clean.join("; ")));
            }
            continue;
        }
        out.push((k.clone(), v.clone()));
    }
    out
}

pub(crate) fn inject_bridge_script(html: &[u8], script_tag: &str) -> Vec<u8> {
    let lower: Vec<u8> = html.iter().map(u8::to_ascii_lowercase).collect();
    if let Some(pos) = find_subslice(&lower, b"</head>") {
        let mut out = Vec::with_capacity(html.len() + script_tag.len());
        out.extend_from_slice(&html[..pos]);
        out.extend_from_slice(script_tag.as_bytes());
        out.extend_from_slice(&html[pos..]);
        return out;
    }
    if let Some(pos) = find_subslice(&lower, b"</body>") {
        let mut out = Vec::with_capacity(html.len() + script_tag.len());
        out.extend_from_slice(&html[..pos]);
        out.extend_from_slice(script_tag.as_bytes());
        out.extend_from_slice(&html[pos..]);
        return out;
    }
    let mut out = Vec::with_capacity(html.len() + script_tag.len());
    out.extend_from_slice(script_tag.as_bytes());
    out.extend_from_slice(html);
    out
}

fn escape_html(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for ch in raw.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#39;"),
            _ => out.push(ch),
        }
    }
    out
}

fn write_error_page(
    stream: &mut TcpStream,
    code: u16,
    title: &str,
    message: &str,
) -> io::Result<()> {
    let body = format!(
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>{t}</title>\
         <style>body{{margin:0;padding:28px 24px;background:#111216;color:#e8e9ee;\
         font:14px/1.55 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;}}\
         h1{{margin:0 0 8px;font-size:16px;font-weight:600;color:#f4f4f6;}}\
         p{{margin:0;color:#a0a3b1;word-break:break-word;}}</style></head>\
         <body><h1>{t}</h1><p>{m}</p></body></html>",
        t = escape_html(title),
        m = escape_html(message),
    );
    let resp = format!(
        "HTTP/1.1 {code} {title}\r\nContent-Type: text/html; charset=utf-8\r\n\
         Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n\
         Content-Length: {}\r\nConnection: close\r\n\r\n",
        body.len()
    );
    stream.write_all(resp.as_bytes())?;
    stream.write_all(body.as_bytes())
}

#[tauri::command]
pub async fn desktop_preview_start(app: AppHandle, url: String) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        app.state::<PreviewState>().start_session(&url)
    })
    .await
    .map_err(|_| "Preview start interrupted.".to_string())?
}

#[tauri::command]
pub async fn desktop_preview_stop(app: AppHandle) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        app.state::<PreviewState>().shutdown();
        json!({ "ok": true })
    })
    .await
    .map_err(|_| "Preview stop interrupted.".to_string())
}

#[tauri::command]
pub fn desktop_preview_status(app: AppHandle) -> Value {
    app.state::<PreviewState>().status()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_local_target_accepts_only_explicit_loopback_http() {
        let a = parse_local_target("http://localhost:5173/app?tab=1#top").unwrap();
        assert_eq!(a.host, "localhost");
        assert_eq!(a.port, 5173);
        assert_eq!(a.initial_path, "/app?tab=1#top");
        assert_eq!(a.origin(), "http://localhost:5173");

        let b = parse_local_target("http://127.0.0.1:3000").unwrap();
        assert_eq!(b.initial_path, "/");

        let c = parse_local_target("http://[::1]:8080/health").unwrap();
        assert_eq!(c.host, "[::1]");
        assert_eq!(c.port, 8080);

        for bad in [
            "",
            "https://localhost:5173/",
            "https://example.org/",
            "http://example.org:8080/",
            "http://10.0.0.1:3000/",
            "http://100.64.0.1:3000/",
            "http://192.168.1.5:3000/",
            "http://169.254.169.254/latest",
            "http://sub.localhost:5173/",
            "http://127.1:5173/",
            "http://2130706433:5173/",
            "http://0x7f000001:5173/",
            "http://[::ffff:127.0.0.1]:5173/",
            "http://user:pass@localhost:5173/",
            "http://localhost:0/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "http://localhost:5173/\r\nX-Inject: 1",
        ] {
            assert!(parse_local_target(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn sanitize_csp_and_redirects_keep_preview_contained() {
        assert_eq!(
            sanitize_csp("default-src 'self'; frame-ancestors 'none'; script-src 'self'; upgrade-insecure-requests"),
            Some("default-src 'self'; script-src 'self'".to_string())
        );
        assert_eq!(sanitize_csp("frame-ancestors 'self'"), None);

        let target = parse_local_target("http://localhost:5173/").unwrap();
        assert_eq!(
            rewrite_location("/dashboard?x=1", &target, 43210),
            Some("/dashboard?x=1".to_string())
        );
        assert_eq!(
            rewrite_location("http://localhost:5173/login?next=1", &target, 43210),
            Some("http://127.0.0.1:43210/login?next=1".to_string())
        );
        assert_eq!(
            rewrite_location("http://127.0.0.1:5173/ok", &target, 43210),
            Some("http://127.0.0.1:43210/ok".to_string())
        );
        assert_eq!(rewrite_location("http://localhost:8000/other", &target, 43210), None);
        assert_eq!(rewrite_location("https://example.org/phish", &target, 43210), None);
        assert_eq!(rewrite_location("//evil.example/a", &target, 43210), None);
    }

    #[test]
    fn inject_bridge_script_targets_head_then_body_and_escapes_errors() {
        let html = b"<!doctype html><html><HEAD><title>App</title></HEAD><body>hi</body></html>";
        let out = String::from_utf8(inject_bridge_script(html, "<script src=\"/b.js\"></script>")).unwrap();
        assert!(out.contains("<script src=\"/b.js\"></script></HEAD>"));
        assert_eq!(
            escape_html("<script>&\"'"),
            "&lt;script&gt;&amp;&quot;&#39;"
        );
    }

    #[test]
    fn token_is_64_hex_and_unique() {
        let a = generate_token().unwrap();
        let b = generate_token().unwrap();
        assert_eq!(a.len(), 64);
        assert_eq!(b.len(), 64);
        assert_ne!(a, b);
        assert!(a.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f')));
    }

    #[test]
    fn end_to_end_proxy_injects_bridge_blocks_host_and_origin_and_serves_script() {
        // Start a tiny mock localhost dev server.
        let upstream = TcpListener::bind("127.0.0.1:0").unwrap();
        let upstream_port = upstream.local_addr().unwrap().port();
        let server = thread::spawn(move || {
            for _ in 0..2 {
                let Ok((mut s, _)) = upstream.accept() else { break };
                let _ = read_http_head(&mut s);
                let html = "<!doctype html><html><head><title>Demo</title></head><body><h1>Hello</h1></body></html>";
                let resp = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n\
                     X-Frame-Options: DENY\r\nContent-Security-Policy: default-src 'self'; frame-ancestors 'none'\r\n\
                     Content-Length: {}\r\nConnection: close\r\n\r\n{html}",
                    html.len()
                );
                let _ = s.write_all(resp.as_bytes());
            }
        });

        let state = PreviewState::default();
        let started = state
            .start_session(&format!("http://127.0.0.1:{upstream_port}/"))
            .unwrap();
        let proxy_origin = started["proxyOrigin"].as_str().unwrap().to_string();
        let token = started["token"].as_str().unwrap().to_string();
        let proxy_port: u16 = proxy_origin.rsplit(':').next().unwrap().parse().unwrap();

        // 1. Proxied HTML strips X-Frame-Options + frame-ancestors and injects token script.
        let mut c1 = TcpStream::connect(("127.0.0.1", proxy_port)).unwrap();
        c1.write_all(
            format!("GET / HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\nConnection: close\r\n\r\n")
                .as_bytes(),
        )
        .unwrap();
        let mut resp1 = String::new();
        c1.read_to_string(&mut resp1).unwrap();
        assert!(resp1.starts_with("HTTP/1.1 200 OK"));
        assert!(!resp1.to_ascii_lowercase().contains("x-frame-options"));
        assert!(!resp1.to_ascii_lowercase().contains("frame-ancestors"));
        assert!(resp1.contains(&format!("{BRIDGE_PREFIX}{token}.js")));

        // 2. Bridge script endpoint requires matching token.
        let mut c2 = TcpStream::connect(("127.0.0.1", proxy_port)).unwrap();
        c2.write_all(
            format!(
                "GET {BRIDGE_PREFIX}{token}.js HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\nConnection: close\r\n\r\n"
            )
            .as_bytes(),
        )
        .unwrap();
        let mut resp2 = String::new();
        c2.read_to_string(&mut resp2).unwrap();
        assert!(resp2.starts_with("HTTP/1.1 200 OK"));
        assert!(resp2.contains("__OMH_CFG__"));
        assert!(resp2.contains("omh:picked"));

        // 3. Wrong Host header (DNS rebinding) and external Origin are rejected with 403.
        let mut c3 = TcpStream::connect(("127.0.0.1", proxy_port)).unwrap();
        c3.write_all(b"GET / HTTP/1.1\r\nHost: evil.example:1234\r\nConnection: close\r\n\r\n")
            .unwrap();
        let mut resp3 = String::new();
        c3.read_to_string(&mut resp3).unwrap();
        assert!(resp3.starts_with("HTTP/1.1 403"));

        let mut c4 = TcpStream::connect(("127.0.0.1", proxy_port)).unwrap();
        c4.write_all(
            format!(
                "GET / HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\nOrigin: https://evil.example\r\nConnection: close\r\n\r\n"
            )
            .as_bytes(),
        )
        .unwrap();
        let mut resp4 = String::new();
        c4.read_to_string(&mut resp4).unwrap();
        assert!(resp4.starts_with("HTTP/1.1 403"));

        // 4. Wrong bridge token returns 404.
        let mut c5 = TcpStream::connect(("127.0.0.1", proxy_port)).unwrap();
        c5.write_all(
            format!(
                "GET {BRIDGE_PREFIX}deadbeef.js HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\nConnection: close\r\n\r\n"
            )
            .as_bytes(),
        )
        .unwrap();
        let mut resp5 = String::new();
        c5.read_to_string(&mut resp5).unwrap();
        assert!(resp5.starts_with("HTTP/1.1 404"));

        // 5. Targeting proxy's own port is refused.
        assert!(state
            .start_session(&format!("http://127.0.0.1:{proxy_port}/"))
            .is_err());

        // Trigger second upstream accept so mock server exits cleanly, then shut down proxy.
        let _ = TcpStream::connect(("127.0.0.1", upstream_port));
        let _ = server.join();
        state.shutdown();
        assert_eq!(state.status()["active"], json!(false));
    }

    #[test]
    fn proxy_decodes_chunked_html_and_blocks_external_redirects() {
        let upstream = TcpListener::bind("127.0.0.1:0").unwrap();
        let upstream_port = upstream.local_addr().unwrap().port();
        let server = thread::spawn(move || {
            for _ in 0..2 {
                let Ok((mut s, _)) = upstream.accept() else { break };
                let Ok((head, _)) = read_http_head(&mut s) else { continue };
                let first = std::str::from_utf8(&head).unwrap_or("");
                if first.starts_with("GET /chunked") {
                    let p1 = "<html><head></head>";
                    let p2 = "<body>chunked</body></html>";
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n\
                         {:x}\r\n{p1}\r\n{:x}\r\n{p2}\r\n0\r\n\r\n",
                        p1.len(),
                        p2.len()
                    );
                    let _ = s.write_all(resp.as_bytes());
                } else {
                    let resp = "HTTP/1.1 302 Found\r\nLocation: https://evil.example/<script>\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
                    let _ = s.write_all(resp.as_bytes());
                }
            }
        });

        let state = PreviewState::default();
        let started = state
            .start_session(&format!("http://127.0.0.1:{upstream_port}/"))
            .unwrap();
        let proxy_origin = started["proxyOrigin"].as_str().unwrap().to_string();
        let token = started["token"].as_str().unwrap().to_string();
        let proxy_port: u16 = proxy_origin.rsplit(':').next().unwrap().parse().unwrap();

        let mut c1 = TcpStream::connect(("127.0.0.1", proxy_port)).unwrap();
        c1.write_all(
            format!("GET /chunked HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\nConnection: close\r\n\r\n")
                .as_bytes(),
        )
        .unwrap();
        let mut resp1 = String::new();
        c1.read_to_string(&mut resp1).unwrap();
        assert!(resp1.contains(&format!("{BRIDGE_PREFIX}{token}.js")));
        assert!(resp1.contains("<body>chunked</body>"));
        assert!(!resp1.to_ascii_lowercase().contains("transfer-encoding: chunked"));

        let mut c2 = TcpStream::connect(("127.0.0.1", proxy_port)).unwrap();
        c2.write_all(
            format!("GET /escape HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\nConnection: close\r\n\r\n")
                .as_bytes(),
        )
        .unwrap();
        let mut resp2 = String::new();
        c2.read_to_string(&mut resp2).unwrap();
        assert!(resp2.starts_with("HTTP/1.1 200"));
        assert!(resp2.contains("Navigation kept on localhost"));
        assert!(resp2.contains("&lt;script&gt;"));
        assert!(!resp2.contains("https://evil.example/<script>"));

        let _ = server.join();
        state.shutdown();
    }
}
