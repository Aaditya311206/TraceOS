"""Stream and summarize TraceOS schema 1 procfs captures."""

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field

NS = 1_000_000_000
MAX_RECORD = 8192
MAX_ENTITIES = 8192
MAX_PROCESSES = 32
METRICS = (
    "cpu_ticks", "voluntary_switches", "involuntary_switches",
    "runtime_ns", "runnable_wait_ns", "read_bytes", "write_bytes",
)


def integer(value, name, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**64 - 1:
        raise ValueError(f"invalid {name}")
    return value


@dataclass
class Meter:
    delta: int = 0
    observed_ns: int = 0
    intervals: int = 0

    def update(self, before, after, elapsed):
        if before is not None and after is not None and after >= before:
            self.delta += after - before
            self.observed_ns += elapsed
            self.intervals += 1


@dataclass
class Entity:
    pid: int
    tid: int
    process_start_ticks: int
    task_start_ticks: int
    command: str
    meters: dict = field(default_factory=lambda: {name: Meter() for name in METRICS})
    previous: dict | None = None
    peak_rss_bytes: int | None = None
    sample_count: int = 0

    def add(self, record):
        previous = self.previous
        if previous is not None:
            elapsed = record["ts_ns"] - previous["ts_ns"]
            index_delta = record["sample_index"] - previous["sample_index"]
            if elapsed <= 0 or index_delta <= 0:
                raise ValueError("unordered samples within one task")
            if index_delta == 1:
                for name, meter in self.meters.items():
                    meter.update(previous.get(name), record.get(name), elapsed)
        rss = record.get("rss_bytes")
        if rss is not None:
            self.peak_rss_bytes = max(self.peak_rss_bytes or 0, rss)
        self.previous = record
        self.sample_count += 1

    def summary(self, ticks):
        cpu = self.meters["cpu_ticks"]
        return {
            "pid": self.pid, "tid": self.tid, "process_start_ticks": self.process_start_ticks,
            "task_start_ticks": self.task_start_ticks, "comm": self.command,
            "sample_count": self.sample_count, "peak_sampled_rss_bytes": self.peak_rss_bytes,
            "cpu_percent_of_one_core": 100 * cpu.delta * NS / (ticks * cpu.observed_ns)
            if cpu.observed_ns else None,
            "counters": {name: vars(meter) for name, meter in self.meters.items() if meter.intervals},
        }


def records(path):
    with open(path, "rb") as capture:
        line_number = 0
        while raw := capture.readline(MAX_RECORD + 1):
            line_number += 1
            if len(raw) > MAX_RECORD:
                raise ValueError(f"line {line_number}: record exceeds {MAX_RECORD} bytes")
            try:
                record = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError) as error:
                raise ValueError(f"line {line_number}: invalid JSON") from error
            if not isinstance(record, dict):
                raise ValueError(f"line {line_number}: expected JSON object")
            yield record


def summarize(path):
    meta = end = None
    entities = {}
    lifecycle = Counter()
    omitted_thread_rows = incomplete_scans = 0
    latest = 0
    for record in records(path):
        kind = record.get("type")
        if end is not None:
            raise ValueError("records after end marker")
        if meta is None:
            if kind != "meta" or record.get("schema") != 1 or record.get("collector") != "procfs":
                raise ValueError("expected a TraceOS schema 1 procfs metadata record")
            started = integer(record.get("started_ns"), "start timestamp")
            ticks = integer(record.get("ticks_per_second"), "clock ticks", 1)
            integer(record.get("interval_ms"), "interval", 1)
            latest = started
            meta = record
            continue
        ts = integer(record.get("ts_ns"), "timestamp")
        if ts < latest:
            raise ValueError("capture timestamps are out of order")
        latest = ts
        if kind == "end":
            end = record
            continue
        if kind == "lifecycle":
            event = record.get("event")
            if event not in ("process_seen", "process_exit_observed", "thread_seen",
                             "thread_exit_observed", "sample_gap", "target_unavailable"):
                raise ValueError("unknown lifecycle event")
            lifecycle[event] += 1
            continue
        if kind != "sample" or record.get("source") != "procfs":
            raise ValueError("unrecognized record type or source")
        pid = integer(record.get("pid"), "PID", 1)
        tid = integer(record.get("tid"), "TID")
        process_start = integer(record.get("process_start_ticks"), "process start")
        task_start = integer(record.get("task_start_ticks"), "task start")
        integer(record.get("sample_index"), "sample index")
        if record.get("scope") != ("thread" if tid else "process"):
            raise ValueError("task scope does not match its TID")
        for name in (*METRICS, "rss_bytes"):
            if record.get(name) is not None:
                integer(record[name], name)
        key = (pid, tid, process_start, task_start)
        if key not in entities:
            if tid == 0 and sum(entity.tid == 0 for entity in entities.values()) >= MAX_PROCESSES:
                raise ValueError("capture exceeds process identity limit")
            if tid and len(entities) >= MAX_ENTITIES:
                omitted_thread_rows += 1
                continue
            command = record.get("comm")
            if not isinstance(command, str):
                raise ValueError("sample is missing its process name")
            entities[key] = Entity(*key, command)
        if tid == 0 and record.get("thread_scan_complete") is False:
            incomplete_scans += 1
        entities[key].add(record)
    if meta is None:
        raise ValueError("capture is empty")
    if end is not None:
        integer(end.get("sample_rounds"), "sample rounds")
    limitations = [
        "Procfs sampling can miss tasks that start and exit between samples.",
        "Process RSS is sampled and shared pages may count in more than one process.",
        "Disk bytes are procfs accounting. A byte count does not establish I/O latency or a bottleneck.",
    ]
    if meta.get("runnable_wait_enabled") is not True:
        limitations.append("Runnable waiting time unavailable. Kernel scheduler statistics are disabled or unreadable.")
    if end is None:
        limitations.append("Capture lacks an end marker. Its final observation interval is unknown.")
    if incomplete_scans or omitted_thread_rows:
        limitations.append("Thread coverage is incomplete. See the scan and omitted-row counts.")
    ordered = sorted(entities.values(), key=lambda entity: (
        entity.pid, entity.tid, entity.process_start_ticks, entity.task_start_ticks))
    return {
        "meta": meta, "complete": end is not None, "end_reason": end.get("reason") if end else None,
        "observed_seconds": (latest - started) / NS, "lifecycle": dict(lifecycle),
        "incomplete_thread_scans": incomplete_scans, "omitted_thread_rows": omitted_thread_rows,
        "processes": [entity.summary(ticks) for entity in ordered if entity.tid == 0],
        "threads": [entity.summary(ticks) for entity in ordered if entity.tid],
        "limitations": limitations,
    }


def compare(before, after):
    baseline, current = before["meta"], after["meta"]
    reasons = []
    if not baseline.get("workload") or baseline.get("workload") != current.get("workload"):
        reasons.append("Captures lack the same explicit workload label.")
    for key in ("kernel", "online_cpus", "interval_ms", "ticks_per_second"):
        if baseline.get(key) != current.get(key):
            reasons.append(f"Capture setting differs: {key}.")
    if not before["complete"] or not after["complete"]:
        reasons.append("At least one capture is incomplete.")
    count = len(before["processes"])
    if not count or count != len(after["processes"]):
        reasons.append("Observed process counts differ or are zero.")
    for summary in (before, after):
        if summary["lifecycle"].get("target_unavailable") or summary["lifecycle"].get("sample_gap"):
            reasons.append("A target was unavailable or unreadable during a capture.")
            break
    tolerance = max(baseline["interval_ms"] / 1000, before["observed_seconds"] * 0.05)
    if abs(before["observed_seconds"] - after["observed_seconds"]) > tolerance:
        reasons.append("Observation windows differ by more than one interval or 5 percent.")
    changes = []
    if not reasons:
        for name in ("cpu_percent_of_one_core", "peak_sampled_rss_bytes"):
            values = [[process[name] for process in summary["processes"]] for summary in (before, after)]
            if any(value is None for group in values for value in group):
                continue
            old, new = (
                max(group) if name == "peak_sampled_rss_bytes" else sum(group) for group in values
            )
            changes.append({
                "metric": name, "baseline": old, "current": new, "difference": new - old,
                "percent_change": (new - old) * 100 / old if old else None,
            })
    return {
        "comparable_settings": not reasons, "limitations": reasons + [
            "Workload equivalence is user asserted. Observation duration is profiler time.",
            "Peak RSS comparison uses the largest sampled per-process value.",
            "These changes are descriptive. Repeated controlled runs are required for regression inference.",
        ],
        "metric_changes": changes,
    }


def amount(metric, value):
    return f"{value / 1024**2:.1f} MiB" if metric.endswith("_bytes") else f"{value:.1f}%"


def print_comparison(result):
    for change in result["metric_changes"]:
        name, percent = change["metric"], change["percent_change"]
        suffix = f" ({percent:+.1f}%)" if percent is not None else ""
        print(f"{name} {amount(name, change['baseline'])} → {amount(name, change['current'])}{suffix}")
    for issue in result["limitations"]:
        print(f"- {issue}")


def print_report(summary):
    print(f"procfs capture, {summary['observed_seconds']:.3f} seconds, "
          f"{len(summary['processes'])} processes, {len(summary['threads'])} thread identities")
    for process in summary["processes"]:
        cpu = process["cpu_percent_of_one_core"]
        usage = f"{cpu:.1f}% of one core" if cpu is not None else "unavailable"
        rss = process["peak_sampled_rss_bytes"]
        memory = f"{rss / 1024**2:.1f} MiB" if rss is not None else "unavailable"
        print(f"PID {process['pid']} {process['comm']!r} | CPU {usage} | sampled peak RSS {memory}")
        for metric in ("read_bytes", "write_bytes"):
            data = process["counters"].get(metric)
            if data:
                print(f"  {metric} {data['delta']} over {data['observed_ns'] / NS:.3f} seconds")
    for issue in summary["limitations"]:
        print(f"- {issue}")


def main():
    parser = argparse.ArgumentParser(prog="traceos")
    subcommands = parser.add_subparsers(dest="command", required=True)
    for command in ("report", "compare"):
        subparser = subcommands.add_parser(command)
        subparser.add_argument("capture")
        if command == "compare":
            subparser.add_argument("current")
            subparser.add_argument("--series", action="store_true", help="compare benchmark manifests with raw or aggregate captures")
        subparser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "compare" and args.series:
            from regression import compare_paths, render
            result = compare_paths(args.capture, args.current)
            if args.json:
                print(json.dumps(result, indent=2, allow_nan=False))
            else:
                render(result)
            return 0
        result = summarize(args.capture)
        if args.command == "compare":
            result = compare(result, summarize(args.current))
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        elif args.command == "report":
            print_report(result)
        else:
            print_comparison(result)
    except (OSError, ValueError, OverflowError, KeyError, TypeError, AttributeError, StopIteration) as error:
        print(f"traceos: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
