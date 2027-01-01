# TraceOS performance dashboard

## Start the dashboard

Use native Ubuntu with CMake, a C++ compiler, Python with venv support, Node.js 22 or newer, and pnpm. From the native checkout run:

```bash
bash scripts/dashboard.sh
```

Open [http://127.0.0.1:5173](http://127.0.0.1:5173). OpenAPI is at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). The launcher builds the CLI if needed, creates the backend venv as needed, installs the pinned frontend dependency graph with pnpm, runs both services on loopback and stops them on Ctrl+C.

To use another completed native build, set `TRACEOS_CLI=/path/to/build/traceos`. For a new build with eBPF enabled, install the kernel dependencies from README.md and use `TRACEOS_BUILD_EBPF=ON` with a fresh dashboard CLI build directory. If the dashboard CLI is already present, rebuild it explicitly with CMake or choose a different compiled CLI. `TRACEOS_API_PORT` and `TRACEOS_UI_PORT` override ports. `TRACEOS_STATE_DIR` selects the session store and `TRACEOS_API_VENV` selects the backend venv.

## Investigation workflow

1. Use **Process Explorer** to locate a process and inspect its threads. **Profile** carries its PID to **Live Profiler**. Choose a TID subset if needed, enter a workload label, set duration and sampling interval, and start. Stop to finalize the capture early.
2. Live resource charts use procfs observations. Successive CPU samples must belong to the same process generation. Memory is sampled RSS. The SSE client tracks byte cursors and reconnects after an interrupted stream. Reloading the dashboard restores the selected session from browser storage.
3. Collect eBPF separately as described in [API.md](API.md#kernel-instrumentation). Import the completed NDJSON through **Live Profiler** after the matched procfs session ends. An import requires matching process or thread generations, clock domain and overlap. It remains a completed eBPF source in the dashboard.
4. **Overview** selects a session or an existing verification trial and an observation window. **Event Timeline** plots recorded intervals and point observations. Filter by family or TID and narrow the time range to inspect a dense capture. The table opens the raw record. The canvas previews up to 5,000 matching events per range. Raw downloads contain the full stored capture.
5. **Bottleneck Analysis** shows measured threshold findings and available limits. **Root-Cause Analysis** shows supported and tentative explanations with their observation scope, procedures and evidence graph. Select a node using the graph or the evidence selector. The timeline action opens the relevant monotonic time range and witness thread when available.
6. **Session History** searches and filters SQLite-backed sessions, opens details, and provides baseline selection and downloads. **Regression Comparison** uses the descriptive session comparison for resource observations. **Paired experiments** show application throughput, latency percentiles, run spread, qualified paired inference and observed finding changes where the report contains them.
7. **Benchmarks** keeps native runs, historical WSL2 and saved-capture replays identifiable. Reports preserve their original score denominators and null values. Use **Inspect trials** to view captured data from a completed M7 or M7.1 matrix. **Settings** switches the theme and shows local collector capabilities.

## Stitch redesign and evidence mapping

The ten original Stitch exports guided the layout, spacing, palette and typography. Light mode uses the warm surfaces and graphite rail from Stitch. Dark mode and the stored theme preference are available in Settings. The renderer uses local system font fallbacks when IBM Plex is unavailable. No display font, component or script requires an external request.

| Stitch screen | Working dashboard |
| --- | --- |
| Overview | Compact telemetry strip, CPU trend and coverage table beside findings and recent captures. Finding links carry the selected capture, process and window into diagnosis. |
| Live Profiler | Procfs CPU and RSS time series replace the flamegraph panel. Capture settings, stream health, elapsed time and sampled task observations use the actual session. |
| Process Explorer | Browse processes and their known child threads. The selected inspector displays identity, matching capture evidence and profiling actions. |
| Event Timeline | Completed eBPF swimlanes grouped by event or thread generation. Filter the time range, family or TID, select a record and download the full capture. |
| Bottleneck Analysis | Recorded thread wait and threshold measurements appear above ranked contributors. Windows remain distinct and thread intervals can overlap. |
| Root-Cause Analysis | The report graph and supporting measurements sit beside ranked hypotheses and a keyboard-accessible node inspector. Selecting a hypothesis or node changes the evidence in view. |
| Regression Comparison | Saved-session and paired-study selectors, paired bars for available measurements, inference details and differences. The direction filter uses the reported classifications. |
| Session History | Search, filter, select and reopen recorded captures. The metadata inspector shows available report and capture downloads. |
| Benchmarks | The local ledger displays provenance and exit status. M7/M7.1 comparisons use the existing reports. M10 artifacts show measured modes, paired overhead and held-out denominators when the files are present. |
| Settings | Persistent light and dark theme controls alongside read-only session configuration and kernel capability checks. |

TraceOS currently has no sampled call-stack data, named lock ownership, hardware counter summary, per-symbol regression data or preview of current ring utilization. The corresponding Stitch example panels use recorded resource and event observations or explicit unavailable states. The browser preserves the collector's separation between live procfs and completed eBPF. It also preserves request service latency and original-bio latency as different measurements.

## Integration and evidence semantics

Vite proxies same-origin `/api` requests to FastAPI. There is no API privilege escalation. React Query caches bounded read results and invalidates session data after mutations. ECharts renders data on Canvas, with bounded live buffers, chart downsampling and paginated event and session tables. Input APIs, SSE, report downloads and additional read-only archived trial routes are documented in [API.md](API.md). State and captures stay in the local project.

Use the number and evidence labels when interpreting a report. A dash indicates unavailable data, while a measured zero is shown as zero. Procfs reports context switches and runnable time per thread, so a process shows the sum over the threads observed in that window. Summary values use the latest window that contains the measurement. Event counters and capture quality are separate. Scheduler intervals come only from recorded events. TCP SRTT is a point observation. Request service latency and original-bio submission-to-completion latency are separate measurements. A session comparison without independent application timings is descriptive. The paired reports expose available application endpoints and uncertainty.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Backend offline | Open `/docs` on the API port or inspect launcher logs. Check `TRACEOS_CLI` and that the CLI's analysis modules remain beside it. |
| Port already in use | Stop the process that owns the port or start with a different `TRACEOS_API_PORT` and `TRACEOS_UI_PORT`. |
| PID unavailable | Refresh Process Explorer. The backend lists processes visible to its Linux user and PID namespace. |
| Stream reconnecting | Confirm the backend is running. The client renews the connection and resumes from its last observed byte cursor. |
| Kernel import rejected | Compare boot ID, PID namespace, selected generation and time overlap. Complete both captures and choose the original kernel NDJSON. |
| Empty kernel chart | Choose a saved kernel capture and clear restrictive family, TID and time filters. |
| Missing benchmark reports | Check that the verification artifact directories are available. Empty, failed and partially completed runs retain their reported status. |

## Verification commands

Run `bash scripts/test-web.sh` for the archive-free Chromium suite against an isolated session store and empty verification root. The runner uses temporary loopback ports 18000/15173 by default. Override them with `TRACEOS_API_PORT` and `TRACEOS_UI_PORT`. Use the Playwright Chromium installation or set `TRACEOS_CHROME` to an installed executable.

For archived-evidence tests, run these commands with the regular dashboard running and the matching local results under `.traceos-results/`:

```bash
cd frontend
./node_modules/.bin/tsc --noEmit
./node_modules/.bin/vitest run src
./node_modules/.bin/vite build
TRACEOS_CHROME=/usr/bin/google-chrome TRACEOS_NATIVE_RUN=m71.ZbzxVT TRACEOS_M10_RUN=m10-full.CLSm6o ./node_modules/.bin/playwright test
```

Set `TRACEOS_UI_URL` for a non-default UI port. Use `TRACEOS_RESULTS_DIR` to explicitly point the API at another local verification root. Use a Chromium installation from Playwright when `TRACEOS_CHROME` is absent. Set `TRACEOS_SCREENSHOTS` to an existing writable directory to save screenshots. Browser tests exercise independent localhost sessions, so the test runner and backend need to share a PID namespace. Backend integration tests are described in [API.md](API.md#run-the-integration-tests).


The redesigned views were checked in Chromium at 1366×768, 1920×1080 and 390×844 against the original Stitch layouts. Development evidence is under `.traceos-results/native/stitch.ZEWwYK/`. The empty-workspace test uses a real FastAPI instance with a fresh SQLite store and an empty verification root. Set `TRACEOS_EMPTY_WORKSPACE=1` only when the test target has neither sessions nor archived runs. Visual checks used a separately captured short local CPU session and actual native archived evidence.

### Same-machine production smoke

The existing benchmark observer ran one short localhost session and the same 94,531-event imported timeline on both the pre-redesign and redesigned production bundles. Each run used the repository's artificial CPU workload as a real Linux process and verified the original capture hash.

| Observation | Before | After |
| --- | ---: | ---: |
| First process sample after navigation | 261.9 ms | 295.0 ms |
| First visible chart draw | 668.5 ms | 749.1 ms |
| Forced SSE reconnect | 1,006.4 ms | 1,008.1 ms |
| Imported timeline draw | 928.5 ms | 817.9 ms |
| Observed consecutive stream records | 153 | 148 |
| Missing or duplicate records in the observed prefix | 0 | 0 |

These are single-run timing observations. They do not support an overhead or throughput trend. Raw results are in `perf-before/result.json` and `perf-after/result.json` under the redesign evidence directory.
