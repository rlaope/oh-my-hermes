# Provider, capture and routing measurements

These measurements cover local OMH code on one shared arm64 Mac with
CPython 3.14.7 and SQLite 3.53.1. Each comparison starts at `ea7759de4`.
The measurements used synthetic records and disposable homes. No model
inference, network latency or message delivery was timed. Other work ran
on the machine, so wall time includes variable scheduling and disk waits.
All sizes use decimal MB. Each arrow shows baseline → candidate.

## Provider prefetch

Candidate `130adb5f2`. Run the following at each revision in a clean
checkout with the project environment installed. Use a fresh process
for each size. On macOS, `/usr/bin/time -l` reports maximum RSS in bytes.

```sh
for n in 1000 5000 10000 50000 100000
do
  PYTHONHASHSEED=15 PYTHONPATH=. /usr/bin/time -l .venv/bin/python -P \
    tools/benchmarks/memory_runtime.py prefetch --records "$n" --repeats 3
done
```

The provider reads approved service records and reviews. Every fifth
record belongs to a foreign project. Each arm ran the same specific
lookup, miss, Korean query, broad query and tag lookup, first once and
then three times in one session. This exercises held-record suppression.
Each warm time is the median of all 15 untraced calls. First lookup is
the specific request after initialization. The traced column is the
largest of five separate per-call Python allocation peaks. RSS covers
the entire process including seeding, retained caches and verification.

| Records | Warm wall ms | Warm CPU ms | Traced MB | Peak RSS MB | First lookup ms | Warm speedup |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 63.78 → 13.83 | 59.74 → 13.74 | 12.09 → 1.61 | 126.47 → 111.30 | 92.47 → 40.19 | 4.61× |
| 5,000 | 323.33 → 66.40 | 300.49 → 66.23 | 59.36 → 7.30 | 234.73 → 148.93 | 583.83 → 273.35 | 4.87× |
| 10,000 | 1,281.01 → 136.02 | 1,254.63 → 135.60 | 118.59 → 14.34 | 392.50 → 229.65 | 7,371.69 → 589.83 | 9.42× |
| 50,000 | 34,530.72 → 3,320.19 | 32,080.90 → 3,272.34 | 592.20 → 311.73 | 1,470.58 → 756.60 | 47,433.96 → 5,442.01 | 10.40× |
| 100,000 | 70,799.33 → 7,870.18 | 66,395.35 → 7,636.31 | 1,183.83 → 622.77 | 2,649.26 → 1,427.23 | 87,738.84 → 18,051.41 | 9.00× |

All 100 first and warm output hashes matched, including the empty results.
A fresh session recovered the target in all ten runs. One process per
size and arm is insufficient for a latency distribution. The 10,000-row
traced peak met the 20 MB target. The 100 ms warm wall target was missed.
Beyond the 16,384-file decoded window, the provider returns to a complete
read. It still checks the corpus, so a six-figure lookup takes seconds.

### Integration check on 6.0

The same five-size prefetch run at `867c9398e`, including main through
`de19d372d`, again matched all 100 baseline output hashes. This repeat
used the same selection rule. It is separate from the original comparison.

| Records | Warm wall ms | Warm CPU ms | Traced MB | Peak RSS MB |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 14.66 | 14.62 | 1.61 | 110.20 |
| 5,000 | 68.75 | 67.97 | 7.30 | 147.57 |
| 10,000 | 146.46 | 144.34 | 14.34 | 229.90 |
| 50,000 | 3,529.94 | 3,512.92 | 311.73 | 848.94 |
| 100,000 | 7,203.32 | 7,191.03 | 622.77 | 1,624.85 |

## Attended turns and shutdown

The attended test calls `on_turn_start` followed by `prefetch`, including
the consolidation checks omitted by the prefetch loop above. It used
one fixed set of approved location records, candidates and reviews per
size, with no pending expiries. The provider initialized with the store
already present. Each process asked for location numbers four times.
Warm times are medians of calls two through four. Initialization and
shutdown are one measurement each. Phase timings use CPython monitoring.
This comparison isolates the provider changes through `6a7dfc9cd`.

| Records | Initialize wall ms | Warm wall ms | Warm CPU ms | Expiry check CPU ms | Shutdown wall ms |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 5,000 | 4,929 → 1,752 | 897 → 104 | 832 → 103 | 387 → 14 | 1,676 → 957 |
| 10,000 | 34,260 → 10,985 | 17,928 → 594 | 15,643 → 366 | 7,819 → 43 | 20,066 → 2,173 |

The check also ran on stores restored after initialization, and on
`ce4309e89` before the expiry change. Across those three revisions and
two store setups, all 48 turns agreed on record order, rendering and
exclusion counts. All 36 warm responses matched byte for byte. The first
responses differed only in the observed session start timestamp. Stores
with actionable deadlines require the actual review checks.

## Capture

The candidate is `8ce264c20`. Each cell began with one synthetic library
entry and numbered location records, each with its own candidate and
approval. The six captures through `omh_memory` saved a contact, a staging
database version, a parking location, a version update, a receipt rule
and another version update. Ordinary values are medians of saves 2, 3
and 5. Similar values are medians of saves 4 and 6, which had to find a
related record. First is save 1 after seeding. RSS covers the whole
process through six read-backs and shutdown.

| Records | Ordinary wall ms | Ordinary CPU ms | Similar wall ms | Similar CPU ms | First wall ms | First CPU ms | Peak RSS MB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 147.26 → 20.19 | 142.87 → 20.00 | 659.63 → 25.75 | 643.63 → 25.51 | 157.45 → 90.35 | 151.83 → 89.78 | 83.15 → 78.14 |
| 5,000 | 670.95 → 81.09 | 650.66 → 80.74 | 3,480.12 → 112.71 | 3,358.47 → 111.52 | 671.59 → 641.45 | 662.32 → 486.01 | 150.09 → 130.24 |
| 10,000 | 1,633.82 → 162.45 | 1,514.84 → 157.63 | 11,316.10 → 245.00 | 10,682.02 → 221.10 | 1,376.36 → 960.46 | 1,345.16 → 940.15 | 231.75 → 194.82 |
| 50,000 | 36,896.00 → 1,307.44 | 12,029.15 → 1,090.39 | 102,605.98 → 1,779.84 | 61,901.82 → 1,511.84 | 46,677.08 → 26,506.40 | 14,464.72 → 8,232.58 | 895.29 → 700.61 |
| 100,000 | 47,474.98 → 7,946.44 | 18,588.92 → 4,172.91 | 157,271.80 → 8,674.93 | 108,824.66 → 5,399.22 | 40,627.59 → 45,777.19 | 16,608.12 → 14,819.76 | 1,751.84 → 1,352.12 |

An earlier version (`d0be5d500`) reread the tail after 16,384 entries.
At 100,000 records its ordinary median rose from 47.47 to 66.79 seconds.
The new packed identity table covers up to 131,072 entries per section.
It retains fixed-size keys and derived filters between calls. Possible
matches, coarse timestamps and overflow still require canonical reads.

The first 100,000-record save was slower on the first pass despite
using less CPU. We repeated this size in reverse order, measuring
`130adb5f2` before `ea7759de4` with the same capture code and inputs.

| 100,000 records, reverse run | Wall ms | CPU ms |
| --- | ---: | ---: |
| First | 65,074.39 → 25,526.46 | 23,555.32 → 12,604.34 |
| Ordinary | 70,274.13 → 4,530.88 | 23,728.04 → 3,950.98 |
| Similar | 203,307.19 → 9,736.22 | 119,011.34 → 6,756.71 |

First-save wall time went in opposite directions in the two runs.
The ordinary and similar medians improved in both. Disk and scheduling
costs were substantial. Across both orders and the five sizes, all 72
saves returned `remembered` with a `replay_ready` receipt, and all 72 reads
returned an eligible record with the exact expected summary. Each store
ended with six more candidate, record and review files.

## Routing and history

The routing arm `f6931c7ce` changes only the hook and routing sources
against the same baseline. New inputs varied an issue ID across four
sessions. The English and Korean prompts contain repeated log lines
within each message. The two arms ran in ABBA order after five warmups
per process. Each result is the median of 14 batch means per arm, five
calls per hook batch and two per direct routing batch.

| Input | Process CPU ms per call |
| --- | ---: |
| Fresh English, about 8,300 characters | 22.25 → 10.55 |
| Fresh Korean, 8,010 characters | 50.08 → 21.14 |
| Fresh log with distinct warning keys, 8,124 characters | 23.45 → 11.90 |
| Short English hook | 1.95 → 1.74 |
| Repeated fenced hook | 4.42 → 2.14 |
| Repeated fenced direct route | 0.477 → 0.057 |
| Repeated plain English direct route | 0.0585 → 0.0625 |

The 10 ms English and 15 ms Korean targets were missed. The plain repeat
was slightly slower. A separate nine-call median over 10,000 prior user
turns fell from 20.90 to 12.58 ms CPU. Every ninth user item was typed
multimodal content. The search for absent reminders made one backward
pass in place of three. The history digest was unchanged. The two arms
also agreed on 20 multilingual inputs, 96 concurrent route and policy
combinations, and 33,104 combinations of local request clauses.

## Relevance and context size

With the selector at `130adb5f2`, the explicit previous-month approval
query in English and Korean returned three appropriate records and 415
characters, compared with six and 845 at baseline. The current-day query
returned three and 418. The broad deployment query stayed at six and
845. The fixture uses 39 dated deployment facts, 78 unrelated notebook
facts, a six-record budget and a UTC clock on January 1, 2027. These
are rendered characters. Tokenization depends on the model.

Fourteen hand-written Korean/English technical topic probes each used
a target and twenty distractors. Direct lexical scoring found the target
alone in 0 of 14 baseline cases and 12 of 14 candidate cases. Both arms
rejected all ten negative controls. The two misses used an unsupported
question form and a noun outside the vocabulary. The finite phrase list
does not provide general translation.

## Resident provider over 24 hours

The two processes ran the same [offline probe](memory_soak.py) over
1,000 records from separate disposable homes. We verified their Python
sources against the two commits below. The provider snapshot predates
the capture-only follow-up, the TUI benchmark fix and later main merges.
This workload does not time writes to the capture store.

```sh
PYTHONHASHSEED=15 PYTHONPATH=. .venv/bin/python -PB \
  tools/benchmarks/memory_soak.py --records 1000 \
  --duration-seconds 86400 --interval-seconds 60
```

One initial lookup established the resident session. Each batch checked
two held lookups, a foreign-scope query and target recovery in a fresh
session. The clock started after seeding and initialization. Both arms
exited successfully and emitted a passing end event. Every observed
batch is included, with no synthetic samples added for scheduling gaps.

| Metric | `ea7759de4` | `6a7dfc9cd` |
| --- | ---: | ---: |
| Elapsed seconds | 86,400.85 | 86,400.39 |
| Completed batches | 1,351 | 1,382 |
| Completed turns | 5,405 | 5,529 |
| Reported errors | 0 | 0 |
| Idle seconds | 81,026.68 | 82,917.37 |
| Idle CPU seconds | 0.0463 | 0.0490 |
| Active CPU ms per turn | 623.48 | 361.79 |
| Process peak RSS, MB | 116.26 | 112.84 |
| Retained traced MB, first 30 batches | 0.215 | 0.723 |
| Retained traced MB, last 30 batches | 1.024 | 1.566 |
| Longest gap between batch starts, seconds | 635.50 | 583.56 |
| Gaps longer than 90 seconds | 13 | 6 |
| Peak traced MB | 17.75 | 16.01 |

The 60 seconds are requested idle time between batches. Idle CPU covers
the sleep calls only. Active CPU divides total timed batch CPU by completed
turns, including fresh session setup and shutdown. Each batch ran with
allocation tracing enabled. Retained values are medians after garbage
collection. Tracing started after the resident provider initialized.
Both runs retained more traced memory at the end. The comparison covers
a finite run with gaps and cannot establish leak freedom or continuous
gateway availability.

The candidate retained more traced bytes at both sample windows. Between
batches 1,378 and 1,379 its post-collection reading fell from 1,569,027
to 1,003,837 bytes. The process peak RSS stayed at 112.84 MB. A separate
short probe reproduced the growth and clearing of the existing bounded
clean-string cache. That cache explains part of the change. A peak RSS
counter cannot show when resident memory falls.

## Larger owner sessions and reviewed saves

**Revisions.** The baseline is `4f569b5dc`, which already includes the
focused lookup and capture changes. The candidate is `4594735af`. This
comparison isolates the additional work on large reads and reviewed
saves. It measures OMH code. Model execution and messaging are outside
the measured intervals.

### Repeated reads at 100,000 records

One baseline process, then one candidate process on the same shared
arm64 Mac, APFS, CPython 3.14.7 and SQLite 3.53.1. Both used the same
100,000 synthetic service records and 100,000 reviews. Every fifth
record belongs to another project. The runner verified file contents
and names before and after each process, starting with fresh sidecars,
profiles and provider state. It timed the calls and fixed clock from
`memory_runtime.py` without the final allocation trace. To repeat in
each checkout, use the candidate's probe script with that checkout
on PYTHONPATH. The standalone command recreates the corpus each time.

```sh
PYTHONHASHSEED=0 PYTHONPATH=. /usr/bin/time -l .venv/bin/python -P \
  tools/benchmarks/memory_runtime.py prefetch --records 100000 --repeats 1 --no-trace
```

Each cell shows baseline → candidate in milliseconds. The first pass
starts after provider initialization. Warm means one more pass over
the same five queries, in the same session. The provider can withhold
items already delivered. All ten returned texts matched by SHA-256,
including empty responses. A new session recovered `record_099999`
on each arm and its complete response also matched.

| Query | First wall ms | Warm wall ms | Warm CPU ms |
| --- | ---: | ---: | ---: |
| specific | 35,264.30 → 5,988.99 | 8,880.05 → 4,415.10 | 7,429.58 → 3,797.60 |
| miss | 11,564.33 → 4,802.48 | 7,867.39 → 6,300.05 | 7,646.87 → 5,614.06 |
| multilingual | 10,932.24 → 6,297.20 | 13,633.36 → 6,019.83 | 9,089.28 → 5,227.95 |
| broad | 10,588.84 → 5,617.80 | 10,263.25 → 6,427.22 | 8,097.59 → 5,725.76 |
| tag | 7,611.54 → 5,332.14 | 11,503.89 → 5,021.35 | 7,751.15 → 3,970.98 |
| Median | 10,932.24 → 5,617.80 | 10,263.25 → 6,019.83 | 7,751.15 → 5,227.95 |

Peak process RSS including initialization and the fresh session was
1,422.02 → 1,044.02 decimal MB. The provider still checks file identities,
restores pages and ranks the eligible corpus. Timings vary with load,
and neither a latency guarantee nor sublinear scaling follows from this
pair. Oversized, unreadable or changing inputs can require a full read.

### Saves through the Hermes memory manager

Hermes Agent `a6a705983d`, local provider only. Four disposable CLI
profiles per arm in baseline/candidate/candidate/baseline then reverse
order. Each profile made 30 calls to `omh_remember` with action `save`
and the summary "The archive for flight QZ{2246+i} is in blue cabinet
{318+i}." for integer i from 0 through 29. The clock covers the memory
manager tool call. Every save had to return `remembered` and `replay_ready`.
A fresh session verified all 30 stored summaries and asked about every
flight. All 120 target texts per arm were present.

| Calls per arm | Median wall ms | Median CPU ms |
| --- | ---: | ---: |
| First save, 4 | 24.89 → 26.75 | 24.15 → 24.19 |
| Following saves, 116 | 7.83 → 6.38 | 7.35 → 6.06 |

The save workload starts empty. It does not measure saving into the
100,000-record read fixture. Both arms use the same OMH review path.

### Reversing the read order

A second pair ran the candidate first and baseline second, with the same
revision pair, clock, five queries and verified input files. The warm
medians were 9,131.17 → 5,290.89 ms wall and 8,011.72 → 4,840.88 ms CPU,
shown in baseline → candidate order. Peak RSS was 1,420.28 → 974.18 MB.
All ten responses and the fresh-session response matched again.
Pooling the ten warm samples per arm across both runs gives 9,139.66 →
5,330.53 ms wall and 7,973.94 → 4,998.51 ms CPU.

### Rebuilding repeated graph edges

An extra shutdown check on the populated profile exposed repeated
interval queries for identical relations. The ordered rebuild in this
change was timed separately against `4f569b5dc` with 5,000 distinct
record IDs. Use the first admitted service fixture above, vary the
component and cluster number in the summary, keep one scope and one
approval time, and run `sync_records_to_graph` with `rebuild=True` and
`recorded_at="2031-06-15T12:00:00Z"` in an empty directory.

In one process per revision, baseline then candidate, the complete
5,000-edge rebuild took 10.22 → 2.76 seconds wall and 10.07 → 2.69
seconds CPU. Both returned 5,000 active edges. All columns of both
tables, sorted by primary key, had the same SHA-256 digest. This times
graph synchronization alone. The regression test compares whole rows
against incremental insertion and exercises historical backfills.

## First save into a populated OMH store

Compare `5568f40d5` to `90ba2ba5f` on the same arm64 Mac with Python
3.11.16, SQLite 3.53.1 and Hermes Agent `a6a705983d`. This isolates the
OMH plugin. Hermes' built-in memory files start empty in both arms.
There is no model call, network request or chat delivery.

For each arm, use a fresh process with `PYTHONHASHSEED=15` and a disposable
copy of the 100,000-record service fixture above, including all 100,000
reviews and 20,000 out-of-scope records. Use the two starting states below,
each without a graph. Initialize a CLI owner through Hermes'
MemoryManager, then call `omh_remember` with action `save` for the first
five flight summaries above. Time initialization, each synchronous tool
call, one provider prefetch for the first flight and shutdown
separately. File checks and fixture creation are outside those clocks.
Both processes used the same input bytes. The OS disk cache was not flushed.

For the empty-index measurement, take the first complete baseline run
and the run of the final plugin on the identical corpus. These are
separate processes on a shared machine. For the indexed measurement,
create the sidecar in an earlier process with the same plugin revision
using `RecordReadWindow.read` and `PYTHONHASHSEED=827`. Verify every
indexed filename and raw JSON body against the source corpus. Exit
that process, then start the measured process with hash seed 15.
Run the indexed baseline before the indexed candidate.

### No initial index

| Stage | Before wall (s) | After wall (s) | Before CPU (s) | After CPU (s) |
| --- | ---: | ---: | ---: | ---: |
| Initialization | 55.212 | 53.404 | 38.752 | 38.876 |
| First save | 21.147 | 1.142 | 8.911 | 1.028 |
| Initialization + first save | 76.359 | 54.546 | 47.664 | 39.904 |
| Median of saves 2–5 | 1.663 | 2.239 | 1.653 | 2.007 |
| Next prefetch | 9.914 | 11.969 | 9.502 | 10.819 |
| Shutdown | 54.273 | 55.301 | 53.122 | 54.094 |

The first save ran 18.53× faster in this pair. Peak process RSS fell
from 1,562.92 to 1,472.79 MB. Subsequent saves and the next prefetch
were slower in this run.

### Restart with a populated index

| Stage | Before wall (s) | After wall (s) | Before CPU (s) | After CPU (s) |
| --- | ---: | ---: | ---: | ---: |
| Initialization | 26.824 | 28.983 | 25.939 | 28.133 |
| First save | 22.839 | 1.925 | 10.110 | 1.431 |
| Initialization + first save | 49.663 | 30.908 | 36.049 | 29.564 |
| Median of saves 2–5 | 2.063 | 1.830 | 1.884 | 1.785 |
| Next prefetch | 11.222 | 10.643 | 10.339 | 10.303 |
| Shutdown | 57.357 | 55.493 | 54.681 | 54.439 |

The first save ran 11.87× faster in this pair. Peak process RSS rose
from 1,365.92 to 1,386.89 MB.

Preparing the index in the earlier process took 35.51 → 35.47 seconds
wall, outside the measured restart. The SQLite file grew from 315.88
to 322.28 MB. The separate 32-byte cache key is local to each store.
An index created by an older version needs one canonical refresh
before it can supply verified inputs on restart.

Each pair has one first-save observation per arm. The ratios describe
those calls only. Every save returned `remembered` and `replay_ready`.
All five record/review pairs matched their expected summaries,
artifact IDs and payload digests. Every prefetch returned the first
flight, and every shutdown produced 80,000 active graph edges.
Results depend on file layout, clock precision and system load.

In a separate Python 3.11.16 allocation check of the same writer change
at `e6990671c` against `5568f40d5`, build the inventory for
100,000 record paths, 100,000 review paths and one candidate before
starting `tracemalloc`. Measure the peak during one `atomic_write_json`
call, then compare the resulting bytes with sorted two-space JSON plus
a final newline. The 7,500,297 bytes matched. Peak traced allocations
during that write fell from 26,427,985 to 747,188 bytes. This excludes
the original lists of paths and measures only the index writer.

## Starting a session and saving before the first question

Use the populated-store protocol above with the same 100,000 synthetic
records, 100,000 reviews and 20,000 out-of-scope records on the same arm64
Mac. Hermes Agent `a6a705983d`, CPython 3.11.16 and SQLite 3.53.1 were
held fixed. Run the first complete base (`6864edc8a`) and final
(`681c3c6b9`) source revisions once each in each starting state. Each
process gets an independent copy of the same JSON files. As above, prepare
the indexed state with a prior owner process at seed 827, verify all
indexed filenames and payloads, then measure at seed 15. Do not flush OS
file caches. Index preparation, fixture copying and verification are
outside the timed stages.

Measure owner initialization, five individual saves, a queued prefetch
for the first saved fact, and shutdown. Report the first call and the
median of calls two through five. The totals use all five individual
calls, including any similarity hints. CPU is process time. Each paired
result describes these particular runs on a shared machine.

### No initial index

| Stage | Base wall (s) | Final wall (s) | Base CPU (s) | Final CPU (s) |
| --- | ---: | ---: | ---: | ---: |
| Initialization | 59.695 | 43.471 | 41.732 | 22.456 |
| First save | 2.347 | 1.108 | 1.683 | 1.074 |
| Initialization + first save | 62.043 | 44.579 | 43.415 | 23.530 |
| Median of saves 2–5 | 2.980 | 2.336 | 2.431 | 2.032 |
| First targeted prefetch | 10.939 | 26.104 | 10.450 | 24.400 |
| Initialization + five saves + prefetch | 85.063 | 80.139 | 63.752 | 56.195 |
| Shutdown | 54.612 | 54.642 | 53.529 | 53.243 |
| All timed stages | 139.675 | 134.781 | 117.281 | 109.438 |

Peak process RSS was 1,487.32 MB on the base and 1,393.97 MB on the final build.

### Index prepared by the same revision

| Stage | Base wall (s) | Final wall (s) | Base CPU (s) | Final CPU (s) |
| --- | ---: | ---: | ---: | ---: |
| Initialization | 31.270 | 0.946 | 29.430 | 0.941 |
| First save | 1.747 | 1.116 | 1.362 | 1.027 |
| Initialization + first save | 33.017 | 2.062 | 30.793 | 1.968 |
| Median of saves 2–5 | 2.003 | 1.700 | 1.907 | 1.696 |
| First targeted prefetch | 12.021 | 24.190 | 11.144 | 23.742 |
| Initialization + five saves + prefetch | 53.609 | 33.055 | 49.875 | 32.475 |
| Shutdown | 54.995 | 55.251 | 54.233 | 54.051 |
| All timed stages | 108.604 | 88.306 | 104.108 | 86.526 |

Peak process RSS was 1,365.84 MB on the base and 1,318.75 MB on the final build.

The prior index build took 35.21 and 34.25 seconds respectively.
The SQLite file grew from 322.28 MB to 338.59 MB. Only the indexed
restart met the three-second initialization target. Neither starting
state met the 50 ms synchronous save target. A large first import still
reads the canonical files. Every save still checks live file identities
and publishes a complete path inventory.

The first real query is slower in both states. It now pays for selection
and policy checks that the old provider performed before any question.
Compare the end-to-end row above before attributing the shorter startup
to saved work. An intermediate build (`785b02cc2`, before the string
scan changes) took 94.262 seconds without an index and 35.450 seconds
with an index through the first prefetch. Its unindexed run overlapped
local checks. These observations were excluded from the final source
comparison.

Both measured revisions in both starting states returned five successful
`remembered` and `replay_ready` receipts. All five summaries, linked
approvals and payload digests matched, all five facts appeared in the
first targeted prefetch, and shutdown produced 80,000 active graph edges.
No LLM or remote chat service participated.

## What the first save reopened

During development, one indexed run of `e6990671c` on the 100,000-record
fixture above took 35.939 s to initialize the session and then 25.814 s
to perform the first save. A previous process used `load_cached_json_dir`
for reviews and records. The first interval includes the whole owner setup.
Neither interval isolates opening a SQLite connection. This diagnostic run
is separate from the before/after comparison.

To identify the extra reads, use a smaller fixture with 5,000 synthetic
records (every fifth one out of scope) and 5,000 corresponding reviews.
Use the same Mac, host and interpreter as the first-save experiment. Run
each revision once per starting state. Recreate the same names and bodies
in fresh directories, so identities and exact clock alignment may differ.
For restart, use the prior-owner preparation and two hash seeds described
above. During initialization and the first save of the QZ2246 fact,
independently collect Python audit `open` events for read-only opens of
pre-existing record and review basenames. Count each distinct name at
most once per stage. This excludes metadata checks, SQLite operations and
new files. See [per-section counts and input digests](memory_file_opens.json).

| Revision | Prior index | Files opened at startup | Files opened on first save |
| --- | --- | ---: | ---: |
| `5568f40d5` | No | 10,000 | 10,000 |
| `5568f40d5` | Yes | 12 | 10,000 |
| `e6990671c` | No | 10,000 | 7 |
| `e6990671c` | Yes | 16 | 10,000 |
| `90ba2ba5f` | No | 10,000 | 6 |
| `90ba2ba5f` | Yes | 18 | 18 |

All six saves returned `remembered` and `replay_ready` and the new pairs
were verified. The last run re-opened ten records and eight reviews with
microsecond-aligned change times. This count depends on the filesystem.
