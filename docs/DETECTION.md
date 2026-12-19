# Bottleneck detection

Run `traceos detect aggregate.ndjson` for a readable report, or add `--json` for versioned NDJSON (`traceos.detection/1`). The engine reads the aggregate footer before evaluating windows, then streams findings. A verdict is evidence of a pattern under declared thresholds. A zero-finding report does not establish healthy performance if telemetry was missing or observations were small.

~~~bash
traceos aggregate --procfs proc.ndjson --kernel kernel.ndjson --window-ms 1000 > aggregate.ndjson
traceos detect aggregate.ndjson --thresholds thresholds.json --evidence evidence.json --json
~~~

Threshold JSON overrides named defaults, for example `{"block_p95_ms": 15, "rss_budget_mib": 512}`. Resource budgets are disabled until supplied. Reports include the effective threshold values and exact positive or missing inputs. Latency comparisons require at least `minimum_latency_samples` (30 by default) and use the inclusive lower histogram bound, so a p95 bucket that straddles the threshold does not trigger. Default minimum window duration is 0.25 seconds. Rates from procfs require coverage of at least half the window. Kernel completions are divided by observation wall time, excluding no-sample gaps only when exposure is known. Unknown capture boundaries use the whole window and can dilute rates. Summed syscall, run-queue and request durations may exceed wall time when threads overlap.

| Rule | Required evidence at defaults |
| --- | --- |
| Scheduler wait | Runnable p95 lower bound at least 5 ms and runnable duration at least 0.10 wall seconds per second. |
| CPU contention | At least 85% of measured or available guest CPU capacity plus both scheduler-wait gates. Busy CPU alone does not qualify. |
| Syscall frequency | At least 10,000 received completions/s and at least 0.10 elapsed syscall seconds per wall second. |
| Slow syscall | Syscall p95 lower bound at least 5 ms and at least 0.10 elapsed syscall seconds per wall second. Intentional blocking can contribute. |
| Context switching | Measured thread switches at least 2,000/s, with at least 25% involuntary. Both counters must have coverage. |
| Block latency | Attributable guest device service p95 lower bound at least 10 ms. |
| I/O-related waiting | Block tail gate plus 0.15 file-API elapsed seconds per second, or at least a 25% uninterruptible state fraction across four or more procfs samples. Neither directly establishes storage waits. |
| Futex overhead | Futex p95 lower bound at least 5 ms, at least 0.15 futex elapsed seconds per wall second, and scheduler waiting or a confirmed throughput shortfall in the same window. Futex presence alone is insufficient. |
| TCP RTT | Socket smoothed RTT p95 lower bound at least 100 ms. Repeated samples can represent one socket. |
| TCP retransmissions | TCP RTT gate plus at least one independently measured retransmission/s in the same window. Cumulative snapshots may only describe prior retransmissions. |
| RSS/storage budgets | Sampled peak RSS or measured task-attributed read-plus-write rate meets the caller's limit. These are budget findings, and shared pages/caching affect their interpretation. |
| Sustained degradation | At least a 20% throughput shortfall for three consecutive valid windows from the same labelled workload. A gap resets the streak. The reference or observation must represent at least 20 operations. |

Severity is the minimum observed-to-threshold ratio across required gates. Labels state whether the weakest gate meets its threshold, reaches 1.5 times, or reaches twice its threshold. Evidence grade is independent. A single reliable stream is measured, independent corroboration can produce corroborated, and relevant loss, unknown coverage, source gaps or identity ambiguity reduce the grade to limited. No confidence probability is inferred. Capture-wide losses cannot be assigned to a particular window. Each finding carries affected identities where known, alternatives, measured counterevidence where available, and an investigation step.

## CPU restrictions and workload observations

Record a snapshot within the profiled window with `traceos cpu-context PID > evidence.json`. The snapshot binds to boot, PID namespace, process start ticks and monotonic time. It reports the union of observed thread affinity masks and the tightest readable cgroup v2 ancestor quota. This is an upper bound for the process: the quota may be shared, restrictions may change, and process snapshots cannot measure throttling. Without a valid snapshot, the detector can use online guest CPUs as an upper bound. Data without either capacity is insufficient for CPU saturation. Affinity does not describe the Windows host or Linux VM steal time.

Throughput and independent TCP activity use the optional evidence object's `workload` key. Its `id` must match `profile --workload` in the procfs capture, and `origin_monotonic_ns` must match aggregate metadata. Provide `baseline.operations_per_s` from a comparable run and one `windows` entry per observation, with `tgid`, `process_start_ticks`, `index`, `observed_ns` equal to the full aggregate window width, and `completed`. The workload origin, identity and window are checked; workload equivalence is caller asserted. If known from an independent same-window source such as tracked TCP_INFO deltas for distinct sockets, add `tcp_retransmit_delta`. Keep the field absent if socket identity or reset handling is unavailable. The engine does not derive it by differencing or summing unkeyed snapshots. Syscall counts per operation are included when matching workload counts are available.

Older aggregates lack optional syscall class, process state and resource-context fields. Re-aggregate original captures with the current version when those inputs existed. The engine preserves missing evidence on old inputs. Older collectors may have omitted such evidence and it cannot be recovered by re-aggregation.
