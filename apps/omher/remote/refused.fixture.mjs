// What a phone must never reach, by the names a changed page would try: used by the tests of each layer
// (relay, host.js, web server; the bridge and the shell keep their own copies in Python and Rust).
export const REFUSED_COMMANDS = [
  "shell_start", "session_start", "session_write", "session_close", "session_resize", "session_close_all", "session_list",
  "kept_attach", "rterm_start", "rterm_end", "rterm_probe", "chat_start", "chat_input", "chat_close", "chat_close_all",
  "account_login_start", "account_login_cancel", "gh_login_start", "worktree_create", "worktree_remove", "term_path_read",
  "term_ports", "term_media_read", "custom_agent_preview", "custom_agent_confirm", "custom_agent_remove", "set_agent_cli_enabled",
  "remote_sessions", "remote_attach", "remote_chat_attach", "remote_check", "peers_list", "peers_watch", "peers_hosts", "peers_check", "peers_add", "agent_state", "open_media",
  "update_install", "daemon_ensure", "plugin:event|listen", "plugin:event|unlisten", "plugin:process|exit", "plugin:dialog|open",
];
export const REFUSED_OPS = [
  "term.git_status", "term.git_stamps", "term_queue.add", "term_queue.list", "accounts.list", "accounts.add", "accounts.pool", "accounts.set_active", "accounts.remove",
  "panel.diff", "panel.terminal", "panel.session_terminal", "panel.commit", "panel.push", "files.read", "files.tree", "runs.session_get",
  "bots.delete", "bots.create", "bots.routes_set", "bots.restart", "computer.toggle", "computer.grant", "device.authorize",
  "device.exec", "device.declare", "machines.set", "machines.list", "cloud.machines", "cloud.connect", "peers.probe", "peers.attach", "peers.detach", "fallback.set", "plugins.toggle", "plugins.install", "apps.list", "apps.install", "apps.login", "apps.remove", "mcp.status", "mcp.test", "mcp.reload", "folder.open", "rooms.create",
  "rooms.disband", "thread.remove", "rollback.restore", "vault.unlock_prompt",
];
// The login cards' two ops, refused until the phone has its login sheets: to allow them, name them in phone-allow.json's
// `login_and_code` group and in the bridge's PHONE_OPS, and delete this line and its uses.
export const NOT_YET_OPS = ["secure.ready", "secure.respond"];
