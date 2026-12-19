# Event processing and aggregation

Use `traceos aggregate --procfs snapshot.ndjson` or `traceos aggregate --kernel kernel.ndjson`. Pass both flags for concurrently collected inputs with matching clock provenance. `--window-ms` controls fixed-width windows, `--reorder-ms` controls the reorder horizon, and `--normalized-out` optionally writes a separate unified NDJSON stream. The aggregate CLI writes NDJSON to standard output.

## Telemetry schema version 1

The input adapters read existing procfs and kernel schema 1. The optional canonical stream starts with `telemetry_meta` and contains `telemetry_event` records with normalized monotonic `t_ns`, source, family, event kind, TGID, nullable task generations, and typed measurement values. A `telemetry_end` record carries capture completeness. Procfs cumulative values are distinct from individual kernel intervals and TCP socket observations. Integer time fields use nanoseconds unless their name identifies ticks or milliseconds.

The aggregate stream starts with `aggregate_meta` and ends with `aggregate_end`, each with schema `traceos.aggregate`, version 1. A `window` includes its half-open time bounds, accepted event counts, quality counters, and process/thread rows. A `gap` represents a contiguous range with no observations. Consumers should inspect the end record before ranking a finding. An absent footer indicates an incomplete aggregate stream.

## Clock and identity

New captures include boot ID, PID namespace inode, tick frequency, monitor start/end, and a zero-offset check for both Linux time-namespace clocks. Combined input requires compatible boot, namespace, tick and clock fields. Kernel event time comes from the BPF monotonic clock. Start monotonic time anchors the timeline, and the minimum observed time supplies the origin for standalone legacy kernel captures without a start marker. Historical files with incomplete clock provenance can be aggregated individually. Even when clocks match, an overlap of zero describes separate observation windows.

Process identity uses TGID plus start ticks. Threads in a standalone kernel capture use their full start timestamp. During a verified join, kernel thread start timestamps convert to the same clock ticks as procfs. If distinct kernel lifetimes share the same tick, the second stays separate and ambiguity is counted. Procfs cannot independently resolve reuse within a single clock tick. Process and thread exit records retire their own identities. A later block completion can still describe a previously attributed request. Entity eviction is counted and can reduce lifecycle or delta continuity.

## Metrics and completeness

Cumulative procfs counters produce deltas only for consecutive valid samples with increasing timestamps and nondecreasing counters. Each delta carries observed nanoseconds and interval counts. Kernel scheduling and service durations, and procfs delta intervals that cross a window boundary, are assigned to the window containing their end. Duration sums therefore represent completed observations. They do not imply a utilization fraction within that window.

Nearest-rank percentiles use up to eight integer subdivisions of each power-of-two band. Each result provides a midpoint estimate and inclusive bounds, clipped to observed extrema. Values below eight nanoseconds have exact buckets. Later bucket widths are at most one eighth of their octave's lower power-of-two boundary. Min, max, sample counts and duration sums are exact for accepted measurements. Small counts can make p95 or p99 equal the maximum; no statistical precision is inferred.

Syscall counts include received completions. They retain observed failures, duration and maximum per syscall number up to the cardinality cap. TCP SRTT samples use the estimated socket RTT, with elapsed request duration stored separately in syscall data. The retransmission value is cumulative and can appear repeatedly for the same socket. Without a stable socket key or reset history, the window reports sample count and maximum snapshot. The unique retransmission count remains null.

Unavailable families, active families with no observations, legacy captures without loss summaries, and observed zero values remain distinct. An active block family with issue events but no completions has null service latency. Reported kernel losses apply to the capture and cannot be assigned to a window by timestamp. The footer tracks malformed, oversized, conflicting, duplicate and late input, source gaps, ring drops, state-map failures, unpaired exits, unmatched identities and entity-cap omissions. Deduplication covers identical normalized events within a bounded recent set. Without source sequence IDs, identical distinct events within that set could be collapsed. Input outside the reorder horizon after an earlier event was emitted is counted as late.

## Complexity

Let N be input records, B the reorder cap, E the entity cap, H the fixed histogram bucket bound (at most 512), and S the fixed syscall cardinality cap (128 numbers per entity per window). Parsing and hashing use bounded records; reorder time is O(N log B) and space O(B) per source. Expected state updates use keyed maps and take O(1) per observation. The two-source merge uses O(1) additional state. At each flush, sorting histogram buckets costs O(E × H log H) for a fixed number of histogram types. Memory is O(B + E × (H + S)), independent of capture duration. Gaps are encoded as ranges, so long idle intervals do not create unbounded output records.
