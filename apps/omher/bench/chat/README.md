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
