# Engineering decisions

- Keep the procfs profiler unprivileged. Permission failures are reported as missing observations. Kernel probes run in a separate collector with its own capability and privilege checks.
- Use Linux monotonic nanoseconds for capture timing and keep scheduler counters in their native units until reporting. A process can use more than 100 percent of one core.
- Emit process RSS once and keep task-level scheduler and switch measurements independent. Summing the process and task views would double-count activity.
- Read scheduler waiting time only when the guest reports the scheduler statistics setting enabled. This distinguishes a zero measurement from disabled accounting.
- Keep the first capture format append-friendly. A missing end marker still permits partial summaries and is visible in the result.
- Classify early comparisons as descriptive. A matching workload label and configuration bound the comparison. Repeated experiments and application-level latency and throughput are needed for stronger claims.
