"""TraceOS diagnostic input validation, scoped correlation and CLI."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
import sys
import tempfile

from aggregate import aggregate, bounded
from causal import Case, explain
from detect import Detector, NS, group_id, load_object, number, quality, rows, settings
from telemetry import Capture


def diagnostic_settings(overrides=None):
    overrides = dict(overrides or {})
    latency = overrides.pop("latency_increase_fraction", 0.20)
    if not number(latency):
        raise ValueError("latency_increase_fraction must be finite and positive")
    return dict(settings(overrides), latency_increase_fraction=latency)


@contextmanager
def aggregate_input(path, window_ms):
    with open(path, "rb") as source:
        header = next(rows(source), {})
        source.seek(0)
        if header.get("type") == "aggregate_meta":
            if window_ms is not None:
                raise ValueError("--window-ms applies to raw captures only")
            yield source
            return
        kind = {"kernel_meta": "ebpf", "meta": "procfs"}.get(header.get("type"))
        if not kind:
            raise ValueError("expected a TraceOS capture or aggregate")
        capture = Capture(source, kind, 100_000_000, 4096)
        with tempfile.TemporaryFile("w+b") as spool:
            for item in aggregate([capture], (window_ms or 1000) * 1_000_000, 256, None):
                spool.write(json.dumps(item, separators=(",", ":"), allow_nan=False).encode() + b"\n")
            spool.seek(0)
            yield spool


class Correlator:
    def __init__(self, meta, footer, cfg, evidence):
        self.model = Detector(cfg, meta, footer, evidence)
        self.cfg, self.meta = cfg, meta
        self.inputs = {r["source"]: r for r in meta["inputs"]}
        self.ends = {r["source"]: r for r in footer["inputs"]}
        if (set(self.inputs) != set(self.ends) or len(self.inputs) != len(meta["inputs"])
                or len(self.ends) != len(footer["inputs"]) or self.inputs.keys() - {"procfs", "ebpf"}):
            raise ValueError("inconsistent source metadata")
        self.issues = {}
        for fam in ("procfs", "scheduler", "syscalls", "block", "tcp"):
            self.issues[fam] = quality([fam], footer, set(), False)["coverage_issues"]
        clock = [(r.get("boot_id"), r.get("pid_namespace_inode"), r.get("ticks_per_second"))
                 for r in self.inputs.values()]
        self.joinable = (len(clock) == 2 and None not in clock[0] and clock[0] == clock[1]
                         and meta.get("aligned_captures") is True and (footer.get("source_overlap_ns") or 0) > 0)
        self.origin = meta.get("origin_monotonic_ns")

    def partitions(self, window):
        lo, hi = (self.origin + window[k] for k in ("start_ns", "end_ns_exclusive"))
        spans = {}
        for name, r in self.inputs.items():
            start, end = r.get("starts_at_ns"), self.ends[name].get("end_ns")
            left, right = max(lo, start if start is not None else lo), min(hi, end if end is not None else hi)
            if right > left:
                spans[name] = (left, right, None in (start, end))
        if self.joinable and len(spans) == 2 and spans["procfs"] == spans["ebpf"] and not spans["procfs"][2]:
            yield ("procfs", "ebpf"), spans["procfs"]
        else:
            for name, span in sorted(spans.items()):
                yield (name,), span

    def application(self, proc, window, span):
        data = self.model.auxiliary.get("workload") or {}
        inp = self.inputs.get("procfs", {})
        # Explicit boot and PID namespace bind externally supplied measurements.
        keys = ("boot_id", "pid_namespace_inode")
        if (not inp.get("workload") or data.get("id") != inp["workload"]
                or any(inp.get(k) is None or data.get(k) != inp[k] for k in keys)
                or data.get("origin_monotonic_ns") != self.origin or span[2]):
            return None
        record = self.model.workload_windows.get((*group_id(proc), window["index"]), {})
        width = window["end_ns_exclusive"] - window["start_ns"]
        if span[1] - span[0] != width or record.get("observed_ns") != width:
            return None
        baseline = data.get("baseline") or {}
        app = {"pairs": []}
        throughput = self.model.workload(proc, window)
        if throughput:
            app["pairs"].append(("throughput", throughput["operations_per_s"], throughput["reference"], "operations/s"))
        count = record.get("latency_samples")
        latency, ref = number(record.get("latency_p95_ns")), number(baseline.get("latency_p95_ns"))
        if (type(count) is int and count >= self.cfg["minimum_latency_samples"] and latency is not None and ref
                and type(baseline.get("latency_samples")) is int
                and baseline["latency_samples"] >= self.cfg["minimum_latency_samples"]):
            app["pairs"].append(("latency_p95", latency, ref, "ns"))
            app["latency_samples"] = count
        delta = record.get("tcp_retransmit_delta")
        if type(delta) is int and delta >= 0:
            app["tcp_retransmit_delta"] = delta
        return app

    def analyze(self, window):
        groups = defaultdict(dict)
        for row in window["entities"]:
            pid, start = group_id(row)
            if type(pid) is not int or pid <= 0 or type(start) is not int or start < 0:
                continue
            ident = tuple(row.get(k) for k in ("tid", "task_start_ticks", "task_start_ns"))
            if ident[0] is not None and (type(ident[0]) is not int or ident[0] <= 0
                    or not any(type(x) is int and x >= 0 for x in ident[1:])):
                continue
            if ident in groups[pid, start]:
                raise ValueError("duplicate entity generation within one window")
            groups[pid, start][ident] = row
        issues = {k for k, v in window.get("quality", {}).items() if v}
        ambiguous = "same_tick_identity_collision" in issues
        for sources, span in self.partitions(window):
            lo, hi, estimated = span
            flags = issues | ({"source boundary unavailable; using nominal interval"} if estimated else set())
            bounds = dict(index=window["index"], start_monotonic_ns=lo, end_monotonic_ns_exclusive=hi,
                          sources=list(sources), estimated_bounds=estimated)
            if len(self.inputs) > len(sources):
                bounds["correlation_limit"] = ("Source coverage differs within this window" if self.joinable else
                                               "Compatible clocks and positive overlap could not be established")
            for (pid, start), group in sorted(groups.items()):
                leader = group.get((None, None, None))
                proc = leader or {"tgid": pid, "process_start_ticks": start, "tid": None}
                app = self.application(proc, window, span) if "procfs" in sources and not ambiguous else None
                cases = []
                for ident in sorted(group, key=lambda key: tuple(-1 if n is None else n for n in key)):
                    row = group[ident]
                    kernel = "ebpf" in sources and any(row.get(k) for k in ("scheduler", "syscalls", "block", "tcp"))
                    sampled = "procfs" in sources and bool(row.get("procfs"))
                    if not (kernel or sampled or (app and row["tid"] is None)):
                        continue
                    # A process rollup contains the same kernel events as its threads.
                    if row["tid"] is None and kernel and not (sampled or app) and len(group) > 1:
                        continue
                    case = Case(proc, row, bounds, self.issues, flags)
                    seconds = (hi - lo) / NS
                    if ambiguous or seconds < self.cfg["minimum_window_s"]:
                        case.note("missing", "Unambiguous generation and minimum observation duration",
                                  case.graph.node("scope", "scope"))
                    else:
                        explain(case, row, proc, seconds, self.cfg, self.model, app,
                                "procfs" in sources, kernel)
                    if row["tid"] is None and kernel and len(group) == 1:
                        case.note("missing", "Thread generation with attributed kernel events",
                                  case.graph.node("scope", "scope"))
                    cases.append(case.result())
                if cases:
                    # Compare witnesses across threads without transferring their evidence.
                    ranking = {}
                    for i, case in enumerate(cases):
                        for c in case["ranked_causes"]:
                            ranking.setdefault(c["cause"], []).append((c["rank_key"], i))
                    ranked = []
                    for name, witnesses in ranking.items():
                        best = max(key for key, _ in witnesses)
                        ranked.append(dict(cause=name, rank_key=best, witness_cases=[i for _, i in witnesses],
                                           strongest_cases=[i for key, i in witnesses if key == best]))
                    ranked.sort(key=lambda c: (*(-x for x in c["rank_key"]), c["cause"]))
                    yield dict(type="process_diagnosis", process={"tgid": pid, "process_start_ticks": start},
                               window=bounds, cases=cases, ranked_causes=ranked,
                               status="ranked_hypotheses" if ranked and ranked[0]["rank_key"][0] else "insufficient_evidence")


def diagnose(stream, cfg, evidence=None):
    iterator = rows(stream)
    meta = next(iterator, {})
    if (meta.get("schema"), meta.get("version"), meta.get("type")) != ("traceos.aggregate", 1, "aggregate_meta"):
        raise ValueError("expected aggregate schema version 1")
    width = meta.get("window_ns")
    if type(width) is not int or width <= 0:
        raise ValueError("invalid window width")
    footer, next_index = None, 0
    for rec in iterator:
        if footer is not None:
            raise ValueError("aggregate records after footer")
        kind = rec["type"]
        if kind == "window":
            idx = rec["index"]
            if (idx != next_index or rec["start_ns"] != idx * width or rec["end_ns_exclusive"] != (idx + 1) * width
                    or type(meta.get("origin_monotonic_ns")) is not int):
                raise ValueError("inconsistent aggregate window or clock origin")
            next_index += 1
        elif kind == "gap" and rec["first_window"] == next_index and rec["window_count"] > 0:
            next_index += rec["window_count"]
        elif kind == "aggregate_end" and rec.get("version") == 1 and rec.get("schema") == meta["schema"]:
            footer = rec
        else:
            raise ValueError("invalid aggregate record or gap")
    if footer is None:
        raise ValueError("missing aggregate footer")
    model = Correlator(meta, footer, cfg, evidence)
    yield dict(type="diagnostic_meta", schema="traceos.diagnosis", version=1, inputs=meta["inputs"],
               coverage=footer["inputs"], thresholds=cfg)
    counts = defaultdict(int)
    stream.seek(0)
    for rec in rows(stream):
        if rec["type"] == "window":
            for result in model.analyze(rec):
                counts[result["status"]] += 1
                yield result
        elif rec["type"] == "gap":
            counts["unobserved_windows"] += rec["window_count"]
    yield dict(type="diagnostic_end", counts=dict(counts),
               status="ranked_hypotheses" if counts.get("ranked_hypotheses") else "insufficient_evidence")


def human(row):
    if row["type"] == "diagnostic_end":
        print("Capture result:", row["status"], dict(row["counts"]))
    if row["type"] != "process_diagnosis":
        return
    win, proc = row["window"], row["process"]
    print(f"PID {proc['tgid']} (start {proc['process_start_ticks']} ticks), monotonic "
          f"[{win['start_monotonic_ns']}, {win['end_monotonic_ns_exclusive']}) ns: {row['status']}")
    if "correlation_limit" in win:
        print("  Correlation limit:", win["correlation_limit"])
    for rank, candidate in enumerate(row["ranked_causes"], 1):
        print(f"  {rank}. Possible {candidate['cause']} (witnesses {candidate['witness_cases']})")
    for i, case in enumerate(row["cases"]):
        print(f"  Witness {i}, {case['thread'] or 'process-wide'}")
        for node in case["graph"]["nodes"]:
            if node["kind"] == "measurement":
                print(f"    {node['id']} = {node['value']} {node['unit']}")
            elif node["kind"] in ("observed_symptom", "missing", "counter_observation"):
                print("   ", node["kind"], node.get("label") or node["text"])
        for candidate in case["ranked_causes"]:
            print("    Inference:", candidate["cause"], candidate["tier"], "from", ", ".join(candidate["supporting"]))
            for issue in candidate["quality_issues"] + candidate["contradictory"]:
                print("    Qualifier:", issue)
            print("    Alternative:", candidate["alternative"])
            print("    Investigate:", candidate["investigate"])


def main():
    parser = argparse.ArgumentParser(prog="traceos diagnose")
    parser.add_argument("capture", help="raw procfs/eBPF capture or version 1 aggregate")
    parser.add_argument("--window-ms", type=bounded(3_600_000), help="window size for raw input")
    parser.add_argument("--thresholds")
    parser.add_argument("--evidence")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        cfg = diagnostic_settings(load_object(args.thresholds) if args.thresholds else None)
        evidence = load_object(args.evidence) if args.evidence else None
        with aggregate_input(args.capture, args.window_ms) as stream:
            for result in diagnose(stream, cfg, evidence):
                if args.json:
                    print(json.dumps(result, separators=(",", ":"), allow_nan=False))
                else:
                    human(result)
    except (ValueError, OSError, TypeError, KeyError, AttributeError, OverflowError) as error:
        print(f"traceos diagnose: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

