# VaultBI | Local capacity and fairness

## Phase 4.6.14 decision

Keep strict alternation and use 20 simultaneous requests **in total** as the next local rehearsal target. The two-worker experiment split 20 lanes across two processes. It did not test 40 lanes. The earlier Phase 4.6.13 results below describe the experimental scheduler before this decision.

The [benchmark instructions](../README.md) describe the test-only flags. All measurements used synthetic data, a mocked planner, two workspaces, all four roles and isolated PostgreSQL on Windows. Timings exclude a hosted proxy, browser rendering, real model latency and provider quotas.

### Scheduling comparison

On one fresh fixture, run strict, adaptive, adaptive, strict in order. Each block included two rounds of 50 and 100 simultaneous totals and follow-up charts, then eight 49-to-1 bursts. Both policies served 1,200 balanced operations each and 800 skewed operations each. All completed correctly. The table shows medians of eight batch P95 measurements per row in milliseconds. Stage percentiles are independent.

| Policy | Burst | Initial wait | Return wait | Completion | Worst completion | Batches within 2 s |
|---|---:|---:|---:|---:|---:|---:|
| Strict | 50 | 1410.4 | 232.3 | 1766.7 | 2344.1 | 5/8 |
| Adaptive | 50 | 1413.4 | 511.9 | 1927.6 | 2241.6 | 4/8 |
| Strict | 100 | 3299.2 | 218.9 | 3926.5 | 4188.8 | 0/8 |
| Adaptive | 100 | 2982.4 | 1012.5 | 3977.3 | 4500.3 | 0/8 |

The extra admission reduced initial waiting at 100 but increased the wait for returning turns. Median completion did not improve at either size. The last-submitted peer finished within two seconds in 16/16 strict bursts and 15/16 adaptive bursts. The production path therefore retains strict alternation. The alternative is enabled only within the opt-in comparison. Timings still vary with local resource pressure. Earlier 503s remain a risk at overload.

### Sustained pilot comparison

The same 20 clients completed 40 total/chart pairs per configuration, sharing eight active worker database slots. A separate parent fixture retained its own pool. In each configuration every synthetic session belonged to a single worker. Workers refreshed each session four times. Each intermediate quarter included a two-second idle interval before resuming. Throughput includes those pauses. Time percentiles are milliseconds.

| Workers × slots | Requests | Requests/s | Result P95 | Completion P95 | P99 | Refresh P95 | Rotations / refresh calls |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 × 8 | 1600 | 24.95 | 814.0 | 820.1 | 931.3 | 509.1 | 32/32 |
| 2 × 4 | 1600 | 31.99 | 852.7 | 858.9 | 1029.4 | 572.8 | 16/32 |
| 2 × 4 | 1600 | 37.53 | 633.8 | 637.6 | 728.3 | 348.3 | 16/32 |
| 1 × 8 | 1600 | 25.81 | 811.9 | 815.3 | 910.1 | 499.1 | 32/32 |

All 16 quarter P95s were below one second. Refresh responses retained tenant and role. Within the 15-second reuse window, another refresh may reuse the successor. The exercise used explicit refreshes within the access lifetime. Natural expiry and long-duration leak behavior remain unverified.

First-to-last idle resident memory changed by −24 and −388 KiB for the single workers. For the two-worker runs, per-process changes were −136, −600, +760 and +1060 KiB. Two workers required roughly twice the aggregate memory. All workers returned their database sessions with no waiters. Production pools still default to eight slots per worker. Validate deployment sizing before scaling out.

### Fixed arrival and pilot confirmation

A separate strict run completed all 120 requests in six 20-client bursts. Median batch completion P95 was 765.3 ms and the worst was 1231.3 ms. At 20 scheduled arrivals per second for 30 seconds, all 600 requests completed with zero drops. Peak outstanding was three. Submission delay P95 was 13.6 ms and end-to-end P95 from the scheduled time was 74.8 ms. The paced run sent totals first and follow-ups second. It exercises a different demand pattern from simultaneous bursts.

The final targeted run passed 22 checks. The complete regression runs passed 348 backend tests and 307 frontend tests across 24 suites. The production build generated 21 of 21 static pages. These results cover the local synthetic configuration only.

## Phase 4.6.13 historical assessment

**Decision** — Plan the next synthetic rehearsal around 20 simultaneous chat requests per worker. Keep 25 as a boundary test. The evidence does not support a production limit, a sustained requests-per-second estimate or a live provider throughput claim.

## Method

Local branch `codex/capacity-reliability` based on `c9ccb61`, including local Phase 4.6.12 work. Each fresh start used a disposable loopback PostgreSQL cluster, restricted application login, two separately seeded workspaces, four roles, one measured worker and eight runtime slots. The sampler used a separate observer connection. The provider was mocked. No customer data, network round trips to a provider or browser rendering were measured. Machine load and available RAM varied.

The [test instructions](../README.md) describe the environment flags. Each level ran three pairs of totals and follow-up charts in each direction. The eight independent starts ran in order 10, 15, 20, 25, 25, 20, 15, 10. Timings start at batch submission. The first SSE frame signals stream startup. The first visualization frame carries the financial result. Completion includes receipt and parsing of the response in the test client. Percentiles use nearest ranks within each batch. The table uses medians across batch P95 values, in milliseconds, rounded to the nearest millisecond.

## Independent loads before the scheduling adjustment

| Requests per burst | Correct / planned | Opening frame | Financial result | Completion | Worst completion P95 | Batches within 2 s |
|---|---:|---:|---:|---:|---:|---:|
| 10 | 120 / 120 | 174 | 339 | 340 | 394.1 | 12 / 12 |
| 15 | 180 / 180 | 385 | 576 | 578 | 693.5 | 12 / 12 |
| 20 | 240 / 240 | 559 | 756 | 757 | 913.5 | 12 / 12 |
| 25 | 300 / 300 | 913 | 1250 | 1252 | 1989.9 | 12 / 12 |

A Finance Analyst chart request reached 2001.5 ms at 25 clients. The aggregate P95 still passed because its nearest rank was the 24th of 25 requests. The worst observed role-specific batch P95 at 20 was 922.9 ms. These role samples are small. Treat the role observations as diagnostics.

## Overload investigation

The original mixed run completed 936 of 950 attempts out of 1050 scheduled. At 100 clients, eleven totals in the second round and three charts in the third received HTTP 503 with a one-second retry hint. All fourteen were initial checkout deadlines. The second chart batch of 100 was skipped because some parent threads were unavailable. The test failed as designed. All eight recovery queries completed after each affected batch in 292.2 and 449.6 ms respectively. The initial slot wait P95 reached 5003.5 ms while returning turns waited at most 546.3 ms at P95.

The experimental [checkout admission](../backend/app/db/admission.py) policy allowed one extra initial checkout when the initial queue exceeds both three pool widths and twice the number of queued returns. A waiting return can be bypassed by at most two new admissions. FIFO for initial checkouts and rotation among returning workspaces remain in place. The adjustment leaves the five-second checkout deadline, pool capacity, identity checks and queue limits unchanged. With eight slots the adjustment requires at least 25 queued arrivals. None of the independent runs reached that backlog.

## Two fresh mixed runs after the change

| Concurrent | Correct / planned | Median completion P95 ms | Worst P95 ms | Batches within 2 s |
|---|---:|---:|---:|---:|
| 25 | 300 / 300 | 859.8 | 1516.7 | 12 / 12 |
| 50 | 600 / 600 | 1727.7 | 2898.6 | 10 / 12 |
| 100 | 1200 / 1200 | 3694.7 | 4391.2 | 0 / 12 |

At 100, initial queue P95 peaked at 3186 ms and returning queue P95 reached 1256.7 ms. The observed cost is longer waits for some returning turns. No requests were rejected or skipped in either repeat. Prior runs on this host also varied, including error-free runs under the original scheduler. The measurements cannot isolate the scheduler's causal effect. Repeat controlled comparisons before deployment.

## Fairness and recovery

The following checks ran separately from the mixed counts on both post-change starts.

- In 16 bursts of 24 requests from one workspace followed by one from its peer, all 400 results were correct. Each role was the low-volume peer in each direction. The peer took 293.0–933.8 ms. Submission order does not guarantee arrival order inside the queue.
- Eight first-frame writes were held open in each run. All four roles in the other workspace completed while those readers remained stalled. The slowest peer took 432.3 ms. All eight slots were available before unblocking the readers.
- Each run cancelled eight of sixteen queued requests. All sixteen survivors across both runs completed correctly within 384.5 ms. No waiters remained.
- After two seconds idle, all eight tenant-role recovery requests finished in 334.6 and 271.4 ms. The following 25-request total bursts had P95 values of 1088.1 and 829.8 ms.
- The targeted suite passed 22 tests twice. It includes admission order, cancellation, checkout timeouts, stream timing, cross-workspace access checks, financial reconciliation and recovery. The new admission order test exercises a deep queue and the transition back to normal alternation.

The final full backend regression completed with 348 passing tests in 186.68 seconds. All disposable database servers stopped after testing.

## Follow-up proposed at the end of Phase 4.6.13

Run an interleaved comparison with the same total connection budget and controlled resources. Measure recovery and first-result latency under sustained arrivals, including skew at the deeper queue threshold. Repeat the 20-client candidate with one worker of eight slots and two workers of four. Keep the pilot limit provisional until both the arrival pattern and intended deployment configuration have been tested.
