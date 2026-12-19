#!/usr/bin/env bash
set -Eeuo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $(uname -s) == Linux ]]
results=$(mktemp -d "$root/.traceos-results/m6.XXXXXX")
build=$(mktemp -d "${TMPDIR:-/tmp}/traceos-m6.XXXXXX")
export TRACEOS_TEST_ARTIFACTS="$results/m1-regression"
printf 'Results: %s\nBuild: %s\n' "$results" "$build"
set +e
(
    set -e
    uname -sr
    cmake -S "$root" -B "$build" -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTRACEOS_EBPF=ON
    cmake --build "$build" --parallel 2
    ctest --test-dir "$build" --output-on-failure
    binary="$build/traceos"
    tests="$root/tests"
    saved="$root/.traceos-results"
    python3 -B "$tests/verify_saved_aggregate.py" "$saved" "$results" "$binary" aggregate
    python3 -B "$tests/verify_saved_detection.py" "$saved/m3.Wi8Wjg" "$results" "$binary" detect
    python3 -B "$tests/verify_diagnosis.py" "$saved/m3.Wi8Wjg" "$results" --mode saved --command "$binary" diagnose
    python3 -B "$tests/verify_diagnosis.py" "$saved/m4.YUUZew" "$results" --mode cpu --command "$binary" diagnose
    printf 'Ubuntu may ask for approval to trace the controlled test workloads.\n'
    sudo -v
    timeout 180s python3 -B "$tests/test_kernel.py" "$binary" "$build/kernel_workload" "$results"
    timeout 150s python3 -B "$tests/test_io_network.py" "$binary" "$results"
    timeout 45s python3 -B "$tests/test_joint_capture.py" "$binary" "$build/kernel_workload" "$results"
    timeout 55s python3 -B "$tests/test_detection_live.py" "$binary" "$results"
    python3 -B "$tests/verify_diagnosis.py" "$results" "$results" --mode cpu --command "$binary" diagnose
    "$binary" diagnose "$results/contended-aggregate.ndjson" --thresholds "$results/live-thresholds.json" > "$results/contended-report.txt"
    python3 -B "$tests/verify_saved_regression.py" "$saved" "$results/replay" "$binary" compare
    sudo -v
    timeout 200s python3 -B "$tests/test_regression_live.py" "$binary" "$results/benchmark"
) 2>&1 | tee "$results/validation.log"
pipeline=("${PIPESTATUS[@]}")
set -e
status=${pipeline[0]}
if (( status == 0 )); then status=${pipeline[1]}; fi
printf '%s\n' "$status" > "$results/exit-status.txt"
printf 'Verification exit status: %s\n' "$status"
exit "$status"

