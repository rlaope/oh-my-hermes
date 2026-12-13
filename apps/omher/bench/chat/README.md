# Local chat and Multi-Bot Room measurements

[Raw samples](measurement.json) compare the app at `59ced5697` (base) with
the production source blobs listed in the file (new). The baseline window
used `98f8d0d3a`, whose entire `apps/omher` tree matched `59ced5697`.
The arrays preserve run order. Each cell below is the median of **all**
samples for that arm and workload, in milliseconds, except the last two counts.

| Local operation | Base | New | Samples per arm |
| --- | ---: | ---: | ---: |
| Bot answer chunk to DOM, 1 room | 7 | 5 | 112 |
| Room draft input handler, 1 room | 15 | 4 | 96 |
| Room send click to confirmed row, 1 room | 41.5 | 18 | 4 |
| Three new replies to DOM, 1 room | 32 | 6 | 48 |
| Open 600 room rows, 1 room | 87 | 84.5 | 4 |
| Bot answer chunk to DOM, 100 rooms | 9 | 5 | 56 |
| Three new replies to DOM, 100 rooms | 32 | 10 | 24 |
| Open 600 room rows, 100 rooms | 89.5 | 91 | 2 |
| Translate 5,000 user/answer pairs, newest 200 returned | 57.2152 | 8.6722 | 9 |
| Dispatch 1,000 chunks and select pending asks, 100 chats | 8.268 | 3.481 | 9 |
| Reducer alone, 1,000 chunks in one 5,000-row stress chat | 1.435 | 1.725 | 9 |
| Unrelated sidebar rows constructed during a turn, 100 rooms | 2,900 | 0 | 2 |
| Rows visible after overlapping notifications, 657 expected | 637 | 657 | 6 |

## Workloads and limits

Each run used a fresh, visible debug Tauri window on the same Mac with
an isolated home, a Vite test probe and local synthetic bridge replies.
The app handled the events and rendered the UI in WKWebView. The probe
sent one draft into a 200-message conversation, then emitted 28 lines,
one per animation frame, checking the final answer and send count. The
100-room variant counted sidebar row construction during streaming and
completion. The active room had three bots and 600 initial events in
three pages. The probe dispatched 24 Korean/Latin edits, sent once and
delivered 12 groups of three replies. It checked all 637 sequence IDs.
Input timing covers synchronous input dispatch. Other window timings end
at a DOM mutation observed with the expected text or row.

To reproduce the ordering race, hold the next idle room log snapshot.
Append 20 sequenced replies, each with a change notification followed by
an unrelated room notification. Release the stale snapshot after 75 ms,
then check the rendered sequence after 550 ms. Base read once. New made
one follow-up read and rendered every row in order. See
[`roomLog.test.ts`](../../src/pages/roomLog.test.ts) for the deterministic
regression covering the delayed response, cancellation and coalescing.

The bridge and store probes ran separately with three warmups followed by
nine trials per arm in alternating order. The Python probe called
`chat_messages` on synthetic alternating rows and checked output hashes.
The Node probe used a 200-row active chat and 99 ten-row chats, checking
`selectAsks` after each delta. The reducer-only stress case bypassed
dispatch and selection and used a history above the normal open limit.

Opening a room showed no consistent improvement. The reducer alone paid
a small extra cost in the stress case. These are local observations on
one machine under varying load. They do not measure production package
performance, physical keyboard or display latency, network time, or model
generation speed. Use correctness tests as gates, not these wall times.

## Opening rooms and returning to bot chat

[Rendering samples](rendering.json) compare the `da7f51c0e` app to the two source
blobs in the file. The baseline macOS window used the identical app tree from
`03bef8029`. Six pairs ran in alternating order on the same M4 Pro with an
isolated debug Tauri window per run. Values are medians across **all** samples
per arm, in milliseconds. Times run from navigation until the expected last
message appears in the DOM. The additional `Frame` fields stop after reading
that row's geometry in the next animation frame.

| Workload | Base | New | Samples per arm |
| --- | ---: | ---: | ---: |
| First room, simple bold | 93 | 46.5 | 6 |
| Plain room | 64.5 | 35 | 6 |
| Mixed room | 74.5 | 50 | 6 |
| Rich room | 97.5 | 83.5 | 6 |
| Return to bot chat | 57.5 | 48.5 | 18 |
| Dispatch and select pending asks, 100 chats | 3.84 | 2.481 | 9 |

Each run starts with the 200-message bot, one local send and 28 streamed
lines. Open a 600-row room with one bold phrase per message, then replay the
same draft, member replies and delayed snapshot described above. All 657
rows must appear in order. Return to the bot chat before opening each of
three more 600-row rooms in rotating order. Each has 150 user messages
and 450 bot replies. The plain room cycles through short multilingual
sentences. Every ten rows of the mixed room contain six plain, two bold
and two richer messages. The rich room cycles through lists, inline code,
emphasis, strikethrough and multiple paragraphs. Check every row ID and
compare SHA-256 digests of all rendered bubble HTML for each workload.

The separate Node store test dispatches 1,000 chunks to one 200-row chat
with 99 other chats and calls `selectAsks` after each dispatch. It uses
three warmups and nine paired trials. The React server render samples
measure batches of 450 messages with two warmups and nine paired trials.
A separate Node process per arm sampled 10,000 replaced chat maps and
10,000 replaced item arrays across 500,000 chunks. Forced collection
released all sampled references in both arms. This checks cache retention
only. All runs used synthetic local data without a live model.
