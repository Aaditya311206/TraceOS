"""Bounded streaming aggregation for TraceOS schema 1."""

import argparse
from collections import Counter, OrderedDict
from contextlib import ExitStack
from dataclasses import dataclass
import heapq
import json
import sys

from telemetry import Capture, COUNTERS, NS


class Histogram:
    """Eight integer buckets per power-of-two band."""
    __slots__ = ("bins", "count", "total", "minimum", "maximum")

    def __init__(self):
        self.bins = Counter()
        self.count = self.total = 0
        self.minimum = self.maximum = None

    def add(self, value):
        base = 1 << max(0, value.bit_length() - 1)
        step = max(1, base // 8)
        lower = value // step * step
        self.bins[lower, lower + step - 1] += 1
        self.count += 1
        self.total += value
        self.minimum = value if self.minimum is None else min(value, self.minimum)
        self.maximum = value if self.maximum is None else max(value, self.maximum)

    def wire(self):
        buckets = sorted(self.bins.items())
        ranks = [(self.count * p + 99) // 100 for p in (50, 95, 99)]
        bounds, previous = [], 0
        for (lower, upper), count in buckets:
            previous += count
            while len(bounds) < len(ranks) and previous >= ranks[len(bounds)]:
                lo, hi = max(lower, self.minimum), min(upper, self.maximum)
                bounds.append({"estimate_ns": (lo + hi) // 2, "lower_ns": lo, "upper_ns": hi})
        return {
            "count": self.count, "total_ns": self.total, "min_ns": self.minimum, "max_ns": self.maximum,
            "p50": bounds[0], "p95": bounds[1], "p99": bounds[2],
            "buckets": [[lower, upper, count] for (lower, upper), count in buckets],
        }


class Entity:
    def __init__(self):
        self.events = Counter()
        self.counters = {}
        self.histograms = {}
        self.syscalls = {}
        self.category_latency = {}
        self.states = Counter()
        self.other_syscalls = 0
        self.failures = 0
        self.rss_peak = None
        self.block_operations = Counter()
        self.block_failures = 0
        self.tcp_directions = Counter()
        self.rtt_missing = 0
        self.retrans_samples = 0
        self.retrans_max = None

    def observe(self, event, deltas):
        self.events[event.kind] += 1
        values = event.values
        hist = {"on_cpu": "on_cpu", "runnable": "runnable_wait", "syscall": "syscall",
                "original_bio_complete": "original_bio_latency",
                "block_complete": "block_service", "tcp_activity": "tcp_srtt"}.get(event.kind)
        if hist:
            value = values.get("srtt_ns") if hist == "tcp_srtt" else values["duration_ns"]
            if value is None:
                self.rtt_missing += 1
            else:
                if hist not in self.histograms:
                    self.histograms[hist] = Histogram()
                self.histograms[hist].add(value)
        if event.kind == "sample":
            if values["state"]:
                self.states[values["state"]] += 1
            rss = values["rss_bytes"]
            if rss is not None:
                self.rss_peak = rss if self.rss_peak is None else max(self.rss_peak, rss)
            for key, (delta, covered) in deltas.items():
                counter = self.counters.setdefault(key, [0, 0, 0])
                counter[0] += delta
                counter[1] += covered
                counter[2] += 1
        elif event.kind == "syscall":
            category = values["category"]
            if category is not None:
                if category not in self.category_latency:
                    self.category_latency[category] = Histogram()
                self.category_latency[category].add(values["duration_ns"])
            number = values["number"]
            failure = int(bool(values["errno"]))
            self.failures += failure
            if number in self.syscalls or len(self.syscalls) < 128:
                stats = self.syscalls.setdefault(number, [0, 0, 0, 0])
                stats[0] += 1
                stats[1] += failure
                stats[2] += values["duration_ns"]
                stats[3] = max(stats[3], values["duration_ns"])
            else:
                self.other_syscalls += 1
        elif event.kind == "block_complete":
            self.block_operations[values["operation"]] += 1
            self.block_failures += int(values["block_status"] != 0)
        elif event.kind == "tcp_activity":
            self.tcp_directions[values["direction"]] += 1
            snapshot = values["socket_retransmits_total"]
            if snapshot is not None:
                self.retrans_samples += 1
                self.retrans_max = snapshot if self.retrans_max is None else max(self.retrans_max, snapshot)

    def wire(self):
        histograms = {key: item.wire() for key, item in self.histograms.items()}
        return {
            "events": dict(self.events),
            "procfs": None if not self.events["sample"] else {
                "samples": self.events["sample"], "peak_sampled_rss_bytes": self.rss_peak,
                "states": dict(self.states),
                "counters": {k: {"delta": v[0], "covered_ns": v[1], "intervals": v[2]}
                             for k, v in self.counters.items()},
            },
            "scheduler": None if not any(self.events[k] for k in ("wake", "on_cpu", "runnable", "migrate", "task_exit"))
            else {"on_cpu": histograms.get("on_cpu"), "runnable_wait": histograms.get("runnable_wait")},
            "syscalls": None if not self.events["syscall"] else {
                "observed_completions": self.events["syscall"], "observed_failures": self.failures,
                "latency": histograms["syscall"], "other_syscalls": self.other_syscalls,
                "by_category": {key: {"latency": hist.wire()} for key, hist in self.category_latency.items()},
                "by_number": {k: {"completions": v[0], "failures": v[1], "total_ns": v[2], "max_ns": v[3]}
                              for k, v in self.syscalls.items()},
            },
            "block": None if not (self.events["block_issue"] or self.events["block_complete"]) else {
                "issues": self.events["block_issue"], "completions": self.events["block_complete"],
                "service_latency": histograms.get("block_service"),
                "completed_operations": dict(self.block_operations), "failed_completions": self.block_failures,
            },
            **({"original_bio": {"submit_to_completion_latency": histograms["original_bio_latency"]}}
               if self.events["original_bio_complete"] else {}),
            "tcp": None if not self.events["tcp_activity"] else {
                "observations": self.events["tcp_activity"], "missing_rtt": self.rtt_missing,
                "directions": dict(self.tcp_directions),
                "srtt": histograms.get("tcp_srtt"), "socket_retransmit_snapshots": self.retrans_samples,
                "max_socket_retransmit_snapshot": self.retrans_max, "unique_retransmit_count": None,
            },
        }


@dataclass(slots=True)
class State:
    last_sample: tuple | None = None
    exit_ns: int | None = None
    kernel_start_ns: int | None = None


class Windows:
    def __init__(self, origin, size, cap, aligned):
        self.origin, self.size, self.cap, self.aligned = origin, size, cap, aligned
        self.index = 0
        self.rows = {}
        self.states = OrderedDict()
        self.stats = Counter()
        self.quality = Counter()
        self.window_totals = Counter()
        self.have_window = False

    def flush(self):
        if not self.have_window:
            return None
        return {
            "type": "window", "index": self.index, "start_ns": self.index * self.size,
            "end_ns_exclusive": (self.index + 1) * self.size,
            "accepted_events_by_family": dict(self.window_totals), "quality": dict(self.quality),
            "entities": [identity(key) | entity.wire() for key, entity in self.rows.items()],
        }

    def advance(self, index):
        if self.have_window:
            yield self.flush()
        previous = self.index + int(self.have_window)
        if index > previous:
            yield {"type": "gap", "first_window": previous, "window_count": index - previous,
                   "reason": "no_observations"}
        self.index = index
        self.rows.clear()
        self.window_totals.clear()
        self.quality.clear()
        self.have_window = False

    def mark(self, name):
        self.stats[name] += 1
        self.quality[name] += 1

    def state(self, key):
        if key not in self.states:
            if len(self.states) >= self.cap:
                self.states.popitem(last=False)
                self.mark("identity_state_evictions")
            self.states[key] = State()
        self.states.move_to_end(key)
        self.stats["peak_identity_states"] = max(len(self.states), self.stats["peak_identity_states"])
        return self.states[key]

    def choose_keys(self, event):
        process = (event.tgid, 0, event.process_start_ticks, None, None)
        if not event.tid:
            return [process]
        if not self.aligned and event.task_start_ns is not None:
            thread = (event.tgid, event.tid, event.process_start_ticks, None, event.task_start_ns)
        else:
            thread = (event.tgid, event.tid, event.process_start_ticks, event.task_start_ticks, None)
            previous = self.states.get(thread)
            if (event.task_start_ns is not None and previous is not None and previous.kernel_start_ns is not None
                    and previous.kernel_start_ns != event.task_start_ns):
                self.mark("same_tick_identity_collision")
                thread = (*thread[:-1], event.task_start_ns)
        return [thread] if event.source == "procfs" else [thread, process]

    def sample_deltas(self, event, state):
        if event.kind != "sample":
            return {}
        values = event.values
        if values["thread_scan_complete"] is False:
            self.mark("incomplete_thread_scan")
        if state.last_sample is None:
            state.last_sample = (event.ts_ns, values)
            return {}
        prior_ts, prior = state.last_sample
        index = values["index"]
        if index <= prior["index"] or event.ts_ns <= prior_ts:
            self.mark("conflicting_or_old_sample")
            return None
        state.last_sample = (event.ts_ns, values)
        if index != prior["index"] + 1:
            self.mark("procfs_sample_gap")
            return {}
        result = {}
        for name in COUNTERS:
            before, after = prior[name], values[name]
            if before is None or after is None:
                continue
            if after < before:
                self.mark("counter_reset")
                continue
            result[name] = (after - before, event.ts_ns - prior_ts)
        return result

    def observe(self, event):
        self.have_window = True
        self.window_totals[event.family] += 1
        if event.kind in ("sample_gap", "target_unavailable"):
            self.mark(event.kind)
            return
        for key in self.choose_keys(event):
            if key not in self.rows and len(self.rows) >= self.cap:
                self.mark("entity_observations_omitted")
                continue
            state = self.state(key)
            is_thread = key[1] != 0
            if is_thread and event.task_start_ns is not None:
                state.kernel_start_ns = event.task_start_ns
            if (is_thread and event.kind in ("task_exit", "thread_exit_observed")
                    or not is_thread and event.kind == "process_exit_observed"):
                state.exit_ns = event.ts_ns
            elif state.exit_ns is not None and event.ts_ns > state.exit_ns:
                if event.kind in ("block_complete", "original_bio_complete"):
                    self.mark("completion_after_task_exit")
                else:
                    self.mark("post_exit_observation")
                    continue
            deltas = self.sample_deltas(event, state)
            if deltas is None:
                continue
            if key not in self.rows:
                self.rows[key] = Entity()
            self.rows[key].observe(event, deltas)
        self.stats["peak_window_entities"] = max(self.stats["peak_window_entities"], len(self.rows))


def identity(key):
    pid, tid, leader, ticks, nanos = key
    return {"tgid": pid, "tid": tid or None, "process_start_ticks": leader,
            "task_start_ticks": ticks, "task_start_ns": nanos}


def require_alignment(captures):
    if len(captures) == 1:
        return False
    first, second = (item.header for item in captures)
    keys = ("boot_id", "pid_namespace_inode", "ticks_per_second")
    if any(not first.get(key) or first[key] != second.get(key) for key in keys) or any(
        header.get("embedded_monotonic_offset_zero") is not True or header.get("started_ns") is None
        for header in (first, second)
    ):
        raise ValueError("capture clock domains are unverified or incompatible; aggregate legacy files separately")
    ticks = first["ticks_per_second"]
    if type(ticks) is not int or ticks <= 0 or NS % ticks:
        raise ValueError("cannot correlate procfs ticks to BPF task timestamps")
    return True


def aggregate(captures, window_ns, max_entities, normalized=None):
    aligned = require_alignment(captures)
    streams = [tagged(index, source) for index, source in enumerate(captures)]
    merged = heapq.merge(*streams, key=lambda item: (item[0], item[1]))
    first = next(merged, None)
    starts = [item.started_ns for item in captures if item.started_ns is not None]
    if first is not None:
        starts.append(first[0])
    origin = min(starts) if starts else None
    writer = Windows(origin, window_ns, max_entities, aligned)
    yield {"type": "aggregate_meta", "schema": "traceos.aggregate", "version": 1,
           "telemetry_schema": "traceos.telemetry/1", "origin_monotonic_ns": origin,
           "window_ns": window_ns, "aligned_captures": aligned,
           "inputs": [{"source": item.source, "starts_at_ns": item.started_ns,
                       "ticks_per_second": item.ticks,
                       **{key: item.header[key] for key in ("online_cpus", "boot_id", "pid_namespace_inode", "workload")
                          if key in item.header}} for item in captures],
           **({"kernel_event_order": "offline_event_time"}
              if any(item.source == "ebpf" and item.reorder_ns is None for item in captures) else {}),
           "interval_assignment": "completion_window", "percentile_estimate": "nearest_rank_bucket_midpoint"}
    if normalized is not None:
        print(json.dumps({"type": "telemetry_meta", "schema": "traceos.telemetry", "version": 1,
                          "origin_monotonic_ns": origin}), file=normalized)

    def process(item):
        ts, stream, event = item
        capture = captures[stream]
        capture.metrics[f"{event.family}_events"] += 1
        index = (ts - origin) // window_ns
        if index != writer.index:
            yield from writer.advance(index)
        if normalized is not None:
            print(json.dumps(event.wire(origin), separators=(",", ":")), file=normalized)
        writer.observe(event)

    if first is not None:
        yield from process(first)
    for item in merged:
        yield from process(item)
    if writer.have_window:
        yield writer.flush()
    if origin is not None:
        ends = [item.end_ns for item in captures if item.end_ns is not None and item.end_ns > origin]
        if ends:
            final = (max(ends) - origin - 1) // window_ns
            if final > writer.index or not writer.have_window:
                if writer.have_window:
                    yield from trailing_gap(writer.index, final)
                else:
                    yield from writer.advance(final + 1)
    ends = [item.end_ns for item in captures]
    overlap = (max(0, min(ends) - max(item.started_ns for item in captures))
               if aligned and all(end is not None for end in ends) else None)
    footer = {"type": "aggregate_end", "schema": "traceos.aggregate", "version": 1,
              "source_overlap_ns": overlap,
              "window_diagnostics": dict(writer.stats), "inputs": [item.completeness() for item in captures],
              "source_loss_granularity": "capture_only"}
    if normalized is not None:
        print(json.dumps(footer | {"type": "telemetry_end", "schema": "traceos.telemetry"}), file=normalized)
    yield footer


def trailing_gap(index, final):
    yield {"type": "gap", "first_window": index + 1, "window_count": final - index, "reason": "no_observations"}


def tagged(index, capture):
    for event in capture.events():
        yield event.ts_ns, index, event


def bounded(limit):
    def parse(value):
        value = int(value)
        if not 1 <= value <= limit:
            raise argparse.ArgumentTypeError(f"expected an integer in 1..{limit}")
        return value
    return parse


def main(argv=None):
    parser = argparse.ArgumentParser(prog="traceos aggregate")
    parser.add_argument("--procfs")
    parser.add_argument("--kernel")
    parser.add_argument("--window-ms", type=bounded(3_600_000), default=1000)
    parser.add_argument("--reorder-ms", type=bounded(10_000), default=100)
    parser.add_argument("--max-buffered", type=bounded(16_384), default=4096)
    parser.add_argument("--offline-kernel-event-limit", type=bounded(1_000_000),
                        help="sort a completed kernel capture by event time, failing above this event count")
    parser.add_argument("--max-entities", type=bounded(2048), default=256)
    parser.add_argument("--normalized-out", help="write new unified telemetry NDJSON to this path")
    args = parser.parse_args(argv)
    if not (args.procfs or args.kernel):
        parser.error("provide --procfs, --kernel, or both")
    try:
        with ExitStack() as stack:
            captures = [Capture(stack.enter_context(open(path, "rb")), name, args.reorder_ms * 1_000_000,
                                args.max_buffered)
                        for name, path in (("procfs", args.procfs), ("ebpf", args.kernel)) if path]
            if args.offline_kernel_event_limit:
                if not args.kernel:
                    parser.error("offline kernel ordering requires --kernel")
                kernel = next(c for c in captures if c.source == "ebpf")
                kernel.reorder_ns = None
                kernel.buffer_cap = args.offline_kernel_event_limit
            require_alignment(captures)
            output = stack.enter_context(open(args.normalized_out, "x", encoding="utf-8")) if args.normalized_out else None
            for record in aggregate(captures, args.window_ms * 1_000_000, args.max_entities, output):
                print(json.dumps(record, separators=(",", ":"), allow_nan=False))
    except (OSError, ValueError) as error:
        print(f"traceos aggregate: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
