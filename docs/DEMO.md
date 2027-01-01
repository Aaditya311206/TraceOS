# Demonstrations

## Three-minute walkthrough

This needs no special privileges. Start `bash scripts/dashboard.sh` and open [the dashboard](http://127.0.0.1:5173). Then run this from a second terminal in the checkout:

```bash
bash scripts/interview.sh --dashboard
```

1. **Capture.** The script profiles a small CPU workload for three seconds and prints a report with CPU use and memory. It then keeps the workload running for up to three minutes and prints its PID.
2. **Profile.** Enter the PID in **Live Profiler**. Start a 15-second capture at 100 ms and watch CPU, memory and the observed threads. Wait for completion, reopen the session in **Session History** and download its report.
3. **Investigate.** Open **Root-Cause Analysis**. A short CPU capture has no kernel data, so it normally reports insufficient evidence. The [screenshots](images/README.md) show the same views with recorded eBPF events.

Press Ctrl+C in the second terminal to stop the workload.

## Controlled server experiments

These compare an inefficient and a corrected version of a local server. Kernel tracing needs root. In Ubuntu, from the repository root, run one experiment:

```sh
bash scripts/demo.sh --scenario lock --pairs 2
```

The script prints the results directory, builds the C++20 binaries on Linux, then requests approval for the kernel collector. Read `experiment/summary.txt` for the observed outcome. Open a trial's `analysis/diagnose.txt` for the actual ranking, its missing evidence and alternative explanations. Open `study-1/comparison.txt` for the independently measured application changes. A two-pair run gives descriptive results. The full verification command runs all six scenarios with one warm-up per condition and three measured pairs each.

## What the server does

A client sends an eight-byte lookup frame to an IPv4 loopback listener. A pool of workers accepts connections, folds a deterministic 4 KiB record and replies with its 32-bit checksum. Each connection serves one request. All 64 records have stable contents. The client computes its answer table before timing, checks every reply and records a latency only for verified completions. The Linux protocol test also checks every key in every available variant with a separate Python implementation.

| Scenario | Inefficient treatment | Corrected counterpart | Target diagnosis and attribution boundary |
| --- | --- | --- | --- |
| CPU | Three redundant maintenance threads compete with request workers on one allowed CPU | Remove the redundant threads and keep workers on the same CPU | CPU contention. Runnable delay is related evidence. Shared capacity alone cannot identify which competitor delayed a request. |
| Lock | Hold one mutex across independent 6 ms waits and record folds | Perform the same wait and fold independently | Synchronization wait. Futex timing may include unrelated waits. Its telemetry cannot name this mutex. |
| Syscall | Recheck the process identity with 96 real system calls per lookup | Perform the invariant check once | Excessive kernel interaction. High frequency must also meet the elapsed-time gate. |
| Disk | Synchronously read the selected 4 KiB page with O_DIRECT for each fold of the immutable record | Serve the identical preloaded, verified immutable page from memory | Storage wait. The block probe sees selected single-bio requests. Fast guest service or a cache miss alone may fall below the evidence gate. |
| Schedule | Yield between record folds while sharing a CPU with a runnable maintenance thread | Complete the same folds without the yields. The maintenance thread runs in both variants | Scheduling delay. The guest scheduler can immediately redispatch a yielding task. |
| Network | Perform four redundant peer-confirmation round trips before returning the checksum | Send the response directly | Network wait. Delay is deliberately introduced at the application peer. Loopback SRTT may stay low. A high application latency does not establish packet loss or network-path congestion. |

Both variants have the same server worker count, client, offered request schedule, checksums, logical lookup and CPU placement within a study. CPU and schedule use 192 folds per request in the standard experiments. The other studies use 24. Each scheduled slot selects the same key in both variants. Under overload, a client lane can miss a slot. The report preserves this difference in delivered load. Equivalent work is checked per completed request. The disk study creates an anonymous file on a verified native ext4/XFS block device, seeds and reads it back before readiness, and records the device identity. Unsupported storage setups retain the actual preflight reason.

## Reproducing an experiment

For a full matrix use `bash scripts/demo.sh`. Select one of `cpu`, `lock`, `syscall`, `disk`, `schedule`, or `network` with `--scenario`. Configure `--workers`, `--concurrency`, `--rate` (aggregate offered requests per second), `--duration-ms`, `--pairs`, and optionally `--seed`. The default is four workers, eight client lanes, 240 offered requests/s and a two-second application phase. Use `--primary throughput_ops_s` to prespecify throughput instead of the default request p95. The comparison reports both outcomes. Independent paired inference requires at least six non-tied measured pairs.

For an already-built tree, run:

```sh
sudo -v
python3 -B demo/experiment.py --build /path/to/linux-build --output /path/to/new-results --scenario cpu --pairs 3
```

For a manual protocol demonstration, start the server, then substitute its printed ephemeral port in the client command in a second Ubuntu terminal:

```sh
./traceos-demo-server --scenario syscall --variant inefficient --workers 4 --port 0
./traceos-demo-client --port PORT --concurrency 8 --rate 240 --duration-ms 2000
```

The client measures monotonic time immediately before connecting through receipt of a checked response. It reports successful completions per timed second, failed requests, wrong replies, offered slots, missed slots, and the raw successful-request latency array. The interval includes draining in-flight work. Scheduled slots missed by a busy client have a separate count and no fabricated latency. This is a paced client with bounded concurrency. Its successful-request tails can understate overload. Server completion and failure counters provide an independent consistency check. Transport failures remain in the measured outcome. Wrong checksums fail correctness verification. Request latency describes successful replies and must be interpreted alongside failures and missed slots.

## Reading evidence

The harness starts a fresh server for each trial and selects its exact process generation. It waits for kernel readiness and a live procfs sample before launching the client. Both source spans must cover the application phase. The blind aggregate uses one-second windows. The detector and diagnostic engine receive the aggregate and CPU context using their existing defaults. Workload ground truth, variant names and expected causes are confined to experiment control and subsequent scoring. A process-level application sidecar associates the client's observed workload with the serving generation for regression comparison. It supplies no per-request kernel attribution.

- `ground-truth.json` holds the treatment assignment, predeclared hypothesis, settings for disk where applicable, and seeded within-pair order.
- `rNNN/application/` contains server counters, client observations and the clock-bound application sidecar.
- `rNNN/telemetry/` contains raw procfs and eBPF captures, collector stderr and process CPU context.
- `rNNN/analysis/` contains the aggregate, detector findings, diagnostic graphs, and human-readable reports.
- `rNNN/assessment.json` records the actual ranking, measured support, contrary or missing evidence, family coverage and event loss.
- `A.json` and `B.json` feed the regression comparator. A is corrected and B is inefficient. `comparison.json` and `comparison.txt` retain the measured differences, uncertainty and explanatory evidence. Warm-ups are retained and excluded from comparison statistics.
- `results.json` and `summary.txt` collect the study outcomes. Infrastructure failures and incompatible comparisons are recorded separately.

Scoring uses the original process diagnosis for the eBPF-containing window with greatest overlap with the timed workload. Ties prefer broader source coverage and then the earlier window. This rule is independent of which cause ranked highest. The report records all ranked candidates, including tentative ones. Only supported candidates count toward a match. A related cause is identified separately. For a corrected run, a supported target cause counts as a false positive against the experimental label. Other mechanisms could actually affect the control and are reported as off-target observations.

A positive intervention can yield a false negative. The targeted metric may remain below a gate, or available probes may lack an independent progress witness. Source loss or missing required instrumentation can make a label inconclusive. The unqualified observation is retained alongside its coverage-qualified verdict. An unexpected diagnosis is valid experiment output. No rule or threshold is tuned to guarantee a hit. Demonstration accuracy and profiling overhead require measurements of their own.

The server binds exclusively to loopback and limits worker count, backlog, request size, I/O deadlines and lifetime. The client bounds offer rate, concurrency and duration. The harness uses fresh directories and drains kernel output continuously. A 96 MiB per-trial raw kernel limit, cumulative output-budget checks and disk headroom bound collection. Exceeding the raw limit fails the trial and retains its prefix. Partial studies do not contribute a completed comparison.
