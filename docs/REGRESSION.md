# Performance regression analysis

Use `traceos compare --series baseline.json current.json` for repeated benchmarks. Add `--json` for the version 1 `traceos.regression` report. The existing two-capture procfs comparison keeps its original interface and output. A benchmark can have one measured execution per side. Additional executions measure variability.

## Describing a study

Each cohort manifest is a JSON object. This abbreviated example illustrates the shape of one measured run. Replace the example identities and environment with values recorded during the run.

```json
{
  "schema": "traceos.benchmark", "version": 1,
  "workload": "lcg-batch-v1", "condition": "healthy", "role": "worker",
  "parameters": {"batch": 256, "duration_ns": 2800000000},
  "profile": {"family": "scheduler", "window_ms": 5000, "filter_scope": "tgid",
              "thresholds": {"scheduler_p95_ms": 4, "minimum_latency_samples": 12}},
  "primary": "throughput_ops_s", "independent_pairs": true,
  "runs": [{"id": "healthy-1", "pair": "block-1", "warmup": false,
            "capture": "healthy-1.ndjson", "application": "healthy-1-app.json",
            "target": {"tgid": 123, "process_start_ticks": 400},
            "environment": {"kernel": "example-release", "arch": "x86_64",
                            "online_cpus": 8, "affinity": [3], "memory_bytes": 8589934592,
                            "cpu_limit": {"cores": 1, "basis": "measured quota"}}}]
}
```

Use an explicit workload identity, a stable process role and matching workload parameters, including relevant input, concurrency, build and phase. Record resource limits, affinity, kernel and profiling configuration for every execution. Describe the deliberate treatment difference with `condition`. For a version-to-version benchmark, record the tested version in the condition and hold workload inputs fixed. Caller-supplied workload equivalence and environmental measurements are study assumptions. Warm-ups have their own capture and `warmup: true`. They remain in the report and are excluded from all comparisons. Paths are relative to the manifest unless absolute. Use distinct run IDs across both cohorts. A paired block has one fresh measured execution on each side and a common pair ID.

Capture may be a procfs or kernel stream, or an existing version 1 aggregate. For two simultaneously collected sources, supply their joined aggregate. The selected TGID and start ticks must exist within the run. Each side may have different numeric IDs. The model compares the chosen workload role across executions. Thread-only kernel filters cannot represent a whole process. For older aggregate inputs declare the original filter and procfs sample interval when known. The optional `evidence` path accepts the existing diagnostic sidecar, including CPU capacity snapshots.

The optional `application` file holds independent observations from a harness or the workload itself. A minimal measured example follows. Its values are illustrative.

```json
{"workload":"lcg-batch-v1","tgid":123,"process_start_ticks":400,
 "clock":"CLOCK_MONOTONIC","boot_id":"recorded-boot-id","pid_namespace_inode":4026532215,
 "start_ns":5000000000,"end_ns":7000000000,"completed":4000}
```

The timestamps delimit execution or the explicitly defined phase. A fixed-duration workload should select throughput as its primary endpoint. A fixed-work benchmark can select `execution_ns`. Optional `request_latencies_ns` contains raw nonnegative integer request timings. Optional `socket_retransmit_delta` must count unique, reset-aware socket increments observed for the selected process during that phase. The analyzer checks task lifetime, clock, boot, namespace and workload. A fully captured application phase is required to link a current candidate to measured application change. Preserve the application file and original capture for audit. The report retains their references, capture digest, input metadata, coverage, and extracted per-run measurements.

## Comparable measurements

| Measurement | Per-run calculation |
| --- | --- |
| Execution and throughput | Application end minus start, and independently completed operations per measured second |
| Request latency | Nearest-rank p50/p95/p99 of the timed requests |
| CPU and memory | Process CPU tick delta divided by its covered time and tick frequency, expressed as a percentage of one CPU. Peak sampled process RSS in bytes |
| Context switches | Leader voluntary plus involuntary switch rate over covered time, and summed observed thread deltas per capture second. Thread scans may miss short-lived threads |
| Scheduler | Completed runnable interval duration sum, nanoseconds per capture second, mean and histogram percentiles |
| Syscalls and futex | Observed syscall completions per second, mean and tail duration, futex duration per second, mean and tails |
| Block I/O | Mean and tail service time of attributable completed guest requests, plus procfs accounted byte rate when measured |
| TCP | Mean and tail SRTT samples, maximum cumulative retransmission snapshot, and independent segment delta per second if supplied |

Only selected process aggregate rows contribute kernel histograms. Thread switch counters use thread rows, which prevents counting the kernel rollup twice. Histograms merge bucket counts across windows before computing the run percentile. Histogram midpoint estimates retain their bounds. The minimum sample count is the larger of the configured latency minimum and 2 for p50, 20 for p95 or 100 for p99. A missing histogram, source, reference or denominator stays unavailable. A measured zero remains zero. A cumulative TCP snapshot can reflect activity before the benchmark. Changes in that snapshot cannot measure a retransmission rate.

Rates use recorded source exposure or procfs counter coverage. The run report retains monotonic source spans, sample counts, loss summaries and window quality flags. Missing exposure suppresses event rates. A duration spread above 5% warns and suppresses the comparison of total runnable waiting time. Other rates and independent application outcomes retain their own units. Capture-wide losses and incomplete scans limit the corresponding measurements. In particular, waits summed over threads can exceed wall time.

Workload, parameters, role, recording configuration, primary endpoint, study design, environmental differences and attachment changes are checked. Incompatible inputs retain their raw measurements and suppress comparison deltas. Missing environment or recording settings warn and restrict inference. Duplicate capture hashes, duplicate run IDs, reused identified process lifetimes in paired studies, missing partners and duplicate block IDs are rejected. One manifest may contain up to 256 runs. Older archives without a benchmark manifest can be described retrospectively for descriptive replay, with unknown fields left absent.

## Change, variability and uncertainty

Each execution contributes one metric value. Reports show the median, min, max, median absolute deviation (MAD), valid run count, absolute difference of medians and percentage change relative to the baseline median. A zero baseline leaves percentage change null. A metric measured on only some runs is flagged. A relative MAD over 0.20 is a variability warning. Per-run observations remain available in JSON. Histogram medians also carry the median lower and upper bucket bounds. Overlapping bounds flag uncertain tail changes. CPU, RSS and counters can move in either direction for legitimate reasons.

Prespecify one application endpoint. Unpaired cohorts and small samples are descriptive. With matched independent blocks, complete primary data and known comparison settings, the inferential statistic is a two-sided exact paired sign test. For n nonzero paired differences and k signs on the less frequent side, the p-value is twice the Binomial(n, 0.5) lower tail through k, capped at one. Ties contribute to the paired median and drop out of the sign test. At least six non-tied pairs are required. The null is equal chances for the two directions among non-tied independent blocks. The report also gives the paired median absolute-unit change and a conservative, distribution-free 95% interval for the population median difference using binomial order statistics. Repeated requests, kernel events and histogram buckets are subsamples within an execution.

A supported improvement or regression requires p at most 0.05 on the prespecified primary endpoint and consistent direction between the paired median difference and the difference of group medians. Other changes are descriptive. No secondary metric is significance-tested. No significance threshold establishes practical importance. Use effect sizes, ranges and application objectives. Thermal drift, changing background load, run order, common-host autocorrelation and non-independent blocks can invalidate inference. The analyzer cannot verify independence from a manifest.

## Relating performance to telemetry

The engine runs existing detection and diagnosis over each capture. It retains the strongest measured detector severity per category and the strongest diagnostic witness per cause, including thread, observation window, graph measurements, contradictory evidence, alternatives and investigations. Across runs it reports incidence, median severity and median observed rank. Changes may be newly observed, resolved in sampled runs, worsened, less severe or rank changes. Weak coverage and mixed incidence keep a descriptive label. A disappearing finding under missing instrumentation cannot establish resolution. Ranking across windows compresses phase detail. The per-run witnesses retain the original context.

A plausible regression explanation requires independently worse application performance, a qualifying current diagnostic candidate, overlap with the timed phase and a worsening mechanism metric with measured quality. The comparison uses the matched baseline where available or its cohort median. A histogram change must clear the baseline bucket uncertainty. Examples include runnable time per second for scheduler delay, futex time per second for synchronization, and service p95 for storage. Reports include the actual metric changes and specific suggested investigations. Shared observation windows still cannot establish the critical path or exclusive causation. Scheduler waiting without application measurements yields a telemetry change and insufficient application evidence.

## Cost and reproducibility

The reader reuses the bounded aggregator and the diagnostic footer checks. Processing takes a fixed number of passes over each capture or aggregate. Work includes aggregation, detection and graph construction as described in their respective guides. Run-level histogram merging is linear in input bucket entries, with O(H log H) final sorting for H distinct bins per metric. Sorting N raw request latencies takes O(N log N) time and O(N) space. Application sidecars are limited to 4 MiB. For R executions and M metrics, cohort summaries cost O(M R log R) time and O(M R) retained metric storage plus per-run witnesses and coverage. Raw inputs use temporary disk for their aggregate. The cohort comparison keeps separate input measurements and limits each group to 256 runs.

The Linux verifier runs the previous regression suites and replays archived WSL2 traces. Its live experiment pins the same arithmetic worker to the same CPU with zero or three competitors. It records one warm-up per condition, eight randomized within-block comparisons, fresh processes and application-owned monotonic timing and operation counts. The schedule, raw captures, context snapshots, application observations, manifests and full reports stay in the results directory. The experiment checks for a material observed throughput decrease with scheduler evidence in at least five current runs. The measured p-value and classification are reported by the engine. See [VALIDATION.md](../VALIDATION.md) for verification status.

