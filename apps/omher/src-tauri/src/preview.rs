//! Localhost-only HTTP reverse proxy for the opt-in Built-in Preview & Design Mode.
//!
//! Only binds to `127.0.0.1` (ephemeral port) and only connects upstream to loopback (`127.0.0.1` / `::1`) on a
//! validated TCP port (`1..=65535`). Arbitrary remote hosts are never proxied.
//!
//! For `text/html` responses, the proxy strips frame-blocking headers (`X-Frame-Options` and `frame-ancestors` in CSP)
//! on loopback only and injects a tiny self-contained Design Mode picker bridge `<script>` before `</body>`. Non-HTML
//! responses (JS, CSS, JSON, images, fonts, streams) pass through unmodified, and `Upgrade` requests (such as Vite /
//! Next.js HMR WebSockets) are tunnelled bidirectionally.

use std::collections::HashMap;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
const IO_TIMEOUT: Duration = Duration::from_secs(15);
const MAX_HEADER_BYTES: usize = 64 * 1024;
const MAX_HTML_BYTES: usize = 16 * 1024 * 1024;
const MAX_REQ_BODY_BYTES: usize = 16 * 1024 * 1024;

pub const BRIDGE_MARKER: &str = "data-omher-design-bridge";

/// Self-contained Design Mode picker script injected into proxied localhost HTML documents.
pub const DESIGN_MODE_SCRIPT: &str = r##"<script data-omher-design-bridge="1">(function(){if(window.__omherDesignBridge)return;window.__omherDesignBridge=true;var enabled=false,box=null,badge=null,hovered=null;function ensureOverlay(){if(!box){box=document.createElement("div");box.setAttribute("data-omher-design-overlay","1");box.style.cssText="position:fixed;pointer-events:none;z-index:2147483646;border:2px dashed #ec4899;background:rgba(236,72,153,0.08);border-radius:3px;box-sizing:border-box;display:none;transition:top 40ms ease,left 40ms ease,width 40ms ease,height 40ms ease;";document.documentElement.appendChild(box);}if(!badge){badge=document.createElement("div");badge.setAttribute("data-omher-design-overlay","1");badge.style.cssText="position:fixed;pointer-events:none;z-index:2147483647;background:#ec4899;color:#fff;font:600 11px/1.3 -apple-system,BlinkMacSystemFont,ui-monospace,monospace;padding:2px 6px;border-radius:4px;white-space:nowrap;max-width:320px;overflow:hidden;text-overflow:ellipsis;display:none;box-shadow:0 2px 8px rgba(0,0,0,0.28);";document.documentElement.appendChild(badge);}}function hideOverlay(){if(box)box.style.display="none";if(badge)badge.style.display="none";hovered=null;}function isOverlay(el){return !!(el&&el.closest&&el.closest("[data-omher-design-overlay]"));}function shortLabel(el){var s=el.tagName.toLowerCase();if(el.id)s+="#"+el.id;else if(el.classList&&el.classList.length){var cls=Array.prototype.slice.call(el.classList,0,2).join(".");if(cls)s+="."+cls;}return s;}function cssEsc(v){try{return CSS&&CSS.escape?CSS.escape(v):v.replace(/[^a-zA-Z0-9_-]/g,"\\$&");}catch(_){return v;}}function buildSelector(el){try{if(el.id)return "#"+cssEsc(el.id);var parts=[],cur=el,depth=0;while(cur&&cur.nodeType===1&&depth<4){var tag=cur.tagName.toLowerCase();if(cur.id){parts.unshift("#"+cssEsc(cur.id));break;}var part=tag;if(cur.classList&&cur.classList.length){var c=Array.prototype.slice.call(cur.classList,0,2).filter(function(x){return x&&x.length<40;}).map(cssEsc);if(c.length)part+="."+c.join(".");}var p=cur.parentElement;if(p){var sibs=Array.prototype.filter.call(p.children,function(ch){return ch.tagName===cur.tagName;});if(sibs.length>1)part+=":nth-of-type("+(sibs.indexOf(cur)+1)+")";}parts.unshift(part);if(tag==="body"||tag==="html")break;cur=p;depth++;}return parts.join(" > ");}catch(_){return el.tagName?el.tagName.toLowerCase():"";}}function extractSourceHint(el){try{var cur=el,steps=0;while(cur&&cur.nodeType===1&&steps<8){var attr=cur.getAttribute&&(cur.getAttribute("data-source")||cur.getAttribute("data-omher-source")||cur.getAttribute("data-component")||cur.getAttribute("data-testid"));if(attr)return attr;var keys=Object.keys(cur);for(var i=0;i<keys.length;i++){var k=keys[i];if(k.indexOf("__reactFiber$")===0||k.indexOf("__reactInternalInstance$")===0){var f=cur[k],hop=0;while(f&&hop<10){if(f._debugSource&&f._debugSource.fileName){var s=f._debugSource;return s.fileName+(s.lineNumber?":"+s.lineNumber:"")+(s.columnNumber?":"+s.columnNumber:"");}if(f.type&&typeof f.type==="function"){var n=f.type.displayName||f.type.name;if(n&&n.length>1)return "<"+n+">";}f=f.return;hop++;}}if(k==="__vueParentComponent"&&cur[k]&&cur[k].type){var vt=cur[k].type;if(vt.__file)return vt.__file;if(vt.name)return "<"+vt.name+">";}}cur=cur.parentElement;steps++;}}catch(_){}return "";}function collectStyles(el){var out={};try{var cs=window.getComputedStyle(el);var props=["display","position","color","backgroundColor","fontSize","fontWeight","fontFamily","padding","margin","borderRadius","gap","flexDirection","width","height"];for(var i=0;i<props.length;i++){var p=props[i],v=cs[p];if(v)out[p]=v;}}catch(_){}return out;}function updateOverlay(el){if(!enabled||!el||el.nodeType!==1||isOverlay(el)){hideOverlay();return;}ensureOverlay();hovered=el;var r=el.getBoundingClientRect();box.style.display="block";box.style.left=r.left+"px";box.style.top=r.top+"px";box.style.width=r.width+"px";box.style.height=r.height+"px";badge.textContent=shortLabel(el);badge.style.display="block";var bt=r.top-24;if(bt<4)bt=r.bottom+4;var bl=Math.max(4,Math.min(r.left,window.innerWidth-180));badge.style.left=bl+"px";badge.style.top=bt+"px";}function onMove(e){if(!enabled)return;updateOverlay(e.target);}function onLeave(){if(!enabled)return;hideOverlay();}function onClick(e){if(!enabled)return;var el=e.target;if(!el||el.nodeType!==1||isOverlay(el))return;e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();var r=el.getBoundingClientRect();var text="";try{text=(el.innerText||el.textContent||"").trim().replace(/\s+/g," ").slice(0,160);}catch(_){}var classes=[];try{classes=Array.prototype.slice.call(el.classList||[],0,20);}catch(_){}var payload={tag:el.tagName.toLowerCase(),id:el.id||"",classes:classes,selector:buildSelector(el),text:text,styles:collectStyles(el),rect:{x:Math.round(r.left),y:Math.round(r.top),width:Math.round(r.width),height:Math.round(r.height)},sourceHint:extractSourceHint(el),url:window.location.href};try{window.parent.postMessage({type:"omher-design-pick",payload:payload},"*");}catch(_){}}function setEnabled(next){enabled=!!next;if(enabled){document.addEventListener("mousemove",onMove,true);document.addEventListener("mouseleave",onLeave,true);document.addEventListener("click",onClick,true);document.documentElement.style.cursor="crosshair";}else{document.removeEventListener("mousemove",onMove,true);document.removeEventListener("mouseleave",onLeave,true);document.removeEventListener("click",onClick,true);document.documentElement.style.cursor="";hideOverlay();}}window.addEventListener("message",function(e){if(e&&e.data&&e.data.type==="omher-design-mode"){setEnabled(!!e.data.enabled);}});try{window.parent.postMessage({type:"omher-design-ready",url:window.location.href},"*");}catch(_){}})();</script>"##;

/// Validate that a TCP port is in the legal non-zero range (`1..=65535`).
pub fn validate_local_port(port: u16) -> Result<u16, String> {
    if port == 0 {
        return Err("preview proxy requires a valid TCP port (1-65535)".into());
    }
    Ok(port)
}

/// Strictly validate that a hostname is loopback (`127.0.0.1`, `localhost`, or `::1`).
/// Arbitrary remote hosts are rejected.
pub fn validate_local_host(host: &str) -> Result<(), String> {
    let trimmed = host.trim();
    let bare = trimmed
        .strip_prefix('[')
        .and_then(|s| s.strip_suffix(']'))
        .unwrap_or(trimmed);
    if bare == "127.0.0.1" || bare == "::1" || bare.eq_ignore_ascii_case("localhost") {
        Ok(())
    } else {
        Err(format!("preview proxy only allows loopback hosts, refused: {host}"))
    }
}

/// Whether a `Content-Type` header value represents an HTML document.
pub fn is_html_content_type(content_type: &str) -> bool {
    let mime = content_type.split(';').next().unwrap_or("").trim();
    mime.eq_ignore_ascii_case("text/html") || mime.eq_ignore_ascii_case("application/xhtml+xml")
}

/// Whether a response header blocks same-app iframe embedding on localhost and should be dropped completely.
pub fn should_strip_response_header(name: &str) -> bool {
    name.eq_ignore_ascii_case("x-frame-options")
}

/// Remove any `frame-ancestors` directive from a `Content-Security-Policy` value (localhost preview only).
/// Returns `None` if no directives remain after stripping.
pub fn strip_frame_ancestors_csp(value: &str) -> Option<String> {
    let kept: Vec<&str> = value
        .split(';')
        .map(str::trim)
        .filter(|dir| {
            if dir.is_empty() {
                return false;
            }
            let first = dir.split_whitespace().next().unwrap_or("");
            !first.eq_ignore_ascii_case("frame-ancestors")
        })
        .collect();
    if kept.is_empty() {
        None
    } else {
        Some(kept.join("; "))
    }
}

/// Inject the Design Mode bridge `<script>` before `</body>` (case-insensitive), falling back to `</html>` or append.
/// Idempotent: if the marker is already present, returns the input unchanged.
pub fn inject_design_bridge(html: &[u8]) -> Vec<u8> {
    if find_ascii_case_insensitive(html, BRIDGE_MARKER.as_bytes()).is_some() {
        return html.to_vec();
    }
    let script = DESIGN_MODE_SCRIPT.as_bytes();
    let insert_at = rfind_ascii_case_insensitive(html, b"</body>")
        .or_else(|| rfind_ascii_case_insensitive(html, b"</html>"))
        .unwrap_or(html.len());
    let mut out = Vec::with_capacity(html.len() + script.len());
    out.extend_from_slice(&html[..insert_at]);
    out.extend_from_slice(script);
    out.extend_from_slice(&html[insert_at..]);
    out
}

fn find_ascii_case_insensitive(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || needle.len() > haystack.len() {
        return None;
    }
    haystack
        .windows(needle.len())
        .position(|w| w.eq_ignore_ascii_case(needle))
}

fn rfind_ascii_case_insensitive(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || needle.len() > haystack.len() {
        return None;
    }
    haystack
        .windows(needle.len())
        .rposition(|w| w.eq_ignore_ascii_case(needle))
}

/// Decode an HTTP/1.1 `Transfer-Encoding: chunked` payload into contiguous bytes.
pub fn decode_chunked(input: &[u8]) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    let mut pos = 0;
    while pos < input.len() {
        let line_end = find_crlf(&input[pos..]).ok_or_else(|| "malformed chunk size line".to_string())?;
        let line = std::str::from_utf8(&input[pos..pos + line_end]).map_err(|_| "non-utf8 chunk size".to_string())?;
        let size_hex = line.split(';').next().unwrap_or("").trim();
        let size = usize::from_str_radix(size_hex, 16).map_err(|_| format!("invalid chunk size: {size_hex}"))?;
        pos += line_end + 2;
        if size == 0 {
            return Ok(out);
        }
        if pos + size > input.len() {
            return Err("truncated chunk body".into());
        }
        out.extend_from_slice(&input[pos..pos + size]);
        pos += size;
        if pos + 2 <= input.len() && &input[pos..pos + 2] == b"\r\n" {
            pos += 2;
        }
    }
    Ok(out)
}

fn find_crlf(buf: &[u8]) -> Option<usize> {
    buf.windows(2).position(|w| w == b"\r\n")
}

/// Rewrite a redirect `Location` pointing at the local target port so navigation remains inside the proxy.
fn rewrite_location(val: &str, target_port: u16, proxy_port: u16) -> String {
    for host in ["localhost", "127.0.0.1", "[::1]"] {
        let prefix = format!("http://{host}:{target_port}");
        if let Some(rest) = val.strip_prefix(&prefix) {
            if rest.is_empty() || rest.starts_with('/') || rest.starts_with('?') || rest.starts_with('#') {
                return format!("http://127.0.0.1:{proxy_port}{rest}");
            }
        }
    }
    val.to_string()
}

/// Rewrite `Origin` / `Referer` from the proxy address to `http://localhost:<target_port>`.
fn rewrite_origin(val: &str, proxy_port: u16, target_port: u16) -> String {
    for host in ["127.0.0.1", "localhost"] {
        let prefix = format!("http://{host}:{proxy_port}");
        if let Some(rest) = val.strip_prefix(&prefix) {
            if rest.is_empty() || rest.starts_with('/') {
                return format!("http://localhost:{target_port}{rest}");
            }
        }
    }
    val.to_string()
}

struct RunningProxy {
    proxy_port: u16,
    stop: Arc<AtomicBool>,
}

/// Registry of active localhost preview proxies, keyed by upstream target port.
#[derive(Default)]
pub struct PreviewProxies {
    active: Mutex<HashMap<u16, RunningProxy>>,
}

impl PreviewProxies {
    /// Start (or reuse) a loopback-only HTTP proxy for `http://127.0.0.1:<target_port>`.
    /// Returns `http://127.0.0.1:<proxy_port>`.
    pub fn start(&self, target_port: u16) -> Result<String, String> {
        let target_port = validate_local_port(target_port)?;
        let mut map = self.active.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(existing) = map.get(&target_port) {
            if !existing.stop.load(Ordering::Acquire) {
                return Ok(format!("http://127.0.0.1:{}", existing.proxy_port));
            }
        }

        let listener = TcpListener::bind(("127.0.0.1", 0))
            .map_err(|e| format!("could not bind local preview proxy: {e}"))?;
        let proxy_port = listener
            .local_addr()
            .map_err(|e| format!("could not read proxy address: {e}"))?
            .port();
        let stop = Arc::new(AtomicBool::new(false));
        let stop_bg = Arc::clone(&stop);

        thread::Builder::new()
            .name(format!("omher-preview-{target_port}"))
            .spawn(move || accept_loop(listener, target_port, proxy_port, stop_bg))
            .map_err(|e| format!("could not spawn preview proxy thread: {e}"))?;

        map.insert(target_port, RunningProxy { proxy_port, stop });
        Ok(format!("http://127.0.0.1:{proxy_port}"))
    }

    /// Stop the proxy serving `target_port`, if one is running.
    pub fn stop(&self, target_port: u16) {
        let removed = {
            let mut map = self.active.lock().unwrap_or_else(|e| e.into_inner());
            map.remove(&target_port)
        };
        if let Some(p) = removed {
            signal_stop(&p);
        }
    }

    /// Stop every running preview proxy (called on app quit).
    pub fn stop_all(&self) {
        let all: Vec<RunningProxy> = {
            let mut map = self.active.lock().unwrap_or_else(|e| e.into_inner());
            map.drain().map(|(_, v)| v).collect()
        };
        for p in all {
            signal_stop(&p);
        }
    }
}

fn signal_stop(p: &RunningProxy) {
    p.stop.store(true, Ordering::Release);
    // Wake the blocking `accept()` on loopback so the thread exits promptly.
    let _ = TcpStream::connect_timeout(
        &SocketAddr::from(([127, 0, 0, 1], p.proxy_port)),
        Duration::from_millis(100),
    );
}

fn accept_loop(listener: TcpListener, target_port: u16, proxy_port: u16, stop: Arc<AtomicBool>) {
    for stream in listener.incoming() {
        if stop.load(Ordering::Acquire) {
            break;
        }
        let Ok(client) = stream else {
            continue;
        };
        let stop_conn = Arc::clone(&stop);
        let _ = thread::Builder::new()
            .name(format!("omher-preview-conn-{target_port}"))
            .spawn(move || {
                if !stop_conn.load(Ordering::Acquire) {
                    let _ = handle_connection(client, target_port, proxy_port);
                }
            });
    }
}

fn connect_loopback(target_port: u16) -> io::Result<TcpStream> {
    let v4 = SocketAddr::from(([127, 0, 0, 1], target_port));
    match TcpStream::connect_timeout(&v4, CONNECT_TIMEOUT) {
        Ok(s) => Ok(s),
        Err(e) => {
            let v6 = SocketAddr::from(([0, 0, 0, 0, 0, 0, 0, 1], target_port));
            TcpStream::connect_timeout(&v6, CONNECT_TIMEOUT).or(Err(e))
        }
    }
}

fn read_http_head<R: BufRead>(reader: &mut R) -> io::Result<(String, Vec<(String, String)>)> {
    let mut first = String::new();
    let n = reader.read_line(&mut first)?;
    if n == 0 {
        return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "empty stream"));
    }
    let first = first.trim_end_matches(&['\r', '\n'][..]).to_string();
    let mut total = first.len();
    let mut headers = Vec::new();
    loop {
        let mut line = String::new();
        let n = reader.read_line(&mut line)?;
        if n == 0 {
            break;
        }
        total += n;
        if total > MAX_HEADER_BYTES {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "headers too large"));
        }
        let trimmed = line.trim_end_matches(&['\r', '\n'][..]);
        if trimmed.is_empty() {
            break;
        }
        if let Some((k, v)) = trimmed.split_once(':') {
            headers.push((k.trim().to_string(), v.trim().to_string()));
        }
    }
    Ok((first, headers))
}

fn write_error_response(client: &mut TcpStream, status: &str, message: &str) {
    let body = format!("<!doctype html><html><body><pre>{message}</pre></body></html>");
    let resp = format!(
        "HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    let _ = client.write_all(resp.as_bytes());
    let _ = client.flush();
}

fn handle_connection(client: TcpStream, target_port: u16, proxy_port: u16) -> io::Result<()> {
    let _ = client.set_read_timeout(Some(IO_TIMEOUT));
    let _ = client.set_write_timeout(Some(IO_TIMEOUT));

    let mut client_reader = BufReader::new(client.try_clone()?);
    let (req_line, req_headers) = match read_http_head(&mut client_reader) {
        Ok(h) => h,
        Err(_) => return Ok(()),
    };

    // Guard against DNS rebinding: if the client sent a Host header, require it to be loopback.
    if let Some((_, host_val)) = req_headers.iter().find(|(k, _)| k.eq_ignore_ascii_case("host")) {
        let host_only = if host_val.starts_with('[') {
            host_val.split(']').next().map(|s| format!("{s}]")).unwrap_or_default()
        } else {
            host_val.split(':').next().unwrap_or("").to_string()
        };
        if validate_local_host(&host_only).is_err() {
            let mut c = client;
            write_error_response(&mut c, "403 Forbidden", "Preview proxy only accepts loopback Host headers");
            return Ok(());
        }
    }

    let is_upgrade = req_headers.iter().any(|(k, _)| k.eq_ignore_ascii_case("upgrade"));
    let req_content_len: usize = req_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-length"))
        .and_then(|(_, v)| v.parse::<usize>().ok())
        .unwrap_or(0)
        .min(MAX_REQ_BODY_BYTES);

    let mut upstream = match connect_loopback(target_port) {
        Ok(s) => s,
        Err(e) => {
            let mut c = client;
            write_error_response(&mut c, "502 Bad Gateway", &format!("Could not reach localhost:{target_port} ({e})"));
            return Ok(());
        }
    };

    if is_upgrade {
        // Tunnel WebSocket / Upgrade connections (e.g., Vite/Next HMR) without timeouts.
        let _ = client.set_read_timeout(None);
        let _ = client.set_write_timeout(None);
        let _ = upstream.set_read_timeout(None);
        let _ = upstream.set_write_timeout(None);

        let mut head = format!("{req_line}\r\n");
        let mut saw_host = false;
        for (k, v) in &req_headers {
            if k.eq_ignore_ascii_case("host") {
                saw_host = true;
                head.push_str(&format!("Host: localhost:{target_port}\r\n"));
            } else if k.eq_ignore_ascii_case("origin") || k.eq_ignore_ascii_case("referer") {
                head.push_str(&format!("{k}: {}\r\n", rewrite_origin(v, proxy_port, target_port)));
            } else {
                head.push_str(&format!("{k}: {v}\r\n"));
            }
        }
        if !saw_host {
            head.push_str(&format!("Host: localhost:{target_port}\r\n"));
        }
        head.push_str("\r\n");
        upstream.write_all(head.as_bytes())?;
        let buffered = client_reader.buffer().to_vec();
        if !buffered.is_empty() {
            upstream.write_all(&buffered)?;
        }
        upstream.flush()?;

        let mut c_read = client_reader.into_inner();
        let mut c_write = c_read.try_clone()?;
        let mut u_read = upstream.try_clone()?;
        let mut u_write = upstream;

        let t1 = thread::spawn(move || {
            let _ = io::copy(&mut c_read, &mut u_write);
        });
        let _ = io::copy(&mut u_read, &mut c_write);
        let _ = t1.join();
        return Ok(());
    }

    let _ = upstream.set_read_timeout(Some(IO_TIMEOUT));
    let _ = upstream.set_write_timeout(Some(IO_TIMEOUT));

    // Forward HTTP request with loopback host and identity encoding so HTML can be inspected.
    let mut out_req = format!("{req_line}\r\n");
    let mut saw_host = false;
    for (k, v) in &req_headers {
        if k.eq_ignore_ascii_case("host") {
            saw_host = true;
            out_req.push_str(&format!("Host: localhost:{target_port}\r\n"));
        } else if k.eq_ignore_ascii_case("accept-encoding") || k.eq_ignore_ascii_case("connection") {
            continue;
        } else if k.eq_ignore_ascii_case("origin") || k.eq_ignore_ascii_case("referer") {
            out_req.push_str(&format!("{k}: {}\r\n", rewrite_origin(v, proxy_port, target_port)));
        } else {
            out_req.push_str(&format!("{k}: {v}\r\n"));
        }
    }
    if !saw_host {
        out_req.push_str(&format!("Host: localhost:{target_port}\r\n"));
    }
    out_req.push_str("Accept-Encoding: identity\r\nConnection: close\r\n\r\n");
    upstream.write_all(out_req.as_bytes())?;

    if req_content_len > 0 {
        let mut body = vec![0u8; req_content_len];
        client_reader.read_exact(&mut body)?;
        upstream.write_all(&body)?;
    }
    upstream.flush()?;

    // Read upstream response head.
    let mut up_reader = BufReader::new(upstream);
    let (status_line, resp_headers) = match read_http_head(&mut up_reader) {
        Ok(h) => h,
        Err(e) => {
            let mut c = client;
            write_error_response(&mut c, "502 Bad Gateway", &format!("Upstream response error: {e}"));
            return Ok(());
        }
    };

    let is_html = resp_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-type"))
        .map(|(_, v)| is_html_content_type(v))
        .unwrap_or(false);

    let is_compressed = resp_headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-encoding"))
        .map(|(_, v)| !v.trim().is_empty() && !v.trim().eq_ignore_ascii_case("identity"))
        .unwrap_or(false);

    let is_chunked = resp_headers
        .iter()
        .any(|(k, v)| k.eq_ignore_ascii_case("transfer-encoding") && v.to_ascii_lowercase().contains("chunked"));

    let mut client_out = client;

    if is_html && !is_compressed {
        let mut raw_body = Vec::new();
        let mut limited = up_reader.take((MAX_HTML_BYTES + 1) as u64);
        limited.read_to_end(&mut raw_body)?;

        let decoded = if raw_body.len() <= MAX_HTML_BYTES {
            let body = if is_chunked {
                decode_chunked(&raw_body).unwrap_or(raw_body)
            } else {
                raw_body
            };
            inject_design_bridge(&body)
        } else {
            raw_body
        };

        let mut head = format!("{status_line}\r\n");
        for (k, v) in &resp_headers {
            if should_strip_response_header(k)
                || k.eq_ignore_ascii_case("content-length")
                || k.eq_ignore_ascii_case("transfer-encoding")
                || k.eq_ignore_ascii_case("connection")
            {
                continue;
            }
            if k.eq_ignore_ascii_case("content-security-policy")
                || k.eq_ignore_ascii_case("content-security-policy-report-only")
            {
                if let Some(clean) = strip_frame_ancestors_csp(v) {
                    head.push_str(&format!("{k}: {clean}\r\n"));
                }
                continue;
            }
            if k.eq_ignore_ascii_case("location") {
                head.push_str(&format!("{k}: {}\r\n", rewrite_location(v, target_port, proxy_port)));
                continue;
            }
            head.push_str(&format!("{k}: {v}\r\n"));
        }
        head.push_str(&format!("Content-Length: {}\r\nConnection: close\r\n\r\n", decoded.len()));
        client_out.write_all(head.as_bytes())?;
        client_out.write_all(&decoded)?;
        client_out.flush()?;
        return Ok(());
    }

    // Non-HTML (or compressed) passthrough: preserve body bytes unmodified.
    let mut head = format!("{status_line}\r\n");
    for (k, v) in &resp_headers {
        if should_strip_response_header(k) || k.eq_ignore_ascii_case("connection") {
            continue;
        }
        if k.eq_ignore_ascii_case("content-security-policy")
            || k.eq_ignore_ascii_case("content-security-policy-report-only")
        {
            if let Some(clean) = strip_frame_ancestors_csp(v) {
                head.push_str(&format!("{k}: {clean}\r\n"));
            }
            continue;
        }
        if k.eq_ignore_ascii_case("location") {
            head.push_str(&format!("{k}: {}\r\n", rewrite_location(v, target_port, proxy_port)));
            continue;
        }
        head.push_str(&format!("{k}: {v}\r\n"));
    }
    head.push_str("Connection: close\r\n\r\n");
    client_out.write_all(head.as_bytes())?;
    let _ = io::copy(&mut up_reader, &mut client_out);
    let _ = client_out.flush();
    Ok(())
}

/// Start (or reuse) the localhost-only preview proxy for `port`.
/// Returns `http://127.0.0.1:<proxy_port>`.
#[tauri::command]
pub fn preview_proxy_start(
    port: u16,
    proxies: tauri::State<'_, Arc<PreviewProxies>>,
) -> Result<String, String> {
    proxies.start(port)
}

/// Stop the localhost-only preview proxy for `port`.
#[tauri::command]
pub fn preview_proxy_stop(
    port: u16,
    proxies: tauri::State<'_, Arc<PreviewProxies>>,
) -> Result<(), String> {
    validate_local_port(port)?;
    proxies.stop(port);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_loopback_ports_and_hosts_strictly() {
        assert!(validate_local_port(0).is_err());
        assert_eq!(validate_local_port(1), Ok(1));
        assert_eq!(validate_local_port(3000), Ok(3000));
        assert_eq!(validate_local_port(65535), Ok(65535));

        for ok in ["127.0.0.1", "localhost", "LOCALHOST", "::1", "[::1]"] {
            assert!(validate_local_host(ok).is_ok(), "expected loopback ok: {ok}");
        }
        for bad in [
            "",
            "0.0.0.0",
            "192.168.1.10",
            "10.0.0.1",
            "example.com",
            "localhost.evil.com",
            "127.0.0.1.evil.com",
            "127.0.0.2",
            "http://localhost",
        ] {
            assert!(validate_local_host(bad).is_err(), "expected non-loopback rejected: {bad}");
        }
    }

    #[test]
    fn injects_design_bridge_before_body_and_is_idempotent() {
        let html = b"<!doctype html><html><body><h1>Hi</h1></body></html>";
        let out = String::from_utf8(inject_design_bridge(html)).unwrap();
        let script_idx = out.find(BRIDGE_MARKER).expect("bridge script missing");
        let body_idx = out.find("</body>").expect("closing body missing");
        assert!(script_idx < body_idx);
        assert!(out.contains("omher-design-mode"));
        assert!(out.contains("omher-design-pick"));

        // Case-insensitive </BODY>
        let upper = b"<HTML><BODY><p>Test</p></BODY></HTML>";
        let out_upper = String::from_utf8(inject_design_bridge(upper)).unwrap();
        assert!(out_upper.find(BRIDGE_MARKER).unwrap() < out_upper.find("</BODY>").unwrap());

        // Fallback when </body> is missing
        let no_body = b"<html><div>Hi</div></html>";
        let out_no_body = String::from_utf8(inject_design_bridge(no_body)).unwrap();
        assert!(out_no_body.find(BRIDGE_MARKER).unwrap() < out_no_body.find("</html>").unwrap());

        // Plain fragment appends cleanly
        let frag = b"<div>fragment</div>";
        let out_frag = String::from_utf8(inject_design_bridge(frag)).unwrap();
        assert!(out_frag.starts_with("<div>fragment</div>"));
        assert!(out_frag.contains(BRIDGE_MARKER));

        // Idempotent: second call does not inject twice
        let twice = String::from_utf8(inject_design_bridge(out.as_bytes())).unwrap();
        assert_eq!(twice.matches(BRIDGE_MARKER).count(), 1);
    }

    #[test]
    fn detects_html_vs_non_html_content_types() {
        assert!(is_html_content_type("text/html"));
        assert!(is_html_content_type("text/html; charset=utf-8"));
        assert!(is_html_content_type("TEXT/HTML; charset=UTF-8"));
        assert!(is_html_content_type("application/xhtml+xml"));

        assert!(!is_html_content_type("application/json"));
        assert!(!is_html_content_type("application/javascript; charset=utf-8"));
        assert!(!is_html_content_type("text/css"));
        assert!(!is_html_content_type("image/png"));
        assert!(!is_html_content_type("text/plain"));
    }

    #[test]
    fn strips_x_frame_options_and_frame_ancestors_csp() {
        assert!(should_strip_response_header("X-Frame-Options"));
        assert!(should_strip_response_header("x-frame-options"));
        assert!(!should_strip_response_header("Content-Type"));

        assert_eq!(strip_frame_ancestors_csp("frame-ancestors 'none'"), None);
        assert_eq!(
            strip_frame_ancestors_csp("default-src 'self'; frame-ancestors 'none'; img-src *"),
            Some("default-src 'self'; img-src *".to_string())
        );
        assert_eq!(
            strip_frame_ancestors_csp("default-src 'self'"),
            Some("default-src 'self'".to_string())
        );
    }

    #[test]
    fn decodes_chunked_http_bodies() {
        let raw = b"5\r\nHello\r\n7\r\n, world\r\n0\r\n\r\n";
        assert_eq!(decode_chunked(raw).unwrap(), b"Hello, world");
    }

    #[test]
    fn proxies_localhost_html_with_injection_and_passes_non_html_through() {
        // Spin up a local mock dev server on 127.0.0.1:0.
        let upstream = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let upstream_port = upstream.local_addr().unwrap().port();

        let server_thread = thread::spawn(move || {
            for _ in 0..2 {
                let (mut s, _) = upstream.accept().unwrap();
                let mut reader = BufReader::new(s.try_clone().unwrap());
                let mut req_line = String::new();
                reader.read_line(&mut req_line).unwrap();
                // Drain remaining request headers.
                loop {
                    let mut line = String::new();
                    reader.read_line(&mut line).unwrap();
                    if line == "\r\n" || line == "\n" || line.is_empty() {
                        break;
                    }
                }
                if req_line.starts_with("GET /api/data ") {
                    let body = r#"{"ok":true,"html":"</body>"}"#;
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                    s.write_all(resp.as_bytes()).unwrap();
                } else {
                    let body = "<!doctype html><html><body><main id=\"app\">Hello</main></body></html>";
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nX-Frame-Options: DENY\r\nContent-Security-Policy: default-src 'self'; frame-ancestors 'none'\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                    s.write_all(resp.as_bytes()).unwrap();
                }
            }
        });

        let proxies = PreviewProxies::default();
        let url = proxies.start(upstream_port).unwrap();
        assert!(url.starts_with("http://127.0.0.1:"));
        // Idempotent reuse of the same proxy port.
        assert_eq!(proxies.start(upstream_port).unwrap(), url);

        let proxy_port: u16 = url.rsplit(':').next().unwrap().parse().unwrap();

        // 1. HTML request: bridge injected, X-Frame-Options and frame-ancestors stripped.
        let html_resp = http_get(proxy_port, "/");
        let (head, body) = html_resp.split_once("\r\n\r\n").unwrap();
        assert!(head.starts_with("HTTP/1.1 200 OK"));
        assert!(!head.to_ascii_lowercase().contains("x-frame-options"));
        assert!(!head.to_ascii_lowercase().contains("frame-ancestors"));
        assert!(head.contains("default-src 'self'"));
        assert!(body.contains(BRIDGE_MARKER));
        assert!(body.contains("<main id=\"app\">Hello</main>"));

        // 2. JSON request: non-HTML passthrough without injection even if JSON contains `</body>`.
        let json_resp = http_get(proxy_port, "/api/data");
        let (jhead, jbody) = json_resp.split_once("\r\n\r\n").unwrap();
        assert!(jhead.contains("application/json"));
        assert_eq!(jbody, r#"{"ok":true,"html":"</body>"}"#);
        assert!(!jbody.contains(BRIDGE_MARKER));

        proxies.stop(upstream_port);
        server_thread.join().unwrap();
    }

    fn http_get(port: u16, path: &str) -> String {
        let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
        let req = format!("GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
        s.write_all(req.as_bytes()).unwrap();
        let mut out = String::new();
        s.read_to_string(&mut out).unwrap();
        out
    }
}
