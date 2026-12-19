# Root-cause analysis

Use `traceos diagnose capture.ndjson` for raw procfs or eBPF data. The raw path uses the existing version 1 aggregator with its standard bounds and a temporary file. Choose the raw window width with `--window-ms`. For two concurrently recorded sources, run the aggregator once and pass the result to diagnosis.

```sh
traceos aggregate --procfs process.ndjson --kernel kernel.ndjson --window-ms 1000 > joined.ndjson
traceos diagnose joined.ndjson --evidence workload.json
traceos diagnose joined.ndjson --evidence workload.json --thresholds limits.json --json > diagnosis.ndjson
```

## Reading the report

Each process report covers a half-open monotonic interval and one process generation. It ranks candidate explanations and lists the witness cases for each. A witness is a process-wide observation or a single thread generation. Open that case to inspect its measurements, missing evidence, alternatives and next investigations. The console and version 1 NDJSON reports use the same results. NDJSON begins with `diagnostic_meta` and finishes with `diagnostic_end`. The header preserves thresholds and original capture completeness. A missing end record means the diagnostic report is incomplete.

An observed symptom is a measured combination such as a high runnable latency tail and substantial completed runnable time. A candidate is an inference about what could explain a symptom or affect progress. An alternative is an unverified hypothesis. A scheduling delay can be measurable even when the application has supplied no performance objective. An empty ranking or exclusively tentative candidates yields `insufficient_evidence`. This status also covers healthy controls. It makes no claim about unobserved behavior.

## Correlation boundaries

The key is the aggregate window, TGID and process start ticks, plus TID and thread generation for a thread witness. The kernel-only path retains nanosecond thread generation. Joined data uses the identity constructed by the aggregator. Ambiguous same-tick collisions suppress inference for the window. Process rollups duplicate kernel events and therefore contribute no additional kernel witness. Process CPU capacity and application observations describe the process as a whole. Linking those to a thread records a contemporaneous process symptom, with no per-request attribution.

Source ranges are clipped to the nominal window. Procfs and eBPF may corroborate one another only with the aggregate alignment flag, matching boot ID, PID namespace and tick frequency, positive source overlap and identical clipped coverage of the window. Different clipped spans remain separate even if they overlap partially. Earlier aggregates without the additional provenance can still provide single-source evidence. Missing capture boundaries use the nominal interval and limit quality. The aggregate assigns completed intervals to their ending window. No rule establishes event order, overlap between individual operations, or the application critical path within a bin. Shorter windows can resolve some ambiguity at the cost of fewer samples.

## Evidence and ranking

Graph nodes represent measurements, observed symptoms, candidate explanations, counter-observations, missing facts and alternatives. Directed edges identify what measures a symptom, supports or contradicts a candidate, or offers an alternative. A cause can coincide with an independent application symptom. CPU contention can underlie a measured scheduling delay. Node IDs are local to one case. Multiple supported mechanisms can appear together. Their relative ranks describe the evidence for each, and their elapsed durations must never be added to estimate lost application time.

| Candidate | Required witness | Important limitation |
| --- | --- | --- |
| Scheduling delay | Runnable p95 lower bound and runnable elapsed time per observed wall time both cross their limits | On-CPU time supplies context. Runnable delay alone cannot identify the competing task. |
| CPU contention | Scheduling delay plus high measured process CPU usage relative to a time-matched affinity or quota snapshot | Conflicting capacity snapshots suppress this candidate. Other threads, scheduling policy and cgroup throttling can also explain the observations. |
| Excessive kernel interaction | Completed syscall rate and total syscall elapsed per wall time both exceed thresholds | Sleeping counts toward elapsed time. A majority of elapsed syscall time spent in futex calls counts against a generic kernel-overhead explanation. A slow tail alone is a symptom. |
| Synchronization-related waiting | High futex p95 and elapsed burden plus same-thread scheduler delay or matched application degradation | Includes idle and timed waits. These probes cannot identify a specific lock, its owner or a source defect. |
| Storage-related waiting | High attributable guest request service p95 plus same-thread file API burden, frequent sampled D state, or matched application degradation | D state needs at least four classified samples. Guest service covers selected single-bio requests. File time and guest device service have different boundaries. |
| Network-related waiting | High sampled SRTT p95 plus same-thread socket API burden, independently measured process socket retransmission delta above its rate limit, or matched application degradation | A socket RTT estimate is distinct from request latency. A cumulative retransmission snapshot supplies historical context only. |
| Resource saturation | Configured process RSS or accounted I/O rate budget exceeded during matched application degradation | A budget is an investigation trigger. Establish pressure or limit enforcement separately. |

The gate values come from the versioned aggregate and the shared [detection thresholds](DETECTION.md). Latency gates use the histogram p95 lower bound with at least `minimum_latency_samples`. Frequency, summed durations and retransmission deltas use the observed interval in seconds. Procfs CPU and I/O rates use covered counter time with the existing minimum coverage gate. Each candidate retains explicit supporting measurement IDs and units.

The rank key is the lexicographic tuple of evidence tier, counterevidence penalty and distinct measurement-domain count, sorted descending. The tiers are 2 for corroboration from at least two compatible domains, 1 for a measured single-domain pattern, and 0 for tentative evidence. Any relevant coverage issue, ambiguous measurement boundary, window quality flag or contrary observation reduces a qualified candidate to tier 0. A candidate with counterevidence receives a further penalty of one at that tier. Ties use the stable cause name. The process ranking uses the strongest individual witness per candidate. Additional threads, duplicate rollups and repeated measurements of one family cannot vote a cause upward. These are ordinal evidence rules with no probability interpretation.

Independent domains are scheduler, syscalls, block, TCP, procfs and externally measured application data. Each family contributes at most once per candidate. Futex and file/socket API observations share the syscall domain. Throughput, application latency and independent socket deltas share one external domain. A healthy application comparison weakens claims of application impact even if a kernel delay is directly observed. Results with conflicting latency and throughput are deliberately conservative. Known losses are capture-wide and affect candidates using the corresponding family even when the exact loss window is unknown.

## Optional application evidence

Supply an independently measured sidecar only for the same workload phase, process generation and clock domain. The window index and duration must match a fully covered procfs window. Enter a zero completion count only when the application observed that zero. Missing fields stay unavailable. CPU context uses the existing `traceos cpu-context PID` format and can share the sidecar.

```json
{
  "workload": {
    "id": "checkout",
    "boot_id": "replace-with-capture-boot-id",
    "pid_namespace_inode": 1234,
    "origin_monotonic_ns": 3000000000,
    "baseline": {"operations_per_s": 100, "latency_p95_ns": 5000000, "latency_samples": 100},
    "windows": [
      {"tgid": 37, "process_start_ticks": 5, "index": 0, "observed_ns": 1000000000,
       "completed": 60, "latency_p95_ns": 12000000, "latency_samples": 60}
    ]
  }
}
```

The example uses illustrative values. Throughput requires a positive comparable baseline rate and sufficient expected or observed operations. Latency can be supplied alone and requires positive baseline latency and sufficient measured samples on both sides. The default relative throughput loss and latency increase limits are each 0.20. Override `throughput_loss_fraction` or `latency_increase_fraction` separately. An optional nonnegative integer `tcp_retransmit_delta` must be independently differenced across stable sockets of the selected process in that very interval with resets accounted for. A process-wide delta cannot identify which thread's socket retransmitted.

## Implementation cost and validation

The reader scans an aggregate twice so the footer can qualify every inference before output. With N records the scans take O(N) in record parsing operations, or linear time in input bytes. Per window, E entity identities are hash-indexed in expected O(E) time and sorted for deterministic output in O(E log E). The rules evaluate seven candidate types. For a case with V nodes and L edges, building the keyed node table and edge set takes expected O(V + L), and stable serialization takes O(V log V + L log L). Indexing the exported edge list by endpoint enables breadth-first explanation traversal in O(V + L) time and space. Per-process ranking groups witness references by cause. It takes O(E × R + R log R) for R fixed candidate types. Memory holds one aggregate window and its process reports plus the bounded evidence sidecar. Runtime also includes CPU snapshot lookups over the matching process snapshots per applicable witness. A raw capture uses the existing bounded aggregator and temporary disk proportional to its aggregate size.

The verifier runs deterministic fixtures, past WSL2 captures, the healthy/contended CPU pair through both input paths, and a fresh controlled experiment. It also runs prior unit, collector, live workload and captured-data regressions. The current status and measured results are recorded in [VALIDATION.md](../VALIDATION.md).

## Correlation across a timed application phase

The optional diagnose-phase command supplements the existing window analysis with a client-timed interval from the same workload, an independent reference execution, per-thread intersections and source-specific capture quality. It records syscall cost per verified request and can distinguish observed peer pacing from transport delay. Its schema, evidence requirements, replay outcomes, time and space bounds, and limitations are described in the [reliability audit](RELIABILITY.md).
