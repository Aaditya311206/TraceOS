# Validation

## Final milestone audit

**18 December 2026.** All ten milestones have working implementations. The review uses the ten milestones in the project brief, the available M9 and M10 requirements, the API and collector contracts, and the recorded acceptance tests. No separate original specification file was found in the checkout. This is a milestone-level assessment, not certification against unavailable criteria.

| Milestone | Evidence and result | Boundary |
|---|---|---|
| 1. CLI profiler | Native parsing, reporting and workload tests pass. Unprivileged demo works from clean sources. | Short-lived threads can escape sampling. RSS is sampled. |
| 2. eBPF | Scheduler, syscall, block and TCP ran on the host. Filtering, signal cleanup and program release checks passed. | BTF, compatible hooks, privilege and supported submission lineage required. No packet-level attribution. |
| 3. Aggregation | Three raw-to-aggregate count checks and offline ordering verification pass. 72 fresh study headers have offline ordering. | Bounded offline sorting uses memory proportional to buffered events. Late streaming events can be rejected. |
| 4. Bottleneck detection | Detector tests pass. Time and coverage gates applied unchanged across six scenarios. | A missed threshold can hide real application impact. |
| 5. Root-cause ranking | Evidence graphs, witness selection and phase diagnoses reproduced. | Evidence for a mechanism cannot establish unique causality. See misses below. |
| 6. Regression | Repeated paired comparison and unit tests pass. M7.1 CPU regression remains separate from M10 overhead. | Two-pair studies are descriptive. Matched settings and independent outcomes are needed for inference. |
| 7. Controlled demos and 7.1 refinement | Both held-out matrices ran. Independent lock demonstration completed. Offline ordering and phase replay confirmed. | Incomplete sensitivity, unknown transport truth and four demo abstentions remain visible. |
| 8. FastAPI | Both localhost integration tests passed, covering sessions, SSE, history, comparison, archive import and export. | Local single-user trust boundary. Kernel collection is external. The archive routes do not expose M10 lower/higher reports. |
| 9. React dashboard | Ten views, TypeScript and four tests, prior two Playwright workflows, fresh production Chromium stream and import checks. | Process sorting is page-local. Kernel preview is capped at 5,000. Live charts are procfs. Long-session memory remains open. UI unchanged in this audit. |
| 10. Benchmarks | All nine host stages and launcher exited 0. All five modes, two workloads, pressure, analysis, browser and holdout evidence checked. | Single machine, short phases, battery operation, historical input dependencies and incomplete kernel-cost accounting. |

### Audit trail

Run `.traceos-results/native/m10-full.CLSm6o`, clean revision `36a1aa6`. Before editing, all 131 recorded SHA-256 digests matched available files. These hashes cover recorded source and build inputs and outputs. They do not authenticate the entire evidence tree. The independent reader checks the report digest, all stage statuses, unique schedule slots, raw application ratios, nearest ranks, CPU/PSS trees, stress counters, dashboard cursor prefix, analysis timings and phase assignments. It imports no TraceOS scoring or report code. It uses the recorded evidence limitations when reconstructing labels. An additional pass reran the existing phase extractor and scorer on saved telemetry. Both lower and higher reliability files matched byte for byte.

```bash
python3 -B bench/audit.py .traceos-results/native/m10-full.CLSm6o --study-captures
python3 -B tests/test_bench.py -v
```

The audit prints JSON and leaves the host run untouched. It expects a complete native archive in the original location, a clean measured revision and the recorded successful schedule. For runs with exclusions or partial trees inspect the per-trial evidence directly. Reproducing the cross-check requires the archived M7.1 inputs.

Audit files are in `.traceos-results/native/m10-audit.fMvrZ5/`. See `final-audit.json`, `hash-check.json`, `{lower,higher}-analysis/` and `demo-phase/`. The full benchmark was not repeated.

- Native Release and separate Debug ASan/UBSan each passed 10/10 CTest suites. API passed 2/2 with saved native evidence. TypeScript and four frontend unit tests passed. The host already ran the production build. See release.log, sanitize.log, backend.log and web.log.
- The host build warned that `/sys/kernel/btf/vmlinux` had a future mtime. A fresh isolated Release build repeated the clock-skew warning and passed 10/10 tests. Five native executables matched the measured hashes. The four eBPF objects had identical executable sections. Debug data differed, as did scheduler and syscall BTF. The original objects are the ones exercised on the host. No system clock changes were made. See rebuild.log, rebuild-hashes.log and bpf-compare.log.
- A source-only export without saved results passed the standalone interview script and 10/10 default-build tests. The interview script also passed with the real host archive. See clean-source.log and interview.log.
- The browser peak calculation previously discarded the last snapshot. Including every observed complete PSS sum corrected the host peak from 338.09 to 339.17 MiB. All six benchmark tests pass, including the last-sample regression. A focused Chromium run verified the corrected peak across 11 snapshots, 159 stream records and a full timeline export. See bench-final.log and dashboard-recheck/. Original measurements, including the smoke report, were preserved.

### Raw held-out event reconciliation

The optional `--study-captures` scan reconciled 72 files, including 24 warm-ups. File, emitted, received and aggregate counts matched across 734,921 scheduler, 614,012 syscall, 190,080 block and 90,581 TCP records (1,629,594 total). All four families were active. There were no recorded ring drops or state failures. The 287 unpaired syscall exits preceded the timed phases. These counters cannot establish completeness for operations outside the supported hooks. See `study-capture-counts.json` and `final-audit.json`. Stress and profiling overhead files have their own denominators.

### Independent phase results

| Population | TP | TN | FP | FN | Inconclusive | Coverage | Precision | Qualified recall | Qualified correctness |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| M7.1 native `m71.ZbzxVT` | 11 | 25 | 0 | 14 | 10 | 50/60 (83.33%) | 11/11 | 11/25 (44%) | 36/50 (72%) |
| M10 lower, 155/s | 4 | 10 | 0 | 6 | 4 | 20/24 (83.33%) | 4/4 | 4/10 (40%) | 14/20 (70%) |
| M10 higher, 285/s | 6 | 10 | 0 | 2 | 6 | 18/24 (75%) | 6/6 | 6/8 (75%) | 16/18 (88.89%) |
| M10 held-out only | 10 | 20 | 0 | 8 | 10 | 38/48 (79.17%) | 10/10 | 10/18 (55.56%) | 30/38 (78.95%) |

The two populations use different load, worker and yielding parameters. Precision was 100% on few predictions. Higher qualified recall coincided with lower coverage. These results do not establish an engine improvement. The earlier corrected replay is another analysis of prior trials, excluded from both rows. No scoring or detector thresholds changed.

For M10, each entry below lists TP / TN / FP / FN / inconclusive. Each design had two measured pairs per scenario.

| Scenario | Lower | Higher | Evidence |
|---|---|---|---|
| CPU | 2/2/0/0/0 | 2/2/0/0/0 | Both intervention and control labels matched. |
| Lock | 0/2/0/2/0 | 2/2/0/0/0 | Lower p95 7.01 and 8.29 ms vs 7.54 ms reference, below +20%. Maximum per-thread futex burden about 1.1%, below 15%. Higher treatment missed 250 slots per run. |
| Syscall | 0/2/0/2/0 | 0/2/0/0/2 | Lower getpid 29,760 calls in 19.47–21.09 ms. Higher 54,720 in 36.30–39.62 ms. Neither met 200 ms over two seconds. Higher rankings remained tentative despite zero ring drops and four pre-phase unpaired exits each. |
| Disk | 0/2/0/2/0 | 0/2/0/2/0 | 7,440 or 13,680 nested requests per treatment. Service covered about 22.6–26.5% of file-call time, below the required majority. |
| Scheduling | 2/2/0/0/0 | 2/2/0/0/0 | Both loads qualified. Higher runs missed 1,040 slots across the study. |
| Transport | 0/0/0/0/4 | 0/0/0/0/4 | Application peer pacing supplies no independent path-impairment label. |

Higher syscall recall is undefined because no positive treatments qualified. Transport precision, recall and correctness are undefined. Scored separately, peer pacing yielded 4 TP and 4 TN. The held-out **window** scorer returned 4 TP, 8 TN, 0 FP, 4 FN and 32 inconclusive. A supported phase witness and the original single window have different evidence scopes. An intervention alone does not prove it slowed the application.

The lock demo at `.traceos-results/demo.5zofUN/experiment` had four inconclusive original window verdicts. Each measured capture had five unpaired syscall exits and no ring or state loss. The separate phase replay verified that all five preceded each measured phase and found 2 TP and 2 TN. It used the same underlying executions. See [the measured application changes](BENCHMARKS.md#diagnostic-and-demonstration-outcomes).

### Publication assessment

The source is suitable for a local portfolio demonstration. A clean checkout cannot reproduce the complete published numbers without the excluded native archives. Before a public release, provide a sanitized fixture or a configurable archive-generation path, decide licensing, review machine-specific paths and historical text encoding, and review CI artifact retention. Current CI includes CLI and API jobs and uploads a results directory from CLI jobs. It does not cover privileged eBPF or full browser validation. Git status and ignore checks are local checks, not a hosted CI result or an exhaustive secret review. No remote publication was performed.

The entries below remain chronological evidence, including failures and earlier pending items.

## Milestone 1 — verified on Ubuntu WSL2

| Batch | Build | procfs_parsing | report_unit | linux_workload | Exit |
| --- | --- | --- | --- | --- | --- |
| Normal | Passed | Passed | Passed | Passed | 0 |
| ASan and UBSan | Passed | Passed | Passed | Passed | 0 |

Actual logs are under `.traceos-results/m1-normal.X2ZtG2/` and `.traceos-results/m1-sanitize.p0UTDv/`.

## Milestone 2 — scheduler and syscall core verified on Ubuntu WSL2

The `.traceos-results/m2.6xpvDR/validation.log` transcript and `exit-status.txt` confirm BPF compilation, all three regression tests passing, the live hook checks, and exit 0. The publisher also exited 0. Raw NDJSON demonstrates the following results.

| Capture | Retained | Ring drops | State failures | Other verified evidence |
| --- | ---: | ---: | ---: | --- |
| scheduler | 64 | 0 | 0 | 19 wakeups, 20 runnable intervals, 20 on-CPU intervals, 2 migrations, 3 exits |
| syscalls-tgid | 468 | 0 | 0 | 400 controlled getppid completions, three unpaired exits |
| syscalls-tid | 233 | 0 | 0 | 200 controlled getppid completions, one unpaired exit |
| signal-cleanup | 468 | 0 | 0 | End reason signal, three unpaired exits, attached programs released |
| ring-pressure | 19,028 | 100,988 | 0 | Consumer intentionally stalled, two unpaired exits |

In each capture, emitted and received counts agree. An unpaired exit indicates missing entry state and has a separate counter. The deliberate pressure test exercises the drop counter under overload. The small controlled scheduler and syscall runs are the zero-drop observations available so far.


## Milestone 2 block/TCP extension — WSL2 run exited 1

Actual evidence is in `.traceos-results/m2-io.4teio2/`. All four BPF objects compiled, and all three procfs regression tests passed. The publisher and verifier exited 1 because the block-only capture was empty.

| Capture | Scheduler | Syscalls | Block | TCP | Total retained | Ring drops |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Standalone TCP loopback | — | — | — | 513 | 513 | 0 |
| Representative guest I/O | 4 | 150 | 0 | 0 | 154 | 0 |
| Representative loopback | 871 | 1,164 | 0 | 513 | 2,548 | 0 |

Every family reported its emitted count equal to its received count. TCP send/receive, positive RTT observations, exclusion of the control process and release of the attached programs passed. The representative loss observations used a continuously drained stream. The guest-I/O result measured event loss for scheduler and syscalls during the workload. It supplies no block-device loss or latency measurement.

For target 1198, the standalone block capture recorded active attachments for submit_bio (75), bio_endio (76), block_rq_issue (77) and block_rq_complete (78). It contained zero kernel events, emissions and ring drops. There was no wrong-TGID event. The original run did not log mount type, backing device or device counter deltas, so the empty capture does not establish a WSL2 kernel limitation.


## Milestone 2 — corrected block run verified

The `.traceos-results/m2-block.P7x94R/` runtime evidence confirms that all four eBPF families compiled and the block verifier and publisher exited 0. The selected and unselected workloads used aligned 4,096-byte O_DIRECT buffers on native ext4 `/dev/sdd` (8:48), whose logical block size was 512 bytes. The selected process completed 64 reads and 64 writes (262,144 bytes each). Guest device counters advanced by 128 reads and 128 writes during its measurement window. Device totals include concurrent traffic; per-request attribution uses the exact selected bio.

Six block hooks attached. The targeted capture recorded 128 matched submissions, queues, issues and completions, 256 emitted and received events, and zero identity mismatches, ring drops, map failures or unpaired exits. The standalone capture verified unselected-process exclusion and release of its program IDs. See `block-direct.ndjson`, `block-direct.device.json`, `validation.log` and `exit-status.txt`.


## Milestone 3 — verified on Ubuntu WSL2

`.traceos-results/m3.Wi8Wjg/` contains the Linux build, four passing CTest entries (procfs_parsing, aggregate_unit, report_unit, linux_workload), saved-capture checks, and an overlapping live capture. Verification and publication each exited 0. Saved procfs, scheduler (64 events), syscall (468), ring pressure (19,028), TCP (513), and block (256) inputs passed. The live aggregate confirms matching clock provenance and 100,654,239 ns of overlap. Worker TID 13450 had one procfs sample and exactly 200 getppid completions in the resulting shared identity.

## Milestone 4 - verified on Ubuntu WSL2

Inspected `.traceos-results/m4.YUUZew/validation.log`, `exit-status.txt`, the healthy and contended kernel captures, aggregates and findings, and the publisher log `TraceOS-M4/publish.GyMNrB.log`. The CLI built. All five CTest suites (procfs_parsing, detection_unit, aggregate_unit, report_unit, linux_workload) passed in 2.80 seconds. The seven saved aggregate evidence guards passed. The lowered block threshold produced one finding supported by 128 completions. The verification and publication exit statuses were both 0.

| CPU 11 workload | Competitors | Kernel events | Runnable intervals | Completed runnable time | Completed on-CPU time | Runnable p95 lower bound | Scheduler-wait findings |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Healthy, PID 13925 | 0 | 40 | 20 | 1,472,558 ns | 3,944,503,385 ns | 0.065536 ms | 0 |
| Contended, PID 13933 | 3 | 495 | 247 | 2,966,897,979 ns | 990,622,246 ns | 15.72864 ms | 1 |

The earlier portable M4 check also passed eight detector, six aggregate and four report tests. The live pair used a minimum of 12 samples, a 4 ms lower-bound p95 threshold, and a runnable-to-wall threshold of 0.18. Both scheduler captures reported zero drops, state failures and unpaired exits.

## Milestone 5 - portable and Ubuntu verification

The portable Python runner passed eleven diagnostic tests covering single and simultaneous causes, stable ordering, healthy and contradictory evidence, partial or incompatible clocks, PID/TID generations, resource limits, independently bound application latency, retransmit deltas and family-specific event loss. All eight existing detector tests, six aggregation tests and four report tests passed in the same portable runner (29 tests total).

Seven actual M3 aggregates passed diagnostic replay. Each returned insufficient evidence under default settings, including the intentional pressure capture with its 100,988 reported drops. The M4 controlled captures produced identical diagnostic records through raw and aggregate input. The healthy capture returned insufficient evidence. The contended capture ranked scheduling delay first with 247 intervals, a 15.72864 ms p95 lower bound and no application throughput measurement. The controlled experiment establishes the number of competitors separately from the telemetry available to the diagnostic engine.

The published Ubuntu run in `.traceos-results/m5.JCIVQ6/` passed six CTest suites in 2.70 seconds. Both the verifier and publisher returned 0. The saved checks, scheduler and syscall probe regressions, SIGTERM release, and live procfs/eBPF clock and worker-TID correlation passed.

| Live M5 capture | Actual evidence |
| --- | --- |
| Direct block I/O | 128 matched completions on ext4, 256 emitted and received |
| TCP loopback | 513 emitted and received |
| Representative guest I/O | 821 events, zero ring drops, one unpaired syscall exit |
| Representative loopback | 2,452 events, zero ring drops, two unpaired syscall exits |
| Intentional pressure | 101,002 drops and 19,015 received under forced consumer stall |
| Healthy worker on CPU 11 | 40 events, 1,326,030 ns runnable, no ranked cause |
| Contended worker on CPU 11 | 493 events, 2,963,104,304 ns runnable, scheduling delay ranked first |

Recounted the kernel records and compared both raw-path diagnostic files with their aggregate-path counterparts byte for byte. The M5 workers did not record independent application performance.

## Milestone 6 - verified on Ubuntu WSL2

The signed-in Ubuntu run is recorded under `.traceos-results/m6.WUtNyO/`. Its build and all seven CTest suites passed. Both verifier and publisher exited 0.

The staged tree passed 39 portable unit tests: ten comparison tests, eleven diagnosis tests, eight detection tests, six aggregation tests and four report tests. The legacy procfs comparison produced identical JSON on the saved Linux workload. A disposable publication check applied all 13 files, applied zero files on retry, and preserved a conflicting local edit. Both shell entry points passed syntax checks.

Replayed the actual M4 and M5 healthy/contended experiments as two measured executions per condition. Healthy runnable totals were 1,472,558 and 1,326,030 ns. Contended totals were 2,966,897,979 and 2,963,104,304 ns. The comparator recovered all four totals and the change in scheduling diagnosis. Both cohorts lacked independently measured application performance. The result was `insufficient_application_evidence` with no statistical or causal application claim.

Additional saved M5 inputs verified block p95 from 128 completions, TCP p50 from 513 observations, syscall rate from 468 completions, and degraded coverage in the deliberate pressure capture with 19,015 received events. The real procfs capture supplied CPU, peak RSS and observed thread context-switch rates.

The measured run contained one warm-up and eight measured executions per side. Recomputing throughput from each worker's completed operations and monotonic interval produced group medians of 15,185,556.22 and 3,826,121.80 operations/s. All 16 measured scheduler captures had received counts consistent with their kernel records and zero ring drops. The archived comparison reported -11,359,434.42 operations/s (-74.8042%), eight non-tied pairs, two-sided exact sign p = 0.0078125 and eight scheduling-delay witnesses. See [BENCHMARKS.md](BENCHMARKS.md).

## Milestone 7 - verified on Ubuntu WSL2

The original validation.log and exit-status.txt in .traceos-results/m7.vFS4Qo/ and the matching publication log confirm nine CTest suites passed and both commands exited 0. All six studies completed. The saved M6 comparison replay matched. The client, server, original diagnosis and assessments in experiment/study-1 through study-6 supply the per-trial evidence. There were 3 TP, 6 TN, 0 FP, 3 FN and 24 inconclusive outcomes in 36 measured trials.

## Milestone 7.1 - saved capture validation

Reprocessing the original 36 measured cases and six independent reference phases with the phase analyzer produced 6 TP, 6 TN, 0 FP, 0 FN and 24 inconclusive outcomes. All three recovered classifications were severe scheduling runs. Scorable coverage stayed 12/36. Qualified agreement changed from 9/12 to 12/12. This is development-set replay. The recorded outcome definitions, conservative loss rules and numerical evidence for each scenario are in [the reliability audit](docs/RELIABILITY.md).

Portable verification passed 51 tests, including eight focused reliability checks. The phase command's script and the batch produced identical results for the saved severe scheduling trial r002. Publication into a disposable project updated 18 files, a second pass updated zero, and a conflicting existing edit was preserved.

Fresh Linux compilation, all ten CTest suites, collector regressions, the repeated CPU benchmark and two fresh workload matrices are driven by scripts/verify-m71.sh through the M71 publisher. Their runtime status is pending. The fresh batch preserves both reports, enforces request accounting and a minimum completed sample count for moderate scheduling, and emits accuracy and coverage without a target score. See BENCHMARKS.md for the original application measurements.

## Native 7.1 block attribution, 17 December 2026

Host run `.traceos-results/native/m71.yGzH5x/`, build `build/m71.is6JW0/`, kernel 7.0.0-48-generic, exited 1. All ten CTest suites, scheduler and syscall target/filter/release checks passed. Standalone TCP emitted and received 513 records with zero ring drops. The block failure stopped the verifier before the fresh workload matrices.

Both the standalone and representative aligned direct-I/O captures recorded 128 selected, saved, queued and ended original bios, 192 queue observations without an origin in selected context, 64 issue observations without an origin in selected context, and zero paired issues or completions. Standalone block had six attached hooks, zero ring drops and zero state failures. Both workload processes performed 64 verified reads and 64 writes of 4,096 bytes. Device-wide counters include the control process. The live sysfs dependency chain from device 252:1 was dm-1 (LVM), dm-0 (dm-crypt), nvme0n1p7. The saved capture establishes loss of bio identity at the request boundary. It contains no clone edges from which to reconstruct request latency.

Focused repair evidence is in `.traceos-results/native/m2-block.dvtr3q/`. All four objects and the collector built. The six extension programs were enabled by the live kernel/module BTF prototype checks (`btf-hooks.log`). The focused verifier from the restricted shell stopped at sudo with exit 1. Kernel loading and the new counters require a host run. The aggregate regression test checks that an original-bio observation alone supplies no request histogram and that two observations with different endpoints retain distinct durations. Native acceptance still requires both request directions, filtering, positive successful request intervals and release. The extended test also checks original-bio sample counts and attribution when available.

The post-change native CTest retry passed 10/10 suites, including the loopback protocol test after socket access was granted. Seven aggregation unit tests passed. All six saved aggregation checks passed, including the historical block capture's 256 events. See `ctest-retry.log`, `aggregate-unit.log` and `replay.log` in the focused evidence directory.

The post-change full verifier in `.traceos-results/native/m71.K3RGX4/` passed 10/10 CTest suites, historical capture checks and M6 comparison replay. It exited 1 at sudo before privileged live testing. It produced no fresh standard or moderate study results.

### Milestone 8 backend smoke test

A temporary loopback Uvicorn server served the read-only API from the Ubuntu checkout using FastAPI 0.168.1 and Uvicorn 0.58.0. HTTP checks exercised native and historical listings, the failed host run's recorded exit 1, its artifact inventory, and exact byte equality for block-direct.ndjson, archive/reliability.json and validation.log. Unknown run and traversal inputs returned 404 and POST returned 405. The OpenAPI schema was available. The server was stopped after the checks. See `.traceos-results/native/m2-block.dvtr3q/m8-http.log`.

## Native privileged verification and diagnostic audit, 17 December 2026

The focused `m2-block.O5dGqt` and full `m71.6o8kL1` native host verifiers both returned 0. The full verifier passed all ten CTest suites and completed the two workload matrices. In the focused raw block capture, PID 20283 owned all 384 events. The capture contained 128 issues, 128 matched request completions and 128 original-bio completions. The trailer recorded 320 clone links, 64 dm-crypt buffer links and 128 completions through descendants. All 384 emitted records were received with zero ring drops, state failures or completion identity mismatches. The full run reproduced both 128-completion measurements for PID 20796. BENCHMARKS.md records their latency endpoints and the independent throughput experiment.

### Fresh classifications and saved-capture replay

| Cases | TP | TN | FP | FN | Inconclusive | Coverage | Precision | Recall | Correct among qualified |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| As-run severe | 0 | 0 | 0 | 0 | 36 | 0/36 | undefined | undefined | undefined |
| As-run moderate | 0 | 8 | 0 | 8 | 8 | 16/24 | undefined | 0% | 50% |
| As-run total | 0 | 8 | 0 | 8 | 44 | 26.67% | undefined | 0% | 50% |
| Replay severe | 9 | 15 | 0 | 6 | 6 | 30/36 | 100% | 60% | 80% |
| Replay moderate | 2 | 10 | 0 | 8 | 4 | 20/24 | 100% | 20% | 60% |
| Replay total | 11 | 25 | 0 | 14 | 10 | 83.33% | 100% | 44% | 72% |

Precision is TP/(TP+FP) and recall is TP/(TP+FN) among qualified cases. Inconclusive trials stay in the coverage denominator. Replay precision represents 11 credited positive calls. The replay uses the original trials and reference phases. Its scores are descriptive, with independent generalization still unverified.

### How the scores were produced

The window scorer chooses the matching process generation's most-overlapping eBPF window, with source count and start time as tie-breakers. It tests the exact prespecified cause. A related scheduler diagnosis alone earns no CPU-contention credit. The logged list included every ranked cause, including tentative tier zero entries. For example, severe CPU r003 ranked CPU contention and scheduling delay, with an empty supported list and a scheduler source-quality issue. This was a window false negative. The final scorer combines supported window causes with qualifying whole-phase witnesses against a held-out corrected warm-up. It abstains for missing evidence or a still-tentative expected cause. The new trial log labels the window verdict, matched cause, supported list and full ranking. Replay checks both cohort manifests against the stored randomized schedule, treatment label, trial IDs, pairs, warm-ups, expected hypothesis and application identity.

The loss of eligibility arose in aggregation. The collector drains per-family ring buffers, and file order across families can differ from monotonic event order. Reproducing the original 100 ms watermark found **186 rejected syscall records in 42 severe captures** (36 measured plus six references), and **13 in five moderate CPU captures** (four measured plus one reference). Every rejected record was present in the raw file and timestamped before the measured client phase. Source-wide rejection flags affected every required family. The syscall family also had fewer accepted records than its raw trailer. This explains why all severe controls and treatments became inconclusive.

The bounded offline mode now orders completed experiment captures by event time with stable ties and fails on overflow. The demo uses a one-million-event ceiling. Replay regenerated both the aggregate windows and their diagnoses, then ran the phase analyzer with the original thresholds. Each family's accepted count equaled its raw, emitted and received counts across all 72 captures. Ring drops and state failures totaled zero. The trailer recorded 210 unpaired exits across severe captures and 90 across moderate captures. Their latest timestamps placed them before the client phases. The audit matched boot ID, PID namespace, monotonic clock, selected TGID and process birth, and corroborated every in-phase eBPF thread generation against procfs. Across both designs the minimum shared capture lead was 316.7 ms and the minimum tail was 3.05 s.

### Remaining diagnostic limitations

* **Lock.** Both moderate treatments had zero observed in-phase futex waits, 120 completed requests/s and p95 of 6.59–6.71 ms against a 6.64 ms reference. A request arrived on average every 8.33 ms for a 6 ms critical section. The treatment assigns a mutex, but material contention was unestablished. All three severe treatments supported synchronization wait after replay.
* **Syscalls.** Each moderate treatment made 23,040 getpid calls. Their total durations were 11.03 and 15.47 ms over two seconds, below the 200 ms burden gate. Both crossed the p95 impact gate. Severe runs made 46,080 calls totaling 34.95–36.75 ms. Excess calls were directly observed in all five misses. The elapsed-cost requirement for a causal diagnosis was unmet.
* **Disk.** Both moderate treatments supplied 5,760 attributable nested requests with increased client p95. Per-worker measured service covered 23.5–27.0% of file-call time, below the required half. Severe ratios were also below 28%. Substantial file-call time fell outside the request-service interval. Logical-stack latency is separately available and cannot be added to overlapping request durations. Five treatments missed the storage diagnosis.
* **Scheduling.** Both moderate treatments completed 240 requests each, with p95 around 9.4 ms versus 1.40 ms in the reference. The largest runnable fractions were 47.09% and 46.92%, below the majority-of-phase gate. High-wait workers had dispatch p95 near 3 ms, below the window's 5 ms rule. This is a detection sensitivity limit with real application impact. All three severe treatments had maximum runnable fractions above 99.5% and qualified after replay.
* **Network.** All ten network-path cases remain inconclusive. The intervention delays the application peer and supplies no independent ground truth for transport impairment. The separate peer-pacing endpoint recovered five treated and five control cases on replay. Those outcomes are excluded from the primary counts.

Reproduction evidence is under `.traceos-results/native/m71-replay.ps7PU3/`. It includes per-trial regenerated windows and phase reports, input-audit.json, replay-outcomes.json and the source-run identifier. All ten CTest suites passed after the ordering change. An independent earlier native mixed-family capture produced a byte-identical aggregate after permuting its 2,379 events while preserving equal-timestamp order. Replaying the original WSL2 M7 archive through its saved windows reproduced 6 TP, 6 TN and 24 inconclusive. Loopback HTTP checks compared the original, replay and missing-report API responses.

## M7.1 ordering gate and M8 backend verification

The available independent native host experiment is `native/m71.6o8kL1`. It ran with the original streaming aggregation path and exited 0. The available post-fix evidence is the replay `native/m71-replay.ps7PU3`. No independent post-fix host result was present in the checkout at this checkpoint. The original native and replay coverage, precision, recall, qualified correctness and inconclusive counts are listed in the diagnostic audit above.

The aggregator now writes `kernel_event_order: offline_event_time` when operating in completed-kernel-capture mode. The M7.1 verifier requires that marker in the aggregates for measured runs and all warm-ups in both completed matrices. In a direct reaggregation of native severe CPU r003 using that mode, the original windowing accepted 3,033 of 3,035 syscall records and reported two late records. The marked aggregate accepted all 3,035 with zero late records. See `order-marker-check.ndjson` in the replay directory. The original capture timestamps, counts and detection thresholds were preserved.

The native M8 build passed 10 of 10 CTest suites. Both automated HTTP integration tests passed on Uvicorn with the compiled CLI and actual evidence. The live test covered a selected thread, SSE telemetry and resume, validation, graceful stop, target exit, filtering, pagination, exports, descriptive comparison and persistence after server restart. The second test imported matching real procfs and eBPF data from a measured native disk treatment, verified all four kernel family capability records, retrieved request and original-bio latency histograms, ran diagnosis and retrieved the 60-case historical evaluation and paired benchmark. It used the previously privileged host capture. The API itself ran unprivileged. See `m8-ctest.log` and `m8-integration-final.log` in the replay directory.

## Independent native M7.1 confirmation

Host result `.traceos-results/native/m71.ZbzxVT/` returned 0 with all ten CTest suites passing. Both matrices carried the offline event-ordering marker in measured trials and in all warm-ups. The original pre-fix host evidence and corrected replay were retained.

| Design | TP | TN | FP | FN | Inconclusive | Coverage | Precision | Qualified recall | Qualified correctness |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Standard | 9 | 15 | 0 | 6 | 6 | 30/36 | 100% | 60% | 80% |
| Moderate | 2 | 10 | 0 | 8 | 4 | 20/24 | 100% | 20% | 60% |
| Independent total | 11 | 25 | 0 | 14 | 10 | 50/60 | 100% | 44% | 72% |

Standard misses were syscall and disk treatments. Moderate misses remained in lock, syscall, disk and scheduling treatments. Transport-path cases remained inconclusive. This independently reproduced the corrected replay's classification counts. BENCHMARKS.md records the separately measured paired throughput experiment.

## M9 dashboard validation

TypeScript checking and the Vite production build passed. Four frontend unit tests checked missing values, generation-aware CPU deltas, process-vs-thread aggregation, bounded live storage and event interval semantics. Ten native CTest suites and two backend HTTP integration tests passed. The HTTP checks included a byte-identical native archived trial download, a real mixed kernel import, independent latency fields, stream cursor resume and rejected artifact paths.

Two Chromium browser tests used the real local Vite proxy and FastAPI backend. They exercised process capture, live resource graphs, SSE reconnection, reload persistence, stopping, session history, comparison, export, empty and disconnected states, the native disk timeline, diagnostic evidence graph, and archived evaluation and significance reports. Visual inspection covered dark at 1366×768 and light at 1920×1080. Build and test logs are under `.traceos-results/native/m9-dashboard/`.

The browser timelines use a bounded preview and offer raw capture downloads. Live instrumentation is procfs. Real eBPF is visualized through completed captures, with privileged collection handled by the CLI.

## M10 validation on native Ubuntu 26.04.1

The development host ran kernel 7.0.0-48-generic. Application source was at `eb635f480b025457f6c50fb12b8aaf23b57af52f`. Analysis code, thresholds, workload implementations and scoring rules were unchanged. The new harness ran outside the application. All paths below are under `.traceos-results/native/`.

| Check | Result | Location |
|---|---|---|
| Optimized native CLI, demo, eBPF objects and tests | Release 10/10 | m10-validation.XVVX01/release.log |
| Separate Debug ASan and UBSan build | 10/10 | m10-validation.XVVX01/sanitize.log |
| API integration with native disk archive | 2/2 | m10-validation.XVVX01/web.log |
| TypeScript, frontend tests and Vite build | Passed, 4/4 tests. Chart chunk warning at 596.74 kB | m10-validation.XVVX01/web.log |
| Local dashboard launcher and Chrome | Health reached 200 after readiness, 2/2 Playwright tests passed, graceful shutdown | m10-validation.XVVX01/startup.log and e2e.log |
| Benchmark tests | 5/5 | m10-validation.XVVX01/benchmark-tests.log |
| Pilot and initial smoke | Four pilot phases and 16 smoke trials | m10-pilot.3wy3ji2t and m10-smoke.9QRB7j |
| Unprivileged full study, run in stages | Exit 0, verified 72/72 including eight excluded warm-ups | m10-full.tXE5XO/verified.json and REPORT.md |
| Final `bash scripts/benchmark.sh smoke` | Exit 0, verified 16/16 | m10-smoke.sML3a5/verify.log |
| Fresh scheduler-only overhead, stress ramp, held-out phase runs and privileged lock demo | Pending, scheduler load failed with EPERM | m10-full.tXE5XO/probe.log |

The full measurements used the M9 production bundle built before adding frontend/benchmark.mjs. Rescanning that file with Tailwind in the later smoke build changed asset fingerprints. Rebuilding without the observer file in the frontend scan reproduced both measured JS SHA-256 values in m10-validation.XVVX01/production/assets. See rebuild-in-place.log. The observer runs in Playwright, outside the bundle.

Each measured worker checksum and client count was checked. All 54 profiled procfs trials, including warm-ups, had start and end markers bracketing the timed phase, one process generation and 15 in-phase process samples. The 18 browser trials each showed 6–7 visible redraw batches with in-phase samples. The verifier checked the SSE receipt offsets against each file prefix. The longer disconnect test used a separate process and session. See BENCHMARKS.md for paired uncertainty, resource accounting, the sustained stream, archive loss and analysis timings. A successful offline replay does not establish live collection capacity.

### Phase audit and prespecified holdout

m10-full.tXE5XO/reference.json recomputes all measured verdicts from m71.ZbzxVT/{standard,moderate}-analysis/reliability.json, checks assignment IDs, excludes warm-ups and exactly matches fresh-outcomes.json. All 84 aggregate headers including warm-ups recorded offline_event_time. Each cell below gives TP / TN / FP / FN / inconclusive.

| Scenario | Standard | Moderate |
|---|---|---|
| CPU | 3 / 3 / 0 / 0 / 0 | 2 / 2 / 0 / 0 / 0 |
| Lock | 3 / 3 / 0 / 0 / 0 | 0 / 2 / 0 / 2 / 0 |
| Syscall | 0 / 3 / 0 / 3 / 0 | 0 / 2 / 0 / 2 / 0 |
| Disk | 0 / 3 / 0 / 3 / 0 | 0 / 2 / 0 / 2 / 0 |
| Scheduling | 3 / 3 / 0 / 0 / 0 | 0 / 2 / 0 / 2 / 0 |
| Transport | 0 / 0 / 0 / 0 / 6 | 0 / 0 / 0 / 0 / 4 |

Phase coverage was 50/60 (83.33%), precision 11/11 (100%), qualified recall 11/25 (44%) and qualified correctness 36/50 (72%). The original window verdicts separately yielded 5 TP, 10 TN, 0 FP, 5 FN and 40 inconclusive. The ten transport assignments supply no transport impairment truth. Precision, recall and correctness are undefined there. The separate application peer-pacing endpoint yielded 5 TP and 5 TN. No tentative ranking was promoted to a positive.

In the independent post-fix archive, syscall treatments made 46,080 calls to getpid in standard runs and 23,040 in moderate runs. Their elapsed totals were 35.46–37.60 ms and 18.87–20.26 ms respectively, below the 200 ms burden threshold in two seconds. Standard disk workers spent 25.71–27.15% of file-call time in attributable request service, moderate workers 22.69–24.09%. These remain below the required majority even with 11,520 or 5,760 nested requests per treatment. Original-bio duration includes additional logical stack time and can overlap request service. Moderate lock treatments recorded no in-phase futex waits. Moderate scheduling maximum runnable fractions were 45.96% and 47.23%. An assigned intervention and application impact alone do not prove a particular causal mechanism.

The frozen host plan in manifest.json uses two independent designs, each with six scenarios, one warm-up pair then two measured pairs, three workers, eight client lanes, a two-second phase, isolated client and 200 ms settle. Lower uses 155 requests/s, yield every 32 folds and base seed 80190. Higher uses 285 requests/s, yield every four folds and base seed 93183. The existing runner increments the seed per study. The detector receives observations and CPU context. Ground truth stays in the experiment and subsequent scorer. Raw reports and new verdicts will be in a separate host run. These 48 measured cases remain unexecuted.

### Recheck

Run `python3 -B tests/test_bench.py -v` for the benchmark unit suite. Use the [M10 entry point](BENCHMARKS.md#reproduction-and-limits) for smoke, full or privileged host validation. During development the local launcher was tested with TRACEOS_API_VENV pointing at build/m8-venv, TRACEOS_CLI at build/m10-release/traceos, isolated state and loopback ports 18333/15733. The documented kernel demo requires sudo and remains part of the host command. Check its demo.log for the separate evidence directory. No system security or storage settings were changed.

## Original-bio completion on plain NVMe

The controlled direct-I/O check submits 64 reads and 64 writes of 4 KiB. A complete capture holds 128 issues, 128 request completions and 128 original-bio completions. Through LVM and dm-crypt the collector already recorded all 384. After a move to Ubuntu 24.04 with ext4 directly on NVMe, the same verifier failed. Every original-bio completion was missing, since the kernel emits `block_bio_complete` for stacked devices but not for a bio that goes straight to an NVMe queue. The collector now also completes a fully matched bio at `bio_endio`. [How both paths work](docs/KERNEL.md#stacked-devices-and-original-bio-latency)

| Storage under ext4, kernel 7.0 | Before | After |
| --- | --- | --- |
| NVMe | 256 events, verifier failed | 384 emitted and received |
| dm-crypt on NVMe | 384 emitted and received | 384 emitted and received |

All of these captures had zero ring drops, zero state failures and no event from the unselected control process. The attached program IDs were gone after each run. The NVMe row was observed on the native host with kernel 7.0.0-44 and repeated in a disposable QEMU guest with kernel 7.0.0-56 and an emulated NVMe disk. The dm-crypt row comes from the guest.

The guest also ran the rest of the privileged suite. The scheduler, syscall, SIGTERM cleanup, ring-pressure, TCP and joint procfs checks passed. In 12 further one-second captures the workload kept running after the capture ended. Emitted, received and persisted counts agreed in every one, with zero ring drops. The last held 223,463 events. Over a three-second workload the scheduler probe reported 1,985.1 ms on CPU, and the kernel's own `schedstat` counter reported 1,989.1 ms.
