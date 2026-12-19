"""Version 1 adapters for existing TraceOS procfs and eBPF NDJSON captures."""

from collections import Counter, OrderedDict
from dataclasses import dataclass
import hashlib
import heapq
import json

NS = 1_000_000_000
LIMIT = 8192
FAMILIES = ("procfs", "scheduler", "syscalls", "block", "tcp")
EVENTS = {
    "scheduler": {"wake", "runnable", "on_cpu", "migrate", "task_exit"},
    "syscalls": {"syscall"},
    "block": {"block_issue", "block_complete", "original_bio_complete"},
    "tcp": {"tcp_activity"},
}
PROC_LIFECYCLE = {
    "process_seen", "process_exit_observed", "thread_seen", "thread_exit_observed",
    "sample_gap", "target_unavailable",
}
COUNTERS = (
    "cpu_ticks", "voluntary_switches", "involuntary_switches", "runtime_ns",
    "runnable_wait_ns", "read_bytes", "write_bytes",
)
LOSS = ("emitted", "received", "ring_drops", "state_failures", "unpaired_exits")


def uint(value, field, low=0):
    if type(value) is not int or not low <= value < 2**63:
        raise ValueError(f"invalid {field}")
    return value


def optional_uint(value, field):
    return None if value is None else uint(value, field)


def text(value, field, maximum=120):
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError(f"invalid {field}")
    return value


@dataclass(slots=True)
class Event:
    ts_ns: int
    source: str
    family: str
    kind: str
    tgid: int
    tid: int
    process_start_ticks: int
    task_start_ticks: int | None
    task_start_ns: int | None
    values: dict

    def wire(self, origin):
        return {
            "type": "telemetry_event", "t_ns": self.ts_ns - origin, "source": self.source,
            "family": self.family, "event": self.kind, "tgid": self.tgid, "tid": self.tid,
            "process_start_ticks": self.process_start_ticks, "task_start_ticks": self.task_start_ticks,
            "task_start_ns": self.task_start_ns, "values": self.values,
        }


class Capture:
    def __init__(self, file, source, reorder_ns, buffer_cap):
        self.file = file
        self.source = source
        self.reorder_ns = reorder_ns
        self.buffer_cap = buffer_cap
        self.metrics = Counter()
        self.targets = {}
        self.tids = set()
        self.capabilities = {}
        self.hooks = {}
        self.loss = {}
        self.ended = False
        self.end_ns = None
        self.end_reason = None
        self.iter_records = self.records()
        self.header = next(self.iter_records, None)
        kind = "meta" if source == "procfs" else "kernel_meta"
        if (not self.header or self.header.get("type") != kind or type(self.header.get("schema")) is not int
                or self.header["schema"] != 1 or self.header.get("clock") != "CLOCK_MONOTONIC"):
            raise ValueError(f"{source}: expected schema 1 CLOCK_MONOTONIC header")
        if source == "procfs":
            if self.header.get("collector") != "procfs":
                raise ValueError("expected a procfs capture")
            self.capabilities["procfs"] = True
        self.started_ns = optional_uint(self.header.get("started_ns"), "capture start")
        self.ticks = optional_uint(self.header.get("ticks_per_second"), "clock ticks")
        if self.ticks == 0 or (source == "procfs" and (self.ticks is None or self.started_ns is None)):
            raise ValueError("invalid clock metadata")
        self.tid_filter = self.header.get("filter") == "tid"

    def records(self):
        while raw := self.file.readline(LIMIT + 1):
            if len(raw) > LIMIT:
                self.metrics["oversized"] += 1
                while not raw.endswith(b"\n") and (raw := self.file.readline(LIMIT + 1)):
                    pass
                continue
            try:
                record = json.loads(raw)
                if not isinstance(record, dict):
                    raise ValueError("not an object")
            except (ValueError, RecursionError):
                self.metrics["malformed"] += 1
                continue
            yield record

    def proc_event(self, row):
        kind = row.get("type")
        if kind not in ("sample", "lifecycle"):
            raise ValueError("unknown procfs record")
        pid = uint(row.get("pid"), "PID", 1)
        tid = uint(row.get("tid"), "TID")
        leader = uint(row.get("process_start_ticks"), "leader start")
        task = uint(row.get("task_start_ticks"), "task start")
        ts = uint(row.get("ts_ns"), "time")
        if kind == "lifecycle":
            name = text(row.get("event"), "lifecycle event")
            if name not in PROC_LIFECYCLE:
                raise ValueError("unknown lifecycle event")
            return Event(ts, "procfs", "procfs", name, pid, tid, leader, task, None, {})
        if row.get("source") != "procfs" or row.get("scope") != ("thread" if tid else "process"):
            raise ValueError("wrong procfs sample source or scope")
        values = {key: optional_uint(row.get(key), key) for key in (*COUNTERS, "rss_bytes", "virtual_bytes")}
        values["index"] = uint(row.get("sample_index"), "sample index")
        values["state"] = None if row.get("state") is None else text(row["state"], "task state", 1)
        values["thread_scan_complete"] = row.get("thread_scan_complete") if tid == 0 else None
        return Event(ts, "procfs", "procfs", "sample", pid, tid, leader, task, None, values)

    def kernel_event(self, row):
        family = text(row.get("family"), "family")
        kind = text(row.get("event"), "event name")
        if row.get("source") != "ebpf" or kind not in EVENTS.get(family, ()):
            raise ValueError("wrong kernel event source or family")
        tgid = uint(row.get("tgid"), "TGID", 1)
        tid = uint(row.get("tid"), "TID", 1)
        if tgid not in self.targets or (self.tid_filter and (tgid, tid) not in self.tids):
            self.metrics["unmatched_identity"] += 1
            return None
        start = uint(row.get("task_start_ns"), "task start", 1)
        ticks = None
        if self.ticks and NS % self.ticks == 0:
            ticks = start // (NS // self.ticks)
        ts = uint(row.get("ts_ns"), "time")
        values = {"duration_ns": uint(row.get("duration_ns"), "duration"),
                  "cpu": uint(row.get("cpu"), "CPU")}
        if kind == "syscall":
            values["number"] = uint(row.get("syscall"), "syscall number")
            values["errno"] = uint(row.get("errno"), "errno")
            category = row.get("category")
            values["category"] = category if category in ("futex", "socket_api", "file_api", "fd_api", "other") else None
        if kind in ("block_issue", "block_complete", "original_bio_complete"):
            values["operation"] = text(row.get("operation"), "block operation")
            if values["operation"] not in ("read", "write"):
                raise ValueError("unknown block operation")
            values["block_status"] = uint(row.get("block_status"), "block status")
            values["attribution"] = text(row.get("attribution"), "attribution")
        if kind == "tcp_activity":
            values.pop("duration_ns")
            values["srtt_ns"] = optional_uint(row.get("srtt_ns"), "TCP SRTT")
            values["socket_retransmits_total"] = optional_uint(row.get("socket_retransmits_total"), "TCP retransmits")
            values["direction"] = text(row.get("direction"), "TCP direction")
            if values["direction"] not in ("send", "receive"):
                raise ValueError("unknown TCP direction")
        return Event(ts, "ebpf", family, kind, tgid, tid, self.targets[tgid], ticks, start, values)

    def adapt(self, row):
        kind = row.get("type")
        if self.ended:
            self.metrics["after_end"] += 1
            return None
        if kind == ("end" if self.source == "procfs" else "kernel_end"):
            self.end_ns = optional_uint(row.get("ts_ns"), "end time")
            self.end_reason = text(row.get("reason"), "end reason")
            self.ended = True
            if self.source == "ebpf" and row.get("error", 0):
                self.metrics["source_error"] += 1
            return None
        if self.source == "procfs":
            return self.proc_event(row)
        if kind == "kernel_event":
            return self.kernel_event(row)
        if kind == "kernel_target":
            pid = uint(row.get("tgid"), "target TGID", 1)
            tid = uint(row.get("tid"), "target TID")
            start = uint(row.get("process_start_ticks"), "target start")
            if pid in self.targets and self.targets[pid] != start:
                self.metrics["unmatched_identity"] += 1
            elif len(self.targets) < 32 or pid in self.targets:
                self.targets[pid] = start
                if tid and len(self.tids) < 256:
                    self.tids.add((pid, tid))
                elif tid and (pid, tid) not in self.tids:
                    self.metrics["target_limit"] += 1
            else:
                self.metrics["target_limit"] += 1
        elif kind == "kernel_family":
            family, active = text(row.get("family"), "family"), row.get("active")
            if family not in EVENTS or type(active) is not bool:
                raise ValueError("invalid kernel capability")
            self.capabilities[family] = active
        elif kind == "kernel_probe":
            family, hook = text(row.get("family"), "family"), text(row.get("hook"), "hook")
            attached = row.get("attached")
            if family not in EVENTS or type(attached) is not bool:
                raise ValueError("invalid probe capability")
            if len(self.hooks) < 64 or (family, hook) in self.hooks:
                self.hooks[family, hook] = attached
        elif kind == "kernel_loss":
            family = text(row.get("family"), "family")
            if family not in EVENTS:
                raise ValueError("unknown kernel family")
            if family in self.loss:
                self.metrics["duplicate_loss_summary"] += 1
            else:
                self.loss[family] = {key: optional_uint(row.get(key), key) for key in LOSS}
        elif kind not in ("kernel_ready", "kernel_syscall_summary", "kernel_block_diagnostics"):
            raise ValueError("unknown kernel record")
        return None

    def events(self):
        queue, seen = [], OrderedDict()
        maximum, previous, sequence = -1, -1, 0
        for row in self.iter_records:
            try:
                event = self.adapt(row)
            except ValueError:
                self.metrics["invalid"] += 1
                continue
            if event is None:
                continue
            if self.started_ns is not None and event.ts_ns < self.started_ns:
                self.metrics["before_start"] += 1
                continue
            if event.ts_ns < previous:
                self.metrics["too_late"] += 1
                continue
            digest = hashlib.blake2b(json.dumps(event.wire(0), sort_keys=True).encode(), digest_size=16).digest()
            if digest in seen:
                self.metrics["duplicate"] += 1
                continue
            seen[digest] = None
            if len(seen) > self.buffer_cap:
                seen.popitem(last=False)
            sequence += 1
            heapq.heappush(queue, (event.ts_ns, sequence, event))
            if self.reorder_ns is None:
                if len(queue) > self.buffer_cap:
                    raise ValueError("completed kernel capture exceeds offline event limit")
                continue
            maximum = max(maximum, event.ts_ns)
            while queue and (queue[0][0] <= maximum - self.reorder_ns or len(queue) > self.buffer_cap):
                if len(queue) > self.buffer_cap:
                    self.metrics["reorder_capacity_flush"] += 1
                previous, _, ready = heapq.heappop(queue)
                yield ready
        while queue:
            _, _, ready = heapq.heappop(queue)
            yield ready

    def completeness(self):
        errors = dict(self.metrics)
        families = {}
        for family in FAMILIES:
            if (family == "procfs") != (self.source == "procfs"):
                continue
            active = self.capabilities.get(family)
            loss = self.loss.get(family)
            reported_events = errors.get(f"{family}_events", 0)
            state = ("observed" if reported_events else "no_observations") if active else (
                "inactive" if active is False else "unavailable")
            coverage = None
            if self.source == "ebpf" and active:
                known = loss is not None and all(value is not None for value in loss.values())
                coverage = "unknown" if not known else (
                    "degraded" if loss["ring_drops"] or loss["state_failures"] or loss["unpaired_exits"]
                    or loss["emitted"] != loss["received"] or loss["received"] != reported_events else "no_reported_loss")
            families[family] = {"active": active, "state": state, "accepted": reported_events,
                                "loss": loss, "coverage": coverage}
        problems = {key: count for key, count in errors.items() if not key.endswith("_events") and count}
        status = "incomplete" if not self.ended else (
            "degraded" if problems or any(row["coverage"] in ("degraded", "unknown") for row in families.values())
            else "ended_without_reported_gaps")
        return {"source": self.source, "status": status, "ended": self.ended, "end_reason": self.end_reason,
                "end_ns": self.end_ns, "diagnostics": errors, "families": families,
                "hooks": [{"family": family, "hook": hook, "attached": attached}
                          for (family, hook), attached in sorted(self.hooks.items())]}
