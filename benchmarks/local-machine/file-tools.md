# Local file-tool comparison on Qwen3-4B-Instruct-2507

This is a small, one-attempt-per-cell diagnostic of file editing. It is
independent of the local-machine v1 installation protocol. Totals include
every first attempt, including failed or unchanged work.
No completed row was removed based on time, cost or grade.

- OMP is the [19.7.0 release](https://github.com/can1357/oh-my-pi/releases/tag/v19.7.0).
  Both OMH arms ran on Hermes Agent `3158e0779add50282a6fa69e16e4eb2a26a9a623`.
  Base uses OMH `6ec47a52c41585af66849fce8b5876a3a852b85a`.
  The confirmation candidate is OMH `fdcb935aabd9ad08070848aeeba7f4051ab886a1`.
  The screen used the same request logic with a call-time import, moved
  to module scope before confirmation to survive plugin unloading.
  The new tasks use OMH `838f2a8b344baf454c323fb62ca55c194a03b9f5`
  after broadening the recognition of direct file edits.
  The retest repeats all eight new tasks with OMH
  `29149bdb5310af5ca6c26d18f7903285a70977a4`, separating requests for
  a read-only API member from read-only instructions. These tasks were
  known by then. Treat the stages as separate experiments.
- One RTX PRO 6000 Blackwell Max-Q, BF16, Transformers 5.24.0, SDPA,
  [model revision](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507/tree/cdbee75f17c01a7cc42f958dc650907174af0554),
  greedy decoding, 65,536-token context, 1,024 new tokens per request,
  12 requests at most, a 135-second task limit, one slot and no cross-request cache. Both native
  harnesses used the same buffered loopback relay to the inference host.
  Counts use the model tokenizer on the rendered input and generated IDs.
  RPC changes OMP's instructions. Compare arms within a mode only.
- Each set contains eight frozen, synthetic Python edits. Screen followed six
  development examples. Confirmation and New tasks each used a new
  frozen set. No retest replaces a first attempt. Execution order rotates by
  task. Each client starts with an empty history and private files. All arms
  receive identical user text and file contents per task, their native
  system prompts and their own read, search, edit and write tools. No shell.
- A pass requires a normal stop and the expected file inventory, changes,
  Python syntax tree and comments. Untouched files must match exactly.
  This does not grade the final prose, formatting of edited files, runtime
  behavior outside the fixtures or interactive terminal rendering.
- CLI elapsed starts at process launch with a running Hermes gateway and
  ends at process exit. Ready elapsed starts at prompt submission on an
  empty OMP RPC or Hermes gateway CLI session and ends at the final event.
  Cold adds gateway boot when applicable and, for ready trials, client
  preparation and shutdown. Neither clock includes model loading, external
  grading or gateway teardown. Active spans first model request through
  last reply. All times are milliseconds. Latencies reflect this host and
  relay and do not establish a general speed ranking.
- The tables contain only measured metadata. Input digests identify the
  local fixtures and plugin snapshots. They allow arithmetic checks.
  Reproducing the exact tasks would require the original fixture files.
- The relay logged early disconnects on separate discovery GETs returning
  404. The audit checked the model POSTs independently. All original
  attempts remain in their respective tables. The same inference process
  configuration was restarted before the retest.

## Screen · CLI

Fixture SHA-256 `642eadc9e607ef6ebc328f8781fc13009b735747fd84c1a9b34f6f0b7a74b135`

Candidate plugin SHA-256 `40716aca0974fea720c5b1b49adc0c6ea3b17eaf8812ebd15965e31f21838c32`

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12012 | 113 | 5452.94 | 5869.21 | 5869.21 |
| h01 | Base | 1 | 3 | 11792 | 179 | 8225.63 | 11196.81 | 16580.50 |
| h01 | Candidate | 1 | 3 | 10511 | 90 | 4484.44 | 7305.55 | 11891.73 |
| h02 | Base | 1 | 4 | 15702 | 134 | 6730.52 | 9889.11 | 15522.72 |
| h02 | Candidate | 1 | 3 | 10759 | 139 | 6716.92 | 9535.08 | 14098.90 |
| h02 | OMP | 1 | 3 | 12077 | 135 | 6466.46 | 6775.21 | 6775.21 |
| h03 | Candidate | 1 | 3 | 11456 | 282 | 12782.50 | 15488.30 | 20142.02 |
| h03 | OMP | 1 | 7 | 29116 | 416 | 18776.88 | 19085.15 | 19085.15 |
| h03 | Base | 0 | 6 | 24487 | 181 | 10261.23 | 12997.19 | 17918.59 |
| h04 | Candidate | 1 | 3 | 11153 | 120 | 5677.54 | 8519.61 | 13377.10 |
| h04 | Base | 1 | 3 | 12486 | 253 | 11849.33 | 14679.23 | 21545.22 |
| h04 | OMP | 1 | 3 | 12232 | 340 | 15272.59 | 15583.55 | 15583.55 |
| h05 | Base | 0 | 5 | 20851 | 318 | 14982.09 | 17849.77 | 22701.92 |
| h05 | OMP | 0 | 6 | 25070 | 350 | 15958.79 | 16605.15 | 16605.15 |
| h05 | Candidate | 0 | 5 | 19059 | 364 | 17266.20 | 20236.14 | 26052.44 |
| h06 | OMP | 0 | 5 | 21529 | 466 | 20630.48 | 20926.69 | 20926.69 |
| h06 | Candidate | 0 | 3 | 11119 | 239 | 10844.90 | 13617.86 | 17916.24 |
| h06 | Base | 0 | 5 | 20253 | 180 | 9010.74 | 12496.54 | 18181.09 |
| h07 | Base | 0 | 4 | 15727 | 151 | 7587.73 | 11298.64 | 16908.79 |
| h07 | Candidate | 1 | 3 | 10458 | 139 | 6782.87 | 10336.09 | 16082.95 |
| h07 | OMP | 1 | 3 | 12044 | 125 | 5792.47 | 6471.39 | 6471.39 |
| h08 | OMP | 1 | 3 | 12246 | 256 | 11283.67 | 11630.14 | 11630.14 |
| h08 | Base | 1 | 3 | 12209 | 208 | 9585.64 | 12657.41 | 17732.61 |
| h08 | Candidate | 1 | 3 | 10907 | 207 | 9385.53 | 12102.61 | 16398.30 |
| All | OMP | 6/8 | 33 | 136326 | 2201 | 99634.28 | 102946.49 | 102946.49 |
| All | Base | 4/8 | 33 | 133507 | 1604 | 78232.91 | 103064.70 | 147091.44 |
| All | Candidate | 6/8 | 26 | 95422 | 1580 | 73940.90 | 97141.24 | 135959.68 |

## Screen · ready

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12519 | 121 | 6058.69 | 6097.40 | 6412.25 |
| h01 | Base | 1 | 3 | 11792 | 179 | 8389.96 | 9534.00 | 15155.94 |
| h01 | Candidate | 1 | 3 | 10511 | 90 | 4705.41 | 5848.38 | 11750.85 |
| h02 | Base | 1 | 4 | 15702 | 134 | 6632.05 | 7761.79 | 13551.32 |
| h02 | Candidate | 1 | 3 | 10759 | 139 | 6436.53 | 7370.40 | 12921.32 |
| h02 | OMP | 0 | 3 | 12590 | 134 | 6317.76 | 6346.02 | 7001.45 |
| h03 | Candidate | 1 | 3 | 11456 | 265 | 11802.58 | 12945.81 | 19454.67 |
| h03 | OMP | 1 | 7 | 30299 | 417 | 18930.42 | 18964.42 | 19250.73 |
| h03 | Base | 0 | 6 | 24487 | 181 | 9059.25 | 10015.67 | 15033.35 |
| h04 | Candidate | 1 | 3 | 11153 | 120 | 5484.18 | 6378.50 | 11283.44 |
| h04 | Base | 1 | 3 | 12486 | 253 | 11619.62 | 12566.50 | 17474.94 |
| h04 | OMP | 1 | 3 | 12573 | 140 | 6518.31 | 6547.15 | 6825.13 |
| h05 | Base | 0 | 5 | 20851 | 318 | 14939.06 | 15961.59 | 21155.36 |
| h05 | OMP | 0 | 6 | 26084 | 327 | 14739.05 | 14767.91 | 15014.80 |
| h05 | Candidate | 0 | 5 | 19059 | 364 | 16394.81 | 17315.96 | 22108.72 |
| h06 | OMP | 0 | 5 | 22693 | 596 | 26262.26 | 26293.50 | 26553.65 |
| h06 | Candidate | 0 | 3 | 11119 | 239 | 10932.05 | 11806.25 | 16487.77 |
| h06 | Base | 0 | 5 | 20253 | 180 | 8796.61 | 9659.80 | 14333.00 |
| h07 | Base | 0 | 4 | 15727 | 151 | 7699.70 | 8581.14 | 13221.62 |
| h07 | Candidate | 1 | 3 | 10458 | 139 | 6340.37 | 7205.54 | 12108.16 |
| h07 | OMP | 1 | 3 | 12551 | 130 | 6011.89 | 6046.14 | 6314.63 |
| h08 | OMP | 1 | 3 | 12753 | 197 | 8889.94 | 8920.72 | 9166.73 |
| h08 | Base | 1 | 3 | 12209 | 208 | 9629.33 | 10502.04 | 15167.45 |
| h08 | Candidate | 1 | 3 | 10907 | 207 | 9521.92 | 10399.64 | 15232.90 |
| All | OMP | 5/8 | 33 | 142062 | 2062 | 93728.32 | 93983.26 | 96539.37 |
| All | Base | 4/8 | 33 | 133507 | 1604 | 76765.58 | 84582.53 | 125092.98 |
| All | Candidate | 6/8 | 26 | 95422 | 1563 | 71617.85 | 79270.48 | 121347.83 |

## Confirmation · CLI

Fixture SHA-256 `da40b505c9fa313744e0b08912b29c48b8fb8438437069908c790d790bde2abf`

Candidate plugin SHA-256 `2259b86014491a4a24be92f061053068563ff8b64a84a63662a5401cd7b859c7`

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12060 | 142 | 6582.35 | 6910.37 | 6910.37 |
| h01 | Base | 1 | 3 | 12359 | 104 | 4985.11 | 7357.38 | 11089.75 |
| h01 | Candidate | 1 | 3 | 11057 | 107 | 5156.20 | 7848.49 | 12321.33 |
| h02 | Base | 1 | 3 | 12807 | 235 | 11055.30 | 13945.46 | 18225.64 |
| h02 | Candidate | 1 | 3 | 11577 | 187 | 8867.45 | 11482.38 | 15594.87 |
| h02 | OMP | 0 | 3 | 12240 | 281 | 12033.11 | 12406.86 | 12406.86 |
| h03 | Candidate | 1 | 3 | 10505 | 128 | 6359.50 | 9135.24 | 13564.89 |
| h03 | OMP | 1 | 3 | 12168 | 261 | 11908.67 | 12215.39 | 12215.39 |
| h03 | Base | 1 | 4 | 15733 | 147 | 7807.31 | 10783.86 | 15029.07 |
| h04 | Candidate | 0 | 4 | 15133 | 323 | 14373.38 | 17357.38 | 22940.96 |
| h04 | Base | 0 | 4 | 16836 | 299 | 13765.53 | 16708.81 | 20995.33 |
| h04 | OMP | 0 | 7 | 31158 | 965 | 41325.63 | 42105.22 | 42105.22 |
| h05 | Base | 1 | 4 | 15710 | 147 | 7475.33 | 11467.44 | 17568.59 |
| h05 | OMP | 1 | 3 | 12065 | 131 | 6187.55 | 6902.44 | 6902.44 |
| h05 | Candidate | 1 | 3 | 10385 | 132 | 6408.79 | 10371.52 | 16618.41 |
| h06 | OMP | 1 | 4 | 16621 | 389 | 17573.36 | 18338.89 | 18338.89 |
| h06 | Candidate | 0 | 8 | 29644 | 373 | 17826.94 | 21316.78 | 26727.01 |
| h06 | Base | 0 | 9 | 39146 | 449 | 24589.32 | 28078.05 | 33439.32 |
| h07 | Base | 1 | 3 | 11827 | 218 | 10279.94 | 14532.50 | 20206.78 |
| h07 | Candidate | 1 | 3 | 10529 | 222 | 11328.48 | 15557.59 | 22804.94 |
| h07 | OMP | 1 | 3 | 12224 | 355 | 16373.54 | 17117.22 | 17117.22 |
| h08 | OMP | 1 | 3 | 12260 | 255 | 12319.97 | 12684.98 | 12684.98 |
| h08 | Base | 1 | 4 | 16272 | 247 | 12436.94 | 16107.00 | 22593.87 |
| h08 | Candidate | 0 | 3 | 10338 | 79 | 4509.11 | 8023.73 | 13650.18 |
| All | OMP | 6/8 | 29 | 120796 | 2779 | 124304.18 | 128681.37 | 128681.37 |
| All | Base | 6/8 | 34 | 140690 | 1846 | 92394.78 | 118980.50 | 159148.35 |
| All | Candidate | 5/8 | 30 | 109168 | 1551 | 74829.85 | 101093.11 | 144222.59 |

## Confirmation · ready

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12567 | 150 | 7282.23 | 7310.27 | 7706.44 |
| h01 | Base | 1 | 3 | 12359 | 104 | 5111.01 | 6388.72 | 14453.79 |
| h01 | Candidate | 1 | 3 | 11057 | 107 | 5572.66 | 6906.20 | 18441.03 |
| h02 | Base | 1 | 3 | 12807 | 235 | 11929.39 | 13253.19 | 20664.27 |
| h02 | Candidate | 1 | 3 | 11577 | 187 | 10235.57 | 11528.55 | 18621.66 |
| h02 | OMP | 0 | 3 | 12747 | 243 | 11899.76 | 11946.84 | 12632.91 |
| h03 | Candidate | 1 | 3 | 10505 | 128 | 6655.94 | 7840.89 | 14544.15 |
| h03 | OMP | 1 | 3 | 12577 | 138 | 7342.21 | 7371.47 | 7666.87 |
| h03 | Base | 1 | 4 | 15733 | 147 | 7614.33 | 8647.91 | 14033.76 |
| h04 | Candidate | 0 | 4 | 15133 | 323 | 15401.47 | 16596.49 | 22637.61 |
| h04 | Base | 0 | 4 | 16836 | 299 | 13582.17 | 14781.03 | 20920.53 |
| h04 | OMP | 0 | 4 | 17517 | 375 | 17519.77 | 17547.42 | 18160.90 |
| h05 | Base | 1 | 4 | 15710 | 147 | 7401.61 | 8556.28 | 14326.06 |
| h05 | OMP | 1 | 3 | 12572 | 134 | 6213.62 | 6244.57 | 6902.51 |
| h05 | Candidate | 1 | 3 | 10385 | 132 | 6683.47 | 7864.42 | 14552.65 |
| h06 | OMP | 1 | 4 | 17067 | 332 | 14785.70 | 14857.69 | 15223.14 |
| h06 | Candidate | 0 | 8 | 29644 | 373 | 19785.63 | 21279.38 | 27754.69 |
| h06 | Base | 0 | 9 | 39146 | 449 | 22594.76 | 23652.25 | 29444.99 |
| h07 | Base | 1 | 3 | 11827 | 218 | 10376.54 | 11326.52 | 16274.65 |
| h07 | Candidate | 1 | 3 | 10529 | 222 | 11303.01 | 12120.05 | 16727.94 |
| h07 | OMP | 1 | 3 | 12533 | 122 | 6062.21 | 6100.61 | 6703.63 |
| h08 | OMP | 1 | 3 | 12767 | 206 | 9428.02 | 9472.65 | 9729.33 |
| h08 | Base | 1 | 4 | 16272 | 247 | 12797.28 | 13659.44 | 18204.73 |
| h08 | Candidate | 0 | 3 | 10338 | 79 | 4919.62 | 6067.31 | 11911.32 |
| All | OMP | 6/8 | 26 | 110347 | 1700 | 80533.52 | 80851.52 | 84725.73 |
| All | Base | 6/8 | 34 | 140690 | 1846 | 91407.09 | 100265.34 | 148322.78 |
| All | Candidate | 5/8 | 30 | 109168 | 1551 | 80557.37 | 90203.29 | 145191.05 |

## New tasks · CLI

Fixture SHA-256 `b3f588d2bcc5121eb12f940d9828be50b2479cb8994f158c1325919ed6e38cbe`

Candidate plugin SHA-256 `001233af996c6ee8dccb35347a244506578710b7d30319618704733f8df014e4`

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12065 | 176 | 8306.66 | 8734.17 | 8734.17 |
| h01 | Base | 1 | 3 | 12373 | 127 | 5994.47 | 8685.56 | 13504.13 |
| h01 | Candidate | 1 | 3 | 11155 | 102 | 4904.39 | 7510.42 | 11859.09 |
| h02 | Base | 1 | 7 | 28504 | 253 | 12793.31 | 15274.45 | 19420.67 |
| h02 | Candidate | 1 | 3 | 10980 | 168 | 9069.40 | 11755.58 | 16462.89 |
| h02 | OMP | 1 | 3 | 12321 | 338 | 14998.02 | 15600.18 | 15600.18 |
| h03 | Candidate | 1 | 3 | 11357 | 124 | 6950.54 | 9627.52 | 13489.26 |
| h03 | OMP | 1 | 3 | 12322 | 399 | 17539.87 | 17836.75 | 17836.75 |
| h03 | Base | 0 | 4 | 16711 | 190 | 9598.09 | 12100.12 | 15923.44 |
| h04 | Candidate | 1 | 3 | 11236 | 230 | 11502.70 | 14069.87 | 17904.37 |
| h04 | Base | 0 | 5 | 21334 | 436 | 21548.63 | 24080.20 | 28177.75 |
| h04 | OMP | 0 | 3 | 12584 | 438 | 21053.09 | 21661.28 | 21661.28 |
| h05 | Base | 0 | 3 | 12404 | 150 | 7612.46 | 10414.89 | 14918.22 |
| h05 | OMP | 1 | 3 | 12167 | 184 | 8552.76 | 8836.60 | 8836.60 |
| h05 | Candidate | 0 | 3 | 11186 | 126 | 6934.92 | 9645.02 | 13960.21 |
| h06 | OMP | 0 | 4 | 16672 | 257 | 11718.21 | 12021.76 | 12021.76 |
| h06 | Candidate | 0 | 9 | 41696 | 477 | 23420.09 | 25915.95 | 30122.67 |
| h06 | Base | 0 | 9 | 45602 | 470 | 23753.66 | 26307.55 | 30221.42 |
| h07 | Base | 1 | 3 | 12733 | 141 | 6674.10 | 9146.84 | 13020.46 |
| h07 | Candidate | 1 | 3 | 11523 | 142 | 6526.21 | 8935.29 | 12687.84 |
| h07 | OMP | 1 | 3 | 12105 | 185 | 9231.18 | 9890.21 | 9890.21 |
| h08 | OMP | 0 | 6 | 24962 | 469 | 20754.16 | 21075.08 | 21075.08 |
| h08 | Base | 0 | 3 | 12298 | 233 | 11984.42 | 14865.31 | 19663.21 |
| h08 | Candidate | 0 | 3 | 11068 | 201 | 10288.31 | 13265.74 | 18020.97 |
| All | OMP | 5/8 | 28 | 115198 | 2446 | 112153.95 | 115656.03 | 115656.03 |
| All | Base | 3/8 | 37 | 161959 | 2000 | 99959.14 | 120874.92 | 154849.30 |
| All | Candidate | 5/8 | 30 | 120201 | 1570 | 79596.56 | 100725.39 | 134507.30 |

## New tasks · ready

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12572 | 160 | 7364.13 | 7410.73 | 7802.10 |
| h01 | Base | 1 | 3 | 12373 | 127 | 6186.67 | 7233.28 | 16241.31 |
| h01 | Candidate | 1 | 3 | 11155 | 102 | 5212.36 | 6065.33 | 10814.55 |
| h02 | Base | 1 | 7 | 28504 | 253 | 12990.45 | 13878.88 | 18512.16 |
| h02 | Candidate | 1 | 3 | 10980 | 168 | 8534.20 | 9415.55 | 14186.50 |
| h02 | OMP | 0 | 2 | 8338 | 344 | 15438.30 | 15468.69 | 15719.36 |
| h03 | Candidate | 1 | 3 | 11357 | 124 | 6041.94 | 6894.13 | 11547.77 |
| h03 | OMP | 1 | 3 | 12589 | 143 | 6948.33 | 6987.09 | 7250.02 |
| h03 | Base | 0 | 4 | 16711 | 190 | 9542.78 | 10446.15 | 15056.58 |
| h04 | Candidate | 1 | 3 | 11236 | 230 | 11258.82 | 12313.41 | 18437.33 |
| h04 | Base | 0 | 5 | 21334 | 436 | 20749.67 | 21966.44 | 28679.70 |
| h04 | OMP | 0 | 4 | 17354 | 469 | 20663.11 | 20698.40 | 21131.81 |
| h05 | Base | 0 | 3 | 12404 | 150 | 7162.87 | 8651.55 | 18015.22 |
| h05 | OMP | 1 | 3 | 12674 | 183 | 8364.28 | 8394.18 | 8717.87 |
| h05 | Candidate | 0 | 3 | 11186 | 126 | 6301.68 | 7481.82 | 14226.54 |
| h06 | OMP | 0 | 4 | 17348 | 253 | 11584.09 | 11655.23 | 11978.20 |
| h06 | Candidate | 0 | 5 | 19775 | 391 | 18527.54 | 19816.62 | 27458.23 |
| h06 | Base | 0 | 5 | 21927 | 376 | 17938.95 | 19556.37 | 26636.71 |
| h07 | Base | 1 | 3 | 12733 | 141 | 6858.89 | 8302.84 | 15914.18 |
| h07 | Candidate | 1 | 3 | 11523 | 142 | 6850.54 | 7924.18 | 14045.09 |
| h07 | OMP | 1 | 3 | 12648 | 194 | 8695.20 | 8727.14 | 9487.98 |
| h08 | OMP | 0 | 6 | 26045 | 427 | 19050.51 | 19088.74 | 19394.44 |
| h08 | Base | 0 | 3 | 12298 | 233 | 10488.05 | 11935.30 | 19940.39 |
| h08 | Candidate | 0 | 3 | 11068 | 201 | 9488.88 | 11030.79 | 18760.98 |
| All | OMP | 4/8 | 28 | 119568 | 2173 | 98107.95 | 98430.20 | 101481.78 |
| All | Base | 3/8 | 33 | 138284 | 1906 | 91918.33 | 101970.81 | 158996.25 |
| All | Candidate | 5/8 | 26 | 98280 | 1484 | 72215.96 | 80941.83 | 129476.99 |

## Retest · CLI

Fixture SHA-256 `b3f588d2bcc5121eb12f940d9828be50b2479cb8994f158c1325919ed6e38cbe`

Candidate plugin SHA-256 `3a9f959093cd2a3a59d41fb526952a8b829adae1c3b873bdf90f802d4a61512d`

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12065 | 176 | 8433.35 | 8962.13 | 8962.13 |
| h01 | Base | 1 | 3 | 12373 | 127 | 6530.03 | 10638.17 | 17307.97 |
| h01 | Candidate | 1 | 3 | 11155 | 102 | 5538.98 | 9667.03 | 20234.91 |
| h02 | Base | 1 | 7 | 28504 | 253 | 14035.45 | 18032.18 | 24487.86 |
| h02 | Candidate | 1 | 3 | 10980 | 168 | 7989.67 | 12028.48 | 18468.68 |
| h02 | OMP | 1 | 3 | 12321 | 338 | 15051.27 | 15863.37 | 15863.37 |
| h03 | Candidate | 1 | 3 | 11357 | 124 | 6125.53 | 9989.22 | 16625.86 |
| h03 | OMP | 1 | 3 | 12322 | 399 | 18019.53 | 18784.75 | 18784.75 |
| h03 | Base | 0 | 4 | 16711 | 190 | 9284.19 | 12990.66 | 18645.57 |
| h04 | Candidate | 1 | 3 | 11236 | 230 | 10331.75 | 14189.80 | 20251.99 |
| h04 | Base | 0 | 5 | 21334 | 436 | 20497.15 | 23856.86 | 29252.21 |
| h04 | OMP | 0 | 3 | 12584 | 438 | 19354.09 | 20106.10 | 20106.10 |
| h05 | Base | 0 | 3 | 12404 | 150 | 7222.64 | 10160.18 | 14938.91 |
| h05 | OMP | 1 | 3 | 12167 | 184 | 8550.02 | 9210.40 | 9210.40 |
| h05 | Candidate | 0 | 3 | 11186 | 126 | 6232.54 | 9163.58 | 14300.69 |
| h06 | OMP | 0 | 4 | 16672 | 257 | 11734.09 | 12406.37 | 12406.37 |
| h06 | Candidate | 0 | 3 | 10863 | 194 | 9124.87 | 12416.18 | 17785.33 |
| h06 | Base | 0 | 5 | 21927 | 376 | 17751.28 | 20712.62 | 25651.70 |
| h07 | Base | 1 | 3 | 12733 | 141 | 6828.71 | 9299.13 | 13260.31 |
| h07 | Candidate | 1 | 3 | 11523 | 142 | 6855.12 | 9308.88 | 13188.61 |
| h07 | OMP | 1 | 3 | 12105 | 185 | 8503.46 | 8988.21 | 8988.21 |
| h08 | OMP | 0 | 6 | 24962 | 469 | 21699.01 | 22040.71 | 22040.71 |
| h08 | Base | 0 | 3 | 12298 | 233 | 10787.64 | 13295.08 | 17310.34 |
| h08 | Candidate | 0 | 3 | 11068 | 201 | 8994.80 | 11324.14 | 15082.84 |
| All | OMP | 5/8 | 28 | 115198 | 2446 | 111344.82 | 116362.04 | 116362.04 |
| All | Base | 3/8 | 33 | 138284 | 1906 | 92937.09 | 118984.88 | 160854.87 |
| All | Candidate | 5/8 | 24 | 89368 | 1287 | 61193.26 | 88087.31 | 135938.91 |

## Retest · ready

| Task | Arm | Pass | Requests | Input | Output | Active | Elapsed | Cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| h01 | OMP | 1 | 3 | 12572 | 160 | 7371.75 | 7401.90 | 7669.03 |
| h01 | Base | 1 | 3 | 12373 | 127 | 6231.59 | 7106.89 | 11967.26 |
| h01 | Candidate | 1 | 3 | 11155 | 102 | 5104.45 | 6024.32 | 10827.88 |
| h02 | Base | 1 | 7 | 28504 | 253 | 12848.10 | 13703.34 | 18506.93 |
| h02 | Candidate | 1 | 3 | 10980 | 168 | 7760.28 | 8629.70 | 13397.56 |
| h02 | OMP | 0 | 2 | 8338 | 344 | 15551.18 | 15585.03 | 15864.26 |
| h03 | Candidate | 1 | 3 | 11357 | 124 | 6022.25 | 6890.54 | 11677.31 |
| h03 | OMP | 1 | 3 | 12589 | 143 | 6451.56 | 6482.05 | 6746.57 |
| h03 | Base | 0 | 4 | 16711 | 190 | 9156.55 | 10118.62 | 14960.93 |
| h04 | Candidate | 1 | 3 | 11236 | 230 | 10500.15 | 11358.85 | 16183.73 |
| h04 | Base | 0 | 5 | 21334 | 436 | 19968.21 | 20893.19 | 25700.25 |
| h04 | OMP | 0 | 4 | 17354 | 469 | 20922.86 | 20957.36 | 21225.04 |
| h05 | Base | 0 | 3 | 12404 | 150 | 7256.31 | 8157.80 | 12993.86 |
| h05 | OMP | 1 | 3 | 12674 | 183 | 8998.84 | 9038.60 | 9324.33 |
| h05 | Candidate | 0 | 3 | 11186 | 126 | 6404.27 | 7294.08 | 12313.58 |
| h06 | OMP | 0 | 4 | 17348 | 253 | 11700.34 | 11780.00 | 12057.65 |
| h06 | Candidate | 0 | 3 | 10863 | 194 | 8999.48 | 9909.22 | 14859.31 |
| h06 | Base | 0 | 9 | 45602 | 470 | 23435.73 | 24314.44 | 29140.57 |
| h07 | Base | 1 | 3 | 12733 | 141 | 6805.77 | 7694.78 | 12762.28 |
| h07 | Candidate | 1 | 3 | 11523 | 142 | 7057.58 | 7954.81 | 12749.95 |
| h07 | OMP | 1 | 3 | 12648 | 194 | 8660.18 | 8691.81 | 8960.27 |
| h08 | OMP | 0 | 6 | 26045 | 427 | 19545.70 | 19578.76 | 19844.91 |
| h08 | Base | 0 | 3 | 12298 | 233 | 10552.75 | 11415.92 | 16245.86 |
| h08 | Candidate | 0 | 3 | 11068 | 201 | 9272.61 | 10121.98 | 14896.20 |
| All | OMP | 4/8 | 28 | 119568 | 2173 | 99202.41 | 99515.51 | 101692.06 |
| All | Base | 3/8 | 37 | 161959 | 2000 | 96255.01 | 103404.98 | 142277.94 |
| All | Candidate | 5/8 | 24 | 89368 | 1287 | 61121.07 | 68183.50 | 106905.52 |

## Regression recheck

On confirmation h08 the candidate searched for filenames as file contents
and stopped with both outputs unchanged. The final change recognizes direct
edits after a filename without a comma and additional editing verbs. These
are all the CLI cases whose initial edit cue changed across the six pilot and
sixteen screen and confirmation fixtures. This targeted rerun uses the same
prompt and input file hashes as the corresponding confirmation trials. It
is excluded from the tables above.

| Confirmation task | Before | Recheck | Requests | Input | Output |
| --- | ---: | ---: | ---: | ---: | ---: |
| h01 | 1 | 1 | 3 | 11141 | 95 |
| h03 | 1 | 1 | 3 | 10589 | 110 |
| h07 | 1 | 1 | 3 | 10530 | 100 |
| h08 | 0 | 1 | 3 | 10975 | 184 |
