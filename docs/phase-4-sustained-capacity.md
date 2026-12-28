# Phase 4.6.3 | Scheduling and sustained throughput

Local branch `codex/performance-capacity` based on `4648ca8`. Windows, Python 3.13, Psycopg Python implementation, temporary loopback PostgreSQL 18, in-process ASGI traffic with a mocked planner. No provider quotas, real model processing, Internet latency or production traffic are represented in these capacity numbers.

## Decision

Keep the eight-connection limit per worker. At 25 clients all eight batches met the two-second P95 goal. At 50 clients six of eight met it. At 100 clients none did. Keep 25 as the next validation point. The two-worker measurements below require separate connection headroom. No deployment settings changed.

The scheduler now alternates new requests with returning turns when both queues have work. New arrivals use FIFO and returning turns rotate by verified workspace. A single class can use every slot. The read-only login permission check runs in one autocommit statement on each checkout. Transaction mode is restored before handing off the connection. Permission revalidation after planning, restricted roles, session reset and tenant checks still run.

## Balanced bursts

Two runs per phase, one full suite and one focused run, 700 requests each. Each load has four total and four chart batches. Each value is the median of eight batch statistics except worst P95, maximum lag and the number of P95 misses. Times are milliseconds from batch submission. Wait share uses per-turn slot waiting time. The historical phases were measured at different times. See [4.6.1](phase-4-capacity-baseline.md) and [4.6.2](phase-4-capacity-optimization.md).

| Phase | Clients | Batches | P50 | P95 | P99 | Worst P95 | Misses | Wait % | Slot P95 | Execution P95 | Max lag |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 4.6.1 | 25 | 8 | 893.5 | 1095.2 | 1103.9 | 1624.4 | 0 | 55.9 | 741.8 | 70.3 | 133.6 |
| 4.6.1 | 50 | 8 | 1487.3 | 1929.2 | 1949.5 | 3160.4 | 3 | 73 | 1459.2 | 58 | 228.1 |
| 4.6.1 | 100 | 8 | 2852.6 | 3798.9 | 3845.2 | 4461.3 | 8 | 83.5 | 3217.6 | 57.7 | 341.8 |
| 4.6.2 | 25 | 8 | 774.5 | 1114.1 | 1119.5 | 1560.2 | 0 | 49.2 | 776.5 | 81.5 | 147.1 |
| 4.6.2 | 50 | 8 | 1419.9 | 2259.9 | 2275.5 | 2840.6 | 4 | 68.1 | 1834.8 | 95.3 | 231.5 |
| 4.6.2 | 100 | 8 | 2358.2 | 4068.5 | 4134 | 5124.7 | 8 | 80.8 | 3492 | 84.4 | 257 |
| 4.6.3 | 25 | 8 | 638.8 | 838.1 | 843.1 | 1115.3 | 0 | 52.2 | 591.9 | 70.1 | 43 |
| 4.6.3 | 50 | 8 | 1097.3 | 1786.3 | 1796.5 | 2435.3 | 2 | 69.5 | 1462.7 | 76.6 | 110.2 |
| 4.6.3 | 100 | 8 | 1930.7 | 3247.2 | 3278.4 | 3584 | 8 | 79.8 | 2758.1 | 66.9 | 249.4 |

## Focused 100-client comparison

Median of four batch P95s per phase. The 4.6.1 row uses the local 4648ca8 control captured with the newer probe during Phase 4.6.2. Checkout includes waiting. Hold measures the time until release begins. Stage percentiles cannot be added. The last four columns are per-role completion P95s from submission.

| Phase | Initial | Resume | Initial hold | Resume hold | Non-wait checkout | Admin | Finance | Compliance | Executive |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 4.6.1 | 1447.7 | 1844.5 | 148.4 | 136.3 | 70.4 | 3574.9 | 3559.4 | 3567.9 | 2845.4 |
| 4.6.2 | 2905.6 | 139.1 | 142.1 | 132.2 | 69.8 | 3371.3 | 3440.6 | 3329.2 | 3374.4 |
| 4.6.3 | 2688.3 | 253.5 | 132.8 | 132.6 | 62 | 3190.9 | 3189.1 | 3245.8 | 3173.6 |

At 100 clients, the focused P95 for initial checkout fell by 217.3 ms versus 4.6.2, while post-planning checkout rose by 114.4 ms. Both changes are consistent with shifting service toward new requests. Initial checkout is still slower than 4.6.1. The largest workspace P95 gap across the combined runs was 149.2, 298.6 and 213.8 ms respectively. The 4.6.3 maximum is still above the original baseline. Executive chart turns sometimes resolve locally.

## Sustained closed-loop comparison

Run the concurrent pooled chat test with VAULTBI_TEST_SOAK=1 on a disposable database as described in the README. There are 24 lanes total, each running 20 total/chart pairs without think time. Each row covers 960 reconciled requests. Both tenants and all four roles participate. Each active process owns an eight-connection pool. Two workers therefore have twice the runtime connection budget. Startup and post-load idle time are excluded. The measurement uses concurrent ASGI clients, not a deployed HTTP server.

These are new measurements for this review. The 4.6.1 control uses local commit 4648ca8 with the new harness and an equivalent semaphore availability check. The first attempt used a counter unavailable on that version and was discarded. The 4.6.2 control is a temporary reconstruction of the prior scheduler and transactional login query because the prior working tree was uncommitted. Run order was 4.6.3, 4.6.1, reconstructed 4.6.2 and a fresh 4.6.3 repeat. No comparisons are randomized.

| Phase | Processes | Seconds | Requests/s | P50 | P95 | P99 | Initial MiB | After idle MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 4.6.1 | 1 | 36.54 | 26.27 | 913.9 | 1122.7 | 1535.8 | 80.3 | 94.5 |
| 4.6.1 | 2 | 24.08 | 39.87 | 597.7 | 770.9 | 851.3 | 160.4 | 183.9 |
| 4.6.2 reconstructed | 1 | 33.89 | 28.33 | 825.2 | 952.1 | 1329.8 | 80.5 | 96.5 |
| 4.6.2 reconstructed | 2 | 22.88 | 41.97 | 561.3 | 709.7 | 806.2 | 160.8 | 185.2 |
| 4.6.3 | 1 | 35.87 | 26.77 | 838.5 | 1236.9 | 1489.6 | 80.6 | 94.2 |
| 4.6.3 | 2 | 23.3 | 41.2 | 555.8 | 823.9 | 950.9 | 160.9 | 183.3 |
| 4.6.3 repeat | 1 | 33.9 | 28.32 | 830.5 | 978.3 | 1046.6 | 80.1 | 94.5 |
| 4.6.3 repeat | 2 | 22.67 | 42.35 | 553.6 | 709.9 | 904.7 | 160.9 | 185.9 |

Memory is summed worker working set, including shared pages. PostgreSQL and the parent fixture are excluded. Values in KiB below are per worker at start, 25%, 50%, 75%, completion and after two idle seconds and garbage collection. Persistent growth cannot be inferred from a single short interval.

```text
4.6.1 x1 [[82192,95540,97440,98468,99104,96780]]
4.6.1 x2 [[82136,94024,94344,95152,95864,94296],[82132,93764,94300,94932,95548,93984]]
4.6.2 reconstructed x1 [[82472,95640,96916,99324,98852,98852]]
4.6.2 reconstructed x2 [[82424,93152,93792,94004,94656,94656],[82272,93536,94064,94536,94976,94976]]
4.6.3 x1 [[82556,95432,96612,98964,98760,96476]]
4.6.3 x2 [[82396,92832,93340,93792,94496,94496],[82412,93168,93800,93932,94584,93172]]
4.6.3 repeat x1 [[82068,95648,97196,99248,99244,96788]]
4.6.3 repeat x2 [[82416,93868,94560,94804,95488,95488],[82360,93352,93920,94088,94904,94904]]
```

The current branch completed 3,840 sustained requests across both runs. Its first run had worse sustained P95 than both controls. The repeat nearly matched the reconstructed 4.6.2 two-worker result, with no convincing sustained improvement over that phase. Both current runs reached higher throughput with two workers, at the cost of additional connections and memory. These are short trials of roughly 23 to 36 seconds. They do not establish long-term memory stability or production throughput.

## Verification and raw 4.6.3 measurements

- Backend 340 passed with no skips, including recovery and migration tests. Frontend 307 passed in 24 suites.
- All 1,400 balanced requests passed. All eight connections were available after every batch. The additional 200 skewed requests rotated the minority workspace and role. Each group of 25 verified zero waiters and all slots returned. Failure-path tests separately simulate rejection, cancellation, pool timeout and stream errors.
- Traced live Python bytes after collection and two idle seconds were 325,149 and 316,073. Peaks were 2,212,367 and 2,178,620. These samples cover only traced allocations during skewed traffic and are separate from whole-worker memory.
- The two changes were measured together. Host load was uncontrolled. Recheck with longer alternating trials, fixed total connection budgets and repeated idle periods before changing deployment sizing.

### Full regression

Four-role planner-budget check with 50 ms simulated delay, first and warm P95 of 192.7 and 215.3 ms.

| Batch | P50 | P95 | P99 | Initial P95 | Resume P95 | Wait % | Admin P95 | Finance P95 | Compliance P95 | Executive P95 | Workspace A P95 | Workspace B P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 593.1 | 786.5 | 799.5 | 518 | 252.9 | 57 | 786.5 | 750.6 | 741.5 | 799.5 | 769.8 | 748.1 |
| 1-25-chart | 572.3 | 799.4 | 809.5 | 588.6 | 240.2 | 52.8 | 809.5 | 779.4 | 670.4 | 754.3 | 752.4 | 800.7 |
| 1-50-total | 1013.2 | 1579.8 | 1596.2 | 1207.1 | 293.3 | 68.9 | 1589.4 | 1561.8 | 1596.2 | 1569.5 | 1510.7 | 1473.5 |
| 1-50-chart | 1224.1 | 2094.5 | 2139.5 | 1708.3 | 264.8 | 67.4 | 2139.5 | 2094.5 | 1996.3 | 2084.7 | 2009 | 1880.5 |
| 1-100-total | 1937.4 | 3239.5 | 3259.3 | 2647.7 | 262 | 78.9 | 3072.2 | 3251 | 3257 | 3156.8 | 3025.1 | 2986.9 |
| 1-100-chart | 1820.9 | 3194.3 | 3234.6 | 2751.2 | 152.9 | 79.7 | 3219 | 3144.8 | 3227.1 | 2987.5 | 2999.6 | 3014.4 |
| 2-25-total | 641.3 | 826.9 | 828.6 | 518.2 | 271.2 | 52.9 | 790 | 815.7 | 828.6 | 826.9 | 806.3 | 806.7 |
| 2-25-chart | 705.9 | 1036.1 | 1039.4 | 745 | 213.2 | 50.2 | 1034.1 | 1039.4 | 992.1 | 1036.1 | 1008.7 | 1011.4 |
| 2-50-total | 1309.6 | 1906.1 | 1916.5 | 1494.7 | 362.9 | 70.2 | 1888.1 | 1906.8 | 1916.5 | 1882.4 | 1807.2 | 1790.2 |
| 2-50-chart | 983.5 | 1626.4 | 1642.1 | 1300.6 | 186.9 | 67.5 | 1642.1 | 1617.6 | 1634.2 | 1586.2 | 1538.2 | 1537.4 |
| 2-100-total | 1977.1 | 3377.4 | 3411.3 | 2776 | 290.1 | 80.9 | 3408.9 | 3236.2 | 3330.8 | 3399.7 | 3200.2 | 3151.4 |
| 2-100-chart | 1961.4 | 3405.5 | 3439 | 2879.1 | 116.6 | 80.5 | 3405.5 | 3435.8 | 3263.3 | 3235.4 | 3200.5 | 2986.7 |

Skew observations in ms and bytes with tracing on. Workspace times above start at task entry.

```text
SKEW 1 majority_p95 1968.1 minority 1198.2 traced_bytes 111827 2014441
SKEW 2 majority_p95 1919.4 minority 1666.9 traced_bytes 200616 2114065
SKEW 3 majority_p95 1988.0 minority 1695.5 traced_bytes 263633 2165208
SKEW 4 majority_p95 1873.8 minority 748.1 traced_bytes 325413 2212367
```

### Focused repeat

Four-role planner-budget check with 50 ms simulated delay, first and warm P95 of 196.3 and 211.7 ms.

| Batch | P50 | P95 | P99 | Initial P95 | Resume P95 | Wait % | Admin P95 | Finance P95 | Compliance P95 | Executive P95 | Workspace A P95 | Workspace B P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 636.2 | 833.6 | 838.3 | 527.7 | 267.5 | 51.6 | 838.3 | 797.7 | 804.7 | 833.6 | 806.1 | 819.2 |
| 1-25-chart | 543.9 | 1115.3 | 1124.1 | 716.7 | 233.3 | 41.8 | 1124.1 | 1054.8 | 1115.3 | 559.7 | 1092.2 | 1082.3 |
| 1-50-total | 1494.3 | 2435.3 | 2451.3 | 1810.7 | 466.2 | 73.7 | 2451.3 | 2422.2 | 2445.2 | 2435.3 | 2337.5 | 2297.6 |
| 1-50-chart | 1169.2 | 1920 | 1925.4 | 1581.2 | 259.4 | 69.5 | 1920.5 | 1925.4 | 1912.6 | 1850.7 | 1808.4 | 1801.3 |
| 1-100-total | 1923.9 | 3254.8 | 3297.6 | 2641.5 | 302.7 | 79.7 | 3083.4 | 3278 | 3293.1 | 3207.3 | 3104.3 | 3021.3 |
| 1-100-chart | 1945.5 | 3584 | 3612.2 | 2926.7 | 205.8 | 79.8 | 3603.3 | 3549.3 | 3504.4 | 3129.8 | 3391 | 3298.3 |
| 2-25-total | 652 | 842.6 | 848 | 513.3 | 243.4 | 54.6 | 813.9 | 821.2 | 842.6 | 848 | 823.5 | 832.2 |
| 2-25-chart | 642.7 | 865.5 | 868.3 | 650.1 | 236 | 48.9 | 868.3 | 863.4 | 860.6 | 704.2 | 819.3 | 860.7 |
| 2-50-total | 988.6 | 1567.6 | 1580 | 1169.3 | 318.5 | 70.1 | 1564.1 | 1580 | 1572.5 | 1524.9 | 1530.3 | 1433.3 |
| 2-50-chart | 1025.5 | 1666.5 | 1676.6 | 1376.2 | 204.5 | 69.4 | 1676.6 | 1672 | 1666.5 | 1603.2 | 1563.3 | 1536.2 |
| 2-100-total | 1916.6 | 3198.5 | 3216.2 | 2646.6 | 301.2 | 79.6 | 3202.3 | 3100.1 | 3198.5 | 3173 | 3024.5 | 2985 |
| 2-100-chart | 1814.7 | 3174.1 | 3213.3 | 2729.9 | 110.1 | 80.7 | 3179.6 | 3059.6 | 3169.4 | 3174.1 | 3016.5 | 2921.1 |

Skew observations in ms and bytes with tracing on. Workspace times above start at task entry.

```text
SKEW 1 majority_p95 1925.8 minority 1380.1 traced_bytes 109157 2002326
SKEW 2 majority_p95 1976.6 minority 618.3 traced_bytes 189113 2023176
SKEW 3 majority_p95 1948.7 minority 627.9 traced_bytes 250737 2149880
SKEW 4 majority_p95 1838.4 minority 911.8 traced_bytes 316441 2178620
```
