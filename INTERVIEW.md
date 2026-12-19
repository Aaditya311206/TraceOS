# TraceOS interview guide

**Thirty-second introduction.** I built a Linux profiler that connects process measurements to scheduler, syscall, block and TCP evidence. I wanted to know when a slowdown could be attributed to a specific mechanism. The system records which probes ran, what was lost and which observations support or contradict each hypothesis. In a held-out experiment it qualified 38 of 48 cases and missed eight injected conditions. The misses are useful for explaining the limits of causal attribution.

## Three-minute demo

Before the interview, start `bash scripts/dashboard.sh` and open the local dashboard. Compile the CLI once by running `bash scripts/interview.sh`. During the demo run this from a second terminal in the checkout.

```bash
bash scripts/interview.sh --dashboard
```

1. **0:00–0:45 · Capture.** Point out the selected PID, the three-second report and sampled RSS. Explain how procfs ticks give a percentage of one core. The script keeps the worker available for up to three minutes.
2. **0:45–1:35 · Profile.** Enter the PID in Live Profiler. Start a 15-second capture at 100 ms and show CPU, RSS, thread observations and SSE status. Stop or wait for completion. Reopen the session in History and download its report.
3. **1:35–2:25 · Investigate.** Open [the dashboard gallery](docs/images/README.md) or the saved native M7.1 trial if available. Explain the evidence graph and why a tentative diagnosis may be inconclusive. The historical timeline previews 5,000 events from a 94,531-event capture.
4. **2:25–3:00 · Validate.** Refer to the native study at `36a1aa6`. Scheduler-only p95 was +8.82% with an interval spanning zero. The normal burst delivered 15,017 events without ring drops. The stalled consumer dropped 101,038 reservations. Explain why these counters and an SSE reconnect measure different paths.

Terminate the worker with Ctrl+C. An optional saved host run adds a locally verified benchmark summary.

```bash
bash scripts/interview.sh --dashboard .traceos-results/native/m10-full.CLSm6o
```

## Engineering questions

**Where are the boundaries?** The C++ sampler reads procfs. A separate libbpf collector writes selected kernel events. Python validates and aggregates both streams and runs detection, diagnosis and comparisons. FastAPI owns session metadata in SQLite and streams procfs over SSE. React displays those measurements and lets a user inspect completed kernel captures. See [the architecture diagram](ARCHITECTURE.md).

**How do you avoid PID reuse and double counting?** Match namespace-visible IDs to process and thread start times. Stop using a process generation when it changes. Only difference consecutive, valid counters. Process totals overlap thread totals, and a process's threads share memory mappings. CPU usage is the CPU tick delta divided by tick frequency and wall time, multiplied by 100. A multithreaded process can exceed 100%.

**What happens inside eBPF?** Clang emits BPF objects. libbpf applies CO-RE relocations using kernel type metadata before loading and attaching programs. Bounded selection and pairing maps hold state across hooks. Failed ring reservations increment loss counters. Per-CPU counters reduce shared counter contention. A missing hook or map update can reduce coverage before delivery.

**How does scheduling differ from blocking?** Wakeup makes a task runnable. It can still wait for a CPU. A preempted task can also remain runnable. A switch onto the CPU finishes runnable delay and starts execution time. A sleeping task is off CPU without necessarily competing for it. High scheduler delay alone cannot identify the responsible competitor.

**What makes block attribution difficult?** The completion context can be a worker or interrupt handler. Device-mapper can create another bio. TraceOS propagates selected submission identity through observed clone and crypt-buffer relationships. It checks request identity at completion and omits ambiguous associations. The host test observed 128 request completions and 128 original-bio completions with different p95 values. Guessing by sector or substituting syscall duration would change the metric.

**Which concurrency choices matter?** Probe callbacks run across cores. Userspace drains independent rings and cannot assume cross-family arrival order. A min-heap restores event order within a bound. The demo server uses a worker pool and one lookup per connection. In the lock scenario a mutex serializes otherwise independent work. The browser reads a persisted SSE stream, so a slow browser does not have to stall the kernel collector.

**Which data structures control cost?** Bounded hash maps support expected constant-time pairing. The reorder heap uses O(B) memory and O(log B) per insertion or removal. Fixed histograms trade quantile precision for bounded storage. A completely sorted capture can require memory proportional to its length. The 94,531-event aggregation peaked at 111,196 KiB RSS.

**How do you evaluate a regression?** Freeze the primary metric, pair comparable executions, randomize order within blocks and exclude warm-ups. For overhead, compute the signed ratio inside each block and take the median. MAD describes spread. With eight independent blocks the two-sided distribution-free median interval uses the extrema and is conservative. The separate eight-pair M7.1 contention experiment had all eight non-tied differences in one direction, giving an exact sign-test p-value of 2/256. That result describes injected contention. It cannot measure profiling overhead.

**Why can a relevant ranking still miss?** A ranked hypothesis may be tentative, about another cause, or unsupported in the scored scope. The phase scorer requires eligible observations and applies the prespecified rules. A healthy control can also have unrelated bottlenecks. Held-out precision was 10/10, recall 10/18 and qualified correctness 30/38. Ten cases were inconclusive, including eight without transport-path ground truth. The small number of predictions limits generalization.

**Which limitation would you address first?** Investigate why application time lies outside observed request service and validate a separate logical-stack hypothesis on new trials. For the dashboard, run longer sessions with heap snapshots and repeated attach/detach cycles. The 63-second observation showed increasing browser memory. It cannot show whether usage stabilizes. Privileged collection remains a local operator action.

## Five SDE résumé bullets

- Built a C++20 and eBPF Linux profiler covering four telemetry families, tracing 128 request completions and 128 original-bio completions through LVM and dm-crypt in a controlled direct-I/O test.
- Implemented bounded event ordering and windowed aggregation in Python, reconciling 1,629,594 kernel records across 72 native captures and processing a 94,531-event capture in 2.49 seconds.
- Developed a FastAPI, SQLite and React profiling dashboard with resumable SSE, verifying 1,289 consecutive records and a 1.006-second reconnect in Chromium.
- Designed a randomized five-condition profiler benchmark with 80 measured trials across two workloads, validating 14,400 loopback replies with zero failures or missed slots.
- Evaluated evidence-based root-cause ranking on 48 held-out cases, qualifying 38 with 10/10 precision and 10/18 recall among qualified cases.

**Evidence in `m10-full.CLSm6o`** — bullet 1 uses `pressure/block-direct.ndjson`, 2 uses `large/` and the `--study-captures` scan of `lower/` and `higher/`, 3 uses `dashboard/`, 4 uses `manifest.json` and the server client records, and 5 uses `held-out.json` plus both reliability reports. [Methods](BENCHMARKS.md#privileged-native-host-audit) and [validation](VALIDATION.md#final-milestone-audit) give denominators and limitations.
