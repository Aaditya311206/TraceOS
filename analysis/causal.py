"""Window-scoped explanatory graphs over TraceOS aggregate v1."""
from detect import counter, histogram, number, perf_tail, rate, thread_id, wall


GUIDANCE = {
    "scheduling_delay": ("Affinity, scheduling policy or guest preemption can delay dispatch.",
                         "Compare CPU placement, host load and cgroup throttling over this interval."),
    "cpu_contention": ("Shared quota and restricted CPU placement can resemble CPU competition.",
                       "Measure competing runnable tasks and throttled time on the allowed CPUs."),
    "kernel_interaction": ("Intentional polling, timed sleeps or a blocking API can dominate syscall elapsed time.",
                           "Compare call counts per operation and separate sleeping from executing calls."),
    "synchronization_wait": ("A worker may intentionally wait for work or a timeout.",
                             "Trace futex operation modes and compare wait sites with the application critical path."),
    "storage_wait": ("Page-cache misses, filesystem locks and metadata operations can prolong file API calls.",
                     "Compare matched request timing with file operations and guest device queueing."),
    "network_wait": ("Peer scheduling, delayed ACKs and the remote service can affect this pattern.",
                     "Compare per-connection TCP_INFO, application spans and peer-side timing."),
    "resource_saturation": ("A larger working set or an expected workload phase can exceed a configured budget.",
                            "Check cgroup pressure, enforcement and workload mix during the observed slowdown."),
}


class Graph:
    def __init__(self):
        self.nodes = {}
        self.edges = set()

    def node(self, key, kind, **fields):
        value = dict(id=key, kind=kind, **fields)
        if self.nodes.setdefault(key, value) != value:
            raise ValueError(f"inconsistent evidence node {key}")
        return key

    def link(self, src, label, dst):
        self.edges.add((src, label, dst))

    def wire(self):
        return {"nodes": [self.nodes[k] for k in sorted(self.nodes)],
                "edges": [dict(source=a, relation=b, target=c) for a, b, c in sorted(self.edges)]}


class Case:
    def __init__(self, proc, row, bounds, checks, flags):
        self.process = {"tgid": proc["tgid"], "process_start_ticks": proc["process_start_ticks"]}
        self.thread = thread_id(row) if row["tid"] is not None else None
        self.bounds, self.checks, self.flags = bounds, checks, flags
        self.graph, self.causes, self.symptoms = Graph(), [], set()
        self.app_bad, self.app_good = [], []

    def fact(self, family, name, value, unit, scope=None):
        if number(value) is None:
            return None
        if scope is None:
            scope = "process" if family == "application" or self.thread is None else "thread"
        return self.graph.node(f"{family}.{name}", "measurement", value=value, unit=unit, family=family, scope=scope)

    def symptom(self, name, *facts):
        key = self.graph.node("symptom." + name, "observed_symptom", label=name)
        self.symptoms.add(key)
        for fact in filter(None, facts):
            self.graph.link(fact, "measures", key)
        return key

    def note(self, kind, message, target):
        key = self.graph.node(kind + "." + message, kind, text=message)
        self.graph.link(key, kind, target)

    def candidate(self, name, symptom, facts, missing=(), counters=()):
        facts = sorted(set(filter(None, facts)))
        families = {self.graph.nodes[key]["family"] for key in facts}
        anchor = self.graph.node("cause." + name, "candidate", label=name)
        self.graph.link(anchor, "may_explain", symptom)
        for fact in facts:
            self.graph.link(fact, "supports", anchor)
        for app in self.app_bad:
            self.graph.link(anchor, "coincides_with", app)
        contradictions = sorted(set(counters) | set(self.app_good))
        for fact in contradictions:
            self.graph.link(fact, "contradicts", anchor)
        missing = list(missing)
        if not self.app_bad and not self.app_good:
            missing.append("Comparable application throughput or latency in this interval")
        for message in missing:
            self.note("missing", message, anchor)
        alternative, step = GUIDANCE[name]
        self.note("alternative", alternative, anchor)
        observed = families - {"application"}
        issues = set(self.flags)
        for family in observed:
            issues.update(self.checks[family])
        # Application facts share one lineage whatever the number of application metrics.
        lineages = families | ({"application"} if self.app_bad else set())
        tier = 0 if contradictions or issues else 2 if len(lineages) >= 2 else 1
        self.causes.append(dict(cause=name, node=anchor, tier=("tentative", "measured_pattern", "corroborated")[tier],
                                rank_key=[tier, -int(bool(contradictions)), len(lineages)],
                                supporting=facts, independent_domains=sorted(lineages),
                                quality_issues=sorted(issues), contradictory=contradictions, missing=missing,
                                alternative=alternative, investigate=step))

    def result(self):
        if not self.causes and not self.symptoms:
            self.note("missing", "No qualifying mechanism and impact combination in this scope",
                      self.graph.node("scope", "scope"))
        elif self.symptoms and not self.causes:
            for key in self.app_bad:
                self.note("missing", "An attributed mechanism in this scope", key)
        self.causes.sort(key=lambda c: (*(-n for n in c["rank_key"]), c["cause"]))
        for i, cause in enumerate(self.causes, 1):
            cause["rank"] = i
        supported = [c for c in self.causes if c["tier"] != "tentative"]
        return {"type": "diagnosis", "process": self.process, "thread": self.thread, "window": self.bounds,
                "status": "ranked_hypotheses" if supported else "insufficient_evidence",
                "symptoms": sorted(self.symptoms), "ranked_causes": self.causes, "graph": self.graph.wire()}


def present(value, threshold):
    return value is not None and value >= threshold


def measured_capacity(model, case):
    clock = next(r for r in model.meta["inputs"] if r["source"] == "procfs")
    values = set()
    for snapshot in model.cpu_contexts.get((case.process["tgid"], case.process["process_start_ticks"]), ()):
        when = number(snapshot.get("measured_ns"))
        if (when is None or not case.bounds["start_monotonic_ns"] <= when < case.bounds["end_monotonic_ns_exclusive"]
                or any(clock.get(k) is None or snapshot.get(k) != clock[k] for k in ("boot_id", "pid_namespace_inode"))):
            continue
        caps = [n for k in ("affinity_cpus", "cgroup_quota_cores") if (n := number(snapshot.get(k)))]
        if caps:
            values.add(min(caps))
    return values.pop() if len(values) == 1 else None


def observed_app(case, app, config):
    if not app:
        return
    for label, observed, reference, unit in app["pairs"]:
        value = case.fact("application", label, observed, unit)
        base = case.fact("application", label + "_reference", reference, unit)
        change = (1 - observed / reference if label == "throughput" else observed / reference - 1)
        threshold = config["throughput_loss_fraction"] if label == "throughput" else config["latency_increase_fraction"]
        if change >= threshold:
            case.app_bad.append(case.symptom(label + "_degradation", value, base))
        else:
            key = case.graph.node("comparison." + label, "counter_observation",
                                  text=f"{label} stayed within the configured degradation threshold")
            for node in (value, base):
                case.graph.link(node, "measures", key)
            case.app_good.append(key)
    if app.get("latency_samples") is not None:
        sample = case.fact("application", "latency_samples", app["latency_samples"], "requests")
        for node in case.app_bad + case.app_good:
            if "latency" in node:
                case.graph.link(sample, "measures", node)


def explain(case, row, proc, seconds, cfg, model, app, use_proc, use_kernel):
    observed_app(case, app, cfg)
    thread = case.thread is not None
    # Process rows duplicate eBPF thread totals. Only a thread witness can connect kernel families.
    def interval(family, name, hist, threshold, wall_key=None):
        tail = perf_tail(hist, cfg)
        fraction = wall(hist, seconds)
        facts = [case.fact(family, name + "_count", hist.get("count"), "samples"),
                 case.fact(family, name + "_p95_lower", tail, "ms")]
        if wall_key:
            facts.extend([case.fact(family, name + "_elapsed", hist.get("total_ns"), "ns"),
                          case.fact(family, name + "_per_wall", fraction, "ns/ns")])
        return present(tail, cfg[threshold]) and (wall_key is None or present(fraction, cfg[wall_key])), facts

    if use_proc and not thread:
        rss = number((proc.get("procfs") or {}).get("peak_sampled_rss_bytes"))
        read, write = (rate(counter(proc, k), seconds, cfg) for k in ("read_bytes", "write_bytes"))
        storage = (read + write) / 2**20 if None not in (read, write) else None
        budget_facts = []
        for name, value, key, unit in (("peak_rss", None if rss is None else rss / 2**20, "rss_budget_mib", "MiB"),
                                       ("storage_rate", storage, "io_budget_mib_per_s", "MiB/s")):
            if cfg[key] and present(value, cfg[key]):
                budget_facts.append(case.fact("procfs", name, value, unit))
        if budget_facts:
            over = case.symptom("resource_budget_exceeded", *budget_facts)
            if case.app_bad:
                case.candidate("resource_saturation", over, budget_facts,
                               ["Direct pressure or enforced limit measurements"])
            else:
                case.note("missing", "Concurrent application degradation or pressure measurement", over)
    if not thread or not use_kernel:
        return
    scheduler = row.get("scheduler")
    waiting, wf = interval("scheduler", "runnable", histogram(scheduler, "runnable_wait"),
                           "scheduler_p95_ms", "scheduler_wait_wall")
    oncpu = case.fact("scheduler", "on_cpu_elapsed", histogram(scheduler, "on_cpu").get("total_ns"), "ns")
    if waiting:
        delay = case.symptom("delayed_runnable_dispatch", *wf)
        case.candidate("scheduling_delay", delay, wf + [oncpu], ["Run queue competitors and throttled time"])
        if use_proc:
            ticks = rate(counter(proc, "cpu_ticks"), seconds, cfg)
            cap = measured_capacity(model, case)
            if ticks is not None and cap and model.ticks:
                used = ticks / model.ticks / cap
                if present(used, cfg["cpu_utilization"]):
                    busy = case.fact("procfs", "process_cpu_capacity_used", used, "fraction", "process")
                    capacity = case.fact("procfs", "context_capacity", cap, "cores", "process")
                    case.candidate("cpu_contention", delay, wf + [busy, capacity],
                                   ["Actual competitor occupancy or cgroup throttle time"])
                    case.graph.link("cause.cpu_contention", "could_underlie", "cause.scheduling_delay")

    calls = row.get("syscalls") or {}
    total = histogram(calls, "latency")
    slow, sf = interval("syscalls", "syscall", total, "syscall_p95_ms", "syscall_busy_wall")
    count = number(calls.get("observed_completions"))
    frequency = None if count is None else count / seconds
    call_rate = case.fact("syscalls", "completed_syscall_rate", frequency, "calls/s")
    frequent = present(frequency, cfg["syscalls_per_s"]) and present(wall(total, seconds), cfg["syscall_busy_wall"])
    categories = calls.get("by_category") or {}
    if frequent:
        symptom = case.symptom("frequent_costly_kernel_calls", call_rate, *sf)
        contrary = []
        futex_ns = number(histogram(categories.get("futex"), "latency").get("total_ns"))
        elapsed = number(total.get("total_ns"))
        if elapsed and futex_ns is not None and futex_ns > elapsed / 2:
            contrary.append(case.fact("syscalls", "futex_share_of_elapsed", futex_ns / elapsed, "fraction"))
        case.candidate("kernel_interaction", symptom, sf + [call_rate], ["Kernel CPU time per call"], contrary)
    elif slow:
        symptom = case.symptom("slow_system_calls", *sf)
        case.note("missing", "Call-specific CPU, sleep and blocking breakdown", symptom)

    futex, ff = interval("syscalls", "futex", histogram(categories.get("futex"), "latency"),
                         "futex_p95_ms", "futex_wall")
    if futex:
        symptom = case.symptom("long_futex_calls", *ff)
        if case.app_bad or waiting:
            case.candidate("synchronization_wait", symptom, ff + (wf if waiting else []),
                           ["Futex operation, wait site and owner or waker"])
        else:
            case.note("missing", "Independent evidence that futex time affected progress", symptom)

    for family, metric, limit, api, cause in (
        ("block", "service_latency", "block_p95_ms", "file_api", "storage_wait"),
        ("tcp", "srtt", "tcp_srtt_p95_ms", "socket_api", "network_wait"),
    ):
        high, facts = interval(family, metric, histogram(row.get(family), metric), limit)
        if not high:
            continue
        symptom = case.symptom("elevated_" + metric, *facts)
        burden = wall(histogram(categories.get(api), "latency"), seconds)
        api_fact = case.fact("syscalls", api + "_per_wall", burden, "ns/ns")
        auxiliary = []
        threshold = cfg["file_api_wall"] if family == "block" else cfg["syscall_busy_wall"]
        if present(burden, threshold):
            auxiliary.append(api_fact)
        if family == "block" and use_proc:
            observations = row.get("procfs") or {}
            states = observations.get("states") or {}
            count = observations.get("samples") or 0
            if count >= 4 and sum(states.values()) == count:
                fraction = states.get("D", 0) / count
                if present(fraction, cfg["d_state_fraction"]):
                    auxiliary.append(case.fact("procfs", "thread_uninterruptible_fraction", fraction, "fraction"))
        if family == "tcp":
            snap = case.fact("tcp", "maximum_retransmit_snapshot",
                             (row.get("tcp") or {}).get("max_socket_retransmit_snapshot"), "historical segments")
            if snap:
                case.graph.link(snap, "context_only", symptom)
            if app and app.get("tcp_retransmit_delta") is not None:
                delta = app["tcp_retransmit_delta"]
                observed = case.fact("application", "process_socket_retransmit_delta", delta, "segments")
                if present(delta / seconds, cfg["tcp_retransmits_per_s"]):
                    auxiliary.append(observed)
        if auxiliary or case.app_bad:
            case.candidate(cause, symptom, facts + auxiliary, ["Per-operation critical path linkage"])
        else:
            case.note("missing", "Concurrent application degradation or matching API burden", symptom)

