# Phase 4.6.1 capacity baseline

VaultBI 4648ca8 with test instrumentation. Windows 11, Python 3.13.16, 12 logical CPUs, local PostgreSQL 18.7, one in-process ASGI worker, eight runtime connections. Each run started with an isolated database. Two synthetic workspaces and four roles. No real model or network latency. The frontend suite ran separately.

See README for reproduction. Set VAULTBI_STRESS_ROUNDS=2. Each row below is one simultaneous burst, in milliseconds. Batch P95 starts at submission. Per-turn stages and workspace P95 start at task entry. Wait share is the median across per-turn percentages. Stage percentiles overlap and cannot be added. Allocation counts are interpreter blocks after collection.

## Full regression run

Larger bursts bypass planner admission. Each label gives round, concurrency and task.

| Burst | P50 | P95 | P99 | Wait share % | Slot P95 | SQL P95 | Format P95 | Max lag | Free | Errors | Blocks |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 846.9 | 1084.9 | 1085.7 | 56.5 | 747.6 | 62.8 | 0.7 | 60.3 | 8 | 0 | 516519 |
| 1-25-chart | 716.2 | 904.4 | 905.1 | 55.2 | 551.1 | 52.9 | 0.7 | 52.9 | 8 | 0 | 517136 |
| 1-50-total | 1410.9 | 1783.6 | 1785.7 | 74.5 | 1415.5 | 48.3 | 0.4 | 103.1 | 8 | 0 | 518297 |
| 1-50-chart | 1395.4 | 1828.2 | 1850.5 | 72.5 | 1423.9 | 54.2 | 0.8 | 117.2 | 8 | 0 | 519033 |
| 1-100-total | 2761.3 | 3603 | 3651.5 | 83.8 | 3072.5 | 52.3 | 0.3 | 246.2 | 8 | 0 | 520787 |
| 1-100-chart | 2922.1 | 4250.6 | 4281.9 | 83.2 | 3558.1 | 89.9 | 0.9 | 250.4 | 8 | 0 | 522327 |
| 2-25-total | 971 | 1338.8 | 1344.8 | 57 | 858.6 | 77.8 | 0.7 | 67.3 | 8 | 0 | 522562 |
| 2-25-chart | 953.5 | 1183.1 | 1183.7 | 55 | 736.1 | 80.3 | 0.7 | 133.6 | 8 | 0 | 522940 |
| 2-50-total | 1663.8 | 2135 | 2136.3 | 74 | 1655.5 | 59.3 | 0.3 | 164.8 | 8 | 0 | 523656 |
| 2-50-chart | 1677 | 2095.3 | 2109.4 | 74 | 1653.8 | 58.5 | 0.5 | 123.5 | 8 | 0 | 524478 |
| 2-100-total | 3141.6 | 4033.5 | 4085.2 | 82.5 | 3402.7 | 56.2 | 0.4 | 328.4 | 8 | 0 | 525976 |
| 2-100-chart | 2985.6 | 3994.8 | 4038.8 | 83.4 | 3362.6 | 64 | 0.8 | 263.3 | 8 | 0 | 527249 |

| Burst | Admin P95 | Finance P95 | Compliance P95 | Executive P95 | A P95 | B P95 | Start delay P95 | Non-wait checkout P95 | Context P95 | History P95 | Audit P95 | Explain P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 1085.7 | 1084.9 | 1047.6 | 1060.5 | 1056.6 | 1032.9 | 74.3 | 76.1 | 74 | 45.7 | 28.2 | 39.2 |
| 1-25-chart | 904.4 | 879.3 | 905.1 | 652.5 | 874.9 | 883.4 | 67.9 | 67.3 | 61.3 | 50.3 | 21.5 | 33.3 |
| 1-50-total | 1785.7 | 1785.2 | 1757.3 | 1783.6 | 1695 | 1675.8 | 115.2 | 70 | 62.2 | 45.6 | 27.2 | 36.2 |
| 1-50-chart | 1850.5 | 1836.2 | 1827.5 | 1168.2 | 1718.5 | 1704.9 | 130.2 | 65.9 | 62 | 56.9 | 23.4 | 35.8 |
| 1-100-total | 3597 | 3603 | 3632.3 | 3651.5 | 3395.6 | 3253.8 | 250.2 | 74 | 66.2 | 49 | 22.6 | 31.8 |
| 1-100-chart | 4250.6 | 4252.9 | 4280.4 | 2043.7 | 4016.5 | 3867.3 | 255.3 | 94.8 | 66.3 | 70 | 39.9 | 54.6 |
| 2-25-total | 1288.6 | 1287.7 | 1338.8 | 1344.8 | 1298 | 1288.2 | 81.2 | 98.7 | 65.2 | 72.5 | 32.6 | 50.5 |
| 2-25-chart | 1110.3 | 1183.7 | 1145.9 | 887.6 | 1087 | 1063.7 | 147.8 | 73.2 | 85.1 | 48.9 | 27.7 | 39.6 |
| 2-50-total | 2118.9 | 2136.3 | 2135.9 | 2135 | 1944.6 | 1969 | 171.3 | 92.7 | 74.2 | 58.4 | 26.5 | 34.7 |
| 2-50-chart | 2109.4 | 2095.9 | 2068.7 | 1260.4 | 1960.7 | 1980.6 | 132.5 | 82.8 | 76.7 | 57.7 | 28.6 | 38.2 |
| 2-100-total | 4060.8 | 4006.3 | 4060.3 | 4030.8 | 3725.8 | 3744.4 | 324.6 | 81.5 | 68.1 | 51.7 | 25.4 | 34.7 |
| 2-100-chart | 3951.2 | 3994.8 | 4027.3 | 2358.3 | 3766.3 | 3685.9 | 271.3 | 79.3 | 75.6 | 58.3 | 24.6 | 36.1 |

## Fresh worker repeat

First and warm four-role chats used the shared admission budget with a 50 ms simulated provider delay. First means first after login. With only four samples, P95 is the maximum.

| Chat | Completion P50 | Completion P95 | Admission P95 | Checkout P95 |
|---|---:|---:|---:|---:|
| first | 276.2 | 316.2 | 1.7 | 179.7 |
| warm | 213.5 | 261.9 | 30 | 82.8 |

Larger bursts bypass planner admission. Each label gives round, concurrency and task.

| Burst | P50 | P95 | P99 | Wait share % | Slot P95 | SQL P95 | Format P95 | Max lag | Free | Errors | Blocks |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 940.1 | 1105.4 | 1122.1 | 60.3 | 747.4 | 134.9 | 0.6 | 88.5 | 8 | 0 | 447182 |
| 1-25-chart | 1278.9 | 1624.4 | 1649.6 | 54.3 | 1117.7 | 118.7 | 0.9 | 63.6 | 8 | 0 | 447797 |
| 1-50-total | 2579.4 | 3160.4 | 3181 | 73.6 | 2523.4 | 117.6 | 0.6 | 177 | 8 | 0 | 449025 |
| 1-50-chart | 1563.7 | 1936.5 | 1964.5 | 70.1 | 1443 | 53.1 | 0.5 | 228.1 | 8 | 0 | 449526 |
| 1-100-total | 2475.2 | 3290.2 | 3315.1 | 83.5 | 2791.7 | 57 | 0.3 | 228.2 | 8 | 0 | 451299 |
| 1-100-chart | 3426.2 | 4461.3 | 4511.9 | 84 | 3690.5 | 81.9 | 0.9 | 236.4 | 8 | 0 | 452854 |
| 2-25-total | 686.6 | 817.3 | 818.1 | 56.7 | 539.7 | 45.4 | 0.3 | 49.6 | 8 | 0 | 453077 |
| 2-25-chart | 633.9 | 827.9 | 829 | 52.8 | 513.1 | 47.6 | 0.6 | 41.7 | 8 | 0 | 453341 |
| 2-50-total | 1376.5 | 1753.5 | 1762 | 71.8 | 1405.3 | 57.5 | 0.4 | 114.7 | 8 | 0 | 454312 |
| 2-50-chart | 1271.8 | 1921.8 | 1934.4 | 69.4 | 1475.4 | 79.8 | 0.7 | 90.6 | 8 | 0 | 455055 |
| 2-100-total | 2783.2 | 3541.9 | 3569.7 | 84.7 | 2983 | 58.4 | 0.3 | 267.4 | 8 | 0 | 456415 |
| 2-100-chart | 2542.6 | 3368.5 | 3404.8 | 80 | 2758.6 | 52.1 | 0.5 | 341.8 | 8 | 0 | 457579 |

| Burst | Admin P95 | Finance P95 | Compliance P95 | Executive P95 | A P95 | B P95 | Start delay P95 | Non-wait checkout P95 | Context P95 | History P95 | Audit P95 | Explain P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1-25-total | 1105.4 | 1122.1 | 1093.9 | 1099.6 | 1083.8 | 1089.8 | 55.5 | 85.1 | 71.4 | 49.1 | 21.6 | 103.4 |
| 1-25-chart | 1624.4 | 1588.2 | 1649.6 | 885.3 | 1508.9 | 1598.8 | 74.7 | 157.1 | 131 | 90.9 | 72.4 | 77.6 |
| 1-50-total | 3124.6 | 3181 | 3162 | 3159.4 | 3003.6 | 3051.1 | 179.2 | 125.4 | 168.9 | 105.8 | 43 | 57.2 |
| 1-50-chart | 1963.4 | 1964.5 | 1914.7 | 1358.7 | 1724.4 | 1727.3 | 230.7 | 69.1 | 78.6 | 51 | 22 | 28.4 |
| 1-100-total | 3161.7 | 3291.3 | 3244.2 | 3290.2 | 3087.4 | 2961.8 | 232.9 | 67.5 | 55.5 | 40.7 | 22.8 | 28.2 |
| 1-100-chart | 4495.3 | 4366.1 | 4494.5 | 2499.6 | 4258.8 | 4235.2 | 236.3 | 92.8 | 95.9 | 72.6 | 35 | 44.1 |
| 2-25-total | 818.1 | 804.4 | 817.3 | 800.8 | 774.4 | 801.3 | 62.2 | 68 | 52.5 | 35.3 | 19.1 | 31.1 |
| 2-25-chart | 829 | 768.1 | 735.1 | 537.6 | 770.8 | 815 | 57.1 | 59.8 | 56.9 | 43.7 | 22 | 29.1 |
| 2-50-total | 1754 | 1762 | 1735.5 | 1753.5 | 1627.2 | 1618.2 | 126.8 | 69.3 | 64.2 | 49.3 | 20.3 | 29.4 |
| 2-50-chart | 1922.5 | 1934.4 | 1896.9 | 1006.2 | 1818.9 | 1798.6 | 103.6 | 99.5 | 57.5 | 66.9 | 37.4 | 44.3 |
| 2-100-total | 3558 | 3510 | 3412.3 | 3569.7 | 3284.1 | 3278.6 | 272 | 65.8 | 63.1 | 46.4 | 20.8 | 31.3 |
| 2-100-chart | 3368.5 | 3403.6 | 3365.1 | 2098.3 | 3104.6 | 3018.8 | 329.5 | 70.5 | 56.5 | 46.9 | 24.7 | 28.3 |

## Interpretation and next experiments

Across both runs, 1,400 burst requests completed with zero errors and all eight connections available after each batch. All eight 25-request batches met the two-second batch P95 target. Three of eight 50-request batches exceeded it, as did all eight 100-request batches. Keep 25 as a candidate for further testing only. These measurements include the load generator and instrumentation, exclude real provider and network delays, and do not establish sustained capacity.

- At 100 requests the median turn spent 80.0-84.7% of its duration waiting on checkout slots. Median checkouts were two. The pipeline releases a connection before planning and checks out again to revalidate access. Preserve revalidation. Measure slot hold time and distinguish initial checkout from resumption before changing pool size.
- At 100 requests the event loop slipped by up to 342 ms. Compare synchronous lease and session work against executor scheduling under the same load. Formatting P95 stayed below 1 ms.
- The largest workspace P95 gap was 149.2 ms. Rotating mixed traffic checks isolation and offers a fairness signal. It does not test one workspace saturating the other. Executive chart follow-ups can take a local path, so role costs differ.
- Allocated Python blocks rose by 10,730 and 10,397 from the first to final batch in each run. The test retains thread IDs and the application has bounded caches. Measure resident memory and post-idle retention under sustained load before attributing growth to a leak.
- The earlier focused run before adding start delay and wait-share measurements had first/warm four-role completion P95 of 279.4/235.9 ms and planner slot P95 of 10.5/40.5 ms. This is a small sample. The full regression log filter dropped the first burst summary, so only the repeat has paired timing rows here.
