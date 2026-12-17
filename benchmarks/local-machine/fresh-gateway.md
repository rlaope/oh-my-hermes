# Fresh gateway startup in a file-only CLI

The shorter section removed 1,236 system-message characters for each
of eight calibration prompts. The first-request timing difference changed
sign between runs A and B. These observations do not establish a startup
speedup. In run C, even a full Hermes gateway without OMH took several
seconds to reach its first request.

## What the clock measures

The client sent an existing calibration prompt to a recording endpoint
that returned a fixed stop response. The timer ends on arrival of the
first request. No inference, model token count, edits, task success or
end-to-end performance can be inferred from this table.

On macOS arm64, each Hermes trial launched a fresh full gateway in a
separate home. Readiness required its PID, socket and housekeeping log,
polled at 50 ms intervals. Then a new classic CLI client submitted the
prompt via stdin. Each OMP trial launched a new CLI directly. The gateway
column is inapplicable there. Setup, staging files, model loading and
cleanup are outside the interval. The source plugin was staged without
bytecode, OMP's native libraries were available on disk, and OS caches
were left in place. All arms used file tools only.

A alternated pairs, B rotated three arms, and C repeated the rotation
with stock Hermes replacing the OMH baseline. All used the same eight
previously inspected prompts. The tables include each attempt in these
three runs. No private task content is included. Each column is a
separate median across eight observations. The total uses the per-trial
sum before taking the median.

| Run | Arm | Gateway ms | Client to request ms | Total ms | System characters |
| --- | --- | ---: | ---: | ---: | ---: |
| A | OMH baseline | 3600.35 | 1961.63 | 5583.78 | 10,371 |
| A | OMH candidate | 3506.42 | 1900.56 | 5423.41 | 9,135 |
| B | OMP | n/a | 232.60 | 232.60 | 9,954 |
| B | OMH baseline | 3500.54 | 1905.14 | 5411.48 | 10,371 |
| B | OMH candidate | 3510.05 | 1918.26 | 5428.31 | 9,135 |
| C | OMP | n/a | 233.59 | 233.59 | 9,954 |
| C | Hermes alone | 2586.67 | 1781.86 | 4368.91 | 8,263 |
| C | OMH candidate | 3456.61 | 1886.80 | 5353.54 | 9,135 |

## Versions and selection

- Baseline OMH `e30f80c9b`, candidate `842731cdc`. Local profile and middleware enabled, lean tools.
- Hermes `3158e0779` with Python 3.14.9, full gateway and classic CLI in quiet mode.
- OMP 19.7.0, Darwin arm64, offline, thinking off, file tools only.
- Calibration set SHA-256 `b3f588d2bcc5121eb12f940d9828be50b2479cb8994f158c1325919ed6e38cbe`.

## Per-trial measurements

| Run | Arm | Prompt ID | Gateway ms | Client to request ms | Total ms | System characters |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| A | OMH baseline | h01 | 4188.93 | 2052.12 | 6241.05 | 10,371 |
| A | OMH candidate | h01 | 3424.66 | 1870.52 | 5295.18 | 9,135 |
| A | OMH baseline | h02 | 3440.26 | 1941.00 | 5381.26 | 10,371 |
| A | OMH candidate | h02 | 3481.57 | 1880.26 | 5361.83 | 9,135 |
| A | OMH baseline | h03 | 3557.46 | 1887.25 | 5444.71 | 10,371 |
| A | OMH candidate | h03 | 3705.10 | 1988.49 | 5693.59 | 9,135 |
| A | OMH baseline | h04 | 3543.84 | 1938.02 | 5481.86 | 10,371 |
| A | OMH candidate | h04 | 3660.94 | 1930.56 | 5591.50 | 9,135 |
| A | OMH baseline | h05 | 3751.09 | 1912.44 | 5663.53 | 10,371 |
| A | OMH candidate | h05 | 3519.12 | 1894.25 | 5413.37 | 9,135 |
| A | OMH baseline | h06 | 3598.26 | 1982.26 | 5580.52 | 10,371 |
| A | OMH candidate | h06 | 3479.30 | 1906.86 | 5386.16 | 9,135 |
| A | OMH baseline | h07 | 3608.64 | 2051.28 | 5659.92 | 10,371 |
| A | OMH candidate | h07 | 3493.71 | 2041.77 | 5535.48 | 9,135 |
| A | OMH baseline | h08 | 3602.43 | 1984.61 | 5587.04 | 10,371 |
| A | OMH candidate | h08 | 3557.61 | 1875.84 | 5433.45 | 9,135 |
| B | OMH baseline | h01 | 4309.30 | 2095.98 | 6405.28 | 10,371 |
| B | OMP | h01 | n/a | 356.02 | 356.02 | 9,954 |
| B | OMH candidate | h01 | 3536.06 | 2040.43 | 5576.49 | 9,135 |
| B | OMH baseline | h02 | 3616.45 | 1962.93 | 5579.38 | 10,371 |
| B | OMP | h02 | n/a | 491.37 | 491.37 | 9,954 |
| B | OMH candidate | h02 | 3874.96 | 1923.26 | 5798.22 | 9,135 |
| B | OMH baseline | h03 | 3487.83 | 1911.77 | 5399.60 | 10,371 |
| B | OMP | h03 | n/a | 238.80 | 238.80 | 9,954 |
| B | OMH candidate | h03 | 3564.54 | 1905.60 | 5470.14 | 9,135 |
| B | OMH baseline | h04 | 3499.03 | 1892.31 | 5391.34 | 10,371 |
| B | OMP | h04 | n/a | 230.62 | 230.62 | 9,954 |
| B | OMH candidate | h04 | 3485.86 | 1901.44 | 5387.30 | 9,135 |
| B | OMH baseline | h05 | 3491.57 | 1888.29 | 5379.86 | 10,371 |
| B | OMP | h05 | n/a | 232.34 | 232.34 | 9,954 |
| B | OMH candidate | h05 | 3486.24 | 1913.45 | 5399.69 | 9,135 |
| B | OMH baseline | h06 | 3502.04 | 1921.32 | 5423.36 | 10,371 |
| B | OMP | h06 | n/a | 232.86 | 232.86 | 9,954 |
| B | OMH candidate | h06 | 3449.45 | 1904.91 | 5354.36 | 9,135 |
| B | OMH baseline | h07 | 3556.75 | 1898.50 | 5455.25 | 10,371 |
| B | OMP | h07 | n/a | 230.24 | 230.24 | 9,954 |
| B | OMH candidate | h07 | 3533.85 | 1923.07 | 5456.92 | 9,135 |
| B | OMH baseline | h08 | 3475.50 | 1889.01 | 5364.51 | 10,371 |
| B | OMP | h08 | n/a | 221.06 | 221.06 | 9,954 |
| B | OMH candidate | h08 | 3461.60 | 1933.23 | 5394.83 | 9,135 |
| C | OMP | h01 | n/a | 233.93 | 233.93 | 9,954 |
| C | OMH candidate | h01 | 3504.23 | 1880.50 | 5384.73 | 9,135 |
| C | Hermes alone | h01 | 2994.39 | 1983.93 | 4978.32 | 8,263 |
| C | OMP | h02 | n/a | 236.15 | 236.15 | 9,954 |
| C | OMH candidate | h02 | 3438.00 | 1882.06 | 5320.06 | 9,135 |
| C | Hermes alone | h02 | 2577.91 | 1788.07 | 4365.98 | 8,263 |
| C | OMP | h03 | n/a | 233.25 | 233.25 | 9,954 |
| C | OMH candidate | h03 | 3463.95 | 1912.50 | 5376.45 | 9,135 |
| C | Hermes alone | h03 | 2584.78 | 1794.10 | 4378.88 | 8,263 |
| C | OMP | h04 | n/a | 231.84 | 231.84 | 9,954 |
| C | OMH candidate | h04 | 3437.75 | 1891.53 | 5329.28 | 9,135 |
| C | Hermes alone | h04 | 2574.05 | 1776.58 | 4350.63 | 8,263 |
| C | OMP | h05 | n/a | 226.41 | 226.41 | 9,954 |
| C | OMH candidate | h05 | 3484.06 | 1872.76 | 5356.82 | 9,135 |
| C | Hermes alone | h05 | 2589.63 | 1782.21 | 4371.84 | 8,263 |
| C | OMP | h06 | n/a | 235.75 | 235.75 | 9,954 |
| C | OMH candidate | h06 | 3456.85 | 1893.41 | 5350.26 | 9,135 |
| C | Hermes alone | h06 | 2588.56 | 1771.99 | 4360.55 | 8,263 |
| C | OMP | h07 | n/a | 482.48 | 482.48 | 9,954 |
| C | OMH candidate | h07 | 3442.21 | 1919.42 | 5361.63 | 9,135 |
| C | Hermes alone | h07 | 2583.68 | 1781.51 | 4365.19 | 8,263 |
| C | OMP | h08 | n/a | 224.51 | 224.51 | 9,954 |
| C | OMH candidate | h08 | 3456.37 | 1877.52 | 5333.89 | 9,135 |
| C | Hermes alone | h08 | 2642.38 | 1751.21 | 4393.59 | 8,263 |
