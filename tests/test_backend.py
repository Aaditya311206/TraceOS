"""Exercise the local API through Uvicorn and the compiled TraceOS CLI."""
import argparse
import concurrent.futures
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--cli", required=True, type=Path)
parser.add_argument("--native-run", type=Path, help="optional M7.1 host run containing real mixed telemetry")
args, unittest_args = parser.parse_known_args()

WORKER = """
import threading, time
thread = threading.Thread(target=lambda: time.sleep(30))
thread.start()
print(thread.native_id, flush=True)
thread.join()
"""


class API(unittest.TestCase):
    cli = args.cli.resolve()

    def start_server(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.port = listener.getsockname()[1]
            self.server = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend.app:app", "--fd", str(listener.fileno()), "--log-level", "warning"],
                cwd=ROOT, pass_fds=[listener.fileno()], env={
                    **os.environ, "TRACEOS_CLI": str(self.cli), "TRACEOS_STATE_DIR": str(self.state),
                    "PYTHONDONTWRITEBYTECODE": "1"})
        for _ in range(100):
            self.assertIsNone(self.server.poll())
            try:
                self.request("GET", "/openapi.json")
                break
            except OSError:
                time.sleep(.05)
        else:
            self.fail("Uvicorn did not start")

    def stop_server(self):
        if getattr(self, "server", None) and self.server.poll() is None:
            self.server.terminate()
            self.server.wait(timeout=10)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.addCleanup(self.stop_server)
        self.start_server()

    def request(self, method, path, body=None, expected=200, headers=None, raw=False):
        headers = dict(headers or {})
        if isinstance(body, dict):
            body = json.dumps(body)
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.status, expected, data[:1000])
            return (response, data) if raw else json.loads(data)
        finally:
            connection.close()

    def wait_terminal(self, sid):
        for _ in range(120):
            session = self.request("GET", f"/api/sessions/{sid}")
            if session["status"] not in ("running", "stopping"):
                return session
            time.sleep(.05)
        self.fail("Session did not terminate")

    def test_live_sessions_reports_and_restart(self):
        worker = subprocess.Popen([sys.executable, "-c", WORKER], stdout=subprocess.PIPE, text=True)

        def reap_worker():
            worker.terminate()
            worker.communicate(timeout=5)

        self.addCleanup(reap_worker)
        tid = int(worker.stdout.readline())
        self.assertEqual(self.request("GET", "/api/health")["status"], "ok")
        self.assertEqual(self.request("GET", "/api/capabilities")["kernel"]["mode"], "external_capture")
        threads = self.request("GET", f"/api/processes?pid={worker.pid}")
        self.assertIn(tid, [row["id"] for row in threads["items"]])
        spec = {"name": "traceos HTTP test", "workload": "test", "duration_seconds": 2, "interval_ms": 100,
                "targets": [{"pid": worker.pid, "tids": [tid]}]}
        self.request("POST", "/api/sessions", spec | {"targets": [{"pid": -1}]}, expected=422)
        self.request("POST", "/api/sessions", spec, expected=403, headers={"Origin": "https://example.org"})
        baseline = self.request("POST", "/api/sessions", spec, expected=201)["id"]
        prefix = "/api/sessions/" + baseline
        with concurrent.futures.ThreadPoolExecutor() as pool:
            reading = pool.submit(self.request, "GET", prefix+"/stream", raw=True)
            self.assertEqual(self.wait_terminal(baseline)["status"], "completed")
            response, wire = reading.result(timeout=10)
        self.assertIn("text/event-stream", response.getheader("Content-Type"))
        self.assertIn(b"event: telemetry", wire)
        self.assertIn(b"event: status", wire)
        last_id = next(line.split(b": ")[1].decode() for line in wire.splitlines() if line.startswith(b"id: "))
        _, resumed = self.request("GET", prefix+"/stream", raw=True, headers={"Last-Event-ID": last_id})
        self.assertNotIn(("id: "+last_id+"\n").encode(), resumed)
        _, resumed_with_cursor = self.request("GET", prefix+f"/stream?cursor={last_id}", raw=True)
        self.assertEqual(resumed_with_cursor, resumed)
        _, capture = self.request("GET", prefix+"/captures/procfs.ndjson", raw=True)
        samples = [r for l in capture.splitlines() if (r := json.loads(l))["type"] == "sample"]
        self.assertTrue(samples)
        self.assertEqual({r["tid"] for r in samples if r["tid"]}, {tid})
        result = self.request("GET", prefix+"/metrics?limit=1")
        self.assertEqual(len(result["windows"]), 1)
        self.assertTrue(all(value is None for value in result["kernel_families"].values()))
        self.assertIsNotNone(result["procfs_report"])
        for kind in ("report", "detect", "diagnose", "aggregate"):
            resp, raw = self.request("GET", f"{prefix}/reports/{kind}?download=true", raw=True)
            self.assertIn("attachment", resp.getheader("Content-Disposition"))
            self.assertTrue(json.loads(raw))
        self.request("GET", prefix+"/captures/validation.log", expected=422)
        self.request("PUT", prefix+"/kernel", b"", expected=422, headers={"Content-Type": "application/x-ndjson"})
        current = self.request("POST", "/api/sessions", spec | {"duration_seconds": 20}, expected=201)["id"]
        time.sleep(.4)
        stopped = "/api/sessions/" + current
        self.request("POST", stopped+"/stop")
        self.assertEqual(self.wait_terminal(current)["status"], "stopped")
        self.request("POST", "/api/comparisons", {"baseline": baseline, "current": current})
        self.request("PATCH", prefix, {"name": "persisted baseline"})
        results = self.request("GET", f"/api/sessions?status=completed&q=persisted&pid={worker.pid}&limit=1")
        self.assertEqual(results["total"], 1)
        self.assertEqual(results["items"][0]["id"], baseline)
        exiting = self.request("POST", "/api/sessions", spec | {"duration_seconds": 20}, expected=201)["id"]
        time.sleep(.4)
        worker.terminate()
        worker.wait(timeout=3)
        self.assertEqual(self.wait_terminal(exiting)["reason"], "targets_exited")
        self.stop_server()
        self.start_server()
        self.assertEqual(self.request("GET", prefix)["name"], "persisted baseline")

    def add_session(self, sid, procfs):
        target = next(row for row in procfs if row["type"] == "sample" and not row["tid"])
        (self.state/sid).mkdir()
        (self.state/sid/"procfs.ndjson").write_text("".join(json.dumps(row)+"\n" for row in procfs))
        targets = [{"pid": target["pid"], "start_ticks": target["process_start_ticks"], "threads": []}]
        with sqlite3.connect(self.state/"sessions.sqlite3") as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, 3, 100, 'completed', 0, 3, 'duration')",
                       (sid, "schema fixture", "test", json.dumps(targets)))
        return "/api/sessions/"+sid

    def test_health_while_analyses_use_every_slot(self):
        """Two reports in progress used to make the dashboard announce an offline backend."""
        slow = self.state/"slow-traceos"
        slow.write_text(f'#!/bin/sh\n[ "$1" = aggregate ] && sleep 2\nexec "{self.cli}" "$@"\n')
        slow.chmod(0o700)
        self.stop_server()
        self.cli = slow
        self.start_server()
        prefix = self.add_session("c"*32, [json.loads(line) for line in
                                  (ROOT/"examples/captures/interview-procfs.ndjson").read_text().splitlines()])
        with concurrent.futures.ThreadPoolExecutor() as pool:
            reports = [pool.submit(self.request, "GET", prefix+"/metrics") for _ in range(2)]
            time.sleep(.7)
            self.request("GET", prefix+"/metrics", expected=429)
            self.assertEqual(self.request("GET", "/api/health")["status"], "ok")
            self.assertTrue(self.request("GET", "/api/capabilities")["procfs"]["available"])
            for report in reports:
                self.assertTrue(report.result(timeout=15)["windows"])

    def test_kernel_import_schema_without_host_archive(self):
        # Test-only schema vectors. The procfs sample's measured deltas remain unchanged.
        procfs = [json.loads(line) for line in
                  (ROOT/"examples/captures/interview-procfs.ndjson").read_text().splitlines()]
        header = procfs[0]
        header.update(boot_id="test-fixture", pid_namespace_inode=1)
        target = next(row for row in procfs if row["type"] == "sample" and not row["tid"])
        pid, generation = target["pid"], target["process_start_ticks"]
        start = header["started_ns"]
        kernel_header = {key: header[key] for key in ("clock", "boot_id", "pid_namespace_inode",
                         "ticks_per_second", "embedded_monotonic_offset_zero", "started_ns")}
        kernel_header.update(type="kernel_meta", schema=1, filter="tgid")
        events = [kernel_header, dict(type="kernel_target", tgid=pid, tid=0, process_start_ticks=generation),
                  dict(type="kernel_family", family="block", active=True)]
        for kind, duration in (("block_complete", 1_000), ("original_bio_complete", 2_000)):
            events.append(dict(type="kernel_event", source="ebpf", family="block", event=kind,
                               ts_ns=start+50_000_000, tgid=pid, tid=pid, cpu=0,
                               task_start_ns=generation*(10**9//header["ticks_per_second"]),
                               duration_ns=duration, operation="read", block_status=0,
                               attribution="selected_bio", detail=0))
        events.extend([dict(type="kernel_loss", family="block", emitted=2, received=2,
                            ring_drops=0, state_failures=0, unpaired_exits=0),
                       dict(type="kernel_end", ts_ns=procfs[-1]["ts_ns"], reason="duration")])

        def encode(records):
            return "".join(json.dumps(row)+"\n" for row in records).encode()

        prefix = self.add_session("b"*32, procfs)
        mime = {"Content-Type":"application/x-ndjson"}
        mismatched = [dict(kernel_header, boot_id="other-boot"), *events[1:]]
        self.request("PUT", prefix+"/kernel", encode(mismatched), expected=422, headers=mime)
        raw = encode(events)
        self.assertTrue(self.request("PUT", prefix+"/kernel", raw, expected=201, headers=mime)["kernel_capture_attached"])
        _, received = self.request("GET", prefix+"/captures/kernel.ndjson", raw=True)
        self.assertEqual(received, raw)
        metrics = self.request("GET", prefix+"/metrics")
        entities = [entity for window in metrics["windows"] for entity in window["entities"]]
        self.assertTrue(any(e["block"] and e["block"]["service_latency"] for e in entities))
        self.assertTrue(any(e.get("original_bio", {}).get("submit_to_completion_latency") for e in entities))

    @unittest.skipUnless(args.native_run, "real mixed kernel capture requires --native-run")
    def test_native_kernel_capture_and_archived_reports(self):
        run = args.native_run.resolve()
        study = run/"moderate/study-4"
        truth = json.loads((study/"ground-truth.json").read_bytes())
        selected = next(case["run"] for case in truth["schedule"]
                        if not case["warmup"] and case["condition"] == truth["inefficient"])
        trial = study/selected/"application/measured.json"
        app = json.loads(trial.read_bytes())
        telemetry = trial.parents[1] / "telemetry"
        sid = "a"*32
        folder = self.state / sid
        folder.mkdir()
        shutil.copyfile(telemetry/"process.ndjson", folder/"procfs.ndjson")
        targets = [{"pid": app["tgid"], "start_ticks": app["process_start_ticks"], "threads": []}]
        with sqlite3.connect(self.state/"sessions.sqlite3") as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, 6, 100, 'completed', 0, 6, 'duration')",
                       (sid, "native capture fixture", app["workload"], json.dumps(targets)))
        prefix = "/api/sessions/" + sid
        raw = (telemetry/"events.ndjson").read_bytes()
        uploaded = self.request("PUT", prefix+"/kernel", raw, expected=201,
                                headers={"Content-Type": "application/x-ndjson"})
        self.assertTrue(uploaded["kernel_capture_attached"])
        _, downloaded = self.request("GET", prefix+"/captures/kernel.ndjson", raw=True)
        self.assertEqual(downloaded, raw)
        result = self.request("GET", prefix+"/metrics?limit=100")
        self.assertTrue(all(result["kernel_families"][f]["active"] for f in ("scheduler", "syscalls", "block", "tcp")))
        entities = [e for w in result["windows"] for e in w["entities"]]
        self.assertTrue(any(e["block"] and e["block"]["service_latency"] for e in entities))
        self.assertTrue(any(e.get("original_bio", {}).get("submit_to_completion_latency") for e in entities))
        self.assertTrue(self.request("GET", prefix+"/reports/diagnose"))
        archive = "/api/runs/native/" + run.name
        self.assertEqual(self.request("GET", archive+"/diagnostics")["reported_case_metrics"]["total"], 60)
        self.assertTrue(self.request("GET", archive+"/benchmark")["metric_changes"])
        trials = self.request("GET", archive+"/trials")
        self.assertTrue(any(t["level"] == "moderate" and t["trial"] == selected
                            and "kernel" in t["assets"] for t in trials))
        base = archive+f"/trials/moderate/study-4/{selected}"
        _, archived_capture = self.request("GET", base+"/kernel", raw=True)
        self.assertEqual(archived_capture, raw)
        self.request("GET", base+"/%2e%2e", expected=422)
        self.request("GET", archive+"/trials/moderate/.private/r001/kernel", expected=404)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *unittest_args])
