#!/bin/sh
# Build omher kanban fixtures from Hermes v0.23.5's real CLI serializer on an isolated temp board.
# usage: kanban-fixtures-v0235.sh <hermes v0.23.5 checkout> <python with Hermes' deps> <out dir>
set -eu
CHECKOUT=$1; PY=$2; OUT=$3
S=$(mktemp -d "${TMPDIR:-/tmp}/kb-items.XXXXXX")
mkdir -p "$OUT"
H() { env -i HOME="$HOME" PATH=/usr/bin:/bin TMPDIR="$S" HERMES_HOME="$S" HERMES_KANBAN_HOME="$S" HERMES_KANBAN_DB="$S/kanban.db" \
        PYTHONPATH="$CHECKOUT" "$PY" -m hermes_cli.main "$@"; }
K() { H kanban "$@"; }
J() { K "$@" --json | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }

PARENT=$(J create "Ship the Kanban items view" --assignee default --body "Done means: omher shows a bot's Kanban tasks as item cards and CI is green." --completion-contract https://github.com/rlaope/oh-my-hermes/pull/3292)
RUN=$(J create "Write the items bridge ops" --assignee default --body "Done means: kanban.list and kanban.show return parsed tasks; tests pass.")
BLOCK=$(J create "Wait for CI on the items PR" --assignee default --body "Done means: CI on #3292 is green.")
REVIEW=$(J create "Review the waiting line copy" --assignee default)
DONE=$(J create "Pin BOUNDARY rule 73" --assignee default --body "Done means: rule 73 documented and pinned by tests.")
OTHER=$(J create "Bump the docs site" --assignee default --body "Done means: the private docs site shows the new page." --completion-contract https://github.com/octo-org/private-site/pull/12)
SCHED=$(J create "Retry the nightly build" --assignee default)
ELSE=$(J create "A task of another bot" --assignee friren)

K link "$RUN" "$PARENT" >/dev/null
K link "$BLOCK" "$PARENT" >/dev/null
K claim "$RUN" >/dev/null
K claim "$BLOCK" >/dev/null
K block "$BLOCK" CI on '#3292' --kind needs_input >/dev/null
K claim "$REVIEW" >/dev/null
K request-review "$REVIEW" --summary "Copy drafted in en/ko/ja/zh" --force >/dev/null
K claim "$DONE" >/dev/null
K complete "$DONE" --result "Rule 73 added" --metadata '{"published_pr": "https://github.com/rlaope/oh-my-hermes/pull/3290"}' --force >/dev/null
K schedule "$SCHED" after the 18:00 quota reset >/dev/null
K comment "$RUN" "Started on the bridge side; fixtures next." --author default >/dev/null

# the exact argv forms the bridge runs (BOUNDARY rule 73)
H -p default kanban list --assignee default --json > "$OUT/list.json"
for t in "$PARENT" "$RUN" "$BLOCK" "$REVIEW" "$DONE" "$OTHER" "$SCHED"; do
  H -p default kanban show "$t" --json > "$OUT/show-$t.json"
done
H -p default kanban comment --author user "$BLOCK" -- '-p default; $(id) `x` | --profile=evil "q"' > "$OUT/comment.out"
H -p default kanban unblock "$BLOCK" > "$OUT/unblock.out"
H -p default kanban show "$BLOCK" --json > "$OUT/show-after-$BLOCK.json"
echo "$PARENT $RUN $BLOCK $REVIEW $DONE $OTHER $SCHED $ELSE" > "$OUT/ids.txt"
# scrub this computer's names out of the values (workspace paths, claim locks); nothing else is changed
"$PY" - "$OUT" "$S" <<'EOF'
import pathlib, re, socket, sys
out, tmp = pathlib.Path(sys.argv[1]), sys.argv[2]
host = socket.gethostname()
for p in out.glob("*.json"):
    s = p.read_text(encoding="utf-8").replace(tmp, "/home/demo/.hermes").replace(host, "demo-host")
    s = re.sub(r'"demo-host:\d+"', '"demo-host:4242"', s)
    p.write_text(s, encoding="utf-8")
EOF
rm -rf "$S"
