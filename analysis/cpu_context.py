"""Record a Linux process CPU-constraint snapshot for traceos detect."""
import argparse
import json
import os
import sys
import time
from pathlib import Path


def process_start(pid):
    text = Path(f"/proc/{pid}/stat").read_text()
    return int(text.rsplit(")", 1)[1].split()[19])


def cgroup_quota(pid):
    path = next((line.split(":", 2)[2] for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
                 if line.startswith("0::")), None)
    if path is None:
        return None, "cgroup v2 membership unavailable"
    mount = None
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        left, _, right = line.partition(" - ")
        fields = left.split()
        if right.split()[:1] == ["cgroup2"] and fields[3:5] == ["/", "/sys/fs/cgroup"]:
            mount = Path(fields[4])
            break
    if mount is None:
        return None, "full cgroup v2 hierarchy unavailable"
    current = (mount / path.lstrip("/")).resolve()
    if not current.is_relative_to(mount):
        return None, "invalid cgroup location"
    restrictions = []
    try:
        for scope in [current, *current.parents]:
            if scope == mount:
                break
            amount, period = (scope / "cpu.max").read_text().split()
            if amount != "max":
                restrictions.append(int(amount) / int(period))
    except (OSError, ValueError, ZeroDivisionError):
        return None, "at least one ancestor quota is unreadable"
    return min(restrictions) if restrictions else None, "full cgroup v2 ancestor chain"


def snapshot(pid):
    start = process_start(pid)
    self_ns = Path("/proc/self/ns/pid").stat().st_ino
    if self_ns != Path(f"/proc/{pid}/ns/pid").stat().st_ino:
        raise ValueError("CPU snapshot requires the target's PID namespace")
    tasks = sorted(Path(f"/proc/{pid}/task").iterdir())
    if not 1 <= len(tasks) <= 4096:
        raise ValueError("CPU snapshot supports at most 4096 tasks")
    available = set()
    for task in tasks:
        available.update(os.sched_getaffinity(int(task.name)))
    quota, basis = cgroup_quota(pid)
    result = {
        "tgid": pid, "process_start_ticks": start, "pid_namespace_inode": self_ns,
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "measured_ns": time.clock_gettime_ns(time.CLOCK_MONOTONIC), "affinity_cpus": len(available),
        "cgroup_quota_cores": quota, "quota_basis": basis,
    }
    if process_start(pid) != start:
        raise ValueError("PID changed while taking the CPU snapshot")
    return {"cpu_contexts": [result]}


def main():
    parser = argparse.ArgumentParser(prog="traceos cpu-context")
    parser.add_argument("pid", type=int)
    args = parser.parse_args()
    try:
        print(json.dumps(snapshot(args.pid), indent=2))
    except (OSError, ValueError, IndexError) as error:
        print(f"traceos cpu-context: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
