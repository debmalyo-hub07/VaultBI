# Phase 4.6.4 | Stability and publication review

Local working tree on `codex/performance-capacity` based on `4648ca8`. This phase changes the optional synthetic workload and documentation. The runtime changes being verified come from the preceding Phase 4.6 work. The default production pool remains eight connections per worker.

## Verification

- The full backend suite passed 340 tests in 203.35 seconds without skips. The cluster used temporary loopback PostgreSQL 18 and the restricted runtime login, with PostgreSQL backup tools on PATH. The setup applied migrations twice. Both email and model delivery were offline.
- The frontend passed 307 tests across 24 suites in 31.47 seconds. The local Next.js production build succeeded. No deployment was performed.
- The concurrent test includes two workspaces and all four roles. It verifies exact totals and daily charts, export permissions, thread boundaries, session isolation, cancellation before and after admission, and stale turn protection. It exercises queue rejection, HTTP 503, streaming failure and recovery under deliberately exhausted capacity. A successful query from every synthetic identity follows pool recovery.
- A four-role planner-budget probe with a simulated 50 ms provider delay recorded first and warm completion P95 of 198 and 211 ms. The larger capacity tests bypass planner admission and use an in-process ASGI client with a mocked provider. These are local CPU and database measurements.

## Burst measurements

Run the isolated concurrent test with `VAULTBI_STRESS_ROUNDS=2` and `VAULTBI_TEST_RETENTION=1`. Four batches per size, split evenly between total requests and chart follow-ups. All 700 requests succeeded. All eight connections were available after each batch. Times below are milliseconds. Batch percentiles start at submission. Wait share is the median per-turn fraction spent waiting for a checkout slot.

| Batch | P50 | P95 | P99 | Wait % | Initial checkout P95 | Resume P95 | Max lag | Free | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 622.1 | 820 | 827.4 | 51.1 | 514.6 | 281.8 | 33.3 | 8 | 0 |
| 1-25-chart | 677 | 963.1 | 974.8 | 54 | 684 | 248.1 | 31.9 | 8 | 0 |
| 1-50-total | 1043.4 | 1643.5 | 1654.1 | 68.9 | 1234.5 | 302.7 | 87.4 | 8 | 0 |
| 1-50-chart | 960.2 | 1671.5 | 1685.2 | 67 | 1377.9 | 207.8 | 85.6 | 8 | 0 |
| 1-100-total | 1948.6 | 3296.4 | 3327.8 | 80.2 | 2719.4 | 303.7 | 194.9 | 8 | 0 |
| 1-100-chart | 1992.2 | 3465 | 3510.2 | 80.4 | 3012.6 | 179 | 197.8 | 8 | 0 |
| 2-25-total | 609.8 | 831.9 | 837.1 | 51.7 | 545.8 | 271.2 | 34.9 | 8 | 0 |
| 2-25-chart | 643 | 855 | 857.9 | 50.7 | 632.4 | 259.1 | 31.6 | 8 | 0 |
| 2-50-total | 1054.7 | 1629.8 | 1637.6 | 68 | 1223.9 | 325.2 | 92.6 | 8 | 0 |
| 2-50-chart | 1060.2 | 1742 | 1753 | 63.4 | 1445.3 | 179.7 | 82.1 | 8 | 0 |
| 2-100-total | 1925.7 | 3313.6 | 3353 | 79.6 | 2720 | 319.6 | 198.7 | 8 | 0 |
| 2-100-chart | 2190.2 | 3701.6 | 3737.9 | 81.3 | 3215.7 | 204.5 | 199.9 | 8 | 0 |

| Clients | 4.6.1 P95 | 4.6.2 P95 | 4.6.3 P95 | 4.6.4 P95 | 4.6.4 worst P95 | 4.6.4 batches within 2 s |
|---|---:|---:|---:|---:|---:|---:|
| 25 | 1095.2 | 1114.1 | 838.1 | 843.5 | 963.1 | 4/4 |
| 50 | 1929.2 | 2259.9 | 1786.3 | 1657.5 | 1742.0 | 4/4 |
| 100 | 3798.9 | 4068.5 | 3247.2 | 3389.3 | 3701.6 | 0/4 |

P95 columns use the median batch P95. Each prior phase combined two runs (eight batches per size). This phase has one four-batch sample per size. Variability between runs limits comparisons. See [baseline](phase-4-capacity-baseline.md), [checkout optimization](phase-4-capacity-optimization.md) and [scheduling](phase-4-sustained-capacity.md).

The separate traced skew test ran four 24-to-1 batches, rotating the single client's workspace and role. All 100 responses reconciled. Each batch ended with all slots free and no application waiters. Traced live allocations after collection and two seconds idle were 325,086 bytes against a peak of 2,262,330 bytes. Tracing changes performance. Those requests are excluded from the burst and sustained distributions.

## Extended workload

Use `VAULTBI_TEST_SOAK=extended` with stress rounds unset on a fresh isolated database and the default 15-minute synthetic sessions. The test runs one eight-slot worker followed by two four-slot workers against the same cluster. The parent harness and maintenance connections are outside this budget. This is a test-only sizing change. Each configuration keeps 24 clients in a closed loop, each issuing 100 total and chart pairs. The 4,800 timings per configuration include request through stream completion. Process startup and post-load idle are excluded. The second configuration runs against tables already populated by the first. There is one trial per configuration.

| Active workers | Slots each | Requests | Seconds | Requests/s | P50 ms | P95 ms | P99 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 8 | 4800 | 171.26 | 28.03 | 832.7 | 1066.6 | 1317.6 |
| 2 | 4 | 4800 | 101.14 | 47.46 | 491.1 | 633.5 | 768.4 |

All 9,600 responses passed the expected checks. Each worker ended with all slots free, all opened pool connections available and zero waiters. The overall concurrent test also passed the subsequent forced-timeout and recovery steps. The temporary PostgreSQL servers were stopped.

| Active workers | Q1 P95 ms | Q2 P95 ms | Q3 P95 ms | Q4 P95 ms |
|---|---:|---:|---:|---:|
| 1 | 1116.1 | 1012.2 | 912.1 | 1196.2 |
| 2 | 671.9 | 573.8 | 618.0 | 692.5 |

Each quarter groups responses by completion order within each worker. Both final quarters were slower than their first, but the intermediate quarters were faster. The data do not show a steady slowdown.

| Worker | Start KiB | Q1 | Q2 | Q3 | Q4 | Idle KiB |
|---|---:|---:|---:|---:|---:|---:|
| Single | 82348 | 99260 | 98880 | 99016 | 92984 | 91148 |
| Pair A | 82180 | 94816 | 95900 | 95428 | 94740 | 92508 |
| Pair B | 82332 | 94624 | 95452 | 95544 | 95176 | 93248 |

Working set includes shared pages and excludes the parent and database. Idle follows two seconds and garbage collection. The single process settled at 89.0 MiB and the pair totaled 181.4 MiB. Every process finished below its highest observed sample but above startup. These intervals cannot rule out a longer-term leak.

## Recommendation

The two-worker configuration delivered 69.3% more throughput and 40.6% lower P95 with the same eight active slots in this trial. Validate it in repeated, alternating runs before changing runtime defaults. Launching two ordinary workers today would permit sixteen runtime connections.

Keep 25 concurrent clients as the conservative next validation level. The 50-client result improved this run, but two of eight batches missed the target in Phase 4.6.3. All four 100-client batches here exceeded two seconds and median wait share reached 80.3%. A hosted run, sustained open-loop traffic, and a longer memory observation would be needed for a deployment capacity claim. This report covers local synthetic tests only.
