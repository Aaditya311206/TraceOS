#!/usr/bin/env bash
set -Eeuo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $(uname -s) == Linux ]]
mkdir -p "$root/.traceos-results/native" "$root/build"
results=$(mktemp -d "$root/.traceos-results/native/m71.XXXXXX")
build=$(mktemp -d "$root/build/m71.XXXXXX")
printf '%s\n' "$build" > "$results/build-path.txt"
export TRACEOS_TEST_ARTIFACTS="$results/procfs-regression"
printf 'Results: %s\nBuild: %s\n' "$results" "$build"
set +e
(
    set -e
    uname -sr
    cmake -S "$root" -B "$build" -DTRACEOS_EBPF=ON -DCMAKE_BUILD_TYPE=RelWithDebInfo
    cmake --build "$build" --parallel 2
    ctest --test-dir "$build" --output-on-failure
    tests="$root/tests"
    trace="$build/traceos"
    saved="$root/.traceos-results"
    python3 -B "$tests/verify_saved_aggregate.py" "$saved" "$results" "$trace" aggregate
    python3 -B "$tests/verify_saved_detection.py" "$saved/m3.Wi8Wjg" "$results" "$trace" detect
    python3 -B "$tests/verify_diagnosis.py" "$saved/m3.Wi8Wjg" "$results" --mode saved --command "$trace" diagnose
    python3 -B "$tests/verify_diagnosis.py" "$saved/m4.YUUZew" "$results" --mode cpu --command "$trace" diagnose
    python3 -B "$tests/verify_saved_regression.py" "$saved" "$results/regression-replay" "$trace" compare
    python3 -B "$root/demo/refine.py" "$saved/m7.vFS4Qo/experiment" "$results/archive"
    trial="$saved/m7.vFS4Qo/experiment/study-5/r002"
    replay="$results/archive/study-5"
    "$trace" diagnose-phase --kernel "$trial/telemetry/events.ndjson" --aggregate "$trial/analysis/aggregate.ndjson" --application "$trial/application/measured.json" --protocol "$replay/protocol.json" --reference "$replay/reference.json" > "$results/phase-cli.json"
    python3 -B - "$replay/r002.json" "$results/phase-cli.json" <<'PY'
import json,sys
from pathlib import Path
a,b=(json.loads(Path(p).read_text()) for p in sys.argv[1:])
assert a["interpretation"]==b["interpretation"] and a["quality"]==b["quality"], "phase CLI replay mismatch"
PY
    before="$saved/m6.WUtNyO/benchmark"
    "$trace" compare --series "$before/healthy.json" "$before/contended.json" --json > "$results/m6-replay.json"
    python3 -B "$root/tests/verify_m6_replay.py" "$before/comparison.json" "$results/m6-replay.json"
    sudo -v
    timeout 180s python3 -B "$tests/test_kernel.py" "$trace" "$build/kernel_workload" "$results"
    timeout 150s python3 -B "$tests/test_io_network.py" "$trace" "$results"
    timeout 45s python3 -B "$tests/test_joint_capture.py" "$trace" "$build/kernel_workload" "$results"
    timeout 55s python3 -B "$tests/test_detection_live.py" "$trace" "$results"
    python3 -B "$tests/verify_diagnosis.py" "$results" "$results" --mode cpu --command "$trace" diagnose
    sudo -v
    timeout 200s python3 -B "$tests/test_regression_live.py" "$trace" "$results/benchmark"
    matrix_status=0
    for level in standard moderate; do
        sudo -v
        args=(--pairs 3 --workers 4 --rate 240 --yield-every 1)
        if [[ $level == moderate ]]; then args=(--pairs 2 --workers 2 --rate 120 --yield-every 64); fi
        python3 -B "$root/demo/experiment.py" --build "$build" --output "$results/$level" --isolate-client --settle-ms 200 "${args[@]}" || matrix_status=$?
        python3 -B "$root/demo/refine.py" "$results/$level" "$results/$level-analysis" || matrix_status=$?
    done
    (( matrix_status == 0 )) || exit "$matrix_status"
    python3 -B "$tests/verify_phase_batch.py" "$results" --require-offline-order
) 2>&1 | tee "$results/validation.log"
pipeline=("${PIPESTATUS[@]}")
set -e
status=${pipeline[0]}
if (( status == 0 )); then status=${pipeline[1]}; fi
printf '%s\n' "$status" > "$results/exit-status.txt"
printf 'Verification exit status: %s\n' "$status"
exit "$status"
