# TraceOS architecture

TraceOS observes a selected Linux process generation through two independent paths. The unprivileged live session owns a procfs stream. An authorized operator can collect eBPF separately and import a completed capture after the session ends. Analysis runs through the same CLI for the terminal, backend and experiments.

~~~mermaid
flowchart TD
    P["Selected PID / TIDs"] --> S["C++20 procfs sampler"]
    P --> B["eBPF programs and kernel maps"]
    B --> R["Per-family rings"]
    R --> K["External libbpf collector"]
    S --> F["Procfs NDJSON"]
    K --> U["Completed kernel NDJSON"]
    U --> V["Clock, identity and overlap checks"]
    F --> V
    V --> W["Ordered aggregate windows"]
    W --> D["Detection and diagnosis"]
    W --> C["Regression comparison"]
    A["Independent client results"] --> C
    A --> H["Phase evidence"]
    W --> H
    H --> G["Score against frozen assignments"]
    API["FastAPI on loopback"] --> S
    API <--> DB["SQLite session metadata"]
    F --> E["File-backed SSE"]
    E --> UI["React dashboard"]
    D --> API
    C --> API
    API --> UI
~~~

## Privilege and lifetime boundaries

- `src/cli` dispatches collection, reporting and Python analysis. `src/profiler` reads procfs. The backend launches a bounded subprocess with argument arrays and verifies the requested process start ticks before publishing samples. A selected thread subset is filtered by TID and start ticks while keeping process totals.
- `src/collector/kernel.cpp` uses libbpf to load separate CO-RE objects built from `bpf/traceos.bpf.c` and the kernel's BTF. The collector records active families, individual attachment results, source counters and termination. It polls rings, detaches and drains on termination. The web service does not load probes or run sudo.
- `backend/sessions.py` owns a single-worker SQLite store and per-session capture directories. Active jobs are bounded to four sessions, 16 streams, two analyses and two uploads. Capture and analysis output limits are 64 MiB. Restarted sessions left running are marked interrupted. Completed sessions and exports require a retention policy for long-running deployments.
- The browser reads file-backed SSE with byte-position IDs. A reconnect uses Last-Event-ID or a validated cursor. A slow reader does not block the collector writing the session file. A byte gap and a failed BPF ring reservation describe different boundaries. The web client buffers up to 6,000 live records and plots at most 5,000 matching kernel events per preview. Reading a large range can still require scanning the entire capture.

## Kernel events

The BPF target map has 256 entries. Selection uses namespace-visible IDs and leader start ticks, plus task start time for a thread selection. Per-family rings are 1 MiB. Bounded hash maps retain up to 8,192 entries per pairing map. Per-CPU counters distinguish reservation failures, state errors and unpaired exits. Delivery counts alone cannot prove that every operation was observed.

| Family | Pairing and interpretation |
|---|---|
| Scheduler | Wakeup or runnable switch-out starts a wait. Switch-in closes it and opens an on-CPU interval. Switch-out closes CPU time. Exit clears state. Missing boundary events can leave intervals incomplete. |
| Syscalls | Raw entry and exit hooks associate a selected task with its call number, elapsed time and error. A sleeping syscall can have high elapsed time with little CPU use. |
| Block | Submission records the originating generation. Observed clone and dm-crypt relationships propagate lineage. Request issue through terminal completion measures service for attributable single-bio requests. Original submit through bio completion measures the logical stack separately. Merged or unobserved relationships can be omitted. |
| TCP | Function entry samples socket SRTT and cumulative retransmission state. Repeated counter snapshots cannot be summed. Neither packet traces nor independent path ground truth are available. |

## From records to evidence

`analysis/telemetry.py` validates records, handles duplicates and reorders events with a bounded heap. `analysis/aggregate.py` merges sources only with compatible clock provenance, boot and PID namespace, tick frequency and identities. Half-open windows assign durations on completion. Streaming bounds can reject late events. Completed-capture mode buffers up to its configured limit and marks `offline_event_time`. Reordering costs O(N log B) time and O(B) space for N records and a heap bound B. The full offline case can require B proportional to N.

Histograms expose nearest-rank estimates and bucket bounds. Thresholds can use a conservative lower bound. `analysis/detect.py` records symptoms and coverage. `analysis/diagnose.py` and `causal.py` rank evidence with contradictions and missing witnesses. A tentative candidate alone cannot qualify as a diagnosis.

`analysis/phase.py` checks an independent application phase against the prespecified reference warm-up. `demo/refine.py` compares evidence with the intervention labels after interpretation. `analysis/regression.py` compares matched executions using independent client outcomes. `bench/` measures instrumentation overhead separately. [Native measurements](BENCHMARKS.md#privileged-native-host-audit) and [the milestone audit](VALIDATION.md#final-milestone-audit) describe the limits of those inferences.

The API serves allowlisted archive layouts. Current M10 reports use a separate on-disk layout inspected with `bench/audit.py`. Local clients and imported files are within a single-user trust boundary. Metadata validation cannot authenticate the provenance of an uploaded file.

[Kernel guide](docs/KERNEL.md) · [Aggregation](docs/AGGREGATION.md) · [API](docs/API.md) · [Dashboard](docs/DASHBOARD.md)

## Collector and capture interface

`include/traceos/procfs.hpp` exposes selection identities and typed samples. The CLI owns time, sampling cadence, lifecycle state and serialization. `analysis/report.py` reads capture files sequentially.

| Record | Fields and meaning |
| --- | --- |
| `meta` | Schema version, source, kernel, monotonic start, tick frequency, interval, scheduler availability and optional workload label. |
| `sample` | Monotonic nanoseconds, sample index, scope, target PID, task TID (zero for process), start times, sample state and cumulative counters. |
| `lifecycle` | First observations, exits observed via disappearance or terminal state, identity replacement, and read gaps. Timestamps refer to the scan. |
| `end` | Total sample rounds, end timestamp and stop reason. |

Process and thread start times come from `/proc/*/stat`. A target with a reused PID is retired. Thread identity combines the process and thread start times. Procfs reads can race with exits. The collector rechecks identities before it publishes and flags incomplete thread scans. A single sample timestamp labels the scan for all selected targets. Per-thread names are escaped byte by byte into valid JSON.

Process CPU ticks and storage bytes come from the process view. Thread CPU ticks, context switches, scheduler counters and thread storage bytes come from task-specific files. Process and thread counters describe overlapping views. RSS is emitted at process scope. Unknown values are JSON `null`.

For `P` targets with `T` readable tasks in one pass, scanning takes O(P + T log T) time with ordered maps and O(P + T) in-memory state. The collector caps tracked threads per process at 4,096. Reporting reads one line at a time and keeps at most 8,192 entity summaries plus up to 32 process summaries. Reporting skips deltas across missing samples and counter resets. Durations and sample counts travel with every delta so later analysis can judge coverage.

## Kernel references

- [Linux procfs documentation](https://docs.kernel.org/filesystems/proc.html)
- [Linux scheduler statistics](https://docs.kernel.org/scheduler/sched-stats.html)
