# Phase 4.6.2 | Local checkout and chat performance

Local branch codex/performance-capacity, based on 4648ca8. No hosted services. Each run used a fresh loopback PostgreSQL 18.7 cluster, eight runtime connections, a single in-process ASGI worker, Python 3.13 and Psycopg's Python implementation. See the README for the synthetic test settings.

## Decision

Keep eight connections and treat 25 concurrent requests as the only candidate for further validation against a two-second batch P95 objective. This is a burst test, not a sustained deployment limit. Do not raise the capacity claim. The new scheduling favors finishing authenticated turns. The full-suite tail was slower despite lower median latency. A focused back-to-back comparison showed smaller improvements in P95 than in P50.

## Comparison

Each row summarizes repeated simultaneous batches. P50, P95, P99, wait share, slot and execution are medians of batch statistics. Misses count batches above 2,000 ms P95. Lag is the largest event-loop delay. Times in ms. See [Phase 4.6.1](phase-4-capacity-baseline.md) for the original raw batches.

| Run | Load | Batches | P50 | P95 | P99 | Worst P95 | Misses | Wait % | Slot P95 | Execution P95 | Max lag |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 4.6.1 archived | 25 | 8 | 893.5 | 1095.2 | 1103.9 | 1624.4 | 0 | 55.9 | 741.8 | 70.3 | 133.6 |
| 4.6.1 archived | 50 | 8 | 1487.3 | 1929.2 | 1949.5 | 3160.4 | 3 | 73 | 1459.2 | 58 | 228.1 |
| 4.6.1 archived | 100 | 8 | 2852.6 | 3798.9 | 3845.2 | 4461.3 | 8 | 83.5 | 3217.6 | 57.7 | 341.8 |
| 4.6.2 combined | 25 | 8 | 774.5 | 1114.1 | 1119.5 | 1560.2 | 0 | 49.2 | 776.5 | 81.5 | 147.1 |
| 4.6.2 combined | 50 | 8 | 1419.9 | 2259.9 | 2275.5 | 2840.6 | 4 | 68.1 | 1834.8 | 95.3 | 231.5 |
| 4.6.2 combined | 100 | 8 | 2358.2 | 4068.5 | 4134 | 5124.7 | 8 | 80.8 | 3492 | 84.4 | 257 |
| 4648ca8 focused | 25 | 4 | 746 | 910.4 | 919.4 | 1338.3 | 0 | 56.3 | 594.5 | 63.1 | 70.9 |
| 4648ca8 focused | 50 | 4 | 1394.1 | 1856.8 | 1863.8 | 2192.4 | 1 | 74.4 | 1495.5 | 66.9 | 99.5 |
| 4648ca8 focused | 100 | 4 | 2733.9 | 3568.8 | 3621.5 | 3736 | 4 | 84.7 | 3046.9 | 60.5 | 198.8 |
| 4.6.2 focused | 25 | 4 | 581.9 | 852.4 | 854.9 | 908.7 | 0 | 49.2 | 588 | 65.6 | 74.6 |
| 4.6.2 focused | 50 | 4 | 1061.8 | 1825.9 | 1840.2 | 1988.2 | 0 | 67.1 | 1501.6 | 82.3 | 110.1 |
| 4.6.2 focused | 100 | 4 | 1953.8 | 3414.3 | 3467.3 | 3451.5 | 4 | 79.9 | 2912.8 | 69.5 | 211.2 |

The archived and combined figures each cover one full suite and one fresh-worker repeat. The focused rows compare a temporary local export of 4648ca8 with the current working tree using the same timing probe, excluding the new queue overflow assertion on the old code. The current focused run is also the second half of the combined result. No result has been discarded from the final two runs. The larger batches bypass the planner quota and simulate the provider. The four-role first and warm checks keep the planner quota and simulate 50 ms of provider time.

## Findings

- In the paired 100-request runs, median batch P95 for post-planning checkout fell from 1,844.5 to 139.1 ms. Initial checkout rose from 1,447.7 to 2,905.6 ms. The scheduler moves contention earlier. These separate percentiles cannot be added. Initial and resumed hold P95 moved from 148.4 and 136.3 to 142.1 and 132.2 ms.
- The combined 100-request peak lag improved from 341.8 to 257 ms. The maximum workspace P95 difference grew from 149.2 to 298.6 ms. Role mix and local executive chart replies affect comparisons. The 24-to-1 test checks completion and release under skew. It cannot establish fairness for sustained traffic.
- Exploratory four- and twelve-connection trials each completed 700 requests without errors. Twelve reduced wait share without consistent end-to-end gains. Those trials preceded final refinements and are excluded from the tables.
- All 1,400 final balanced requests completed without errors. All 24 batches released all eight slots. Another 200 requests ran with allocation tracing. Python allocations after two idle seconds were 332,745 and 312,605 bytes versus peaks of 2,224,955 and 2,236,007. Both traces rose across rounds. These are traced allocations, not process RSS. A longer soak is needed.
- The backend suite passed 335 checks with four recovery skips. A separate run with PostgreSQL 18 utilities on PATH passed all 12 recovery tests, including the four skipped cases. The frontend passed 307 tests in 24 suites. Both focused backend comparisons passed.
- Next measure repeated alternating baseline and candidate runs under controlled CPU load. Include sustained multi-worker traffic, initial queue age, cancellations, skew and post-idle RSS. Check whether weighting new arrivals more heavily narrows the workspace gap without delaying cleanup.

## Per-batch evidence

Batch times and role P95 start at submission. Workspace P95 starts at each task. Initial and resume include queue time. Hold ends at the start of checkout scope release. Skew batches are separate from latency totals.

### 4648ca8 local control

Four-role first and warm completion P95 were 226.4 and 246.6 ms.

| Burst | P50 | P95 | P99 | Initial P95 | Hold P95 | Resume P95 | Hold P95 | Wait % | Max lag | Free | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 763 | 940.5 | 957.6 | 252.2 | 104.4 | 397.9 | 133.2 | 57 | 39.7 | 8 | 0 |
| 1-25-chart | 1184.1 | 1338.3 | 1338.7 | 531.9 | 284.1 | 638.6 | 216.3 | 55.8 | 70.9 | 8 | 0 |
| 1-50-total | 1399.7 | 1874.6 | 1878.5 | 580.1 | 102.4 | 941.7 | 157.6 | 73.7 | 95.3 | 8 | 0 |
| 1-50-chart | 1388.5 | 1839 | 1849.2 | 820.9 | 199.5 | 864.7 | 141.6 | 74.1 | 88.7 | 8 | 0 |
| 1-100-total | 2800.5 | 3658.1 | 3710.8 | 1291.3 | 109.7 | 1896.4 | 137.7 | 85 | 197.3 | 8 | 0 |
| 1-100-chart | 2873.7 | 3736 | 3758.5 | 1823.7 | 213.5 | 1911 | 141.7 | 84.4 | 198.8 | 8 | 0 |
| 2-25-total | 729 | 876.3 | 879.4 | 232.2 | 97.1 | 394.6 | 125.4 | 56.9 | 40.9 | 8 | 0 |
| 2-25-chart | 718.1 | 880.3 | 881.2 | 363.8 | 189.4 | 392.7 | 129.3 | 51.8 | 36.8 | 8 | 0 |
| 2-50-total | 1388.1 | 1781.2 | 1782.8 | 586.7 | 105.4 | 869 | 129.5 | 74.7 | 99.5 | 8 | 0 |
| 2-50-chart | 1772.5 | 2192.4 | 2193.6 | 1195.2 | 361.4 | 1278.1 | 137.6 | 76.2 | 92.7 | 8 | 0 |
| 2-100-total | 2667.4 | 3479.5 | 3532.2 | 1256.5 | 100.8 | 1792.5 | 128.1 | 85.1 | 195.4 | 8 | 0 |
| 2-100-chart | 2555.8 | 3477.3 | 3491.7 | 1604 | 187.2 | 1648 | 135 | 83.1 | 198.2 | 8 | 0 |

| Burst | Admin P95 | Finance P95 | Compliance P95 | Executive P95 | Workspace A P95 | Workspace B P95 |
|---|---:|---:|---:|---:|---:|---:|
| 1-25-total | 957.6 | 928.5 | 931.8 | 930.5 | 903.3 | 911.3 |
| 1-25-chart | 1332.4 | 1336.2 | 1338.7 | 961.2 | 1296.6 | 1284.8 |
| 1-50-total | 1853.4 | 1875.4 | 1878.5 | 1819.9 | 1782 | 1787 |
| 1-50-chart | 1839 | 1839.5 | 1849.2 | 1110 | 1749.2 | 1742.1 |
| 1-100-total | 3640.7 | 3639.4 | 3658.1 | 3709.3 | 3447.3 | 3507.8 |
| 1-100-chart | 3736.6 | 3734.6 | 3757.7 | 2169 | 3474.9 | 3582 |
| 2-25-total | 879.4 | 788.1 | 865.4 | 841.9 | 861.2 | 851.6 |
| 2-25-chart | 881.2 | 880.3 | 825.3 | 461.7 | 862.7 | 839.2 |
| 2-50-total | 1718.8 | 1782.8 | 1764 | 1751.3 | 1668.7 | 1657.4 |
| 2-50-chart | 2153 | 2193.6 | 2192.4 | 1459.6 | 2099.7 | 2033.4 |
| 2-100-total | 3509.2 | 3479.5 | 3453.7 | 3521.8 | 3288 | 3332.1 |
| 2-100-chart | 3479.3 | 3477.3 | 3477.7 | 1907.4 | 3298.4 | 3232.2 |

### 4.6.2 full suite

Four-role first and warm completion P95 were 375.2 and 268.5 ms.

| Burst | P50 | P95 | P99 | Initial P95 | Hold P95 | Resume P95 | Hold P95 | Wait % | Max lag | Free | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 1058 | 1529.6 | 1535.2 | 1022.7 | 154.7 | 329.3 | 211.3 | 46.2 | 147.1 | 8 | 0 |
| 1-25-chart | 957.9 | 1319.4 | 1325 | 1019.1 | 340 | 369.8 | 274.1 | 54.7 | 56.5 | 8 | 0 |
| 1-50-total | 1743.2 | 2827.7 | 2850.4 | 2320.4 | 202.2 | 328.6 | 267 | 71.1 | 127.7 | 8 | 0 |
| 1-50-chart | 1555 | 2840.6 | 2880.1 | 2270.7 | 322.3 | 295.8 | 241.3 | 70.2 | 126.8 | 8 | 0 |
| 1-100-total | 2673.9 | 4685.5 | 4740.6 | 4014.8 | 142.2 | 184.6 | 223.8 | 82.6 | 218.4 | 8 | 0 |
| 1-100-chart | 2862.1 | 5031.5 | 5107.2 | 4378.1 | 272.3 | 295.6 | 212.5 | 81.2 | 257 | 8 | 0 |
| 2-25-total | 901.9 | 1346.8 | 1347.4 | 952.6 | 151.4 | 352.1 | 214.6 | 51.7 | 52.7 | 8 | 0 |
| 2-25-chart | 922.6 | 1560.2 | 1579 | 1016.9 | 357.7 | 225.3 | 308.1 | 42.3 | 43 | 8 | 0 |
| 2-50-total | 1630.1 | 2631.2 | 2661.6 | 2023.8 | 135.4 | 225 | 187.6 | 67.9 | 231.5 | 8 | 0 |
| 2-50-chart | 1524.5 | 2531.7 | 2556.2 | 2072.1 | 277.6 | 193 | 192 | 68.2 | 120.9 | 8 | 0 |
| 2-100-total | 2860.5 | 4948.5 | 5004.2 | 4325.1 | 132.3 | 200.3 | 200 | 81.3 | 218.2 | 8 | 0 |
| 2-100-chart | 2835.5 | 5124.7 | 5205.9 | 4440.7 | 296.9 | 179.2 | 211.4 | 81.1 | 240.9 | 8 | 0 |

| Burst | Admin P95 | Finance P95 | Compliance P95 | Executive P95 | Workspace A P95 | Workspace B P95 |
|---|---:|---:|---:|---:|---:|---:|
| 1-25-total | 1521.6 | 1366.1 | 1529.6 | 1535.2 | 1526.5 | 1507.7 |
| 1-25-chart | 1274.3 | 1319.4 | 1325 | 1292.5 | 1266.2 | 1301.2 |
| 1-50-total | 2827.7 | 2850.4 | 2756.9 | 2841.8 | 2708.4 | 2664.1 |
| 1-50-chart | 2851.1 | 2880.1 | 2832.4 | 2797.3 | 2699.3 | 2698.1 |
| 1-100-total | 4685.5 | 4484.8 | 4711.8 | 4679 | 4506.2 | 4207.6 |
| 1-100-chart | 5107.2 | 4675.6 | 4833.7 | 4810.1 | 4767.3 | 4846.3 |
| 2-25-total | 1346.8 | 1115.7 | 1347.4 | 1342.9 | 1301.8 | 1323 |
| 2-25-chart | 1553.3 | 1579 | 1534 | 1468.3 | 1538.7 | 1480.7 |
| 2-50-total | 2550.7 | 2661.6 | 2616.6 | 2646.9 | 2429.9 | 2326.3 |
| 2-50-chart | 2556.2 | 2543.2 | 2531.7 | 2491.8 | 2425.4 | 2323.7 |
| 2-100-total | 4948.5 | 4905.7 | 4821.5 | 4971.5 | 4787.4 | 4704.8 |
| 2-100-chart | 5154.3 | 5191.1 | 4927.6 | 5106.1 | 4887.3 | 4898 |

```text
SKEW 1 majority_p95 3199.5 minority 944.8 traced_bytes 110365 1973207
SKEW 2 majority_p95 3252.5 minority 746.0 traced_bytes 201584 2160817
SKEW 3 majority_p95 2899.1 minority 2583.2 traced_bytes 267471 2160817
SKEW 4 majority_p95 2133.2 minority 1834.1 traced_bytes 333066 2224955
SKEW idle_bytes 332745 2224955
SKEW retained {"pydantic": 106288, "logging": 48680, "other": 116902, "_pytest": 15552, "backend/app": 28787, "asyncio": 6648, "psycopg": 7280, "tests/phase3": 2656, "httpx": 360}
```

### 4.6.2 fresh worker

Four-role first and warm completion P95 were 284.2 and 245.2 ms.

| Burst | P50 | P95 | P99 | Initial P95 | Hold P95 | Resume P95 | Hold P95 | Wait % | Max lag | Free | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 563 | 822.9 | 825.4 | 598.6 | 84.3 | 198 | 126.6 | 48.7 | 32.7 | 8 | 0 |
| 1-25-chart | 561.4 | 823.5 | 828 | 595 | 174.1 | 222.1 | 122.1 | 51.6 | 34.6 | 8 | 0 |
| 1-50-total | 1315.3 | 1988.2 | 1994.8 | 1665 | 130.6 | 268.3 | 188.8 | 70 | 110.1 | 8 | 0 |
| 1-50-chart | 991 | 1704.4 | 1715.6 | 1411.8 | 194.7 | 130.6 | 125.3 | 67.8 | 84.3 | 8 | 0 |
| 1-100-total | 1958.4 | 3451.5 | 3527.3 | 2894.1 | 92.8 | 146.7 | 132.8 | 80.5 | 207.8 | 8 | 0 |
| 1-100-chart | 2042.5 | 3408.7 | 3483.6 | 2924.7 | 191.4 | 142.5 | 145 | 80.4 | 211.2 | 8 | 0 |
| 2-25-total | 600.7 | 908.7 | 914 | 636.1 | 89.8 | 201.8 | 129.1 | 49.6 | 40.8 | 8 | 0 |
| 2-25-chart | 647.1 | 881.2 | 881.7 | 606.8 | 190.3 | 157.9 | 126.5 | 48.6 | 74.6 | 8 | 0 |
| 2-50-total | 1039.6 | 1745.4 | 1757.5 | 1451.4 | 98.4 | 180.5 | 135.4 | 66.4 | 90.8 | 8 | 0 |
| 2-50-chart | 1083.9 | 1906.4 | 1922.8 | 1577.3 | 240.9 | 189.9 | 181.7 | 65.2 | 89.5 | 8 | 0 |
| 2-100-total | 1903.9 | 3312.1 | 3348.9 | 2843.3 | 84 | 120.3 | 123.6 | 79.4 | 195.6 | 8 | 0 |
| 2-100-chart | 1949.1 | 3419.8 | 3451 | 2917 | 192 | 135.7 | 131.6 | 79.3 | 185.8 | 8 | 0 |

| Burst | Admin P95 | Finance P95 | Compliance P95 | Executive P95 | Workspace A P95 | Workspace B P95 |
|---|---:|---:|---:|---:|---:|---:|
| 1-25-total | 822.9 | 787.8 | 825.4 | 786.4 | 802.7 | 811.8 |
| 1-25-chart | 823.5 | 828 | 805.2 | 818.6 | 807 | 817.3 |
| 1-50-total | 1990.6 | 1980.9 | 1988.2 | 1994.8 | 1851.3 | 1872.2 |
| 1-50-chart | 1707.6 | 1715.6 | 1692.7 | 1704.4 | 1608.5 | 1598.2 |
| 1-100-total | 3489.8 | 3451.5 | 3274.5 | 3467.3 | 3293.2 | 3035.5 |
| 1-100-chart | 3297.6 | 3483.6 | 3408.7 | 3399.9 | 3262.5 | 3129.4 |
| 2-25-total | 908.7 | 914 | 902.1 | 872.8 | 853.2 | 903.7 |
| 2-25-chart | 881.2 | 807.2 | 776 | 881.7 | 805.8 | 832.6 |
| 2-50-total | 1730.9 | 1723.4 | 1757.5 | 1745.4 | 1666.7 | 1636.4 |
| 2-50-chart | 1895.4 | 1922.8 | 1906.4 | 1905.6 | 1801.5 | 1807.9 |
| 2-100-total | 3338.2 | 3282 | 3009.4 | 3348.9 | 3147.4 | 3074 |
| 2-100-chart | 3404.5 | 3429.6 | 3383.9 | 3281.2 | 3240.6 | 3243.2 |

```text
SKEW 1 majority_p95 2086.9 minority 637.1 traced_bytes 110372 1987074
SKEW 2 majority_p95 2088.0 minority 1746.1 traced_bytes 190742 2099434
SKEW 3 majority_p95 2078.8 minority 710.1 traced_bytes 258257 2209425
SKEW 4 majority_p95 2022.6 minority 1348.2 traced_bytes 312869 2236007
SKEW idle_bytes 312605 2236007
SKEW retained {"pydantic": 106048, "logging": 45936, "other": 108364, "_pytest": 15552, "backend/app": 22199, "asyncio": 6648, "psycopg": 5152, "tests/phase3": 2704, "httpx": 360}
```
