# TraceOS progress

## GitHub release preparation, 19 December 2026

Checkpointed the Stitch redesign at `17e19aa` and prepared the release tree at `3bfd8f5` with the GitHub README, real dashboard screenshots, sanitized measured procfs example, CI, archive-free test runner, and a live interview demo. Removed workstation paths from the current source and documentation. Older local commits retain the original context and measured revisions. The separate local `github-release-review` branch holds a source-only snapshot for reviewing eventual publication.

The isolated clone installed fresh Python and Node dependencies. Release, ASan/UBSan and CO-RE builds each passed 10/10 CTest suites, and six benchmark unit tests passed. Two archive-free API tests and three tests with the optional native archive passed. TypeScript, four frontend tests, the production build, three archive-free Chromium workflows and two archived Chromium workflows passed. Saved comparison and diagnostic replays retained their results. The interview script passed in both CLI and dashboard modes. CI YAML and shell checks passed locally. See `.traceos-results/native/release.P8PNwW/` for the logs and [publication review](docs/RELEASE.md) for scope and limits.

Licensing is pending the owner's decision. Hosted Actions and any publication also remain pending. The remembered performance figures retain their original revisions. No full privileged benchmark was repeated for this release check.

## Stitch dashboard redesign, 19 December 2026

Implemented all ten Stitch views in the existing React application. The graphite rail, rust accents, warm light theme, compact tables, metrics and inspectors follow the supplied HTML. Existing dark preference, route hashes, selected source, capture controls and SSE remain available. Unsupported design content uses real resource, event and diagnostic data or an unavailable state. Benchmarks reads available M10 summaries and held-out verdicts through the existing allowlisted artifact routes.

The four Chromium workflows passed with real sessions and archives. A fifth test passed against a fresh FastAPI store and an empty verification root. TypeScript, four frontend unit tests, the production build, both backend HTTP integration tests, 10 native CTest suites and six benchmark unit tests passed. Desktop and narrow layouts were checked at 1366×768, 1920×1080 and 390×844. Logs and separate test stores are under `.traceos-results/native/stitch.ZEWwYK/`. A same-machine production smoke showed no SSE gaps or duplicates and a byte-identical download on both builds. See the dashboard guide for the single-run timings. The design exports and screenshots live outside the bundle. Backend contracts, collector code, benchmark definitions and prior evidence remain intact. Changes are local and unstaged.

## M10 host validation and final project audit, 18 December 2026

The native run `.traceos-results/native/m10-full.CLSm6o/` at `36a1aa6` returned 0 from measure, replay, stress, lower, higher, score, demo, report and verify. This closes the pending host checks below. The complete run was not repeated. All ten milestones are implemented within the scope of the available briefs and contracts. See [the milestone map](VALIDATION.md#final-milestone-audit) and [measurements](BENCHMARKS.md#privileged-native-host-audit).

The independent audit checked all five modes, 80 measured trials and 10 warm-ups. Scheduler-only eBPF had −2.97% paired worker loss and +8.82% server p95 change, both intervals spanning zero. API plus browser worker loss was 12.18% versus workload alone. The host ran on battery. All 14,400 paced replies verified. Normal 15,000-call stress had no ring drops, while the largest stalled burst dropped 84.19% of reservations. The 48 held-out verdicts were 10 TP, 20 TN, 0 FP, 8 FN and 10 inconclusive. Coverage was 79.17%, precision 100% among ten predictions, qualified recall 55.56% and qualified correctness 78.95%. Historical M7.1 remains separate.

The original lock demo abstained on all four measured windows. A separate saved phase replay recovered 2 TP and 2 TN after confirming the unpaired exits preceded measurement. The browser delivered 1,289 contiguous records and resumed in 1.006 s. The memory summary omitted the last sample. The corrected observed peak is 339.17 MiB. Updated the benchmark calculation and tested it on saved data and a focused Chromium session. No frontend, detector, scoring or collector changes.

`native/m10-audit.fMvrZ5` under `.traceos-results/` retains the audit files. Native Release, separate ASan/UBSan, fresh eBPF-enabled build and source-only default builds each passed 10/10 CTest suites. Both API integrations, six benchmark tests, TypeScript and four frontend tests passed. The interview demo ran on clean sources and against the full archive.

**Next steps.** Keep the measured revision and local archives intact. Before publication, decide on licensing, remove the dependency on private paths for reproducible benchmark examples, review CI artifacts and add browser coverage. Investigate longer-session memory growth and end-of-stream delivery, build clock skew, and disk/syscall sensitivity on new controlled data. Treat the planned frontend redesign separately. No remote push.

Older entries document the status at their respective checkpoints.

## M10 native engineering measurements, 17 December 2026

The unprivileged study completed with exit 0. The full evidence is in `.traceos-results/native/m10-full.tXE5XO/`, final entry-point smoke in `m10-smoke.sML3a5/` and build, sanitizer, API and browser logs in `m10-validation.XVVX01/`. The measured application revision was eb635f4. New benchmark scripts record source and binary hashes, run order, per-trial application evidence, process-tree resources, dashboard rendering, stream continuity, offline timing and phase scores. BENCHMARKS.md and VALIDATION.md document methods and limits.

All 72 trial records passed verification, including eight excluded warm-ups. Across eight blocks per workload, median worker loss vs workload alone was +0.035% CLI, −1.498% API and −0.830% API with Chromium. All worker intervals spanned zero. Server p95 changed +9.103%, +3.847% and +19.239% respectively, with 11,520 verified replies, no failures or misses. E vs D was +0.824% worker loss and +23.294% p95 increase with wide intervals. The sustained page received 1,273 contiguous records, resumed in 1.006 s and downloaded all 94,531 archived events from a 5,000-event preview.

Release and sanitizer CTest each passed 10/10. Five benchmark tests, two backend integrations, TypeScript, four frontend tests, the production build and two Chromium tests passed. Offline ordering preserved all normalized events across three native captures. The 60 archived phase cases recomputed to 11 TP, 25 TN, 0 FP, 14 FN and 10 inconclusive. Coverage 83.33%, precision 100%, qualified recall 44% and qualified correctness 72%. Syscall cost, request service fraction, moderate lock and scheduling evidence remain limiting. The scoring rules are unchanged.

**Pending host work.** This shell returned EPERM for eBPF. Run `bash scripts/benchmark.sh full --host` in a native terminal as the normal user. Review the printed results directory and exit status, especially C vs A, stress.json, program release, lower/higher held-out reports, held-out.json and demo.log. Record fresh results separately. Keep M10 host verification open until those checks finish.

## M9 Dashboard

The React and TypeScript dashboard is integrated with FastAPI. All ten views are available from the localhost launcher in scripts/dashboard.sh. The workspace has live procfs profiling, resumable SSE, persistent sessions, monitored process and thread generations, archived and imported kernel evidence, bounded event visualization, bottleneck and evidence graph views, session comparisons, paired experiment reports, and downloadable evidence. See docs/DASHBOARD.md for startup and workflows. Run and trial artifact endpoints are read-only and scoped to known files.

The independent post-fix host run `native/m71.ZbzxVT` exited 0. The aggregate headers verified offline event ordering for both matrices, including all warm-ups. Independent diagnostic counts were 11 TP, 25 TN, 0 FP, 14 FN, and 10 inconclusive across 60 cases. Coverage was 83.33%, precision 100%, qualified recall 44%, and qualified correctness 72%. These match the prior replay's totals on different executions. The native paired CPU experiment measured a 76.5236% throughput regression over eight pairs, with exact p = 0.0078125. Earlier host results and replay remain available as separate sources. Detection thresholds were preserved.

M9 validation covers the native CLI suite, real API integration, frontend unit tests and Chromium browser tests against the native archive and live sessions. Test and build logs are under `.traceos-results/native/m9-dashboard/`. The dashboard displays bounded views of completed kernel evidence. The privileged kernel collector remains a separate CLI process. Session resource comparisons use the existing descriptive CLI semantics. Application inference and repeated latency summaries come from archived paired experiments.

M10 remains open for broader engineering benchmarks. Measure collector and dashboard overhead, exercise event density and stress limits, document workload variability and remaining diagnosis sensitivity, and run final end-to-end validation.

## M8 implementation and validation

The FastAPI milestone is implemented and tested. The API manages unprivileged profiling sessions and selected process/thread generations, streams live procfs evidence over resumable SSE, persists historical session metadata in SQLite, and imports aligned eBPF captures collected by the separate privileged CLI. The existing analysis commands supply metrics, detectors, ranked hypotheses and comparisons. Raw and JSON exports, search, filters, pagination, health and capability checks, family loss and uncertainty indicators, and archived benchmark and diagnostic reports are available. See docs/API.md for examples and pressure limits. Milestone 9 remains unstarted.

All ten native CTest suites and both actual HTTP integration tests passed. Tests exercised a live selected thread, termination, SSE resume, restart persistence, comparisons and exports, plus all eBPF family summaries and separate block latency metrics from an actual archived host trial. Logs are in `.traceos-results/native/m71-replay.ps7PU3/`.

The only independent native host matrix available at this checkpoint is `m71.6o8kL1` (26.67% coverage, 44 inconclusive, undefined precision, 0% recall and 50% qualified correctness). Corrected replay of the same cases reached 83.33% coverage, 10 inconclusive, 100% precision, 44% recall and 72% qualified correctness. The ordering mode now leaves an explicit marker checked by the full verifier. Reaggregation restored both late syscall records in a representative severe trial. Independent post-fix verification remains open. Sensitivity limits for lock load, syscall burden, block service fraction and moderate scheduling remain documented in VALIDATION.md. Detection thresholds were preserved.

Next, ingest the independent post-fix native run when it is available, recording its qualification limits and metrics separately from the replay. Begin dashboard work in the next milestone using docs/API.md as the contract.

## Native M7.1 verified execution and M8 diagnostic reporting, 17 December 2026

The privileged focused block run `native/m2-block.O5dGqt` and full M7.1 run `native/m71.6o8kL1` under `.traceos-results/` both exited 0. The focused raw capture has 128 matched requests and 128 original-bio completions, 320 clone links, 64 dm-crypt buffer links and 384 events received with zero ring drops or state failures. All ten suites and both workload matrices completed. The eight-pair native throughput regression was 74.8149% with exact p = 0.0078125. See BENCHMARKS.md for the measured endpoints.

Diagnostic reliability remains limited. The original native phase scorer reported 0 TP, 8 TN, 0 FP, 8 FN and 44 inconclusive across 60 cases. A 100 ms streaming reorder window had rejected saved syscall events, including pre-phase observations in every severe trial and reference. Completed demo captures now use bounded offline event ordering. Replay through regenerated aggregate windows, diagnoses and phase reports yielded **11 TP, 25 TN, 0 FP, 14 FN and 10 inconclusive**. Coverage was 50/60, precision 11/11, recall 11/25 and qualified correctness 36/50. These are saved-case results. The independent native live run for generalization after the fix remains pending. The thresholds and prespecified assignment labels used in the replay match the host run.

The eight moderate treatment misses persist. Lock lacked measured contention and impact, syscall cost was below the elapsed-burden gate, nested request service covered less than half of file-call time, and scheduler wait stayed just below the majority-of-phase rule. The remaining six misses are severe syscall and disk treatments. Ten peer-delay cases have unknown transport ground truth. VALIDATION.md contains the stage-by-stage scoring audit, per-workload measurements and timing and identity checks. Derived evidence is in `native/m71-replay.ps7PU3`.

The M8 API now serves `GET /api/runs/{environment}/{run}/diagnostics` with original or replay provenance, coverage and confusion counts, nullable precision and recall, matrix and case outcomes, ranked window causes, phase-supported causes, eligibility limits and measured evidence. A missing study report is explicit. The native rebuild and ten CTest suites passed. The historical WSL2 scoring regression, independent saved-capture ordering check and actual HTTP checks passed.

Next, review the independent native verifier output when available. Use the diagnostic endpoint for dashboard integration, preserving verdicts, source run and denominators. The dashboard and final engineering benchmarks remain on the roadmap.

## Native Ubuntu checkpoint, 17 December 2026

Host M7.1 run `native/m71.yGzH5x` under `.traceos-results/` passed all ten suites and live scheduler, syscall and TCP checks. It exited 1 on block-direct. The logical volume sits over dm-crypt. All 128 original selected bios reached the queue and end hook, while the original address matcher found zero underlying requests. See VALIDATION.md for evidence and docs/KERNEL.md for attribution and latency definitions.

Implemented explicit clone and dm-crypt buffer lineage with lifetime cleanup, verified BTF prototypes and separate original-bio completion observations. General remaps without an observed relationship remain unattributed. The updated collector and four BPF objects compile. The restricted shell stopped at sudo during the focused block test. The new path still needs privileged runtime evidence.

Run `bash scripts/verify-m2-block.sh && bash scripts/verify-m71.sh` from the native terminal. Check the focused request and original-bio counts, both operations, filtering, loss and release, then inspect the full verifier's two designs, per-study diagnoses and exit status. Preserve both run directories. Runtime M7.1 classification and M10 benchmarks remain open.

The revised normal build passed 10/10 CTest suites, seven aggregation unit tests and six saved aggregation checks. Extension eligibility was confirmed from native kernel and dm-crypt module BTF. Test evidence is in `.traceos-results/native/m2-block.dvtr3q/`.

The post-change full verifier in `.traceos-results/native/m71.K3RGX4/` passed 10/10 CTest suites, historical capture checks and M6 comparison replay. It exited 1 at sudo before privileged live testing. It produced no fresh standard or moderate study results.

Milestone 8 development has started under the documented block-attribution limitation. The local FastAPI backend lists native and verified historical WSL2 milestone runs, exposes exit status and artifact inventories, and serves existing evidence by run. The actual failed M7.1 capture, phase report and validation log were retrieved over loopback and matched the files byte for byte. See README.md for startup and API routes and VALIDATION.md for the HTTP checks. The dashboard and final benchmarks are pending.

## Native Ubuntu checkpoint, 16 December 2026

Milestones 1–7 have historical WSL2 verification. Milestone 7.1 is implemented and awaiting a complete privileged run on native Ubuntu. Milestones 8–10 remain sequenced after that review. Develop from the native Ubuntu checkout. Use this file for future checkpoints and run the verifier directly as described in README.md.

The migrated checkout has an unborn main branch, zero Git objects and untracked project files. The older WSL2 evidence occupies 557 MiB across 11 result directories. The migrated source had Linux line endings, executable shell entry points, redundant executable bits on source and documentation, Python bytecode caches, and no existing CMake cache or native executable in the source tree. Builds started in new directories under `build/`.

### Native build and runtime evidence

Session artifacts are in `.traceos-results/native.Ac7Jx3/`. The environment log records Ubuntu 26.04.1 LTS, kernel 7.0.0-48-generic, i5-13420H with 12 logical CPUs, 14 GiB reported RAM and 32 GiB available on ext4. GCC/G++ 15.2, Clang/LLVM 21.1.8, CMake 4.2.3, Make 4.4.1, Git 2.53.0, bpftool 7.7.0, Python 3.14.4, pip and venv were checked. APT packages for libbpf 1.6.3, libelf 0.194 and zstd development files were extracted under the ignored native build directory for this shell. Native BTF contains all 11 raw tracepoint types used by the collector and all four fentry targets. The kernel configuration enables BPF syscalls, BPF events, BTF and ftrace.

* Built the CLI, collector, demo programs, test workload and scheduler, syscall, block and TCP BPF objects. Clang 21 rejected five declarations in the generated kernel header under project warning flags. The BPF compile now treats the generated include directory as system headers while retaining warnings as errors on TraceOS source.
* All ten CTest suites passed in normal and ASan/UBSan builds. The native protocol test originally skipped disk because its fixture search missed the writable project mount. The fixture now checks the project first. The full sanitizer run exercised both disk variants. A separate O_DIRECT workload verified 64 reads and 64 writes of 4,096 bytes, with readback and observed device-counter deltas of 64 reads and 64 writes on device 252:1. The standalone TCP echo workload passed.
* `.traceos-results/native/m71.3pHxiY/` exited 1 on M6 replay. The only 18 differences were absolute source locations. Replay verification now maps the recorded WSL benchmark directory to its local directory, checks each file exists and compares the complete reports. `.traceos-results/native/m71.DDIPoS/` passed the saved-capture and phase replays and stopped at sudo (exit 1). The direct all-family attempt exited 2. All four families returned EPERM during load. This shell has no effective or bounding capabilities, sets no-new-privileges, and cannot read tracefs events.
* Eight uninstrumented localhost trials exercised the production client and server in corrected/inefficient/inefficient/corrected order with disjoint client/server affinity. All four network runs completed 480/480 each. Their successful-request p95 values were 0.516, 7.664, 7.676 and 0.847 ms. All four moderate scheduling runs completed 240/240 each with p95 values of 1.577, 9.540, 9.440 and 1.666 ms. There were zero failures, misses or wrong replies. See `application-only/` for client samples, server counts and commands. These are application checks during development. They provide no probe or diagnostic classification.

### Milestone 7.1 investigation

The historical `.traceos-results/m71.5SKINw/` run exited 1 in standard network trial r005. It retained server readiness, a procfs sample and a kernel capture. The server logged zero requests and there is no client output. The archive gives Errno 61 without a traceback. The originating operation is unknown. New study failures retain a traceback in `failure.log`. The verifier now analyzes completed studies and tries both designs after a study failure, while still returning failure for an incomplete matrix.

In the failed WSL run the **original window scorer** missed three scheduling treatments and returned inconclusive outcomes for lock, syscall and disk. Replaying its five completed studies through the phase analyzer on Ubuntu yielded 12 TP, 15 TN, 0 FP and 3 FN across 30 trials. CPU, lock, disk and scheduling each had 3 TP and 3 TN. The syscall treatment had all three misses. Each issued 46,080 getpid calls totaling 6.58–6.63 ms in a two-second phase, well below the 10% elapsed-time gate. Two trials also missed the application-impact gate. Preserve these results and criteria. Network and moderate trials are absent from that replay. Evidence is in `native.Ac7Jx3/wsl71-replay/` under `.traceos-results/`.

### Next verification

From an interactive native Ubuntu terminal with sudo available, run `bash scripts/verify-m71.sh` as the normal user after installing the README dependencies. Inspect its printed evidence directory, validation.log, exit-status.txt, family attachments and loss counters, both reliability reports and fresh-outcomes.json. For a failed network trial, inspect its traceback, readiness and request records. Review the observed syscall cost against the application and elapsed-time gates. Record native counts, actual limitations and any required fixes here. After verified M7.1 evidence, continue with the FastAPI backend, React/TypeScript dashboard, then engineering benchmarks and final validation.

## Historical checkpoints


## Milestones 1 and 2 — verified on Ubuntu WSL2

Both normal and sanitizer Milestone 1 runs passed. Scheduler, syscall, and selected-task TCP probes were verified in the Milestone 2 live batches. The corrected block run `.traceos-results/m2-block.P7x94R/` compiled all four families and captured 128 completions, 256 total records and zero ring drops. The O_DIRECT workload ran on native ext4 `/dev/sdd` with 4,096-byte alignment. Exact bio-to-single-request attribution, excluded-control filtering, and attached-program release passed. See VALIDATION.md and [kernel telemetry](docs/KERNEL.md) for scope and evidence.


## Milestone 3 — verified

The WSL2 run `.traceos-results/m3.Wi8Wjg/` built the CLI and BPF objects, passed all four CTest entries, verified six saved captures and correlated a worker TID across an overlapping procfs/eBPF capture. Both verifier and publisher returned 0. See VALIDATION.md.

## Milestone 4 - verified on Ubuntu WSL2

The original run in `.traceos-results/m4.YUUZew/` passed all five CTest suites, seven saved-aggregate evidence checks and block threshold sensitivity. On CPU 11 the healthy worker had zero scheduler findings. Adding three competitors produced one measured scheduler-wait finding. Verification and publication exited 0.

## Milestone 5 - verified on Ubuntu WSL2

The `.traceos-results/m5.JCIVQ6/` run passed all six CTest suites, saved captures, live regressions and the repeated healthy/contended diagnostic check. Raw and aggregate diagnoses agreed for each worker. Both verification and publication exited 0. See VALIDATION.md for event counts and coverage.

## Milestone 6 - verified on Ubuntu WSL2

All seven CTest suites and the full verification batch passed in `.traceos-results/m6.WUtNyO/`. Eight measured pairs showed a 74.8042% decrease in application throughput with three co-running workers. The exact paired sign test gave p = 0.0078125, and all eight contended runs contributed a scheduler witness. Both verifier and publisher exited 0. See [BENCHMARKS.md](BENCHMARKS.md) and VALIDATION.md.

## Milestone 7 - demonstration implementation verified on Ubuntu WSL2

The original run in .traceos-results/m7.vFS4Qo/ passed all nine CTest suites, replayed the Milestone 6 comparison and completed all six server experiments. Verification and publication both exited 0. In 36 measured trials the scorer reported 3 TP, 6 TN, 0 FP, 3 FN and 24 inconclusive.

## Milestone 7.1 - implemented and replayed; fresh Ubuntu verification pending

The focused replay recovered all three severe scheduling misses while preserving the 24 inconclusive outcomes. The old syscall loss records cannot place unmatched exits relative to the client phase. The updated collector records that timing. Whole-phase analysis adds same-thread blocked overlap, syscall cost per verified request and an independent client baseline. Fresh experiments record client placement, deadlines and peer pacing, and run both severe and moderate designs. See [the reliability audit](docs/RELIABILITY.md), [validation](VALIDATION.md) and [benchmarks](BENCHMARKS.md).

At this historical checkpoint the planned WSL2 entry point was the M71 guarded publisher. Inspect both exit statuses, validation.log, the two fresh per-study reports and fresh-outcomes.json. Record successful or failed attempts and retain inconclusive results. Milestone 8 starts after the fresh verification evidence has been reviewed.
