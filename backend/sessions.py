"""Manage unprivileged TraceOS processes and persisted session evidence."""
import asyncio
from contextlib import asynccontextmanager, closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator

ID = Annotated[int, Field(strict=True, gt=0, le=2**31-1)]
SessionId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Status = Literal["running", "stopping", "completed", "stopped", "failed", "interrupted"]
TERMINAL = {"completed", "stopped", "failed", "interrupted"}
BYTE_LIMIT = 64 * 1024 * 1024
LINE_LIMIT = 8192
MAX_ACTIVE = 4
MAX_STREAMS = 16
FILES = {"procfs.ndjson", "kernel.ndjson"}
FAMILIES = {"scheduler", "syscalls", "block", "tcp"}


class Target(BaseModel):
    pid: ID
    tids: list[ID] = Field(default_factory=list, max_length=64)


class NewSession(BaseModel):
    targets: list[Target] = Field(min_length=1, max_length=8)
    name: str = Field(min_length=1, max_length=120)
    workload: str = Field(min_length=1, max_length=120, pattern=r"^[ -~]+$")
    duration_seconds: int = Field(default=10, ge=1, le=300)
    interval_ms: int = Field(default=250, ge=50, le=10000)

    @model_validator(mode="after")
    def unique_targets(self):
        if (len({t.pid for t in self.targets}) != len(self.targets)
                or any(len(set(t.tids)) != len(t.tids) for t in self.targets)):
            raise ValueError("PIDs and each target's TIDs must be unique")
        return self


class RenameSession(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class Comparison(BaseModel):
    baseline: SessionId
    current: SessionId


def process_info(pid, tid=None):
    proc = Path("/proc") / str(pid)
    if tid is not None:
        proc = proc / "task" / str(tid)
    try:
        if proc.stat().st_uid != os.geteuid():
            return None
        data = (proc / "stat").read_text(errors="replace")
        prefix, fields = data.rsplit(")", 1)
        stat = fields.split()
        if stat[0] in ("Z", "X"):
            return None
        return {"id": tid if tid is not None else pid, "name": prefix.split("(", 1)[1],
                "state": stat[0], "start_ticks": int(stat[19])}
    except (OSError, ValueError, IndexError):
        return None


def selected_targets(spec):
    targets = []
    for target in spec.targets:
        process = process_info(target.pid)
        if process is None:
            raise HTTPException(404, f"Process {target.pid} is unavailable to the service user")
        threads = []
        for tid in target.tids:
            thread = process_info(target.pid, tid)
            if thread is None:
                raise HTTPException(404, f"Thread {tid} is unavailable in process {target.pid}")
            threads.append(thread)
        targets.append({"pid": target.pid, "start_ticks": process["start_ticks"], "threads": threads})
    return targets


class Store:
    def __init__(self, root, cli):
        self.root, self.cli = root, cli
        self.tasks = {}
        self.stop_requests = set()
        self.children = {}
        self.streams = 0
        self.analysis_slots = asyncio.Semaphore(2)
        self.uploads = set()

    @asynccontextmanager
    async def lifespan(self, _app):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.root / ".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Session storage already has a running API worker") from exc
            self.execute("""CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, workload TEXT NOT NULL,
                targets TEXT NOT NULL, duration_seconds INTEGER NOT NULL, interval_ms INTEGER NOT NULL,
                status TEXT NOT NULL, started REAL NOT NULL, ended REAL, reason TEXT
            )""")
            self.execute("""UPDATE sessions SET status='interrupted', ended=?, reason='server_restarted'
                            WHERE status IN ('running', 'stopping')""", (time.time(),))
            try:
                yield
            finally:
                for sid in list(self.tasks):
                    self.stop(sid)
                await asyncio.gather(*list(self.tasks.values()), return_exceptions=True)

    def execute(self, sql, args=()):
        with closing(sqlite3.connect(self.root / "sessions.sqlite3")) as db, db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(sql, args)]

    def folder(self, sid):
        return self.root / sid

    def get(self, sid):
        rows = self.execute("SELECT * FROM sessions WHERE id=?", (sid,))
        if not rows:
            raise HTTPException(404, "Unknown profiling session")
        row = rows[0]
        row["targets"] = json.loads(row["targets"])
        row["kernel_capture_attached"] = (self.folder(sid) / "kernel.ndjson").is_file()
        return row

    def start(self, spec, targets):
        if len(self.tasks) >= MAX_ACTIVE:
            raise HTTPException(429, "Concurrent profiling limit reached")
        if not self.cli.is_file() or not os.access(self.cli, os.X_OK):
            raise HTTPException(503, "TraceOS CLI is unavailable")
        sid = uuid4().hex
        self.folder(sid).mkdir(mode=0o700)
        self.execute("""INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, 'running', ?, NULL, NULL)""",
                     (sid, spec.name, spec.workload, json.dumps(targets), spec.duration_seconds,
                      spec.interval_ms, time.time()))
        self.tasks[sid] = asyncio.create_task(self.collect(sid, spec, targets))
        return self.get(sid)

    def stop(self, sid):
        if sid in self.tasks:
            self.stop_requests.add(sid)
            self.execute("UPDATE sessions SET status='stopping' WHERE id=?", (sid,))
            child = self.children.get(sid)
            if child and child.returncode is None:
                try:
                    child.terminate()
                except ProcessLookupError:
                    pass

    async def collect(self, sid, spec, targets):
        command = [str(self.cli), "profile", "--duration", str(spec.duration_seconds),
                   "--interval-ms", str(spec.interval_ms), "--workload", spec.workload]
        expected = {target["pid"]: target for target in targets}
        for pid in expected:
            command.extend(("--pid", str(pid)))
        status, reason = "failed", "collector_error"
        child = None
        try:
            if sid in self.stop_requests:
                status, reason = "stopped", "before_capture"
                return
            child = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.DEVNULL, limit=LINE_LIMIT)
            self.children[sid] = child
            if sid in self.stop_requests and child.returncode is None:
                child.terminate()
            with (self.folder(sid) / "procfs.ndjson").open("xb") as out:
                pending = set(expected)
                ended = None
                async with asyncio.timeout(spec.duration_seconds + 6):
                    while line := await child.stdout.readline():
                        row = json.loads(line)
                        kind = row["type"]
                        if kind == "lifecycle" and row["event"] in ("process_seen", "target_unavailable"):
                            pid = row["pid"]
                            if pid in pending:
                                if row["process_start_ticks"] != expected[pid]["start_ticks"]:
                                    reason = "target_generation_changed_or_unavailable"
                                    break
                                pending.remove(pid)
                        if kind == "sample" and pending:
                            raise ValueError("collector emitted samples before confirming all targets")
                        if row.get("tid") and (target := expected.get(row.get("pid"))) and target["threads"]:
                            if not any(row["tid"] == t["id"] and row.get("task_start_ticks") == t["start_ticks"]
                                       for t in target["threads"]):
                                continue
                        if kind == "end":
                            ended = row["reason"]
                        if out.tell() + len(line) > BYTE_LIMIT:
                            reason = "capture_byte_limit"
                            break
                        out.write(line)
                        out.flush()
                    else:
                        rc = await child.wait()
                        if not rc and ended is not None and not pending:
                            status = "stopped" if sid in self.stop_requests else "completed"
                            reason = ended
                        elif sid in self.stop_requests:
                            status, reason = "stopped", "incomplete_capture"
        except TimeoutError:
            reason = "collector_timeout"
        except (OSError, ValueError, TypeError, KeyError):
            pass
        finally:
            try:
                await reap(child)
                self.execute("UPDATE sessions SET status=?, ended=?, reason=? WHERE id=?",
                             (status, time.time(), reason, sid))
            finally:
                self.children.pop(sid, None)
                self.stop_requests.discard(sid)
                self.tasks.pop(sid, None)

    async def command(self, *args):
        if self.analysis_slots.locked():
            raise HTTPException(429, "Concurrent analysis limit reached")
        async with self.analysis_slots:
            return await self.run(*args)

    async def doctor(self):
        # The dashboard polls this. It must not fail, or block a report, while analyses run.
        return bytes(await self.run("doctor")).decode()

    async def run(self, *args):
        child = None
        try:
            child = await asyncio.create_subprocess_exec(str(self.cli), *map(str, args),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            output = bytearray()
            async with asyncio.timeout(45):
                while chunk := await child.stdout.read(65536):
                    if len(output) + len(chunk) > BYTE_LIMIT:
                        raise HTTPException(413, "Analysis exceeded size limit")
                    output.extend(chunk)
                if await child.wait():
                    raise HTTPException(409, "TraceOS could not analyze this evidence")
            return output
        except FileNotFoundError as exc:
            raise HTTPException(503, "TraceOS CLI is unavailable") from exc
        except TimeoutError as exc:
            raise HTTPException(504, "TraceOS analysis timed out") from exc
        finally:
            await reap(child)


async def reap(child):
    if child is None or child.returncode is not None:
        return
    try:
        child.kill()
    except ProcessLookupError:
        pass
    # Drain the pipe concurrently with wait, including when the reader stopped at a limit.
    await child.communicate()


def usable_capture(store, sid):
    session = store.get(sid)
    if session["status"] not in TERMINAL:
        raise HTTPException(409, "Wait for the capture to end")
    path = store.folder(sid) / "procfs.ndjson"
    if not path.is_file() or not path.stat().st_size:
        raise HTTPException(409, "This session has no procfs evidence")
    return session, path


def capture_records(path):
    with path.open("rb") as stream:
        while line := stream.readline(LINE_LIMIT+1):
            if len(line) > LINE_LIMIT:
                raise ValueError("Oversized telemetry record")
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("Expected a telemetry object")
            yield row


def validate_kernel(path, procfs, session):
    """Bind a separately captured TGID or TID stream to the stored capture and selected generations."""
    proc = capture_records(procfs)
    header = next(proc, {})
    ends = [row["ts_ns"] for row in proc if row["type"] == "end"]
    records = capture_records(path)
    kernel = next(records, {})
    targets = {item["pid"]: item for item in session["targets"]}
    if (kernel.get("type") != "kernel_meta" or kernel.get("schema") != 1 or len(ends) != 1
            or kernel.get("filter") not in ("tgid", "tid")
            or any(kernel.get(k) is None or kernel[k] != header.get(k) for k in
                   ("boot_id", "pid_namespace_inode", "clock", "ticks_per_second", "embedded_monotonic_offset_zero"))):
        raise ValueError("Clock provenance mismatch or incomplete procfs capture")
    start = kernel["started_ns"]
    if type(start) is not int or not 0 <= start < ends[0]:
        raise ValueError("No overlap with procfs")
    declarations = set()
    expected = {(pid, t["id"], t["start_ticks"]) for pid, target in targets.items() for t in target["threads"]}
    ended = False
    for row in records:
        kind = row["type"]
        if ended:
            raise ValueError("Records after kernel trailer")
        if kind == "kernel_target":
            pid, tid = row["tgid"], row["tid"]
            if pid not in targets or row["process_start_ticks"] != targets[pid]["start_ticks"]:
                raise ValueError("Wrong process generation")
            if kernel["filter"] == "tid":
                if (pid, tid, row["task_start_ticks"]) not in expected:
                    raise ValueError("Wrong thread generation")
            elif tid or targets[pid]["threads"]:
                raise ValueError("Thread selection requires a matching TID capture")
            if (pid, tid) in declarations:
                raise ValueError("Duplicate kernel target")
            declarations.add((pid, tid))
        elif kind == "kernel_event":
            pid, tid, birth = row["tgid"], row["tid"], row["task_start_ns"]
            if (type(pid) is not int or type(tid) is not int or type(birth) is not int or birth <= 0
                    or ((pid, tid) if kernel["filter"] == "tid" else (pid, 0)) not in declarations):
                raise ValueError("Event outside selected target")
            if kernel["filter"] == "tid" and (pid, tid, birth // (10**9 // header["ticks_per_second"])) not in expected:
                raise ValueError("Event outside selected thread generation")
        elif kind == "kernel_end":
            if type(row["ts_ns"]) is not int or row["ts_ns"] <= max(start, header["started_ns"]):
                raise ValueError("No overlap with procfs")
            ended = True
    if not declarations or not ended:
        raise ValueError("Incomplete kernel capture")


def session_routes(store):
    router = APIRouter(prefix="/api")

    @router.get("/health")
    async def health():
        try:
            doctor = await store.doctor()
        except HTTPException as exc:
            raise HTTPException(503, "TraceOS CLI health check failed") from exc
        store.execute("SELECT 1")
        return {"status": "ok", "cli": str(store.cli), "doctor": doctor}

    @router.get("/capabilities")
    async def capabilities():
        available = store.cli.is_file() and os.access(store.cli, os.X_OK)
        doctor = await store.doctor() if available else None
        return {
            "procfs": {"available": doctor is not None, "live": True, "details": doctor},
            "kernel": {"mode": "external_capture", "families": sorted(FAMILIES),
                       "collector_built": os.access(store.cli.with_name("traceos-kernel"), os.X_OK),
                       "btf_readable": os.access("/sys/kernel/btf/vmlinux", os.R_OK),
                       "attachment_status": "verify_in_external_capture"},
        }

    @router.get("/processes")
    def processes(pid: Annotated[int | None, Query(gt=0)] = None,
                  q: Annotated[str, Query(max_length=120)] = "",
                  offset: Annotated[int, Query(ge=0)] = 0,
                  limit: Annotated[int, Query(ge=1, le=100)] = 25):
        if pid is not None:
            if process_info(pid) is None:
                raise HTTPException(404, "Process unavailable")
            entries = Path(f"/proc/{pid}/task").iterdir()
        else:
            entries = Path("/proc").iterdir()
        try:
            ids = sorted(int(item.name) for item in entries if item.name.isascii() and item.name.isdigit())
        except OSError as exc:
            raise HTTPException(404, "Process exited or thread listing unavailable") from exc
        items = [row for number in ids
                 if (row := process_info(number) if pid is None else process_info(pid, number))
                 and q.casefold() in row["name"].casefold()]
        return {"items": items[offset:offset+limit], "total": len(items)}

    @router.post("/sessions", status_code=201)
    async def create(spec: NewSession):
        return store.start(spec, selected_targets(spec))

    @router.get("/sessions")
    def list_sessions(status: Status | None = None, pid: Annotated[int | None, Query(gt=0)] = None,
                      q: Annotated[str, Query(max_length=120)] = "",
                      offset: Annotated[int, Query(ge=0)] = 0,
                      limit: Annotated[int, Query(ge=1, le=100)] = 25):
        where = "WHERE (? IS NULL OR status=?) AND (instr(lower(name),lower(?))>0 OR instr(lower(workload),lower(?))>0 OR instr(id,?)>0)"
        where += " AND (? IS NULL OR EXISTS (SELECT 1 FROM json_each(targets) t WHERE json_extract(t.value,'$.pid')=?))"
        args = (status, status, q, q, q, pid, pid)
        items = store.execute(f"SELECT id FROM sessions {where} ORDER BY started DESC,id LIMIT ? OFFSET ?", (*args, limit, offset))
        total = store.execute(f"SELECT count(*) AS total FROM sessions {where}", args)[0]["total"]
        return {"items": [store.get(row["id"]) for row in items], "total": total}

    @router.get("/sessions/{sid}")
    async def session(sid: SessionId):
        return store.get(sid)

    @router.patch("/sessions/{sid}")
    async def rename(sid: SessionId, spec: RenameSession):
        store.get(sid)
        store.execute("UPDATE sessions SET name=? WHERE id=?", (spec.name, sid))
        return store.get(sid)

    @router.post("/sessions/{sid}/stop")
    async def stop(sid: SessionId):
        store.get(sid)
        store.stop(sid)
        return store.get(sid)

    @router.get("/sessions/{sid}/stream", response_class=StreamingResponse,
                responses={200: {"content": {"text/event-stream": {}}}})
    async def stream(sid: SessionId, request: Request,
                     cursor: Annotated[int, Query(ge=0, le=BYTE_LIMIT)] = 0):
        store.get(sid)
        try:
            cursor = int(request.headers.get("last-event-id", cursor))
            if not 0 <= cursor <= BYTE_LIMIT:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(400, "Invalid stream cursor") from exc
        path = store.folder(sid) / "procfs.ndjson"
        if store.streams >= MAX_STREAMS:
            raise HTTPException(429, "Concurrent stream limit reached")
        if cursor:
            if not path.is_file() or cursor > path.stat().st_size:
                raise HTTPException(400, "Invalid stream cursor")
            with path.open("rb") as data:
                data.seek(cursor-1)
                if data.read(1) != b"\n":
                    raise HTTPException(400, "Invalid stream cursor")

        async def events():
            if store.streams >= MAX_STREAMS:
                yield b'event: unavailable\ndata: {"reason":"stream_limit"}\n\n'
                return
            store.streams += 1
            data = None
            try:
                yield b": connected\n\n"
                while not await request.is_disconnected():
                    if data is None and path.is_file():
                        data = path.open("rb")
                        data.seek(cursor)
                    line = b""
                    if data:
                        position = data.tell()
                        line = data.readline(LINE_LIMIT+1)
                        if line.endswith(b"\n") and len(line) <= LINE_LIMIT:
                            yield f"id: {data.tell()}\nevent: telemetry\ndata: ".encode() + line + b"\n"
                            continue
                        data.seek(position)
                    current = store.get(sid)
                    if current["status"] in TERMINAL:
                        # The writer can append the trailer between the read and status lookup.
                        if not line and path.is_file() and (data is None or data.tell() < path.stat().st_size):
                            continue
                        yield ("event: status\ndata: " + json.dumps(current) + "\n\n").encode()
                        return
                    await asyncio.sleep(.1)
            finally:
                if data:
                    data.close()
                store.streams -= 1

        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @router.put("/sessions/{sid}/kernel", status_code=201,
                openapi_extra={"requestBody": {"required": True, "content": {
                    "application/x-ndjson": {"schema": {"type": "string", "format": "binary"}}}}})
    async def attach_kernel(sid: SessionId, request: Request):
        info, procfs = usable_capture(store, sid)
        if request.headers.get("content-type", "").split(";")[0] != "application/x-ndjson":
            raise HTTPException(415, "Expected application/x-ndjson")
        if info["kernel_capture_attached"] or sid in store.uploads:
            raise HTTPException(409, "Kernel capture already attached or being uploaded")
        if len(store.uploads) >= 2:
            raise HTTPException(429, "Concurrent upload limit reached")
        store.uploads.add(sid)
        temporary = store.folder(sid) / f"{uuid4().hex}.upload"
        try:
            with temporary.open("xb") as out:
                async with asyncio.timeout(30):
                    async for chunk in request.stream():
                        if out.tell() + len(chunk) > BYTE_LIMIT:
                            raise HTTPException(413, "Kernel capture exceeds size limit")
                        out.write(chunk)
            await asyncio.to_thread(validate_kernel, temporary, procfs, info)
            await aggregate_capture(store, procfs, temporary)
            temporary.replace(store.folder(sid) / "kernel.ndjson")
        except TimeoutError as exc:
            raise HTTPException(408, "Kernel upload timed out") from exc
        except (ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError) as exc:
            raise HTTPException(422, "Kernel capture format, clock or selected identity mismatch") from exc
        finally:
            temporary.unlink(missing_ok=True)
            store.uploads.discard(sid)
        return store.get(sid)

    @router.get("/sessions/{sid}/metrics")
    async def metrics(sid: SessionId, offset: Annotated[int, Query(ge=0)] = 0,
                      limit: Annotated[int, Query(ge=1, le=100)] = 25):
        info, procfs = usable_capture(store, sid)
        snapshot = await aggregate_capture(store, procfs, store.folder(sid)/"kernel.ndjson" if info["kernel_capture_attached"] else None)
        windows = [r for r in snapshot if r["type"] == "window"]
        report = json.loads(await store.command("report", procfs, "--json"))
        kernel_quality = next((source["families"] for source in snapshot[-1]["inputs"]
                               if source["source"] == "ebpf"), {})
        return {"capture_mode": "procfs_and_external_kernel" if info["kernel_capture_attached"] else "procfs",
                "kernel_families": {family: kernel_quality.get(family) for family in sorted(FAMILIES)},
                "procfs_report": report, "metadata": snapshot[0], "quality": snapshot[-1],
                "windows": windows[offset:offset+limit], "total_windows": len(windows)}

    @router.get("/sessions/{sid}/reports/{kind}")
    async def report(sid: SessionId, kind: Literal["report", "detect", "diagnose", "aggregate"],
                     download: bool = False):
        info, procfs = usable_capture(store, sid)
        if kind == "report":
            content = json.loads(await store.command("report", procfs, "--json"))
        else:
            kernel = store.folder(sid)/"kernel.ndjson" if info["kernel_capture_attached"] else None
            aggregate = await aggregate_capture(store, procfs, kernel)
            if kind == "aggregate":
                content = aggregate
            else:
                # CLI accepts files, so materialize the bounded, clock-aligned input privately.
                path = store.folder(sid) / f"{uuid4().hex}.analysis"
                try:
                    with path.open("x") as out:
                        for row in aggregate:
                            print(json.dumps(row, separators=(",", ":")), file=out)
                    content = decode_records(await store.command(kind, path, "--json"))
                finally:
                    path.unlink(missing_ok=True)
        headers = {"Content-Disposition": f'attachment; filename="{sid}-{kind}.json"'} if download else {}
        return JSONResponse(content, headers=headers)

    @router.post("/comparisons")
    async def compare(spec: Comparison):
        if spec.baseline == spec.current:
            raise HTTPException(422, "Select two different sessions")
        _, baseline = usable_capture(store, spec.baseline)
        _, current = usable_capture(store, spec.current)
        return json.loads(await store.command("compare", baseline, current, "--json"))

    @router.get("/sessions/{sid}/captures/{name}")
    async def download_capture(sid: SessionId, name: Literal["procfs.ndjson", "kernel.ndjson"]):
        usable_capture(store, sid)
        path = store.folder(sid) / name
        if name not in FILES or not path.is_file() or path.is_symlink():
            raise HTTPException(404, "Capture unavailable")
        return FileResponse(path, media_type="application/x-ndjson", filename=name)

    return router


def decode_records(output):
    return [json.loads(line) for line in output.splitlines()]


async def aggregate_capture(store, procfs, kernel):
    args = ["aggregate", "--procfs", procfs]
    if kernel is not None:
        args.extend(("--kernel", kernel, "--offline-kernel-event-limit", 250000))
    return decode_records(await store.command(*args))
