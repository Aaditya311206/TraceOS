# TraceOS

TraceOS is a Linux performance profiler for selected processes and threads. It connects live CPU and memory samples with recorded scheduler, syscall, block I/O and TCP evidence. Follow a finding to the observations that support it, with capture gaps and competing explanations visible along the way.

![TraceOS Overview with recorded CPU, memory, probe coverage and findings](docs/images/overview.png)

## Highlights

TraceOS helps answer "why is this process slow?" It records what a Linux process did, points to likely bottlenecks, and shows the evidence for and against each one.

- **Kernel tracing with eBPF.** Records CPU scheduling, system calls, disk I/O and TCP activity for the processes you choose, and counts any event it could not keep.
- **Full stack.** C++20 collectors, a Python analysis engine, a FastAPI and SQLite backend with live streaming, and a ten-page React and TypeScript dashboard.
- **Works without root.** CPU and memory profiling need no special privileges. Only kernel tracing does.
- **Automated checks.** GitHub Actions builds the project, runs the native, API and browser tests, and compiles the eBPF programs. Tests that load eBPF need root and run separately.

| Verified result | Measurement |
| --- | --- |
| Disk I/O tracing | All 384 expected events from 128 requests, with zero dropped, on plain NVMe and through dm-crypt |
| Sustained tracing | 223,463 events from a one-second capture, with zero dropped |
| CPU time accuracy | Within 0.2% of the kernel's own counter over a three-second workload |
| Diagnosis on 48 unseen test cases | 38 had enough evidence to judge. All 10 problems it reported were correct, and it missed 8 others. |

These are controlled tests on one machine. [Tracing and accuracy tests](VALIDATION.md#original-bio-completion-on-plain-nvme) · [Diagnosis study](BENCHMARKS.md#privileged-native-host-audit)

![Root-cause view linking measurements to a scheduling delay and listing the evidence still missing](docs/images/diagnosis.png)

## How it stays trustworthy

- **Process attribution.** Capture filters track process and thread generations so reused IDs do not silently merge two lifetimes.
- **Traceable diagnoses.** Ranked hypotheses link to measurements, missing evidence, contradictions and the corresponding timeline.
- **Comparable results.** Paired comparisons report workload impact and uncertainty. Source coverage, failed ring reservations and incomplete pairing remain visible.
- **Local workflow.** Capture and compare sessions on loopback, inspect completed kernel traces and download evidence. Procfs profiling works without elevated privileges.

[Timeline screenshot](docs/images/timeline.png) · [Screenshot provenance](docs/images/README.md)

## Architecture

```mermaid
flowchart LR
    P["Selected Linux process or thread"] --> C["C++20 procfs sampler"]
    P --> K["External libbpf collector"]
    C --> S["FastAPI session and file-backed SSE"]
    S --> R["React dashboard"]
    S --> D["SQLite metadata"]
    C --> N["NDJSON captures"]
    K --> N
    N --> A["Python aggregation and analysis CLI"]
    A --> S
```

| Layer | Stack |
| --- | --- |
| Collection | C++20, Linux procfs, optional Clang/LLVM eBPF with libbpf and CO-RE |
| Evidence and analysis | NDJSON, Python, bounded event ordering, windowed metrics and paired comparisons |
| Local services | FastAPI, Uvicorn, SQLite and server-sent events |
| Dashboard | React, TypeScript, Vite, ECharts and TanStack Query |

[Architecture and data model](ARCHITECTURE.md) · [Kernel probe guide](docs/KERNEL.md) · [Root-cause ranking](docs/ROOT_CAUSE.md) · [Regression comparison](docs/REGRESSION.md) · [Local API](docs/API.md) · [Design decisions](DECISIONS.md) · [Concepts](CONCEPTS.md) · [Troubleshooting](TROUBLESHOOTING.md)

## Quick start

Run from the root of the checkout on Ubuntu. The CLI uses a C++20 compiler, CMake and Python 3. The dashboard also needs Node.js 22.13+ and pnpm.

```bash
sudo apt install build-essential cmake python3 python3-venv curl
cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release
cmake --build build/release --parallel 2
build/release/traceos doctor
```

### CLI demo

Read a sanitized procfs example in a fresh checkout, or generate a new three-second capture with the demo script.

```bash
build/release/traceos report examples/captures/interview-procfs.ndjson
bash scripts/interview.sh
```

The sample retains a real controlled worker's observed CPU and memory deltas. [Example provenance](examples/captures/README.md)

### Dashboard demo

With Node.js available, install pnpm if necessary and run the launcher.

```bash
npm install --global pnpm@12.30.1
bash scripts/dashboard.sh
```

Open [TraceOS on localhost](http://127.0.0.1:5173). In a second terminal, run `bash scripts/interview.sh --dashboard`. Enter the printed PID in **Live Profiler**, start a 15-second session at 100 ms and observe CPU and RSS. Stop or wait for completion. In **Session History**, reopen the session and download its report.

The launcher installs the locked frontend dependencies into the checkout and creates a Python venv under `build/`. The API and dashboard bind to loopback. Empty history and unavailable archive reports are expected on a fresh checkout. [Dashboard guide](docs/DASHBOARD.md) · [Three-minute demo](docs/DEMO.md#three-minute-walkthrough)

### Optional eBPF collection

```bash
sudo apt install clang llvm bpftool pkg-config libbpf-dev libelf-dev libzstd-dev
cmake -S . -B build/ebpf -DCMAKE_BUILD_TYPE=Release -DTRACEOS_EBPF=ON
cmake --build build/ebpf --parallel 2
```

An authorized operator runs the collector separately. Hook availability depends on kernel BTF and privileges. The dashboard can inspect a completed, matching capture after import. [Collection and import instructions](docs/API.md#kernel-instrumentation)

## Verified benchmark results

These historical native Ubuntu measurements are from revision `36a1aa6c3023b7f5bee8b064f2e40b8743962866`. The full profiling study used the dashboard available at that revision. The current dashboard has a separate short production check in the dashboard guide.

| Host validation | Result |
| --- | --- |
| Fixed-rate loopback correctness | 14,400 verified replies at 240 requests/s, zero failed or missed requests across all five modes |
| Scheduler-only eBPF vs workload alone | Median paired worker throughput loss −2.97% and server p95 latency change +8.82% over eight blocks per workload. Both intervals crossed zero. |
| FastAPI plus browser vs workload alone | Median paired worker throughput loss +12.18%, 95% interval +0.58% to +16.16% on this host |
| Normally drained syscall burst | 15,017 delivered events in 3.04 s, zero ring drops, two unpaired exits |
| Stalled syscall consumer | 101,038 ring drops from 120,016 reservation attempts |
| Held-out phase diagnoses | 38/48 qualified, 10 true positives, 20 true negatives, 0 false positives, 8 false negatives and 10 inconclusive |

A controlled direct-I/O check delivers all 384 block events for its 128 requests with zero ring drops, both on a plain NVMe disk and through dm-crypt. [Block validation](VALIDATION.md#original-bio-completion-on-plain-nvme)

The overhead study used short runs on one battery-powered host. Fixed-rate success does not establish maximum service throughput. Held-out precision was 10/10 and qualified recall was 10/18. [Study design and limitations](BENCHMARKS.md#privileged-native-host-audit) · [Validation](VALIDATION.md#final-milestone-audit)

## Testing

```bash
ctest --test-dir build/release --output-on-failure
pnpm --dir frontend install --frozen-lockfile --ignore-scripts
pnpm --dir frontend test
pnpm --dir frontend build
pnpm --dir frontend exec playwright install chromium
bash scripts/test-web.sh
build/dashboard-venv/bin/python -B tests/test_backend.py --cli build/release/traceos -v
```

Install browser system dependencies with `playwright install --with-deps chromium`, or set `TRACEOS_CHROME` to a compatible Chrome binary. API integration verifies the kernel import contract with test-only schema vectors and accepts an optional native archive. GitHub Actions runs native Release and ASan/UBSan, API, TypeScript, frontend units and Chromium. It also compiles the optional eBPF collector when runner BTF is available. [CI workflow](.github/workflows/ci.yml) · [Archive-based tests](docs/DASHBOARD.md#verification-commands) · [Publication review](docs/RELEASE.md)

## Known limitations

- Procfs is sampled. Runnable delay and short-lived tasks can be unavailable in a capture.
- Kernel telemetry depends on attached hooks and bounded buffers. Ambiguous device-mapper lineage remains unassigned. Request service and original-bio latency describe different intervals.
- Diagnostics can be tentative or inconclusive. A syscall frequency increase alone does not establish cause. A paced loopback peer supplies no transport-path ground truth.
- The dashboard previews up to 5,000 kernel events and can download the full capture. Longer browser sessions and final SSE delivery through capture shutdown have limited evidence.
- Historical benchmark and replay scripts require their original archives. Installation, the sample report, the live demo and the standard tests work from a source-only checkout.

## License

Original user-space code, supporting tools and shared headers are MIT-licensed.
The in-kernel eBPF program in `bpf/traceos.bpf.c` is GPL-2.0-only.
Third-party terms apply to their respective dependencies and materials.
[License scope](LICENSE) · [MIT text](LICENSES/MIT.txt) · [GPL-2.0-only text](LICENSES/GPL-2.0-only.txt)
