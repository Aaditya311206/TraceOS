# Engineering benchmarks

## Privileged native host audit

On 18 December 2026, `.traceos-results/native/m10-full.CLSm6o/` completed at clean revision `36a1aa6c3023b7f5bee8b064f2e40b8743962866`. All nine stages and the launcher returned 0. `bench/audit.py` independently recalculated the numbers below from the saved run. The original report is preserved. See [validation](VALIDATION.md#final-milestone-audit) for the checksum and build checks.

### Workload impact

The i5-13420H ran Ubuntu 26.04.1, kernel 7.0.0-48-generic, balanced platform profile and powersave governor. AC was offline in all 90 trial snapshots. GCC 15.2 Release used `-O3 -DNDEBUG` and Clang 21.1.8 used `-target bpf -O2 -g`. Seed 421073 randomized each complete five-condition block. One warm-up block per workload was excluded, leaving eight pairs per contrast without exclusions. The 1.5 s LCG worker or four-worker lookup server ran on CPU 11. The independent eight-lane client on CPU 0 offered 240 requests/s with 24 folds per lookup. Other host activity and frequency varied. Keep this battery-powered run separate from the earlier AC study.

A is workload alone, B CLI procfs, C scheduler-only eBPF, D FastAPI procfs and E the same API session with production Chromium, SSE and Playwright. Procfs interval was 100 ms. Positive percentages mean loss of throughput or increased successful-request latency. Each entry is a median of within-block ratios. The ranges are conservative 95% median intervals as defined in the earlier study below. All effects use eight pairs.

| Comparison | Worker loss % [interval] | MAD | Server p50 % | Server p95 % [interval] | MAD | Server p99 % |
|---|---:|---:|---:|---:|---:|---:|
| B vs A | −0.805 [−11.714, 8.611] | 2.913 | +0.370 | +2.575 [−6.443, 12.999] | 1.515 | +0.669 |
| C vs A | −2.974 [−36.024, 10.955] | 8.257 | +4.590 | +8.823 [−8.293, 15.305] | 3.846 | +7.155 |
| D vs A | +1.631 [−22.608, 12.153] | 3.809 | −1.716 | −3.280 [−22.303, 7.507] | 7.504 | +2.036 |
| E vs A | +12.179 [0.584, 16.162] | 3.751 | −9.054 | −0.399 [−7.680, 13.110] | 5.726 | +3.866 |
| E vs D | +10.176 [−1.381, 26.577] | 5.284 | −2.748 | +1.948 [−5.040, 22.057] | 6.468 | +2.339 |

The worker ran at group medians of 5.298, 5.416, 5.606, 5.329 and 4.614 million operations/s in A–E. Negative estimates with wide intervals do not demonstrate speedups. E lost throughput relative to A in every block. The incremental E vs D interval crosses zero. The scheduler-only p99 interval was +0.694% to +23.859%, an exploratory observation among many contrasts. This does not quantify overhead for all four probes together.

Each server mode completed 2,880/2,880 measured requests. All 14,400 replies were correct with zero failures or missed slots. Throughput loss was 0% at this fixed rate. Median per-trial p95 in A–E was 0.773, 0.793, 0.828, 0.769 and 0.785 ms. A fixed rate limits what throughput alone can reveal. The held-out overload experiments below have different request counts.

### Process costs

Values are median CPU % of one logical CPU / end-of-phase PSS MiB, except where RSS is labelled. Tree snapshots bracketed the phases. The independent check matched the observed PID generations and recomputed user plus system CPU deltas. Shared pages contribute proportionally to PSS. RSS includes mappings shared with other processes. Startup, transient children between snapshots and probe work charged outside the collector are not isolated. Zero CPU indicates no median tick advance at this resolution.

| Component | Worker | Server |
|---|---:|---:|
| B CLI | 0.00 / 0.60 | 0.63 / 0.60 |
| C traceos-kernel | 0.00 / 7.57 RSS | 3.80 / 7.57 RSS |
| D API | 0.00 / 42.55 | 0.63 / 42.34 |
| D collector | 0.00 / 0.61 | 0.63 / 0.60 |
| E API | 2.87 / 45.00 | 5.59 / 45.14 |
| E collector | 0.64 / 0.60 | 0.93 / 0.60 |
| E Chromium tree | 24.01 / 263.95 | 32.88 / 264.55 |
| E Node driver | 0.95 / 122.71 | 2.79 / 123.53 |

C's privileged PSS was unavailable. The measured scheduler captures contained 280 worker and 44,132 server events, including 256 and 36,466 respectively within timed phases. The application contrasts include system-wide effects that process CPU accounting misses.

### Kernel delivery and pressure

These are fresh captures. Received records per second use the whole capture span including idle time. Drop percentage uses failed reservations divided by emitted plus failed reservations. Each burst below also had two unpaired syscall exits. All 17 pressure-suite files had matching emitted, received and persisted counts with zero state failures. Neither unpaired exits nor reservation failures are included in the received count.

| Syscall consumer / requested calls | Seconds | Delivered | Delivered/s | Ring drops / attempts | Drop % |
|---|---:|---:|---:|---:|---:|
| Normal 500 | 3.023 | 517 | 171 | 0 / 517 | 0 |
| Normal 5,000 | 3.052 | 5,017 | 1,644 | 0 / 5,017 | 0 |
| Normal 15,000 | 3.044 | 15,017 | 4,934 | 0 / 15,017 | 0 |
| Slow 500 | 3.030 | 517 | 171 | 0 / 517 | 0 |
| Slow 5,000 | 3.057 | 5,017 | 1,641 | 0 / 5,017 | 0 |
| Slow 30,000 | 3.032 | 19,647 | 6,480 | 10,370 / 30,017 | 34.55 |
| Stalled 30,000 | 3.029 | 19,001 | 6,272 | 11,015 / 30,016 | 36.70 |
| Stalled 120,000 | 3.031 | 18,978 | 6,262 | 101,038 / 120,016 | 84.19 |

The normal ramp reached 4,934 records/s without ring drops. Additional syscalls arise from workload execution. No ramp case had zero unpaired exits. A separate 8.029 s ring-pressure test dropped 101,055/120,016. Neither test measures maximum sustainable capacity. Slow draining paused 5 ms per 16 KiB. The stalled case waited for workload exit before draining.

Standalone scheduler, TCP and direct block tests delivered 63, 513 and 384 events respectively with no reported losses. Direct block included 128 issued requests, 128 completed requests and 128 original-bio completions, with 320 linked clones and 64 crypt buffers. Nearest-rank p95 was **157,415 ns** for request service and **215,444 ns** for original submission through completion. These intervals can overlap. See `stress.json`, `stress.log` and `pressure/` for excluded controls, hook IDs, release checks and per-source counters.

### Offline analysis and dashboard

Each cell below gives wall seconds / peak KiB from the individual GNU time records. The inputs are archived M7.1 captures. Kernel records/s divides raw kernel count by aggregate wall time including procfs processing. Detection and diagnosis consume aggregate data. Comparison reads two complete cohorts and their sidecars. Single invocations include startup and do not establish sustained ingestion capacity.

| Input bytes | Kernel events | Aggregate | Events/s | Detect | Diagnose | Compare |
|---:|---:|---:|---:|---:|---:|---:|
| 1,861,297 | 7,791 | 0.31 / 28,900 | 25,132 | 0.09 / 17,828 | 0.10 / 22,504 | 0.25 / 24,252 |
| 14,755,202 | 63,437 | 1.94 / 79,912 | 32,699 | 0.07 / 17,988 | 0.08 / 22,908 | 0.22 / 24,544 |
| 22,041,450 | 94,531 | 2.49 / 111,196 | 37,964 | 0.15 / 17,924 | 0.13 / 22,952 | 0.21 / 24,712 |

All three accepted-count maps matched the original events. The full run also checked normalized event identity and ordering. The comparator inputs represented 97,004, 326,620 and 445,846 underlying events. See `{small,medium,large}/timing.json` and the corresponding `.time` files.

Chrome 159 observed its first process sample at 288.5 ms and the first visible chart draw at 687.5 ms from navigation with collection already underway. A forced closed-connection error resumed delivery at cursor 24,819 after 1,006 ms. The 63.33 s observation received 1,289 contiguous records, including 643 process samples. Zero gaps or duplicates were observed through that cursor sequence. The final file contained 11 more records after the received prefix. The page stopped before the session was stopped, so end-to-end delivery through shutdown remains unverified.

**Memory correction.** The original summary omitted the final snapshot, reporting 338.09 MiB peak PSS. Across 119 snapshots, PSS rose from 252.40 MiB to a final and maximum 339.17 MiB. The last two snapshots retained the same PIDs. Growth over one minute warrants a longer session with heap and cache measurements. The saved report remains unchanged.

The imported historical disk timeline showed 5,000 of 94,531 events. The recorded navigation-to-preview duration was 901.9 ms, through two animation frames after the first timeline draw. This single recorded duration has no independent start/end trace. The downloaded SHA-256 matched all 21,891,040 original bytes. The audit also compared the stored import byte for byte.

### Diagnostic and demonstration outcomes

See [the phase audit](VALIDATION.md#final-milestone-audit) for separate M7.1 and held-out scores. The lower matrix completed 7,440/7,440 measured requests. The higher matrix completed 12,140/13,680 with 500 missed slots in lock and 1,040 in scheduling, no wrong replies and no failed attempts.

The separate `demo.5zofUN/experiment` lock comparison measured 239.64 to 156.19 requests/s (−34.82%) and 7.12 to 61.34 ms p95. The treatment missed 320/960 slots. Two pairs support a descriptive comparison only. All four original window verdicts were inconclusive. A separate offline replay of those same cases qualified 2 TP and 2 TN. Neither score contributes to the held-out estimates.

Earlier sections below are historical measurements. Pending notes refer to those checkpoints.

## WSL2 CPU contention experiment

The verified batch in `.traceos-results/m6.WUtNyO/benchmark/` ran one warm-up per condition and eight randomized paired blocks. Each fresh worker performed the same arithmetic workload on CPU 11. The contended treatment added three competitors on that CPU. The worker timed its own approximately 2.8-second phase and counted completed operations. Both variants ran under the same scheduler instrumentation.

| Application measurement | Healthy | Contended |
| --- | ---: | ---: |
| Measured executions | 8 | 8 |
| Median throughput, operations/s | 15,185,556.22 | 3,826,121.80 |
| Median absolute deviation, operations/s | 190,689.76 | 108,413.74 |
| Range, operations/s | 13,975,487.56 to 15,659,937.09 | 3,544,317.22 to 3,952,704.33 |

The difference of group medians was -11,359,434.42 operations/s (-74.8042%). All eight non-tied paired differences favored the healthy condition. The two-sided exact paired sign test gave p = 0.0078125. The median within-pair change was -11,372,661.20 operations/s, with a conservative 95% median-change interval of -11,852,512.87 to -10,027,474.97 operations/s. The archived diagnostic comparison had eight scheduling-delay witnesses. The measured scheduler captures reported zero ring drops.

Artifacts include `order.json`, `healthy.json`, `contended.json`, per-run kernel captures and application measurements, and `comparison.json`. The benchmark demonstrates a workload regression under controlled CPU competition in this guest. Measuring profiler overhead would require equivalent executions with profiling disabled and enabled.

## Controlled TCP server studies

The Milestone 7 verifier records the results of each server experiment under `.traceos-results/m7.*/experiment/`. Client throughput, request latency, failures and missed slots come from actual requests. See [the demo guide](docs/DEMO.md) for workload scope and repeatable commands. The original verifier and publisher exited 0. The following are medians of three measured runs per condition in m7.vFS4Qo, with 240 offered requests/s per execution.

| Study | Corrected ops/s | Inefficient ops/s | Corrected p95 (ms) | Inefficient p95 (ms) |
|---|---:|---:|---:|---:|
| CPU | 240.00 | 240.00 | 0.398 | 1.184 |
| Lock | 239.73 | 160.95 | 6.390 | 68.163 |
| Syscall | 240.00 | 240.00 | 0.237 | 0.264 |
| Disk | 240.00 | 240.00 | 0.235 | 2.942 |
| Scheduling | 240.00 | 1.56 | 0.501 | unavailable |
| Network/peer delay | 240.00 | 239.66 | 0.230 | 7.006 |

The lock treatment missed 452 slots and completed all 988 attempts. The severe scheduling treatment missed 1,380, failed 48 and completed 12 of 60 attempts. Successful-client p95 requires 30 samples per run. Missed slots have no observed request latency. The fixed offered rate can mask a change in service capacity.

The M7.1 design retains the severe load and adds moderate load at 120 offered requests/s, two workers and reduced voluntary yield frequency. It records client affinity independently of server affinity, and distinguishes client deadline failures from other failures. Phase-level observations and peer pacing have separate output. Fresh measured results will be in the m71 run's standard and moderate directories. [Reliability audit](docs/RELIABILITY.md)

## Native Ubuntu throughput and block measurements, 17 December 2026

Host run `.traceos-results/native/m71.6o8kL1/` on 7.0.0-48-generic returned 0. The CPU experiment ran one warm-up per side and eight paired measured blocks under scheduler instrumentation. Recomputing completed operations divided by elapsed monotonic time for each measured application file gave group medians of **5,372,363.92 operations/s** healthy and **1,353,034.73 operations/s** with three competitors. The difference was −4,019,329.19 operations/s (−74.8149%). All eight pairs favored healthy. The two-sided exact sign test gave p = 0.0078125. Median paired change was −4,086,507.11 operations/s with a conservative 95% interval of [−4,414,831.43, −3,942,040.42]. Eight runs contributed scheduling witnesses. These numbers measure application throughput under contention on this host.

| Native O_DIRECT capture | Request completions | Request issue-to-completion p95 | Original bios | Original submit-to-completion p95 |
|---|---:|---:|---:|---:|
| Focused m2-block.O5dGqt | 128 | 208,897 ns | 128 | 318,541 ns |
| Full m71.6o8kL1 | 128 | 227,404 ns | 128 | 276,008 ns |

Nearest-rank p95 uses the raw durations in each block-direct.ndjson. Both captures have 64 successful reads and 64 successful writes per metric. The original-bio interval spans the logical stack on the LVM/dm-crypt path. Request service begins at lower request issue. The two measurements can overlap.

The 60-case diagnostic evaluation concerns a different set of server experiments. See VALIDATION.md for the as-run and replay confusion counts, eligibility limits and workload-specific evidence.

### Diagnostic evaluation provenance

The most recent available independent native benchmark remains `m71.6o8kL1`. Its 60-case diagnostic matrix qualified 16 cases, left 44 inconclusive and yielded 50% correctness among the qualified cases. Precision was undefined and recall was 0%. Reanalysis of those same raw captures with offline ordering qualified 50 cases, left 10 inconclusive and yielded 72% qualified correctness, 100% precision and 44% recall. The replay added no new native executions. An independent post-fix matrix was unavailable at this checkpoint. See VALIDATION.md for the per-scenario sensitivity limits and separate peer-pacing endpoint.

### Independent post-ordering-fix Ubuntu run

In `.traceos-results/native/m71.ZbzxVT/`, the native host verifier completed both experiment matrices and returned 0. Its benchmark healthy and contended group medians were 4,800,499.50 and 1,126,985.11 operations/s, a change of −76.5235866%. All eight paired differences favored healthy. The two-sided exact sign test returned p = 0.0078125. The median paired change was −3,588,343.37 operations/s and its reported 95% interval was [−4,402,035.91, −3,001,571.62]. Eight runs supplied scheduler witnesses.

The fresh diagnostic trial counts matched the corrected replay even though the host performed new executions. The post-fix host produced 11 TP, 25 TN, 0 FP, 14 FN and 10 inconclusive results across both matrices. This measures diagnostic sensitivity under the recorded scenarios on one host. The runs do not measure profiler overhead or generalize to other workloads.

## M10 native Ubuntu profiling cost

Run `.traceos-results/native/m10-full.tXE5XO/` on 17 December 2026 used the unmodified TraceOS application at `eb635f480b025457f6c50fb12b8aaf23b57af52f` plus the new benchmark drivers. The manifest records the dirty state. `sha256.json` pins the source, measurement drivers, binaries and bundled JavaScript at launch. `replay-code.json` pins the later offline driver, which also checks the entire normalized event multiset and counts all comparison inputs. The harness was run in stages during development. The same stages are available via `bash scripts/benchmark.sh full`. All results below belong to this unprivileged run unless labelled archived. The historical 76.52% CPU regression is excluded from overhead calculations.

The i5-13420H ran kernel 7.0.0-48-generic with CPUs 0–11 available, AC online, balanced platform profile and powersave governor at start. GCC 15.2 used Release, C++20, `-O3 -DNDEBUG`. Clang 21 used `-target bpf -O2 -g`. See compile_commands.json, manifest.json, per-trial power and load observations, application.json, trees.json and trial.json. Dynamic frequency and other host activity were uncontrolled.

* Seed 421073 randomized each complete block. One warm-up block per workload was excluded. Eight measured blocks per workload ran one fresh process per available mode. Each phase ran for 1.5 seconds on CPU 11 after readiness and 350 ms settling. Browser startup preceded the E settling interval. Service readiness times therefore differed. No other benchmark workload ran concurrently.
* A ran the workload alone. B added the CLI at 100 ms. C selects only scheduler eBPF and needs the separate privileged run. D added a FastAPI session with the same procfs settings. E added the production React page in headless Chromium, visible at 1600×1100, with SSE and canvas redraws. D and E used one unprivileged loopback Uvicorn instance per trial, also serving the static production bundle. E includes browser automation and observation costs.
* The existing uncapped LCG worker timed its own 256-operation batches. The harness independently checked its final checksum. The corrected lookup server used four workers and 24 folds. The existing loopback client on CPU 0 offered 240 slots/s across eight lanes, checked replies and recorded end-to-end successful latencies. Per-run quantiles use nearest rank with at least 30 completions. Failed and missed requests have no assigned latency.

### Signed workload impact

Each row uses eight within-block ratios. Throughput loss is 100 × (reference − measured) / reference. Latency increase reverses the numerator. Negative values indicate an observed improvement. Missing or zero references have no ratio. The median absolute deviation (MAD) and conservative two-sided 95% interval are in percentage points. The interval uses binomial order statistics for independent, exchangeable block effects. At n=8 it spans the sample minimum to maximum (99.22% coverage for continuous independent observations). Host drift can violate independence. These descriptive comparisons have no multiple-testing adjustment.

| Measured vs reference | Worker loss % (MAD) | Interval | Server p50 increase % | p95 increase % (MAD) | p95 interval | p99 increase % |
|---|---:|---:|---:|---:|---:|---:|
| B vs A | +0.035 (1.429) | −7.326 to +3.554 | +0.826 | +9.103 (1.941) | −8.909 to +54.701 | +35.477 |
| C vs A | pending | — | — | — | — | — |
| D vs A | −1.498 (2.327) | −6.587 to +9.213 | −0.196 | +3.847 (9.956) | −20.373 to +28.166 | −15.135 |
| E vs A | −0.830 (1.661) | −5.681 to +8.930 | −0.196 | +19.239 (8.627) | +10.545 to +67.641 | +18.511 |
| E vs D | +0.824 (1.134) | −10.532 to +4.601 | +2.917 | +23.294 (23.382) | −13.749 to +72.777 | +19.761 |

Worker medians for A/B/D/E were 7.479/7.525/7.549/7.479 million operations/s. Ratios of these medians can differ from paired effects. Each server mode completed 2,880/2,880 requests, with no failed requests, wrong replies or missed slots. Server throughput loss was 0% in every pair at this offered rate. Median per-run p95 was 0.323/0.343/0.375/0.467 ms. The E vs A p95 increase occurred in all eight blocks. The incremental E vs D estimate is noisy and crosses zero. Fixed-rate throughput tells little about maximum service capacity. See REPORT.md for all tails and intervals and summary.json for individual pairs. No measured trials were excluded.

### User-space footprint

Median CPU percentage of one logical CPU and end-of-phase proportional set size (MiB) follow. The harness samples descendants before and after the application phase, measuring user plus system CPU deltas for matched PID generations divided by elapsed observation time. PSS divides shared pages among mappings. Summed RSS in the raw files double-counts sharing. PID churn between snapshots, tick resolution, setup and shutdown outside the phase, and kernel probe costs outside these processes limit attribution. A measured 0.00% can mean no tick advanced. Unavailable measurements remain null.

| Process | Worker CPU / MiB | Server CPU / MiB |
|---|---:|---:|
| B CLI | 0.00 / 0.62 | 0.64 / 0.61 |
| D API | 0.00 / 42.24 | 0.64 / 42.39 |
| D collector child | 0.00 / 0.62 | 0.64 / 0.61 |
| E API | 1.97 / 44.68 | 5.64 / 45.20 |
| E collector child | 0.00 / 0.61 | 0.63 / 0.61 |
| E Chromium tree | 13.77 / 255.22 | 28.49 / 255.87 |
| E Node driver | 0.66 / 124.56 | 2.20 / 124.57 |

### Production dashboard and stream

Chrome 159.0.8154.107 ran the Vite production bundle on loopback. The 63.08 s observation received its first real procfs process sample 154.6 ms after navigation start and began visible chart drawing at 530.2 ms. The session was already collecting when navigation began. Closing the real EventSource and dispatching the closed-connection error to the app triggered a new connection at byte cursor 19,351. Time to the next process sample was 1,006.1 ms. The 1,273 telemetry record offsets matched the stored NDJSON prefix exactly, with 635 process samples, zero missing records and zero duplicates. The check stops at the last displayed stream receipt. It excludes records generated during subsequent shutdown. This exercises explicit client reconnect, not a physical network outage.

Across 120 roughly half-second snapshots Chromium tree PSS rose from 242.64 MiB to 324.82 MiB, peaking at 328.49 MiB. A minute of growth does not establish a leak or steady state. See dashboard/memory.json, resume.json, sse.json and resume.json.png. In a separate page, historical native standard disk r003 was loaded by seeding its matching procfs record in an isolated store and using the real kernel import endpoint. Navigation through two animation frames following a visible preview and timeline draw took 690.2 ms, excluding upload and browser launch. The page showed 5,000 of 94,531 matching events. The 21,891,040-byte download matched the source SHA-256 in dashboard.json.

### Real-capture CLI measurements

Each cell is wall seconds / peak RSS KiB for one fresh CLI invocation, including interpreter startup, measured with GNU time. These are individual observations on locally cached files. Aggregation consumed both raw inputs. Detection and diagnosis read the resulting aggregate and CPU context independently. Diagnosis also performs detection internally. The comparator reads both complete cohort manifests, aggregate windows, contexts and application sidecars, including warm-ups during parsing. Inference excludes warm-ups. Comparison event counts describe the input windows' underlying kernel observations. Do not add stage times as independent pipeline costs.

| Standard trial | Kernel events | Aggregate | Detect | Diagnose | Compare (study) |
|---|---:|---:|---:|---:|---:|
| Lock r003 | 7,791 | 0.17 / 28,700 | 0.06 / 17,392 | 0.07 / 22,536 | 0.15 / 24,276 |
| Syscall r002 | 63,437 | 1.12 / 79,528 | 0.05 / 17,776 | 0.06 / 22,456 | 0.14 / 24,224 |
| Disk r003 | 94,531 | 1.54 / 111,048 | 0.04 / 18,060 | 0.06 / 22,660 | 0.14 / 24,304 |

Raw input bytes were 1,861,297 / 14,755,202 / 22,041,450. Comparison studies represented 97,004 / 326,620 / 445,846 events. See small, medium and large timing.json files for every command, input path, byte count and timing. Per-family aggregate acceptance matched the raw files. The additional normalized-event hash multiset and monotonic order checks ran outside timing.

### Kernel loss and outstanding stress

The following are **archived** observations from m71.ZbzxVT, rechecked in archive-loss.json and the three raw.json inventories. Duration runs from kernel metadata start through end, including attachment and idle time. Events/s is observed records divided by this duration. The drop fraction is ring reservation failures divided by emitted plus ring drops. State failures and unpaired exits have separate counters and may occur without a reservation attempt. Emitted minus received checks delivery, received minus file records checks persistence. Neither SSE offsets nor offline ordering errors enter these counters.

* The archived deliberately stalled consumer emitted and delivered 19,016 syscall events over 8.04 s. It dropped 101,002/120,018 reservation attempts (84.16%), with two unpaired exits and no state failures. The unstalled selected syscall test delivered 468/468 with zero drops and three unpaired exits.
* Among the inspected captures the largest observed family rates with no drops, unpaired exits, state failures or delivery gaps were 6,836.88 scheduler, 5,471.15 block and 154.03 TCP records/s in standard disk r003. Block records include issues, request completions and original-bio completions. The 8,185.04 syscall records/s in standard syscall r002 had no drops but five unpaired exits. None of these measurements establishes maximum capacity.
* Fresh scheduler cost and collector pressure remain pending. Host mode drives bounded getppid bursts of 500/5,000/15,000 normally, 500/5,000/30,000 with 5 ms pauses per 16 KiB read, then 30,000/120,000 with draining withheld until the workload exits. It checks a concurrent excluded process, exact program ID release, delivery and saved counters. Existing live tests add the separate scheduler, syscall, TCP, direct block and mixed-family cases. These are burst sizes, not configured steady-state rates.

### Reproduction and limits

Run `bash scripts/benchmark.sh smoke` or `bash scripts/benchmark.sh full`, and add `--host` for the privileged hook checks. Run one benchmark at a time, with at least 6 GiB free. The launcher uses an exclusive lock, a two-job build, sequential bounded stages, per-trial free-space checks, a 4 GiB pre-stage evidence guard and 1,200 MiB capture budgets per held-out matrix. Process lifetimes, session sizes, pressure bursts and client concurrency are bounded. The harness creates unique ignored directories and stops its own services. The host demo prints a separate path in demo.log. Unprivileged full mode took about four minutes on this machine. Allow more time for host collection and interactive sudo renewal. Recheck saved results with `python3 -B bench/verify.py .traceos-results/native/m10-full.tXE5XO`. This regenerates the derived report and summary while preserving raw observations.

### Claims supported by local evidence

Paths are relative to `.traceos-results/native/`.

| Defensible claim | Evidence |
|---|---|
| Implemented process-attributed native kernel profiling including LVM/dm-crypt lineage | m2-block.O5dGqt/block-direct.ndjson and validation.log |
| Evaluated phase diagnoses with explicit abstentions and 44% qualified recall | m71.ZbzxVT/fresh-outcomes.json and m10-full.tXE5XO/reference.json |
| Built a resumable React profiler and checked a 94,531-event kernel export | m10-full.tXE5XO/dashboard.json and dashboard/resume.json |
| Measured profiler impact in eight randomized blocks per workload | m10-full.tXE5XO/manifest.json, summary.json and verified.json |
| Verified offline ordering and measured CLI costs across three input sizes | m10-full.tXE5XO/{small,medium,large}/accepted.json and timing.json |
