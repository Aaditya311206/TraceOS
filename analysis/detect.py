"""Deterministic evidence ranking for TraceOS aggregate schema 1."""

import argparse
from collections import defaultdict
import json
import math
import sys

NS = 1_000_000_000
DEFAULTS = {
    "minimum_window_s": 0.25, "minimum_counter_coverage": 0.5, "minimum_latency_samples": 30,
    "cpu_utilization": 0.85, "scheduler_p95_ms": 5, "scheduler_wait_wall": 0.10,
    "syscalls_per_s": 10000, "syscall_busy_wall": 0.10, "syscall_p95_ms": 5,
    "switches_per_s": 2000, "involuntary_switch_fraction": 0.25,
    "block_p95_ms": 10, "file_api_wall": 0.15, "d_state_fraction": 0.25,
    "futex_p95_ms": 5, "futex_wall": 0.15, "tcp_srtt_p95_ms": 100,
    "tcp_retransmits_per_s": 1, "rss_budget_mib": None, "io_budget_mib_per_s": None,
    "throughput_loss_fraction": 0.20, "minimum_workload_events": 20, "sustained_windows": 3,
}

RULES = {
    "cpu_contention": ("Runnable competition or a shared CPU quota can produce this pattern.",
                       "Check per-thread affinity, cgroup cpu.max and throttling, and co-running processes."),
    "scheduler_wait": ("CPU affinity, scheduling policy or guest preemption can delay dispatch.",
                       "Compare runnable latency with CPU placement, cgroup throttling and host load."),
    "syscall_frequency": ("A workload phase that intentionally makes many small calls can cross the limit.",
                          "Group calls by syscall number and compare counts per workload operation."),
    "slow_syscall": ("Timeouts, sleep and blocking calls may intentionally spend time in the kernel.",
                     "Separate syscall types and inspect slow calls against application phase and latency."),
    "context_switches": ("A busy concurrent workload may intentionally yield often.",
                         "Use thread-level switch and scheduler evidence to isolate contention or wakeups."),
    "block_latency": ("Guest device scheduling, request mix and backing storage can affect service time.",
                      "Compare read/write distributions with queue depth and host/guest disk metrics."),
    "io_related_wait": ("File API time may include page cache, filesystem locks or metadata work. D-state can have non-storage causes.",
                        "Align file-operation latency and thread states with matched block completions."),
    "futex_overhead": ("Timed waits, condition variables and worker idling can produce similar futex traces.",
                       "Inspect synchronization paths, futex wait mode and application throughput."),
    "tcp_rtt": ("Loopback scheduling, delayed ACKs and network path changes can affect smoothed RTT.",
                "Compare per-connection RTT against the expected path and workload."),
    "tcp_retransmissions": ("Congestion, packet loss and reordering can cause retransmissions.",
                            "Check same-window TCP_INFO and interface statistics against a known-good run."),
    "rss_budget": ("A larger working set, cache or shared resident pages can raise RSS.",
                   "Verify the configured budget and inspect memory maps and cgroup memory pressure."),
    "storage_budget": ("Sequential I/O, warm-up, or provisioning traffic can consume the expected byte budget.",
                       "Compare byte rate per workload phase and inspect file I/O and cgroup I/O limits."),
    "sustained_degradation": ("Different input mix, concurrency or startup phase can reduce throughput.",
                              "Repeat the same configuration and investigate the overlapping resource evidence."),
}


def number(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


def settings(overrides=None):
    config = DEFAULTS.copy()
    for key, value in (overrides or {}).items():
        if key not in config:
            raise ValueError(f"unknown threshold {key}")
        if value is None and DEFAULTS[key] is None:
            continue
        if number(value) is None or value <= 0:
            raise ValueError(f"{key} must be finite and positive")
        if (key.endswith("_fraction") or key in {"minimum_counter_coverage", "cpu_utilization"}
                ) and value > 1:
            raise ValueError(f"{key} must be at most 1")
        if key in {"minimum_latency_samples", "minimum_workload_events", "sustained_windows"} and type(value) is not int:
            raise ValueError(f"{key} must be an integer")
        config[key] = value
    return config


def metric(name, value, unit, source, threshold=None):
    return {"name": name, "value": value, "unit": unit, "source": source, "threshold_key": threshold}


def histogram(group, name):
    return (group or {}).get(name) or {}


def perf_tail(hist, config):
    rank = hist.get("p95") or {}
    count = number(hist.get("count"))
    lower = number(rank.get("lower_ns"))
    if count is None or count < config["minimum_latency_samples"] or lower is None:
        return None
    return lower / 1_000_000


def wall(hist, seconds):
    total = number(hist.get("total_ns"))
    return None if total is None or not seconds else total / NS / seconds


def counter(row, key):
    return ((row.get("procfs") or {}).get("counters") or {}).get(key) or {}


def rate(sample, seconds, config):
    delta, covered = number(sample.get("delta")), number(sample.get("covered_ns"))
    if delta is None or not covered or covered / NS < seconds * config["minimum_counter_coverage"]:
        return None
    return delta / (covered / NS)


def thread_id(row):
    return {key: row.get(key) for key in ("tid", "task_start_ticks", "task_start_ns")}


def group_id(row):
    return row["tgid"], row["process_start_ticks"]


def quality(families, footer, problems, corroborated):
    issues = []
    for family in sorted(set(families)):
        info = next((item["families"].get(family) for item in footer.get("inputs", [])
                     if family in item.get("families", {})), None)
        if not info:
            issues.append(f"{family}: coverage unavailable")
            continue
        loss = info.get("loss")
        if (info.get("coverage") in ("degraded", "unknown")
                or info.get("state") not in ("observed",)):
            issues.append(f"{family}: {info.get('coverage') or info.get('state')}")
        if loss and any(loss.get(key) for key in ("ring_drops", "state_failures", "unpaired_exits")):
            issues.append(f"{family}: ring_drops={loss.get('ring_drops')}, "
                          f"state_failures={loss.get('state_failures')}, unpaired_exits={loss.get('unpaired_exits')}")
        source = next(item for item in footer["inputs"] if family in item.get("families", {}))
        if not source.get("ended"):
            issues.append(f"{family}: capture did not end cleanly")
        if source.get("status") == "degraded" and any(
            value for key, value in source.get("diagnostics", {}).items() if not key.endswith("_events")
        ):
            issues.append(f"{family}: malformed, rejected or missing source records")
    issues.extend(sorted(problems))
    return {"grade": "limited" if issues else "corroborated" if corroborated else "measured",
            "calculation": "limited for coverage or quality problems; corroborated for independent "
                           "measurement evidence; otherwise measured",
            "coverage_issues": issues}


class Detector:
    def __init__(self, config, meta, footer, auxiliary=None):
        self.config, self.meta, self.footer = config, meta, footer
        self.auxiliary = auxiliary or {}
        self.streaks = {}
        self.cpu_contexts = defaultdict(list)
        for item in self.auxiliary.get("cpu_contexts", []):
            self.cpu_contexts[item.get("tgid"), item.get("process_start_ticks")].append(item)
        self.workload_windows = {}
        for item in (self.auxiliary.get("workload") or {}).get("windows", []):
            key = item.get("tgid"), item.get("process_start_ticks"), item.get("index")
            if key in self.workload_windows:
                raise ValueError("duplicate workload observation")
            self.workload_windows[key] = item
        self.counts = defaultdict(int)
        self.ticks = next((row.get("ticks_per_second") for row in meta["inputs"]
                           if row["source"] == "procfs"), None)
        self.online = next((row.get("online_cpus") for row in meta["inputs"]
                            if row["source"] == "procfs"), None)

    def elapsed(self, window):
        origin = self.meta.get("origin_monotonic_ns")
        low, high = window["start_ns"], window["end_ns_exclusive"]
        ends = [row.get("end_ns") for row in self.footer.get("inputs", ())]
        # Unknown capture boundaries keep the full window as a conservative rate denominator.
        if origin is not None and ends and all(end is not None for end in ends):
            high = min(high, max(ends) - origin)
        return max(0, high - low) / NS

    def context(self, proc, window):
        origin = self.meta.get("origin_monotonic_ns")
        clock = next((item for item in self.meta["inputs"] if item.get("boot_id") and
                      item.get("pid_namespace_inode")), {})
        for item in self.cpu_contexts.get(group_id(proc), ()):
            timestamp = number(item.get("measured_ns"))
            if (origin is not None and timestamp is not None and item.get("boot_id") == clock.get("boot_id")
                    and item.get("pid_namespace_inode") == clock.get("pid_namespace_inode")
                    and clock and (item.get("tgid"), item.get("process_start_ticks")) == group_id(proc)
                    and origin + window["start_ns"] <= timestamp < origin + window["end_ns_exclusive"]):
                caps = [cap for key in ("affinity_cpus", "cgroup_quota_cores")
                        if (cap := number(item.get(key))) is not None and cap > 0]
                if caps:
                    return min(caps), {"affinity_cpus": item.get("affinity_cpus"),
                                       "cgroup_quota_cores": item.get("cgroup_quota_cores")}
        online = number(self.online)
        return (online, {"online_cpus": online}) if online else (None, {})

    def workload(self, proc, window):
        dataset = self.auxiliary.get("workload") or {}
        baseline = dataset.get("baseline") or {}
        label = dataset.get("id")
        captured_label = next((item.get("workload") for item in self.meta["inputs"]
                               if item["source"] == "procfs" and item.get("workload")), None)
        if (not label or captured_label != label or
                dataset.get("origin_monotonic_ns") != self.meta.get("origin_monotonic_ns")):
            return None
        row = self.workload_windows.get((*group_id(proc), window["index"]))
        if row is None:
            return None
        reference, completed = number(baseline.get("operations_per_s")), number(row.get("completed"))
        duration = number(row.get("observed_ns"))
        if (not reference or completed is None or not duration
                or duration != window["end_ns_exclusive"] - window["start_ns"]
                or max(completed, reference * duration / NS) < self.config["minimum_workload_events"]):
            return None
        return {"id": label, "reference": reference, "completed": completed,
                "operations_per_s": completed * NS / duration,
                "tcp_retransmit_delta": number(row.get("tcp_retransmit_delta"))}

    def analyze(self, window):
        index, seconds = window["index"], self.elapsed(window)
        if seconds < self.config["minimum_window_s"]:
            self.counts["short_windows"] += 1
            self.streaks.clear()
            return []
        processes = {}
        threads = defaultdict(list)
        for row in window["entities"]:
            if row["tid"] is None:
                processes[group_id(row)] = row
            else:
                threads[group_id(row)].append(row)
        findings = []
        next_streaks = {}
        for key, proc in processes.items():
            findings.extend(self.process(proc, threads.get(key, []), window, seconds, next_streaks))
        self.streaks = next_streaks
        return sorted(findings, key=lambda finding: (-finding["severity"]["ratio"], finding["category"],
                                                      finding["process"]["tgid"]))

    def process(self, proc, threads, window, seconds, next_streaks):
        output, missing = [], set()
        group = {"tgid": proc["tgid"], "process_start_ticks": proc["process_start_ticks"]}
        config = self.config
        quality_flags = {f"window: {key}" for key, value in window.get("quality", {}).items()
                         if value and key in {"entity_observations_omitted", "procfs_sample_gap",
                                             "incomplete_thread_scan", "identity_state_evictions",
                                             "same_tick_identity_collision", "counter_reset", "sample_gap"}}

        def threshold(name, value, unit, source, key):
            return metric(name, value, unit, source, key)

        def decide(category, tests, families, *, extras=(), affected=(), caveats=(),
                   contradictory=(), corroborated=False):
            if any(item["value"] is None for item in tests):
                missing.add(category)
                return False
            matches = [item["value"] / config[item["threshold_key"]] for item in tests]
            if not matches or min(matches) < 1:
                return False
            ratio = min(matches)
            issue = {
                "category": category, "process": group, "threads": [thread_id(row) for row in affected],
                "window": {key: window[key] for key in ("index", "start_ns", "end_ns_exclusive")},
                "observation_seconds": seconds, "measurements": list(tests) + list(extras),
                "thresholds": {item["threshold_key"]: config[item["threshold_key"]] for item in tests},
                "severity": {"ratio": ratio, "level": "at_least_2x" if ratio >= 2 else
                             "at_least_1_5x" if ratio >= 1.5 else "threshold_met",
                             "calculation": "minimum observed/threshold ratio over the required gates"},
                "evidence_quality": quality(families, self.footer, {
                    flag for flag in quality_flags if "procfs" in families or flag.split()[-1] in (
                        "entity_observations_omitted", "identity_state_evictions", "same_tick_identity_collision")
                }, corroborated),
                "limitations": list(caveats),
                "missing_evidence": [item["name"] for item in extras if item["value"] is None],
                "contradictory_evidence": list(contradictory),
                "alternative_explanations": [RULES[category][0]],
                "investigation": RULES[category][1],
            }
            output.append(issue)
            return True

        def tail(group_name, field, key, name):
            value = histogram(proc.get(group_name), field)
            return value, threshold(name, perf_tail(value, config), "ms", group_name, key)

        def samples(name, value, source):
            return metric(name, value.get("count"), "samples", source)

        sched, wait_tail = tail("scheduler", "runnable_wait", "scheduler_p95_ms", "runnable_wait_p95_lower")
        sched_measure = threshold("runnable_wait_per_window", wall(sched, seconds), "ns/ns", "scheduler",
                                  "scheduler_wait_wall")
        waiting_threads = [row for row in threads if histogram(row.get("scheduler"), "runnable_wait")]
        waiting = decide("scheduler_wait", [wait_tail, sched_measure], ["scheduler"], affected=waiting_threads,
                         extras=[samples("runnable_intervals", sched, "scheduler")],
                         caveats=["Runnable duration is assigned to its completion window."])

        cpu = rate(counter(proc, "cpu_ticks"), seconds, config)
        cap, caps = self.context(proc, window)
        cpu_cores = cpu / self.ticks if cpu is not None and self.ticks else None
        utilization = cpu_cores / cap if cpu_cores is not None and cap else None
        decide("cpu_contention", [threshold("cpu_capacity_used", utilization, "fraction", "procfs",
                                           "cpu_utilization"), wait_tail, sched_measure],
               ["procfs", "scheduler"], affected=waiting_threads, corroborated=True,
               extras=[metric("observed_cpu_cores", cpu_cores, "cores", "procfs"),
                       metric("cpu_capacity_cores", cap, "cores", "cpu_context" if "affinity_cpus" in caps else "procfs"),
                       metric("cpu_capacity_basis", caps, "details", "context"),
                       samples("runnable_intervals", sched, "scheduler")],
               caveats=["Guest online CPU count is an upper bound if process limits are unknown.",
                        "Affinity/quota is a snapshot, and shared quota can be lower in practice.",
                        "Actual cgroup throttling was not measured."])

        workload = self.workload(proc, window)
        calls = proc.get("syscalls") or {}
        syscall_hist, syscall_tail = tail("syscalls", "latency", "syscall_p95_ms", "syscall_p95_lower")
        count = number(calls.get("observed_completions"))
        rate_measure = threshold("completed_syscalls_per_second", count / seconds if count is not None else None,
                                 "calls/s", "syscalls", "syscalls_per_s")
        sys_wall = threshold("syscall_elapsed_per_window", wall(syscall_hist, seconds), "ns/ns", "syscalls",
                             "syscall_busy_wall")
        top_calls = sorted(calls.get("by_number", {}).items(), key=lambda item: (-item[1]["completions"], item[0]))[:5]
        sys_extras = [samples("completed_syscalls", syscall_hist, "syscalls"),
                      metric("observed_failures", calls.get("observed_failures"), "calls", "syscalls"),
                      metric("top_syscall_numbers", dict(top_calls), "details", "syscalls")]
        if workload and workload["completed"] and count is not None:
            sys_extras.append(metric("syscalls_per_completed_operation", count / workload["completed"],
                                      "calls/operation", "syscalls+workload"))
        syscall_threads = [row for row in threads if row.get("syscalls")]
        decide("syscall_frequency", [rate_measure, sys_wall], ["syscalls"], extras=sys_extras,
               affected=syscall_threads, caveats=["Observed syscall time includes blocking, not only CPU execution."])
        decide("slow_syscall", [syscall_tail, sys_wall], ["syscalls"], extras=sys_extras,
               affected=syscall_threads, caveats=["Aggregate percentile mixes syscall types and application phases."])

        for thread in threads:
            voluntary = rate(counter(thread, "voluntary_switches"), seconds, config)
            involuntary = rate(counter(thread, "involuntary_switches"), seconds, config)
            total = voluntary + involuntary if voluntary is not None and involuntary is not None else None
            decide("context_switches", [
                threshold("context_switches_per_second", total, "switches/s", "procfs", "switches_per_s"),
                threshold("involuntary_switch_fraction", involuntary / total if total else
                          (0 if total == 0 else None), "fraction", "procfs", "involuntary_switch_fraction"),
            ], ["procfs"], affected=[thread])

        block_hist, block_tail = tail("block", "service_latency", "block_p95_ms", "block_service_p95_lower")
        block_threads = [row for row in threads if histogram(row.get("block"), "service_latency")]
        block_extras = [samples("completed_block_requests", block_hist, "block")]
        decide("block_latency", [block_tail], ["block"], affected=block_threads, extras=block_extras,
               caveats=["Guest service time covers selected attributable single-bio requests."])
        file_api = ((calls.get("by_category") or {}).get("file_api") or {}).get("latency") or {}
        procfs = proc.get("procfs") or {}
        state_counts = procfs.get("states") or {}
        sampled = number(procfs.get("samples"))
        d_ratio = state_counts.get("D", 0) / sampled if sampled and sampled >= 4 and state_counts else None
        file_measure = threshold("file_api_elapsed_per_window", wall(file_api, seconds), "ns/ns", "syscalls",
                                 "file_api_wall")
        d_measure = threshold("uninterruptible_sample_fraction", d_ratio, "fraction", "procfs", "d_state_fraction")
        if d_ratio is not None and d_ratio >= config["d_state_fraction"]:
            io_evidence, io_family = d_measure, "procfs"
        else:
            io_evidence, io_family = file_measure, "syscalls"
        decide("io_related_wait", [block_tail, io_evidence], ["block", io_family], affected=block_threads,
               extras=block_extras, corroborated=True,
               caveats=["Co-occurrence does not assign individual scheduler waits to block requests."])

        degradation = None if workload is None else max(0, 1 - workload["operations_per_s"] / workload["reference"])
        futex = ((calls.get("by_category") or {}).get("futex") or {}).get("latency") or {}
        if waiting or (degradation is not None and degradation >= config["throughput_loss_fraction"]):
            corroborant = sched_measure if waiting else threshold("throughput_loss", degradation, "fraction",
                                                                  "workload", "throughput_loss_fraction")
            decide("futex_overhead", [threshold("futex_p95_lower", perf_tail(futex, config), "ms", "syscalls",
                                               "futex_p95_ms"),
                   threshold("futex_elapsed_per_window", wall(futex, seconds), "ns/ns", "syscalls", "futex_wall"),
                   corroborant], ["syscalls"] + (["scheduler"] if waiting else []),
                   affected=[row for row in threads if ((row.get("syscalls") or {}).get("by_category") or {}).get("futex")],
                   extras=[samples("futex_intervals", futex, "syscalls")], corroborated=True,
                   caveats=["Futex activity and delay do not identify a lock owner or deadlock."])
        elif futex:
            self.counts["futex_without_corroboration"] += 1

        tcp_hist, tcp_tail = tail("tcp", "srtt", "tcp_srtt_p95_ms", "tcp_srtt_p95_lower")
        tcp = proc.get("tcp") or {}
        tcp_extras = [samples("tcp_rtt_observations", tcp_hist, "tcp"),
                      metric("max_cumulative_retransmit_snapshot", tcp.get("max_socket_retransmit_snapshot"),
                             "historical socket count", "tcp")]
        tcp_threads = [row for row in threads if row.get("tcp")]
        decide("tcp_rtt", [tcp_tail], ["tcp"], extras=tcp_extras, affected=tcp_threads,
               caveats=["Repeated cumulative snapshots cannot establish current retransmissions."],
               contradictory=["No retransmit history was observed in the sampled snapshots."]
               if tcp.get("max_socket_retransmit_snapshot") == 0 else [])
        retrans = workload.get("tcp_retransmit_delta") if workload else None
        decide("tcp_retransmissions", [tcp_tail, threshold("verified_socket_retransmissions_per_second",
               retrans / seconds if retrans is not None else None, "segments/s", "workload", "tcp_retransmits_per_s")],
               ["tcp"], affected=tcp_threads, extras=tcp_extras, corroborated=True,
               caveats=["The delta is supplied independently for unique sockets in the same window."])

        rss = number(procfs.get("peak_sampled_rss_bytes"))
        if config["rss_budget_mib"] is not None:
            decide("rss_budget", [threshold("peak_rss", rss / 2**20 if rss is not None else None, "MiB",
                                           "procfs", "rss_budget_mib")], ["procfs"])
        if config["io_budget_mib_per_s"] is not None:
            read = rate(counter(proc, "read_bytes"), seconds, config)
            write = rate(counter(proc, "write_bytes"), seconds, config)
            storage = (read + write) / 2**20 if read is not None and write is not None else None
            decide("storage_budget", [threshold("accounted_storage_bytes_per_second", storage, "MiB/s", "procfs",
                                               "io_budget_mib_per_s")], ["procfs"])

        if degradation is not None and degradation >= config["throughput_loss_fraction"]:
            key, index = group_id(proc), window["index"]
            last, streak, start = self.streaks.get(key, (-2, 0, index))
            streak, start = (streak + 1, start) if last + 1 == index else (1, index)
            next_streaks[key] = (index, streak, start)
            decide("sustained_degradation", [
                threshold("throughput_loss", degradation, "fraction", "workload", "throughput_loss_fraction"),
                threshold("consecutive_degraded_windows", streak, "windows", "workload", "sustained_windows"),
            ], [], extras=[metric("workload_reference", workload["reference"], "operations/s", "workload"),
                            metric("observed_throughput", workload["operations_per_s"], "operations/s", "workload"),
                            metric("first_degraded_window", start, "window index", "workload")],
               caveats=["Workload equivalence and the baseline are provided by the caller."])

        for category in missing:
            self.counts[f"insufficient:{category}"] += 1
        return output


def rows(file):
    limit = 64 * 1024 * 1024
    while line := file.readline(limit + 1):
        if len(line) > limit:
            raise ValueError("aggregate record exceeds 64 MiB")
        yield json.loads(line)


def report(path, config, auxiliary=None):
    with open(path, "rb") as file:
        iterator = rows(file)
        meta = next(iterator, {})
        if meta.get("type") != "aggregate_meta" or meta.get("schema") != "traceos.aggregate" or meta.get("version") != 1:
            raise ValueError("expected TraceOS aggregate version 1")
        footer = {}
        for record in iterator:
            if footer:
                raise ValueError("aggregate rows after the footer")
            if record.get("type") == "aggregate_end":
                footer = record
        if not footer:
            raise ValueError("aggregate footer missing; finalize the aggregation before detection")
        file.seek(0)
        detector = Detector(config, meta, footer, auxiliary)
        yield {"type": "detection_meta", "schema": "traceos.detection", "version": 1, "thresholds": config,
               "source_completeness": footer.get("inputs", []),
               "coverage_note": "capture loss applies to the entire capture; evidence is not causal"}
        for record in rows(file):
            if record["type"] == "window":
                for result in detector.analyze(record):
                    detector.counts["findings"] += 1
                    yield {"type": "finding", **result}
            elif record["type"] == "gap":
                detector.streaks.clear()
                detector.counts["unobserved_windows"] += record["window_count"]
        yield {"type": "detection_end", "counts": dict(detector.counts)}


def load_object(path):
    with open(path, "rb") as file:
        raw = file.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("configuration file exceeds 4 MiB")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("configuration must be a JSON object")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="traceos detect")
    parser.add_argument("aggregate")
    parser.add_argument("--thresholds", help="JSON object with threshold overrides")
    parser.add_argument("--evidence", help="JSON sidecar with CPU snapshots and workload observations")
    parser.add_argument("--json", action="store_true", help="emit versioned NDJSON")
    args = parser.parse_args(argv)
    try:
        config = settings(load_object(args.thresholds) if args.thresholds else None)
        for row in report(args.aggregate, config, load_object(args.evidence) if args.evidence else None):
            if args.json:
                print(json.dumps(row, separators=(",", ":"), allow_nan=False))
            elif row["type"] == "finding":
                print(f"{row['category']} | PID {row['process']['tgid']} | window {row['window']['index']} | "
                      f"{row['severity']['level']} ({row['severity']['ratio']:.2f}x) | {row['evidence_quality']['grade']}")
                if row["threads"]:
                    print("  Affected TIDs: " + ", ".join(str(thread["tid"]) for thread in row["threads"]))
                for item in row["measurements"]:
                    threshold_key = item["threshold_key"]
                    suffix = f" (threshold {row['thresholds'][threshold_key]})" if threshold_key else ""
                    print(f"  {item['name']} = {item['value']} {item['unit']}{suffix}")
                for message in (*row["limitations"], *row["evidence_quality"]["coverage_issues"]):
                    print(f"  Limit: {message}")
                for message in row["contradictory_evidence"]:
                    print(f"  Counterevidence: {message}")
                print(f"  Alternatives: {' '.join(row['alternative_explanations'])}")
                print(f"  Investigate: {row['investigation']}")
            elif row["type"] == "detection_end":
                print(f"Findings: {row['counts'].get('findings', 0)}. Counts: {row['counts']}")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError) as error:
        print(f"traceos detect: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
