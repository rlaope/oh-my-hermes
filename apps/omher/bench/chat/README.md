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

## Long rooms, streaming and composer work

[Window samples](windowing.json) compare `b695dc53b` with the fourteen
frontend blobs in the file. These are medians of **all** samples for
each arm, from six alternating pairs of fresh, visible debug Tauri
windows on one M4 Pro. No pair was dropped. The source of messages was
a local synthetic bridge. Other tests were running on this machine.
The measurements do not cover the installed release, a remote model,
network round trips, hardware GPU utilization or display latency.

| Workload | Base | New | Samples per arm |
| --- | ---: | ---: | ---: |
| Open 600 mixed messages, next frame with layout | 147.5 ms | 66.5 ms | 6 |
| Open 600 rich messages, same endpoint | 165.5 ms | 34 ms | 6 |
| Open 600 plain messages, same endpoint | 90.5 ms | 21 ms | 6 |
| Open 5,000 mixed messages, last row in DOM | 314 ms | 21 ms | 6 |
| Open 5,000 mixed messages, next frame with layout | 737 ms | 22 ms | 6 |
| Mounted messages at the tail of 5,000 | 5,000 | 40 | 6 |
| History reads for 5,000 rows | 25 | 10 | 6 |
| Return to the individual bot, DOM | 47 ms | 41 ms | 18 |
| Frame-spaced bot delta to DOM | 5 ms | 5 ms | 168 |
| Interval between scripted scroll callbacks | 83 ms | 17 ms | 534 |
| App and WebKit CPU time for opens, returns, jumps and scroll | 13.515 s | 1.85 s | 6 |
| App and WebKit summed RSS after opening 5,000 | 1,337.1 MiB | 690.9 MiB | 6 |
| Summed RSS after scrolling and a 1.6 s pause | 1,004.2 MiB | 621.55 MiB | 6 |
| CPU time during that pause | 0.07 s | 0.12 s | 6 |
| WebKit GPU process RSS at load | 67.1 MiB | 60.75 MiB | 6 |
| WebKit GPU process RSS after the pause | 50.95 MiB | 62.2 MiB | 6 |

Start with a 200-message bot chat, send once and deliver 28 lines one
per frame. Open the mixed, rich, plain and long rooms in that order,
returning to the bot between rooms. Use the same message mix described
above. `DomMs` ends on the last expected row's insertion. `FrameMs` ends
after reading its height in the next animation frame. Check the visible
tail and the consecutive IDs of the mounted messages. Take the load
snapshot after a further 250 ms. Jump to the middle, top, middle and
bottom. Move up by 112 CSS pixels for 45 animation frame callbacks,
then back down for 45. Retain the 89 intervals between callbacks in each
run, including five extra viewport checks. Check the tail again. CPU
time sums process counters between the start of room navigation and the
end of this exercise. The sum includes the app and its WebContent,
Networking and GPU processes. RSS can count shared pages multiple times.

[Behavior checks](windowing-checks.json) used separate launches. In a
single burst, 1,000 chunks reached synchronous listeners in both arms.
Before the final answer the view received 1,000 notifications on base and
one on new. The script checked the completed answer. After a delayed
history read the last visible ID was 607 on base and 657 on new. Sweeping
the histories recovered every message with matching bubble HTML digests
for 657, 600 mixed, 600 rich and 600 plain rows. The copy check intercepted
the local clipboard callback. Whole-list selection, partial selection,
keyboard access and resize have separate observations. Asking for the
entire transcript mounts it until the room closes, with the associated
cost of a full rendering.

For an 18-line draft at 2× scale, the backing surface went from 1,920 ×
656 to 1,920 × 240 pixels. A frame cleared 1,920 × 148 pixels on new.
The offscreen sample recorded 25 draws on base and none on new over
about 600 ms. In deterministic dark and light samples respectively, six
and two pixels differed in color or alpha. The painted positions matched
and the largest alpha or premultiplied channel difference was one unit.

In the first expansion check the button was the active element but did
not match CSS `:focus`, so it remained clipped. In the additional run
with document focus recorded, the button matched `:focus` and appeared
at y=72 with a height of 28 CSS pixels. Activation transferred focus to
the history and kept row 600 in view. A scroll made in the same task
as dismissing the reply bar was restored to the previous top anchor.
After letting the resize settle, a scroll to the middle held rows
273 through 281 at the same offset across the next reply.

[Idle checks](windowing-idle.json) contain two separate single pairs
after the same scroll exercise, outside the six pairs above. In the
15-second run summed CPU time rose from 0.26 to 0.59 seconds. In the
90-second run it rose from 1.19 to 1.26 seconds. WebKit Networking
accounted for 0.04 and 0.15 seconds respectively in that longer run.
The app process used 0.24 and 0.19 seconds. GPU service CPU time was
0.45 seconds for each arm. At the last sample, summed RSS was 631.5
and 399.8 MiB, with 39.5 and 35.4 MiB in the GPU service. Both arms
kept the same visible rows and offset on a mid-history append after
the pause. These isolated samples cannot establish a sustained idle
CPU benefit or rule out longer-term retention.

### Reply bar resize and final verification

The final change keeps width-based anchoring and limits height-only
correction to a pinned bottom that has not moved. The same immediate
dismissal and scroll now leave IDs 273 through 281 at scrollTop 20,706
before and after the next reply. The width check kept message 278 at the
same offset across 1,032, 305 and 1,032 CSS pixels. Focused expansion,
partial selection, whole-list selection and all four digest sweeps passed.

[Final samples and checks](windowing-final.json) repeat the same procedure
on the updated frontend. Only the room history source blob changed. This
table uses all six **new** alternating pairs against `b695dc53b`, with no
exclusions. Medians are independent of the earlier series because machine
load changed. The longer idle diagnostics above apply to the earlier build.

| Workload | Base | Final | Samples per arm |
| --- | ---: | ---: | ---: |
| Open 600 mixed messages, next frame with layout | 116 ms | 41.5 ms | 6 |
| Open 600 rich messages, same endpoint | 130.5 ms | 25 ms | 6 |
| Open 600 plain messages, same endpoint | 76 ms | 17 ms | 6 |
| Open 5,000 mixed messages, last row in DOM | 264.5 ms | 18.5 ms | 6 |
| Open 5,000 mixed messages, next frame with layout | 628.5 ms | 19 ms | 6 |
| Return to the individual bot, DOM | 45 ms | 37 ms | 18 |
| Frame-spaced bot delta to DOM | 5 ms | 5 ms | 168 |
| Interval between scripted scroll callbacks | 75 ms | 17 ms | 534 |
| App and WebKit CPU time for opens, returns, jumps and scroll | 11.85 s | 1.4 s | 6 |
| App and WebKit summed RSS after opening 5,000 | 1,393.55 MiB | 725.4 MiB | 6 |
| WebKit GPU process RSS at load | 69.55 MiB | 62.6 MiB | 6 |
| WebKit GPU process CPU time for navigation and scroll | 0.335 s | 0.36 s | 6 |

The GPU process used slightly more CPU time in this series. Its RSS,
CPU time and the composer's drawing area are distinct measurements.
None gives the hardware GPU's busy time.

## Streaming, focus and returning from Select All

[Per-launch samples and source IDs](flow.json) compare `2ab733f8e` with the
same tree plus the six frontend blobs in that file. The same isolated debug
Tauri shell loaded minified Vite builds over loopback on an M4 Pro Mac.
A local bridge supplied generated messages. All three fresh launches per arm
are included, in base/new, new/base, base/new order. These are medians of
launch totals or, for timings marked *pooled*, all intervals in that arm.

| Workload | Base | Candidate | Observations per arm |
| --- | ---: | ---: | ---: |
| Visible composer canvas clears over 1.6 s with focus | 44 | 44 | 3 |
| Canvas clears over 4 s after a blur event | 112 | 0 | 3 |
| App and WebKit CPU during those 4 s | 0.38 s | 0.14 s | 3 |
| Geometry reads across 180 incoming text chunks | 734 | 78 | 3 |
| Completed line to DOM, pooled | 3 ms | 4 ms | 48 |
| App and WebKit CPU while streaming | 1.25 s | 1.24 s | 3 |
| Open 5,000 mixed room messages, next frame with layout | 37 ms | 38 ms | 3 |
| Scripted scroll interval, pooled | 17 ms | 17 ms | 267 |
| App and WebKit CPU while clearing selection and settling | 0.14 s | 0.26 s | 3 |
| Mounted rows after clearing Select All, then receiving 16 replies | 5,016 | 64 | 3 |
| App and WebKit CPU for 75 unrelated bot updates | 1.25 s | 0.24 s | 3 |
| App and WebKit CPU for 16 room updates | 1.21 s | 0.14 s | 3 |
| Room notification through history refresh and two frame callbacks, pooled | 64 ms | 33 ms | 48 |
| Summed app and WebKit RSS after those updates | 1,066.1 MiB | 1,079.1 MiB | 3 |

To repeat, keep the window visible. Dispatch focus, blur and focus on the
window, leaving 220 ms after blur before counting clears. Confirm animation
resumes. In a 200-message conversation send one message and emit one chunk
per animation frame, ending every eleventh chunk in a newline. Count calls
to `getBoundingClientRect` across the page and verify the exact raw answer
after every chunk. Check the completed transcript, open the long room,
scroll for 90 callbacks and discard the first interval. Select all children
of the transcript, check every row and both selection endpoints, center
row 2,701, then remove all ranges. Wait 580 ms and a frame. With the room
still open, send 75 frame-spaced deltas to the original bot and append 16
room messages one at a time. Verify the anchor moves less than one pixel
and re-expand using Find. The final room and conversation digests matched
across all launches.

Reinstating the window costs CPU once. It saves work on subsequent updates.
The retained RSS and line timings show no improvement in these samples.
Summed RSS can double-count shared pages. The GPU service's CPU seconds are a
subset of WebKit time. No hardware GPU usage, display scanout, remote model
latency or long-term memory trend was measured here.
