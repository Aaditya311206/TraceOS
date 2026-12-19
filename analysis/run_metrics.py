"""Collect run-level measurements without mixing task generations or percentile estimates."""
import hashlib
from collections import Counter, defaultdict
from pathlib import Path

from aggregate import Histogram
from detect import load_object, rows
from diagnose import Correlator, aggregate_input, diagnose, diagnostic_settings

NS = 1_000_000_000
HISTOGRAMS = {"scheduling": ("scheduler", "runnable_wait"), "syscall": ("syscalls", "latency"),
              "block": ("block", "service_latency"), "futex": ("syscalls", "futex"),
              "tcp_rtt": ("tcp", "srtt")}
HISTOGRAM_FAMILIES = {family for family, _ in HISTOGRAMS.values()}
APP = {"execution_ns", "throughput_ops_s", "request_p50_ns", "request_p95_ns", "request_p99_ns"}
UNITS = {"execution_ns": "ns", "throughput_ops_s": "operations/s", "cpu_one_core_pct": "% of one CPU",
         "peak_rss_bytes": "bytes", "accounted_storage_bytes_s": "bytes/s",
         "leader_context_switches_s": "switches/s", "observed_thread_switches_s": "switches/s", "runnable_wait_ns": "ns",
         "runnable_wait_per_s": "ns/s", "syscalls_s": "calls/s", "futex_elapsed_per_s": "ns/s",
         "tcp_max_retransmit_snapshot": "historical segments", "tcp_retransmits_s": "segments/s"}
for label in (*HISTOGRAMS, "request"):
    for p in (50, 95, 99):
        UNITS[f"{label}_p{p}_ns"] = "ns"
for label in HISTOGRAMS:
    UNITS[f"{label}_mean_ns"] = "ns"


def uint(value, label, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"invalid {label}")
    return value


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def point(value, samples, family, **details):
    return dict(value=value, samples=samples, family=family, **details)


def merge_hist(target, source):
    bins = Counter()
    for low, high, count in source["buckets"]:
        uint(low, "bucket start")
        uint(high, "bucket end", low)
        bins[low, high] += uint(count, "bucket count", 1)
    count = uint(source["count"], "histogram count", 1)
    if count != sum(bins.values()):
        raise ValueError("inconsistent histogram sample counts")
    low = uint(source["min_ns"], "histogram minimum")
    high = uint(source["max_ns"], "histogram maximum", low)
    target.bins.update(bins)
    target.minimum = low if target.minimum is None else min(target.minimum, low)
    target.maximum = high if target.maximum is None else max(target.maximum, high)
    target.count += count
    target.total += uint(source["total_ns"], "histogram total")


class Metrics:
    def __init__(self):
        self.hist = defaultdict(Histogram)
        self.counters = defaultdict(Counter)
        self.samples = 0
        self.rss = self.retrans = None
        self.thread_switches = Counter()
        self.leader_switches = Counter()

    def add_thread(self, row):
        counters = (row.get("procfs") or {}).get("counters", {})
        v, i = (counters.get(k, {}) for k in ("voluntary_switches", "involuntary_switches"))
        if not v.get("covered_ns") or (v["covered_ns"],v["intervals"]) != (i.get("covered_ns"),i.get("intervals")):
            return
        observation = {"delta": v["delta"]+i["delta"], "covered_ns": v["covered_ns"], "intervals": v["intervals"]}
        self.thread_switches.update(observation)
        if row["tid"] == row["tgid"]:
            self.leader_switches.update(observation)

    def add(self, row):
        for label, (family, key) in HISTOGRAMS.items():
            obj = row.get(family) or {}
            h = ((obj.get("by_category") or {}).get("futex") or {}).get("latency") if label == "futex" else obj.get(key)
            if h:
                merge_hist(self.hist[label], h)
        proc = row.get("procfs") or {}
        for name, cnt in proc.get("counters", {}).items():
            self.counters[name].update(cnt)
        self.samples += proc.get("samples", 0)
        rss = proc.get("peak_sampled_rss_bytes")
        if rss is not None:
            self.rss = max(self.rss or 0, rss)
        snap = (row.get("tcp") or {}).get("max_socket_retransmit_snapshot")
        if snap is not None:
            self.retrans = max(self.retrans or 0, snap)

    def finish(self, spans, ticks, min_samples):
        metrics = {}
        for label, h in self.hist.items():
            family = HISTOGRAMS[label][0]
            merged = h.wire()
            metrics[f"{label}_mean_ns"] = point(h.total / h.count, h.count, family)
            for p in (50, 95, 99):
                bounds = merged[f"p{p}"]
                enough = h.count >= max(min_samples, (100 + (100-p) - 1) // (100-p))
                metrics[f"{label}_p{p}_ns"] = point(bounds["estimate_ns"] if enough else None, h.count, family,
                                                     lower_ns=bounds["lower_ns"], upper_ns=bounds["upper_ns"])
            if label == "scheduling":
                metrics["runnable_wait_ns"] = point(h.total, h.count, family)
            duration = spans.get("ebpf")
            if duration:
                rate = NS / (duration[1] - duration[0])
                if label == "syscall":
                    metrics["syscalls_s"] = point(h.count * rate, h.count, family)
                if label in ("futex", "scheduling"):
                    key = "futex_elapsed_per_s" if label == "futex" else "runnable_wait_per_s"
                    metrics[key] = point(h.total * rate, h.count, family)
        if self.rss is not None:
            metrics["peak_rss_bytes"] = point(self.rss, self.samples, "procfs")
        if self.retrans is not None:
            metrics["tcp_max_retransmit_snapshot"] = point(self.retrans, None, "tcp")
        cpu = self.counters["cpu_ticks"]
        if ticks and cpu["covered_ns"]:
            metrics["cpu_one_core_pct"] = point(100 * cpu["delta"] * NS / (ticks * cpu["covered_ns"]),
                                                cpu["intervals"], "procfs", covered_ns=cpu["covered_ns"])
        v, i = (self.counters[k] for k in ("voluntary_switches", "involuntary_switches"))
        if v["covered_ns"] and v["covered_ns"] == i["covered_ns"] and v["intervals"] == i["intervals"]:
            metrics["leader_context_switches_s"] = point((v["delta"] + i["delta"]) * NS / v["covered_ns"],
                                                         v["intervals"], "procfs", covered_ns=v["covered_ns"])
        leader = self.leader_switches
        if leader["covered_ns"]:
            metrics["leader_context_switches_s"] = point(leader["delta"]*NS/leader["covered_ns"], leader["intervals"],
                                                         "procfs", covered_ns=leader["covered_ns"])
        if self.thread_switches["intervals"] and spans.get("procfs"):
            lo, hi = spans["procfs"]
            metrics["observed_thread_switches_s"] = point(self.thread_switches["delta"]*NS/(hi-lo),
                                                          self.thread_switches["intervals"], "procfs")
        read, write = (self.counters[k] for k in ("read_bytes", "write_bytes"))
        if read["covered_ns"] and read["covered_ns"] == write["covered_ns"] and read["intervals"] == write["intervals"]:
            metrics["accounted_storage_bytes_s"] = point((read["delta"]+write["delta"])*NS/read["covered_ns"],
                                                         read["intervals"], "procfs", covered_ns=read["covered_ns"])
        return metrics


def app_metrics(data, target, workload, inputs, spans, minimum):
    for key, value in target.items():
        if data.get(key) != value:
            raise ValueError("application measurement belongs to a different process generation")
    if (data.get("workload") != workload or data.get("clock") != "CLOCK_MONOTONIC"
            or any(not data.get(k) or any(src.get(k) != data[k] for src in inputs)
                   for k in ("boot_id", "pid_namespace_inode"))):
        raise ValueError("application measurement provenance mismatch")
    start = uint(data["start_ns"], "application start")
    end = uint(data["end_ns"], "application end", start + 1)
    duration = end - start
    if spans and all(max(lo,start) >= min(hi,end) for lo,hi in spans.values()):
        raise ValueError("application measurement is disjoint from capture")
    result = {"execution_ns": point(duration, 1, "application")}
    if data.get("completed") is not None:
        count = uint(data["completed"], "completed operations")
        result["throughput_ops_s"] = point(count * NS / duration, count, "application")
    if data.get("socket_retransmit_delta") is not None:
        delta = uint(data["socket_retransmit_delta"], "process socket retransmission delta")
        result["tcp_retransmits_s"] = point(delta * NS / duration, delta, "application")
    if "request_latencies_ns" in data:
        latencies = sorted(uint(t, "request latency") for t in data["request_latencies_ns"])
        for p in (50, 95, 99):
            n = len(latencies)
            value = latencies[(n*p+99)//100-1] if n >= max(minimum, (199-p)//(100-p)) else None
            result[f"request_p{p}_ns"] = point(value, n, "application")
    covered = len(spans) == len(inputs) and all(lo <= start < end <= hi for lo, hi in spans.values())
    return result, covered


def read_run(root, spec, cohort):
    cfg = diagnostic_settings(cohort["profile"].get("thresholds"))
    target = spec["target"]
    target = {k: uint(target[k], k, 1 if k == "tgid" else 0) for k in ("tgid", "process_start_ticks")}
    path = (root / spec["capture"]).resolve()
    observation = Metrics()
    issues, finding, causes = set(), {}, {}
    gap_windows = 0
    selected = False
    window_ms = uint(cohort["profile"]["window_ms"], "window size", 1)
    if window_ms > 3_600_000:
        raise ValueError("window size exceeds the aggregate limit")
    auxiliary = load_object(root / spec["evidence"]) if spec.get("evidence") else None
    with path.open("rb") as f:
        header = next(rows(f))
        raw = header["type"] != "aggregate_meta"
    settings = dict(filter_scope=header.get("filter",cohort["profile"].get("filter_scope")),
                    interval_ms=header.get("interval_ms",cohort["profile"].get("interval_ms")))
    for k, actual in settings.items():
        if k in cohort["profile"] and cohort["profile"][k] != actual:
            raise ValueError(f"recorded and declared profiler settings differ for {k}")
    if settings["filter_scope"] == "tid":
        raise ValueError("process-level comparison requires a TGID-scoped kernel capture")
    for k in ("kernel","online_cpus"):
        if header.get(k) is not None and spec["environment"].get(k) not in (None,header[k]):
            raise ValueError(f"declared environment disagrees with capture for {k}")
    with aggregate_input(path, window_ms if raw else None) as stream:
        for item in diagnose(stream, cfg, auxiliary):
            if item["type"] == "diagnostic_meta":
                inputs, coverage = item["inputs"], item["coverage"]
            if item.get("process") != target:
                continue
            for rank, cause in enumerate(item.get("ranked_causes", []), 1):
                witness = item["cases"][cause["strongest_cases"][0]]
                candidate = next(c for c in witness["ranked_causes"] if c["cause"] == cause["cause"])
                strength = (tuple(candidate["rank_key"]), -rank)
                if cause["cause"] not in causes or strength > causes[cause["cause"]][0]:
                    facts = [n for n in witness["graph"]["nodes"] if n["id"] in candidate["supporting"]]
                    causes[cause["cause"]] = (strength, dict(rank=rank, witness=candidate, facts=facts,
                                                              window=item["window"], thread=witness["thread"]))
        stream.seek(0)
        iterator = rows(stream)
        meta = next(iterator)
        if meta["window_ns"] != window_ms * 1_000_000:
            raise ValueError("declared window size differs from capture")
        if any(src.get("workload") and src["workload"] != cohort["workload"] for src in inputs):
            raise ValueError("captured workload differs from declared workload")
        footer = next(r for r in iterator if r["type"]=="aggregate_end")
        partitions = Correlator(meta,footer,cfg,auxiliary)
        model = partitions.model
        stream.seek(0)
        iterator = rows(stream)
        for row in iterator:
            if row["type"] == "gap":
                model.streaks.clear()
                gap_windows += row["window_count"]
            if row["type"] != "window":
                continue
            matching = [entity for entity in row["entities"] if all(entity[k] == v for k, v in target.items())]
            for entity in matching:
                if entity["tid"] is None:
                    observation.add(entity)
                    selected = True
                else:
                    observation.add_thread(entity)
            issues.update(k for k, v in row.get("quality", {}).items() if v)
            for f in model.analyze(dict(row, entities=matching)):
                domains = {m["source"] for m in f["measurements"] if m.get("threshold_key")}
                if "workload" in domains and not any("procfs" in sources and
                        partitions.application(target,row,span) for sources,span in partitions.partitions(row)):
                    continue
                if "workload" in domains:
                    domains.add("procfs")
                if ("procfs" in domains and domains.intersection(HISTOGRAM_FAMILIES) and
                        not any(len(sources)==2 for sources,_ in partitions.partitions(row))):
                    continue
                key = f["category"]
                if key not in finding or f["severity"]["ratio"] > finding[key]["severity"]["ratio"]:
                    finding[key] = f
    if not selected:
        raise ValueError(f"selected process generation absent from {path.name}")
    spans = {}
    by_source = {c["source"]: c for c in coverage}
    families = {}
    for src in inputs:
        name = src["source"]
        footer = by_source[name]
        lo, hi = src.get("starts_at_ns"), footer.get("end_ns")
        if lo is not None and hi is not None and lo < hi:
            spans[name] = [lo, hi]
        for family, info in footer["families"].items():
            families[family] = (info["state"] == "observed" and footer["ended"] and
                                (family == "procfs" or info["coverage"] == "no_reported_loss") and
                                not any(v for k, v in footer.get("diagnostics", {}).items() if not k.endswith("_events")))
    metrics = observation.finish(spans, model.ticks, cfg["minimum_latency_samples"])
    app, linked = None, False
    if spec.get("application"):
        app_path = (root / spec["application"]).resolve()
        app = load_object(app_path)
        measured, linked = app_metrics(app, target, cohort["workload"], inputs, spans, cfg["minimum_latency_samples"])
        metrics.update(measured)
    for m in metrics.values():
        fam = m["family"]
        m["quality"] = "measured" if fam == "application" or (families.get(fam) and not issues) else "limited"
        if fam == "procfs" and m.get("covered_ns") and "procfs" in spans:
            lo, hi = spans["procfs"]
            if m["covered_ns"] < cfg["minimum_counter_coverage"] * (hi-lo):
                m["quality"] = "limited"
    return dict(id=spec["id"], pair=spec.get("pair"), warmup=spec.get("warmup", False),
                capture=str(path), sha256=sha256(path), target=target, environment=spec["environment"],
                condition=cohort["condition"], inputs=inputs, recording_settings=settings, coverage=coverage, spans_ns=spans,
                families=families, window_issues=sorted(issues), metrics=metrics, findings=finding,
                causes={k: v[1] for k, v in causes.items()}, application=spec.get("application"),
                application_interval_ns=[app["start_ns"], app["end_ns"]] if app else None,
                detector_coverage=dict(model.counts), gap_windows=gap_windows,
                evidence=spec.get("evidence"), application_inside_capture=linked)

