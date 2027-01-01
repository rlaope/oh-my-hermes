//! Loopback-only HTTP/1.1 Range server for session-authorized local videos.
//! Binds lazily to 127.0.0.1:0 on first video grant, serves only opaque 256-bit
//! tokens registered from the trusted bundled adapter pipe, re-verifies regular
//! file identity and video container headers with O_NOFOLLOW, and streams HTTP
//! 200/206 byte ranges for WebView `<video>` playback.
use serde_json::Value;
use std::{
    collections::{HashMap, VecDeque},
    fs::{self, File, OpenOptions},
    io::{self, Read, Seek, SeekFrom, Write},
    net::{IpAddr, Ipv4Addr, SocketAddr, TcpListener, TcpStream},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicUsize, Ordering},
        Arc, Mutex, RwLock,
    },
    thread::{self, JoinHandle},
    time::{Duration, SystemTime},
};
use tauri::{AppHandle, Manager};

const MAX_VIDEO_BYTES: u64 = 512 * 1024 * 1024;
const MAX_TOKENS: usize = 64;
const MAX_CONNS: usize = 16;
const MAX_HEADER_BYTES: usize = 8 * 1024;
const CHUNK_BYTES: usize = 64 * 1024;
const IO_TIMEOUT: Duration = Duration::from_secs(15);
const UNAVAILABLE: &str = "Video unavailable. It may have moved or be outside this conversation.";

#[derive(Clone, PartialEq, Eq)]
struct VideoGrant {
    path: PathBuf,
    mime: String,
    length: u64,
    modified: SystemTime,
    #[cfg(unix)]
    identity: (u64, u64),
}

#[derive(Default)]
struct TokenStore {
    by_token: HashMap<String, VideoGrant>,
    order: VecDeque<String>,
}

impl TokenStore {
    fn insert(&mut self, token: String, grant: VideoGrant) {
        self.by_token.insert(token.clone(), grant);
        self.order.push_back(token);
        while self.order.len() > MAX_TOKENS {
            if let Some(old) = self.order.pop_front() {
                self.by_token.remove(&old);
            }
        }
    }

    fn get(&self, token: &str) -> Option<VideoGrant> {
        self.by_token.get(token).cloned()
    }

    fn clear(&mut self) {
        self.by_token.clear();
        self.order.clear();
    }
}

struct RunningServer {
    port: u16,
    running: Arc<AtomicBool>,
    tokens: Arc<RwLock<TokenStore>>,
    thread: Option<JoinHandle<()>>,
}

#[derive(Default)]
pub struct MediaStreamState {
    inner: Mutex<Option<RunningServer>>,
}

impl MediaStreamState {
    pub fn clear(&self) {
        let guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(server) = guard.as_ref() {
            if let Ok(mut store) = server.tokens.write() {
                store.clear();
            }
        }
    }

    pub fn shutdown(&self) {
        let server = self
            .inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .take();
        if let Some(mut server) = server {
            server.running.store(false, Ordering::Release);
            if let Ok(mut store) = server.tokens.write() {
                store.clear();
            }
            let _ = TcpStream::connect_timeout(
                &SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), server.port),
                Duration::from_millis(200),
            );
            if let Some(handle) = server.thread.take() {
                let _ = handle.join();
            }
        }
    }

    pub fn register(&self, raw_path: &str, mime: &str) -> Result<String, String> {
        let grant = inspect_video(Path::new(raw_path), mime)?;
        let token = generate_token().map_err(|_| UNAVAILABLE.to_string())?;
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let (port, tokens) = if let Some(existing) = guard.as_ref() {
            (existing.port, existing.tokens.clone())
        } else {
            let listener = TcpListener::bind(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 0))
                .map_err(|_| "Could not start local media stream.".to_string())?;
            let port = listener
                .local_addr()
                .map_err(|_| "Could not inspect local media stream port.".to_string())?
                .port();
            let running = Arc::new(AtomicBool::new(true));
            let tokens = Arc::new(RwLock::new(TokenStore::default()));
            let active_conns = Arc::new(AtomicUsize::new(0));
            let t_running = running.clone();
            let t_tokens = tokens.clone();
            let handle = thread::Builder::new()
                .name("omh-media-stream".into())
                .spawn(move || accept_loop(listener, port, t_running, t_tokens, active_conns))
                .map_err(|_| "Could not spawn local media stream thread.".to_string())?;
            *guard = Some(RunningServer {
                port,
                running,
                tokens: tokens.clone(),
                thread: Some(handle),
            });
            (port, tokens)
        };
        drop(guard);
        if let Ok(mut store) = tokens.write() {
            store.insert(token.clone(), grant);
        } else {
            return Err(UNAVAILABLE.into());
        }
        Ok(format!("http://127.0.0.1:{port}/v/{token}"))
    }
}

/// Intercepts internal `_video_grant` payloads emitted by the trusted bundled adapter,
/// strips the internal grant before the message reaches the webview, and injects a
/// token-scoped loopback streaming URL.
pub fn rewrite_adapter_message(app: &AppHandle, msg: &mut Value) {
    let Some(result) = msg.get_mut("result").and_then(Value::as_object_mut) else {
        return;
    };
    let Some(grant) = result.remove("_video_grant") else {
        return;
    };
    let parsed = (|| -> Result<String, String> {
        let obj = grant.as_object().ok_or_else(|| UNAVAILABLE.to_string())?;
        let path = obj
            .get("path")
            .and_then(Value::as_str)
            .ok_or_else(|| UNAVAILABLE.to_string())?;
        let mime = obj
            .get("mime")
            .and_then(Value::as_str)
            .ok_or_else(|| UNAVAILABLE.to_string())?;
        app.state::<MediaStreamState>().register(path, mime)
    })();
    match parsed {
        Ok(url) => {
            result.insert("src".into(), Value::String(url));
        }
        Err(err) => {
            if let Some(root) = msg.as_object_mut() {
                root.remove("result");
                root.insert("error".into(), Value::String(err));
            }
        }
    }
}

fn plain_parents(path: &Path) -> bool {
    path.ancestors().skip(1).all(|dir| {
        #[cfg(target_os = "macos")]
        if dir == Path::new("/var") || dir == Path::new("/tmp") {
            return true;
        }
        fs::symlink_metadata(dir).is_ok_and(|m| {
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                if m.file_attributes() & 0x0400 != 0 {
                    return false;
                }
            }
            m.is_dir()
        })
    })
}

fn open_nofollow(path: &Path) -> io::Result<File> {
    let mut opts = OpenOptions::new();
    opts.read(true);
    #[cfg(target_os = "macos")]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(0x0100 | 0x0004); // O_NOFOLLOW | O_NONBLOCK
    }
    #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(0o400000 | 0o4000); // O_NOFOLLOW | O_NONBLOCK
    }
    #[cfg(all(target_os = "linux", target_arch = "aarch64"))]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(0o100000 | 0o4000); // O_NOFOLLOW | O_NONBLOCK
    }
    opts.open(path)
}

fn allowed_mime(ext: &str, mime: &str) -> Option<&'static str> {
    match (ext, mime) {
        ("mp4" | "m4v", "video/mp4" | "video/x-m4v") => Some("video/mp4"),
        ("mov", "video/quicktime" | "video/mp4") => Some("video/quicktime"),
        ("webm", "video/webm") => Some("video/webm"),
        _ => None,
    }
}

fn valid_video_header(ext: &str, head: &[u8]) -> bool {
    match ext {
        "mp4" | "m4v" => head.get(4..8) == Some(b"ftyp"),
        "mov" => matches!(
            head.get(4..8),
            Some(b"ftyp" | b"moov" | b"mdat" | b"wide" | b"free" | b"skip")
        ),
        "webm" => head.starts_with(b"\x1a\x45\xdf\xa3"),
        _ => false,
    }
}

fn inspect_video(path: &Path, mime: &str) -> Result<VideoGrant, String> {
    if !path.is_absolute() || !plain_parents(path) {
        return Err(UNAVAILABLE.into());
    }
    let ext = path
        .extension()
        .and_then(|s| s.to_str())
        .map(str::to_ascii_lowercase)
        .ok_or_else(|| UNAVAILABLE.to_string())?;
    let safe_mime = allowed_mime(&ext, mime).ok_or_else(|| UNAVAILABLE.to_string())?;
    let lmeta = fs::symlink_metadata(path).map_err(|_| UNAVAILABLE.to_string())?;
    if !lmeta.is_file() {
        return Err(UNAVAILABLE.into());
    }
    let canonical = path.canonicalize().map_err(|_| UNAVAILABLE.to_string())?;
    let mut file = open_nofollow(&canonical).map_err(|_| UNAVAILABLE.to_string())?;
    let meta = file.metadata().map_err(|_| UNAVAILABLE.to_string())?;
    if !meta.is_file() || !(1..=MAX_VIDEO_BYTES).contains(&meta.len()) {
        return Err(UNAVAILABLE.into());
    }
    #[cfg(unix)]
    let identity = {
        use std::os::unix::fs::MetadataExt;
        if meta.nlink() != 1 {
            return Err(UNAVAILABLE.into());
        }
        (meta.dev(), meta.ino())
    };
    let mut head = [0u8; 16];
    let n = file.read(&mut head).map_err(|_| UNAVAILABLE.to_string())?;
    if !valid_video_header(&ext, &head[..n]) {
        return Err(UNAVAILABLE.into());
    }
    let modified = meta.modified().map_err(|_| UNAVAILABLE.to_string())?;
    Ok(VideoGrant {
        path: canonical,
        mime: safe_mime.to_string(),
        length: meta.len(),
        modified,
        #[cfg(unix)]
        identity,
    })
}

fn verify_open_file(grant: &VideoGrant, file: &File) -> bool {
    let Ok(meta) = file.metadata() else {
        return false;
    };
    if !meta.is_file() || meta.len() != grant.length {
        return false;
    }
    if meta.modified().ok() != Some(grant.modified) {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.nlink() != 1 || (meta.dev(), meta.ino()) != grant.identity {
            return false;
        }
    }
    true
}

fn accept_loop(
    listener: TcpListener,
    port: u16,
    running: Arc<AtomicBool>,
    tokens: Arc<RwLock<TokenStore>>,
    active_conns: Arc<AtomicUsize>,
) {
    for incoming in listener.incoming() {
        if !running.load(Ordering::Acquire) {
            break;
        }
        let Ok(stream) = incoming else { continue };
        if active_conns.fetch_add(1, Ordering::AcqRel) >= MAX_CONNS {
            active_conns.fetch_sub(1, Ordering::AcqRel);
            let _ = write_status(&stream, 503, "Service Unavailable");
            continue;
        }
        let t_tokens = tokens.clone();
        let t_conns = active_conns.clone();
        let _ = thread::Builder::new()
            .name("omh-media-conn".into())
            .spawn(move || {
                handle_conn(stream, port, t_tokens);
                t_conns.fetch_sub(1, Ordering::AcqRel);
            });
    }
}

fn write_status(mut stream: &TcpStream, code: u16, reason: &str) -> io::Result<()> {
    write!(
        stream,
        "HTTP/1.1 {code} {reason}\r\nContent-Length: 0\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
    )
}

fn parse_range(header: &str, total: u64) -> Result<(u64, u64), ()> {
    if total == 0 {
        return Err(());
    }
    let spec = header
        .trim()
        .strip_prefix("bytes=")
        .ok_or(())?
        .split(',')
        .next()
        .ok_or(())?
        .trim();
    let (start_s, end_s) = spec.split_once('-').ok_or(())?;
    if start_s.is_empty() {
        let suffix: u64 = end_s.parse().map_err(|_| ())?;
        if suffix == 0 {
            return Err(());
        }
        let start = total.saturating_sub(suffix);
        return Ok((start, total - 1));
    }
    let start: u64 = start_s.parse().map_err(|_| ())?;
    if start >= total {
        return Err(());
    }
    let end = if end_s.is_empty() {
        total - 1
    } else {
        let parsed: u64 = end_s.parse().map_err(|_| ())?;
        if parsed < start {
            return Err(());
        }
        parsed.min(total - 1)
    };
    Ok((start, end))
}

fn handle_conn(mut stream: TcpStream, port: u16, tokens: Arc<RwLock<TokenStore>>) {
    let _ = stream.set_read_timeout(Some(IO_TIMEOUT));
    let _ = stream.set_write_timeout(Some(IO_TIMEOUT));
    let mut raw = Vec::with_capacity(1024);
    let mut buf = [0u8; 1024];
    loop {
        if raw.len() >= MAX_HEADER_BYTES {
            let _ = write_status(&stream, 431, "Request Header Fields Too Large");
            return;
        }
        let Ok(n) = stream.read(&mut buf) else {
            return;
        };
        if n == 0 {
            return;
        }
        raw.extend_from_slice(&buf[..n]);
        if raw.windows(4).any(|w| w == b"\r\n\r\n") {
            break;
        }
    }
    let Ok(text) = std::str::from_utf8(&raw) else {
        let _ = write_status(&stream, 400, "Bad Request");
        return;
    };
    let mut lines = text.split("\r\n");
    let Some(req_line) = lines.next() else {
        let _ = write_status(&stream, 400, "Bad Request");
        return;
    };
    let mut parts = req_line.split_whitespace();
    let Some(method) = parts.next() else {
        let _ = write_status(&stream, 400, "Bad Request");
        return;
    };
    let Some(target) = parts.next() else {
        let _ = write_status(&stream, 400, "Bad Request");
        return;
    };
    if !matches!(method, "GET" | "HEAD") {
        let _ = write_status(&stream, 405, "Method Not Allowed");
        return;
    }
    let mut host_ok = false;
    let mut range_hdr: Option<String> = None;
    let expected_ip = format!("127.0.0.1:{port}");
    let expected_lh = format!("localhost:{port}");
    for line in lines {
        if line.is_empty() {
            break;
        }
        if let Some((k, v)) = line.split_once(':') {
            let k = k.trim();
            let v = v.trim();
            if k.eq_ignore_ascii_case("host") {
                host_ok = v.eq_ignore_ascii_case(&expected_ip) || v.eq_ignore_ascii_case(&expected_lh);
            } else if k.eq_ignore_ascii_case("range") {
                range_hdr = Some(v.to_string());
            }
        }
    }
    if !host_ok {
        let _ = write_status(&stream, 403, "Forbidden");
        return;
    }
    let path_only = target.split('?').next().unwrap_or("");
    let Some(token) = path_only.strip_prefix("/v/") else {
        let _ = write_status(&stream, 404, "Not Found");
        return;
    };
    if token.len() != 64 || !token.bytes().all(|b| b.is_ascii_hexdigit()) {
        let _ = write_status(&stream, 404, "Not Found");
        return;
    }
    let grant = tokens.read().ok().and_then(|store| store.get(token));
    let Some(grant) = grant else {
        let _ = write_status(&stream, 404, "Not Found");
        return;
    };
    let Ok(mut file) = open_nofollow(&grant.path) else {
        let _ = write_status(&stream, 404, "Not Found");
        return;
    };
    if !verify_open_file(&grant, &file) {
        let _ = write_status(&stream, 404, "Not Found");
        return;
    }
    let total = grant.length;
    let (status_line, start, end) = if let Some(ref rh) = range_hdr {
        match parse_range(rh, total) {
            Ok((s, e)) => ("HTTP/1.1 206 Partial Content", s, e),
            Err(()) => {
                let _ = write!(
                    stream,
                    "HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */{total}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                );
                return;
            }
        }
    } else {
        ("HTTP/1.1 200 OK", 0, total - 1)
    };
    let content_len = end - start + 1;
    let mut headers = format!(
        "{status_line}\r\nContent-Type: {}\r\nAccept-Ranges: bytes\r\nContent-Length: {content_len}\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n",
        grant.mime
    );
    if range_hdr.is_some() {
        headers.push_str(&format!("Content-Range: bytes {start}-{end}/{total}\r\n"));
    }
    headers.push_str("\r\n");
    if stream.write_all(headers.as_bytes()).is_err() {
        return;
    }
    if method == "HEAD" {
        return;
    }
    if start > 0 && file.seek(SeekFrom::Start(start)).is_err() {
        return;
    }
    let mut remaining = content_len;
    let mut chunk = vec![0u8; CHUNK_BYTES];
    while remaining > 0 {
        let want = (remaining as usize).min(chunk.len());
        match file.read(&mut chunk[..want]) {
            Ok(0) | Err(_) => break,
            Ok(n) => {
                if stream.write_all(&chunk[..n]).is_err() {
                    break;
                }
                remaining -= n as u64;
            }
        }
    }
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
    let mut f = File::open("/dev/urandom")?;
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::UNIX_EPOCH;

    fn temp_video(name: &str, bytes: &[u8]) -> PathBuf {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("omh-video-test-{}-{nonce:x}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join(name);
        fs::write(&path, bytes).unwrap();
        path
    }

    fn http_get(port: u16, req: &str) -> String {
        let mut s = TcpStream::connect(format!("127.0.0.1:{port}")).unwrap();
        s.write_all(req.as_bytes()).unwrap();
        let mut out = Vec::new();
        s.read_to_end(&mut out).unwrap();
        String::from_utf8_lossy(&out).into_owned()
    }

    #[test]
    fn range_parsing_handles_bounded_open_suffix_and_invalid_ranges() {
        assert_eq!(parse_range("bytes=0-9", 100), Ok((0, 9)));
        assert_eq!(parse_range("bytes=50-", 100), Ok((50, 99)));
        assert_eq!(parse_range("bytes=-10", 100), Ok((90, 99)));
        assert_eq!(parse_range("bytes=0-999", 100), Ok((0, 99)));
        assert!(parse_range("bytes=100-110", 100).is_err());
        assert!(parse_range("bytes=20-10", 100).is_err());
        assert!(parse_range("bytes=-0", 100).is_err());
        assert!(parse_range("items=0-5", 100).is_err());
    }

    #[test]
    fn streams_valid_mp4_with_range_and_rejects_bad_headers_or_cleared_tokens() {
        let mp4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2ABCDEFGH";
        let path = temp_video("demo.mp4", mp4);
        let state = MediaStreamState::default();
        let url = state.register(path.to_str().unwrap(), "video/mp4").unwrap();
        let stripped = url.strip_prefix("http://127.0.0.1:").unwrap();
        let (port_s, route) = stripped.split_once('/').unwrap();
        let port: u16 = port_s.parse().unwrap();

        let partial = http_get(
            port,
            &format!("GET /{route} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nRange: bytes=4-11\r\n\r\n"),
        );
        assert!(partial.starts_with("HTTP/1.1 206 Partial Content\r\n"));
        assert!(partial.contains("Content-Type: video/mp4\r\n"));
        assert!(partial.contains(&format!("Content-Range: bytes 4-11/{}\r\n", mp4.len())));
        assert!(partial.ends_with("ftypisom"));

        let wrong_host = http_get(
            port,
            &format!("GET /{route} HTTP/1.1\r\nHost: evil.example:{port}\r\n\r\n"),
        );
        assert!(wrong_host.starts_with("HTTP/1.1 403 Forbidden"));

        state.clear();
        let cleared = http_get(
            port,
            &format!("GET /{route} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"),
        );
        assert!(cleared.starts_with("HTTP/1.1 404 Not Found"));

        state.shutdown();
        let _ = fs::remove_file(&path);
        let _ = fs::remove_dir(path.parent().unwrap());
    }

    #[test]
    fn rejects_non_video_magic_bytes_and_non_video_extensions() {
        let fake = temp_video("fake.mp4", b"not actually an mp4 file");
        let state = MediaStreamState::default();
        assert!(state.register(fake.to_str().unwrap(), "video/mp4").is_err());
        let txt = temp_video("notes.txt", b"\x00\x00\x00\x18ftypisom");
        assert!(state.register(txt.to_str().unwrap(), "video/mp4").is_err());
        let _ = fs::remove_file(&fake);
        let _ = fs::remove_dir(fake.parent().unwrap());
        let _ = fs::remove_file(&txt);
        let _ = fs::remove_dir(txt.parent().unwrap());
    }
}
