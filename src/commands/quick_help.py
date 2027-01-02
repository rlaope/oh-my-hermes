"""Short top-level help shared by the lightweight entry point and full parser.

Keep the text ASCII: a redirected stdout uses the locale's code page, and one
character it cannot encode (CP949 has no em dash) loses the whole help.
"""

_QUICK_HELP_TEXT = """\
usage: omh [global options] <command> [args]

OMH (oh-my-hermes) - Hermes-native setup, status, and workflow control plane.
Run `omh` with no command to open the OMH terminal.

Getting started & TUI:
  setup             Connect OMH workflows to Hermes
  doctor            Check install health and Hermes registration
  quickstart        Show the first-use OMH/Hermes path
  --antigravity     Chat with Google's agy [--agy-account NAME] [--resume ID]
  theme             Pick or list TUI themes (`omh theme --list`)
  update            Update OMH and refresh generated links

Status & diagnostics:
  hud, status       Print compact OMH status line (`--graph`, `--json`)
  probe             Inspect observable OMH/Hermes capabilities
  capabilities      List or inspect OMH capability families
  capability-policy Show or toggle offered capability families
  conformance       Check runtime-run evidence claim conformance

Workflows & control plane:
  recommend, cases  Map tasks to workflows or run demo cases
  chat, playbook    Preview routing or recommend playbooks
  coding, worktree  Prepare coding handoffs and bound worktrees
  runtime, loop     Inspect runtime runs and loop state
  harness, docs     List/validate harnesses and generated docs

Global & bare-launch options:
  -h, --help        Show this grouped summary
  --help-all        Show the complete command and alias inventory
  -V, --version     Show OMH version and build identity
  --omh-home PATH   Override OMH home (default: ~/.omh)
  --hermes-home P   Override Hermes home (default: ~/.hermes)
  --scope SCOPE     Default path scope (user | project)
  --pretty          Pretty-print JSON output
  Bare TUI only:    -r/--resume, -c/--continue, -p/--profile,
                    -w/--worktree, --new

Run `omh --help-all` or `omh help --all` for every command and alias.
Run `omh <command> --help` or `omh help <command>` for command options."""


def format_quick_help() -> str:
    return _QUICK_HELP_TEXT
