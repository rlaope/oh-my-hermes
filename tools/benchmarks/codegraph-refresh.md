# Codegraph warm edit measurement

The two arms ran on the same Apple Silicon host with Python 3.14.7. The
baseline was 895d64502 and the candidate was the overview implementation
committed with this record. Both used the same fresh `git archive 1b41955aa`
extraction (5,318 scanned files, 94,465 symbols) and separate empty OMH homes
outside it. The first plain text build took 8,666.27 ms and 8,524.45 ms
respectively. Those cold runs are separate from the warm sample.

For each integer i from 0 through 11, overwrite `src/codegraph/scanner.py`
with its original bytes plus `\n\ndef added_at_end_{i}(): pass\n`. Run
both arms after the same edit, baseline first on even rounds, candidate
first on odd rounds. Time the entire subprocess with a monotonic clock,
capturing stdout from each checkout's installed `omh --omh-home HOME
codegraph build --repo TREE`. Compare all output lines except the generation
timestamp. All twelve pairs matched. The final candidate cache produced
the same full graph as a cache-disabled build with a fixed timestamp.

| Warm edit in run order | Baseline ms | Candidate ms |
| --- | ---: | ---: |
| 0 | 765.77 | 201.79 |
| 1 | 655.75 | 246.74 |
| 2 | 655.80 | 160.57 |
| 3 | 657.32 | 155.96 |
| 4 | 673.86 | 163.16 |
| 5 | 650.46 | 177.68 |
| 6 | 654.04 | 181.41 |
| 7 | 649.02 | 146.84 |
| 8 | 722.38 | 163.20 |
| 9 | 647.82 | 162.25 |
| 10 | 639.94 | 150.38 |
| 11 | 642.87 | 146.63 |
| Median | 654.895 | 162.705 |
| Under 200 ms | 0 of 12 | 10 of 12 |

These are all measured warm rounds on this host. Two candidate runs exceeded
200 ms. Changes to imports, multiple files or module layout require relinking.
Full JSON output and explicit artifact writes also take a different path.
