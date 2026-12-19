#!/usr/bin/env bash
# Local demonstration with an optional, explicit path to a saved M10 archive.
set -euo pipefail
cd "$(dirname "$0")/.."
hold_for_dashboard=false
if [[ ${1:-} == --dashboard ]]; then
    hold_for_dashboard=true
    shift
fi
if (( $# > 1 )); then
    printf 'Usage: bash scripts/interview.sh [--dashboard] [saved-host-run]\n' >&2
    exit 2
fi
umask 077
mkdir -p .traceos-results/native
out=$(mktemp -d "$PWD/.traceos-results/native/interview.XXXXXX")
echo "Results: $out"
cmake -S . -B build/interview -DTRACEOS_EBPF=OFF -DBUILD_TESTING=OFF \
    -DCMAKE_BUILD_TYPE=Release >"$out/build.log" 2>&1
cmake --build build/interview --target traceos --parallel 2 >>"$out/build.log" 2>&1
cli=build/interview/traceos
worker_seconds=5
if "$hold_for_dashboard"; then worker_seconds=180; fi
python3 -B -c '
import sys, time
stop = time.monotonic() + int(sys.argv[1])
while time.monotonic() < stop:
    sum(range(300000))
    time.sleep(.005)
' "$worker_seconds" &
pid=$!
cleanup() {
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf 'Worker PID %s\n' "$pid"
"$cli" profile --pid "$pid" --workload interview --duration 3 --interval-ms 100 >"$out/live.ndjson"
"$cli" report "$out/live.ndjson" | tee "$out/report.txt"
if ! "$hold_for_dashboard"; then
    wait "$pid"
    trap - EXIT INT TERM
fi

if (( $# )); then
    python3 -B bench/audit.py "$1" >"$out/audit.json"
    python3 -B - "$out/audit.json" <<'PY'
import json, sys
with open(sys.argv[1]) as file:
    data = json.load(file)
print("Saved host study", data["revision"][:7])
latency = data["server"]["effects"]["C-A"]["p95_ns"]
print(f"Scheduler-only paired p95 change {latency[0]:+.2f}% (interval {latency[2]:+.2f}% to {latency[3]:+.2f}%)")
for case in ("normal-15000", "stall-120000"):
    family = data["stress"][case]["families"]["syscalls"]
    print(case, family["n"], "received,", family["drops"], "ring drops,", family["unpaired"], "unpaired exits")
phase = data["held_out"]["phase"]
print("Held-out phase verdicts",phase["counts"])
print(phase["qualified"], "qualified out of",phase["total"])
PY
fi

if "$hold_for_dashboard"; then
    printf 'Open Live Profiler and capture PID %s. The worker exits automatically within three minutes. Ctrl+C stops it sooner.\n' "$pid"
    wait "$pid"
fi
