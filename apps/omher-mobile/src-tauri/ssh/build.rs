use std::{
    env, fs,
    path::{Path, PathBuf},
};

fn read_source(path: &Path) -> String {
    println!("cargo:rerun-if-changed={}", path.display());
    fs::read_to_string(path)
        .unwrap_or_else(|err| panic!("could not read {}: {err}", path.display()))
        .replace("\r\n", "\n")
}

fn section<'a>(source: &'a str, start: &str, end: &str) -> &'a str {
    let start = source
        .find(start)
        .unwrap_or_else(|| panic!("missing {start}"));
    let len = source[start..]
        .find(end)
        .unwrap_or_else(|| panic!("missing {end} after {start}"));
    &source[start..start + len + end.len()]
}

fn replace_once(source: &str, old: &str, new: &str) -> String {
    assert_eq!(
        source.matches(old).count(),
        1,
        "desktop bootstrap changed near {old}"
    );
    source.replacen(old, new, 1)
}

fn main() {
    let manifest = PathBuf::from(env::var_os("CARGO_MANIFEST_DIR").unwrap());
    let desktop = manifest.join("../../../omher/src-tauri/src");
    let peers = read_source(&desktop.join("peers.rs"));
    let bridge = read_source(&desktop.join("bridge.rs"));

    // Keep discovery, hash-checked upload and quoting sourced from the desktop.
    // Mobile asks the bridge to choose its port and reads the token from stdin.
    // A buffered `head -c` (BSD, macOS) may read past the bridge bytes, so the
    // script asks for the token only after the copy is verified or reused. The
    // client sends nothing else on stdin before OMHER_PEER_TOKEN.
    let script = section(&peers, "pub fn remote_script(", "\n}");
    let script = replace_once(script, ", remote_port: u16, token: &str", "");
    let script = replace_once(
        &script,
        "    debug_assert!(token.bytes().all(|c| c.is_ascii_hexdigit()));\n",
        "",
    );
    let script = replace_once(
        &script,
        r#"OMHER_BRIDGE_TOKEN={token} exec "$py" "$f" --port {remote_port} --app --exit-on-stdin-eof"#,
        r#"echo OMHER_PEER_TOKEN
IFS= read -r OMHER_BRIDGE_TOKEN || exit 6
export OMHER_BRIDGE_TOKEN
exec "$py" "$f" --port 0 --app --exit-on-stdin-eof"#,
    );

    let output = [
        section(&peers, "pub fn script_sha12(", "\n}"),
        &script,
        section(&peers, "pub const DISCOVER_PYTHON:", "\"#;"),
        section(&peers, "pub fn sh_quote(", "\n}"),
        section(&bridge, "pub const READY_PREFIX:", ";"),
        section(&bridge, "pub fn parse_ready_line(", "\n}"),
        section(&bridge, "pub fn hex(", "\n}"),
    ]
    .join("\n\n");
    let out_dir = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    fs::write(out_dir.join("bootstrap.rs"), output).unwrap();
}
