# Publication review

TraceOS builds and runs from a source-only native Ubuntu checkout. The repository contains the profiler, dashboard, tests, three reviewed dashboard PNGs, and one sanitized measured CLI sample. Runtime captures, session databases, generated files, browser traces and dependency trees stay ignored. Standard CI has no capture or test artifact upload.

## Source and history

- `17e19aa` checkpoints the Stitch redesign. The current release tree removes personal development paths. A pattern scan across the checked tree and reachable history found workstation paths in older commits. It found no matches for the checked credential patterns, private-key blocks, binaries or databases. Pattern scans provide limited coverage.
- The author's unpublished local history keeps the original commits and benchmark revisions. The public `main` branch starts from a single-commit snapshot of the reviewed source tree and was named `github-release-review` at first publication. This permits review of the publication tree without the older local paths. The benchmark hashes still identify the original measured revisions.
- The only tracked NDJSON is the sanitized, three-second [offline CLI example](../examples/captures/README.md). The archive-free API test makes explicitly synthetic kernel rows in its isolated store to check the schema. Historical captures and session databases were not copied into the publication tree.
- Runtime dependencies remain FastAPI and Uvicorn for the web service, with React, TanStack Query, ECharts and Lucide for the dashboard. Browser automation, bundling and validation tools are development dependencies. Native eBPF tools are optional for the default CLI and dashboard.

## Verification boundaries

The clean checkout starts with no session database and no benchmark archives. The dashboard was exercised at loopback with its documented launcher. The interview worker was captured live through the Vite proxy, with SSE completion and a downloadable CLI report. The historical archive checks ran separately against the existing local artifacts.

| Check | Local result |
| --- | --- |
| CTest Release, ASan/UBSan and CO-RE-enabled build | 10/10 in each |
| Benchmark unit tests | 6/6 |
| HTTP API | Three archive-free and four with the optional native archive |
| TypeScript, frontend units and production build | Passed, 7/7 unit tests |
| Playwright | Three archive-free workflows in pinned Chromium and two native archive workflows in installed Chrome |
| Historical replay | Saved aggregate, detection, diagnosis, regression, relocated M6 and legacy phase scoring ran successfully |
| Interview demo | CLI report, active worker selection, live SSE completion and report export verified |

Evidence is under `.traceos-results/native/release.P8PNwW/`. The tests used independent stores and loopback ports. An early parallel Chrome check collided with the default Playwright output directory. The runner assigns unique output directories and the final pinned Chromium check passed.

The hosted workflow adds source-only native Release and ASan/UBSan, backend HTTP integration, frontend type checks, unit tests, production build and Chromium. The optional CO-RE build checks readable runner BTF. Local validation executed the jobs' build and test steps on Ubuntu. A hosted Actions run still requires GitHub.

Live privileged capture and the full measured studies use their existing native host evidence. The release check rebuilt the collector, but did not rerun privileged attach or produce new benchmark claims. A later check ran the complete privileged suite on kernel 7.0 in a disposable guest. [Results](../VALIDATION.md#original-bio-completion-on-plain-nvme) The known kernel BTF timestamp warning occurred during the local eBPF build. All four collector objects built and the native tests passed. Vite still reports a size warning for the lazy chart chunk.

## Publication decisions

The publication branch uses the approved MIT and GPL-2.0-only scopes described in [LICENSE](../LICENSE). This review records the local validation and screenshot review performed before publication.
