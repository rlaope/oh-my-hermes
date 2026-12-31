# Places screen contract

What `/places` and Ctrl+S promise in the OMH TUI. `tests/test_tui_places_screen_contract.py` and
`tests/test_tui_places_hub.py` hold it. The TUI boundary is in [OMH-TUI-BOUNDARY.md](OMH-TUI-BOUNDARY.md).

## Row

`pointer glyph title ... state`. The state column is reserved and the title is cut with `…`.
Two rows can be told apart without opening them. A raw id is never the title.

| Place | Title |
| --- | --- |
| Inbox | job name, delivery age, first meaningful line of the run |
| Signals | job name, short error line or time |
| Artifacts | path or first content line, age |
| Board | ticket title |
| Bots | bot or session name, with a plain fallback |

The Inbox has one row per job: its run count and latest result. `Enter`, `m`, `n`, `s` and `c` on that row
act on the latest run. Unread runs are counted on it, and landing on an earlier unread run unfolds its job.

## Status

The glyph and the word carry the state; color only repeats it, so `NO_COLOR` loses nothing.

| Glyph | State |
| --- | --- |
| `✗` | failed |
| `!` | needs you |
| `◆` | unread |
| `○` | running |
| `●` | read or healthy |
| `·` | quiet, paused, dismissed or muted; sorted last |

A row that happened since the last time its place was looked at says `new` in the state column. Looking never
marks anything read. The first visit marks nothing.

## Focus

Exactly one pane is focused and looks focused. The other keeps a dim pointer.
One pane below 100 columns, two from 100, one notice below 40x10.

## Needs you

Bare `/places` and Ctrl+S open this list over the tab the urgency ranking picks. It is not a sixth tab. It holds
failed signals, then waiting ones, then each job with an unread run, newest first. `Enter` goes to the item on its
tab and opens it. `0` comes back. With nothing to show, the tab opens as usual.

## Keys

| Key | Does |
| --- | --- |
| `0` | back to Needs you |
| `q` | close |
| `Esc`, `h`, Left | back one level; `Esc` on the top level closes |
| `1`-`5`, `[`, `]` | change place |
| `j`/`k`, arrows, PgUp/PgDn, `g`/`G` | move in the focused pane |
| `Enter`, `l`, Right | open the next level, on the first press |
| `r` | refresh |
| `/` | search; `n`/`N` step through matches and `Esc` ends it |
| `?` | every key for this place |
| `c` | copy the path or id of the selected row |
| `e` | unfold or fold the earlier runs of an Inbox job |
| `t` | read the chat an artifact or DAG signal came from; shown only where the row names it |
| `d u m n p s` | act on the selected row |
| `z` | snooze a signal for 24 hours, repeats included; `u` wakes it. Stored locally |
| `y` | confirm; any other key says "Cancelled", and a navigation key still moves |
| wheel | scroll the pane under the pointer |

A key that cannot act on the selected row is not advertised. The footer always keeps `q close` and `? more`.

## Rules

- `/places` and Ctrl+S land on what is most urgent: failures, then waiting work, then unread runs.
- Loading, empty and unavailable states say why and what to do next.
- Previews are inert: nothing in them is opened, followed or run. A copy is always one line.
- Anything that creates or changes something outside Places asks first.
