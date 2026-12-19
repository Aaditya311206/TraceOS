"""Local API for TraceOS sessions and archived verification evidence."""
import json
import os
import re
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.sessions import Store, session_routes

from demo.scoring import scores

Environment = Literal["native", "wsl2"]
RESULTS = Path(__file__).resolve().parents[1] / ".traceos-results"
MILESTONE_RUN = re.compile(r"m[0-9]+(?:-[a-z0-9-]+)?\.[a-zA-Z0-9]+")
REPORTS = (
    "benchmark/comparison.json", "experiment/results.json", "standard/results.json",
    "moderate/results.json", "standard-analysis/reliability.json",
    "moderate-analysis/reliability.json", "archive/reliability.json",
)
MEDIA = {".json": "application/json", ".ndjson": "application/x-ndjson", ".log": "text/plain"}


def runs(root, environment):
    directory = root / "native" if environment == "native" else root
    if not directory.is_dir() or directory.is_symlink():
        return {}
    found = {}
    for folder in sorted(directory.iterdir(), key=lambda p: p.lstat().st_mtime_ns, reverse=True):
        if not MILESTONE_RUN.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        if environment == "wsl2":
            log = folder / "validation.log"
            if log.is_symlink() or not log.is_file():
                continue
            with log.open("rb") as stream:
                if b"microsoft-standard-wsl2" not in stream.readline(256).lower():
                    continue
        found[folder.name] = folder
    return found


def summary(folder, environment):
    status = folder / "exit-status.txt"
    exit_status = None
    if status.is_file() and not status.is_symlink() and status.stat().st_size <= 8:
        try:
            with status.open("rb") as stream:
                value = stream.read(9).strip()
        except OSError:
            value = b""
        if value.isdigit() and len(value) <= 3:
            exit_status = int(value)
    return {"environment": environment, "run": folder.name, "exit_status": exit_status}


def artifacts(folder):
    files = {p.name: p for p in folder.iterdir()
             if (p.suffix in (".json", ".ndjson") or p.name == "validation.log")
             and not p.is_symlink() and p.is_file()}
    for report in REPORTS:
        path = folder / report
        if path.resolve().is_relative_to(folder) and not path.parent.is_symlink() and not path.is_symlink() and path.is_file():
            files[report] = path
    return files


def diagnostic_report(folder):
    inventory = artifacts(folder)
    source = inventory.get("replay-source.json")
    provenance = json.loads(source.read_bytes()) if source else {"kind": "verification_run"}
    matrices = {}
    outcomes = []
    for level in ("standard", "moderate"):
        path = inventory.get(f"{level}-analysis/reliability.json")
        if path is None:
            matrices[level] = {"status": "report_missing", "metrics": None}
            continue
        studies = []
        labels = []
        for study in json.loads(path.read_bytes())["studies"]:
            if study["status"] != "complete":
                studies.append({"status": study["status"], "detail": study.get("detail")})
                continue
            cases = []
            for run in study["runs"]:
                phase = run["after"]
                cases.append({"id": run["id"], "condition": run["condition"],
                              "window_verdict": run["before"], "window_ranking": run["old_ranking"],
                              "phase_verdict": phase["verdict"], "supported_causes": phase["supported_causes"],
                              "observed_classification": phase["observed_classification"],
                              "limitations": phase["limitations"], "family_quality": run["quality"],
                              "measurements": run["features"], "window": run["chosen_window"]})
            verdicts = [case["phase_verdict"] for case in cases]
            labels.extend(verdicts)
            studies.append({"scenario": study["scenario"], "status": "complete",
                            "metrics": scores(verdicts), "cases": cases,
                            "peer_pacing": study.get("peer_pacing")})
        outcomes.extend(labels)
        matrices[level] = {"status": "available", "metrics": scores(labels), "studies": studies}
    return {"provenance": provenance, "matrices": matrices,
            "reported_case_metrics": scores(outcomes) if outcomes else None}


def create_app(root: Path = RESULTS, *, state: Path | None = None, cli: Path | None = None) -> FastAPI:
    root = root.resolve()
    store = Store(state or Path(os.environ.get("TRACEOS_STATE_DIR", root.parent / ".traceos-state")).resolve(),
                  (cli or Path(os.environ.get("TRACEOS_CLI", root.parent / "build" / "traceos"))).resolve())
    app = FastAPI(title="TraceOS", version="0.8.0", lifespan=store.lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    app.include_router(session_routes(store))

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)
        return await call_next(request)

    def lookup(environment, run):
        folder = runs(root, environment).get(run)
        if folder is None:
            raise HTTPException(404, "Unknown verification run")
        return folder

    @app.get("/api/runs")
    def list_runs(environment: Environment | None = None, q: str = Query("", max_length=120),
                  offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)):
        environments = [environment] if environment else ["native", "wsl2"]
        return [summary(folder, env) for env in environments for folder in runs(root, env).values()
                if q.casefold() in folder.name.casefold()][offset:offset+limit]

    @app.get("/api/runs/{environment}/{run}")
    def get_run(environment: Environment, run: str):
        folder = lookup(environment, run)
        return {**summary(folder, environment), "artifacts": [
            {"path": name, "size_bytes": path.stat().st_size}
            for name, path in sorted(artifacts(folder).items())
        ]}

    @app.get("/api/runs/{environment}/{run}/diagnostics")
    def get_diagnostics(environment: Environment, run: str):
        folder = lookup(environment, run)
        try:
            return {**summary(folder, environment), **diagnostic_report(folder)}
        except (ValueError, TypeError, KeyError, OSError) as exc:
            raise HTTPException(409, "Diagnostic report is incomplete or unreadable") from exc

    @app.get("/api/runs/{environment}/{run}/benchmark")
    def get_benchmark(environment: Environment, run: str):
        path = artifacts(lookup(environment, run)).get("benchmark/comparison.json")
        if path is None:
            raise HTTPException(404, "Benchmark report unavailable")
        return FileResponse(path, media_type="application/json")

    def trial_assets(folder, level, study, trial):
        design = folder / level
        case = design / study / trial
        paths = {"aggregate": "analysis/aggregate.ndjson", "detect": "analysis/detect.ndjson",
                 "diagnose": "analysis/diagnose.ndjson", "kernel": "telemetry/events.ndjson",
                 "procfs": "telemetry/process.ndjson", "application": "application/measured.json"}
        return {name: case / relative for name, relative in paths.items()
                if (case / relative).resolve() == case / relative and (case / relative).is_file()}

    @app.get("/api/runs/{environment}/{run}/trials")
    def list_trials(environment: Environment, run: str):
        folder = lookup(environment, run)
        trials = []
        for level in ("standard", "moderate", "experiment"):
            for study in sorted((folder / level).glob("study-*")):
                truth = study / "ground-truth.json"
                if truth.resolve() != truth or not truth.is_file():
                    continue
                try:
                    plan = json.loads(truth.read_bytes())
                except (OSError, ValueError):
                    continue
                for item in plan.get("schedule", []):
                    trial = item.get("run", "")
                    if not re.fullmatch(r"r[0-9]{3}", trial):
                        continue
                    assets = trial_assets(folder, level, study.name, trial)
                    if assets:
                        trials.append({"level": level, "study": study.name, "trial": trial,
                                       "scenario": plan.get("scenario"), "condition": item.get("condition"),
                                       "warmup": item.get("warmup"), "assets": sorted(assets)})
        return trials

    @app.get("/api/runs/{environment}/{run}/trials/{level}/{study}/{trial}/{asset}")
    def trial_artifact(environment: Environment, run: str, level: Literal["standard", "moderate", "experiment"],
                       study: str, trial: str, asset: Literal["aggregate", "detect", "diagnose", "kernel", "procfs", "application"]):
        folder = lookup(environment, run)
        if not re.fullmatch(r"study-[0-9]+", study) or not re.fullmatch(r"r[0-9]{3}", trial):
            raise HTTPException(404, "Unknown trial")
        path = trial_assets(folder, level, study, trial).get(asset)
        if path is None:
            raise HTTPException(404, "Trial artifact unavailable")
        return FileResponse(path, media_type=MEDIA[path.suffix], filename=f"{study}-{trial}-{asset}{path.suffix}")

    @app.get("/api/runs/{environment}/{run}/artifacts/{name:path}", response_class=FileResponse)
    def get_artifact(environment: Environment, run: str, name: str):
        path = artifacts(lookup(environment, run)).get(name)
        if path is None:
            raise HTTPException(404, "Unknown verification artifact")
        return FileResponse(path, media_type=MEDIA[path.suffix])

    return app


app = create_app(Path(os.environ.get("TRACEOS_RESULTS_DIR", RESULTS)),
                 state=Path(os.environ.get("TRACEOS_STATE_DIR", RESULTS.parent / ".traceos-state")).resolve(),
                 cli=Path(os.environ.get("TRACEOS_CLI", RESULTS.parent / "build" / "traceos")).resolve())
