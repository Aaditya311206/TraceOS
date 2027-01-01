# TraceOS local API

The API provides live procfs profiling, session history, capture analysis and historical verification evidence. FastAPI serves OpenAPI at `/openapi.json` and the interactive reference at `/docs`.

## Start on Ubuntu

From the repository root, build the CLI and install the API dependencies in a virtual environment.

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build -j2
python3 -m venv build/api-venv
build/api-venv/bin/pip install -r backend/requirements.txt
build/api-venv/bin/python -m backend
```

The service listens on `127.0.0.1:8000`. Run as your normal Ubuntu user. `TRACEOS_CLI` selects a different compiled executable and `TRACEOS_STATE_DIR` selects a different private session directory. The defaults are `build/traceos` and `.traceos-state/`. Use one worker per state directory. The workstation's Linux user is the trust boundary. HTTP clients with localhost access can use the session API.

## Sessions

| Method and path | Behavior |
| --- | --- |
| GET /api/health | Check the CLI and SQLite. |
| GET /api/capabilities | Report procfs and CLI availability, BTF readability and external kernel collection mode. Actual hook attachment comes from a kernel capture. |
| GET /api/processes | List selectable processes owned by the service user. Set `pid` to list that process's threads. Name search uses `q`. |
| POST /api/sessions | Create a session and start collection. Returns 201 and the session ID. |
| GET /api/sessions | List newest sessions first. Filter by `status`, selected `pid` or `q` matching name, workload or ID. |
| GET /api/sessions/{id} | Read lifecycle status, selected generations, completion reason and external kernel attachment status. |
| PATCH /api/sessions/{id} | Rename the session with `{"name":"Morning baseline"}`. |
| POST /api/sessions/{id}/stop | Request graceful termination. Poll session detail for the final state. Repeated calls are safe. |
| GET /api/sessions/{id}/stream | Read live procfs NDJSON records framed as SSE telemetry events, followed by a final status event. |

List endpoints support `offset` and `limit` and return `items` and `total`. Use PID and TID values from the process endpoint. Omit `tids` to retain all sampled threads. A TID selection retains those thread generations and the parent process totals. Replace 1234 and 1235 in this example with values from your process list.

```bash
curl -sS http://127.0.0.1:8000/api/processes
curl -sS http://127.0.0.1:8000/api/processes?pid=1234
curl -sS http://127.0.0.1:8000/api/sessions \
  -H 'Content-Type: application/json' \
  -d '{"name":"Morning baseline","workload":"lookup-v1","duration_seconds":30,"interval_ms":250,"targets":[{"pid":1234,"tids":[1235]}]}'
```

The create response includes `id`, `status` initially set to `running`, `targets` with PID and start ticks and selected thread generations, and `kernel_capture_attached` initially set to false. `ended` and `reason` are initially null. `completed` can include a target exit with reason `targets_exited`. A stopped or interrupted session may retain a partial capture. An SSE client can resume using the last record's `Last-Event-ID` header.

```bash
curl -N "http://127.0.0.1:8000/api/sessions/$session/stream"
```

## Kernel instrumentation

Build with `-DTRACEOS_EBPF=ON` and the dependencies in README.md to enable kernel collection. Start the authorized CLI collector in a separate Ubuntu terminal while procfs is recording. Select the same process generations. If the session selects threads, pass their `--tid` values to the external collector. The example captures a whole process session.

```bash
sudo build/traceos kernel --pid 1234 --family all --duration 10 > kernel.ndjson
curl -sS -X PUT "http://127.0.0.1:8000/api/sessions/$session/kernel" \
  -H 'Content-Type: application/x-ndjson' --data-binary @kernel.ndjson
```

Upload when the procfs session reaches a terminal state. The API requires a completed procfs stream, matching boot ID, PID namespace and monotonic clock metadata, an overlapping capture, and matching selected process or thread generations. Uploads cannot replace previous attachments. Uploaded collector flags and counters are caller-supplied evidence. Reported missing families, gaps and errors remain visible. The API runs without sudo and streams live procfs records. Kernel observations become available through metrics, analyses and exports after attachment.

## Metrics, analysis and exports

| Method and path | Behavior |
| --- | --- |
| GET /api/sessions/{id}/metrics | Return CLI procfs summaries, aggregate windows and source quality. Supports `offset` and `limit` for windows. |
| GET /api/sessions/{id}/reports/report | Return CLI CPU, memory, thread and process summaries as a JSON object. |
| GET /api/sessions/{id}/reports/aggregate | Return timestamped windows with CPU and memory evidence plus scheduler, syscall, block and TCP observations when available. |
| GET /api/sessions/{id}/reports/detect | Return raw detector findings and coverage records as a JSON array. |
| GET /api/sessions/{id}/reports/diagnose | Return ranked hypotheses, supporting and contradictory measurements, and missing evidence as a JSON array. |
| GET /api/sessions/{id}/captures/{name} | Download `procfs.ndjson` or the attached `kernel.ndjson`. |
| POST /api/comparisons | Compare two ended procfs sessions using their IDs in `baseline` and `current`. Returns the CLI's descriptive comparison and compatibility reasons. |

Set `download=true` on report endpoints for an attachment filename. The following requests download a JSON diagnosis and compare two sessions.

```bash
curl -OJ "http://127.0.0.1:8000/api/sessions/$session/reports/diagnose?download=true"
curl -sS http://127.0.0.1:8000/api/comparisons \
  -H 'Content-Type: application/json' \
  -d "{\"baseline\":\"$baseline\",\"current\":\"$session\"}"
```

For procfs-only sessions, `kernel_families` contains null for scheduler, syscalls, block and TCP. An attached source exposes individual capability states, accepted event counts, raw emission and drop summaries, and window diagnostics. Inspect the footer's shared-clock overlap, end status and warnings before interpreting a finding. `block.service_latency` measures request issue to completion. `original_bio.submit_to_completion_latency` measures original-bio submission to completion. Histogram availability comes from actual samples. Session comparisons require a user-asserted common workload label and retain the CLI's limitations. Repeated paired comparisons with application outcomes are accessible in archived benchmark results.

## Verification evidence

`GET /api/runs` lists historical runs. Use `environment=native` or `environment=wsl2` and optional `q`, `offset` and `limit`. Run detail at `/api/runs/{environment}/{run}` inventories allowed artifacts. Append `/artifacts/{path}` to read one, `/benchmark` for the paired comparison, or `/diagnostics` for qualified metrics and per-case evidence. Missing reports are explicit. Undefined precision and recall are JSON null. Replay responses identify the original run.

## Storage and limits

SQLite persists lifecycle, input settings and target generations. Capture files live under service-generated session IDs. On restart, sessions left running become interrupted. The worker sends a graceful stop on shutdown and reaps children. Each collector has a maximum duration and capture size. SSE reads at most one NDJSON line at a time from the capture file. Transport backpressure limits the reader without coupling it to collection.

The API supports four active captures, 16 streams, two analyses and two external uploads at a time. Health and capability checks are not analyses, so they answer while reports are being generated. Captures and analysis output are limited to 64 MiB. Kernel imports use a bounded 250,000-event offline aggregate with a processing timeout. Completed captures persist in the configured state directory. Invalid inputs return 422, unavailable session resources return 404 or 409, and concurrency limits return 429. The CLI and API preserve existing diagnostic thresholds.

## Run the integration tests

```bash
build/api-venv/bin/python -B tests/test_backend.py --cli build/traceos -v
```

The default suite checks live sessions and kernel import using a labeled schema fixture. Add `--native-run .traceos-results/native/m71.6o8kL1` when the archived host run is available. This exercises the external upload using matching real procfs and kernel files, including both block latency measurements and their quality metadata.

## Archived trial evidence

`GET /api/runs/{environment}/{run}/trials` returns the completed or retained trial files indexed by original schedule, condition, design and scenario. Each item declares its available asset names. Read an asset through `GET /api/runs/{environment}/{run}/trials/{level}/{study}/{trial}/{asset}`. The allowed assets are aggregate, detect, diagnose, kernel, procfs and application. Unknown trial components and missing files return an error. Archived paths cannot be supplied by the client.

The SSE stream also accepts an optional `cursor` query parameter for clients creating a replacement connection. A supplied `Last-Event-ID` takes precedence. Cursors reference a valid capture record boundary.
