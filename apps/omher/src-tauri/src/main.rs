#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
fn main() {
    // a TERMINALS Claude Code's status line runs this binary as a relay: handled before anything of the app starts
    let args: Vec<std::ffi::OsString> = std::env::args_os().collect();
    // a restored Shell row's program (Program Resume): started in place of this process, before anything of the app
    if let Some(code) = omher_lib::resume_exec(&args) {
        std::process::exit(code);
    }
    // Restart to update's keeper of the TERMINALS programs (rule 69): handled before anything of the app starts
    if let Some(code) = omher_lib::terminal_keeper(&args) {
        std::process::exit(code);
    }
    if let Some(code) = omher_lib::statusline_relay(&args) {
        std::process::exit(code);
    }
    // its hooks run this binary as a relay too (rule 66): handled before anything of the app starts
    if let Some(code) = omher_lib::claude_hook_relay(&args) {
        std::process::exit(code);
    }
    // the read-only command line for agents and scripts (rule 80): `omher ls`, `status`, `open`, `--skill`, `help`
    if let Some(code) = omher_lib::cli_main(&args) {
        std::process::exit(code);
    }
    omher_lib::run()
}
