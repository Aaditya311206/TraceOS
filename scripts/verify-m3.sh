#!/usr/bin/env bash
set -Eeuo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $(uname -s) == Linux ]]
results=$(mktemp -d "$root/.traceos-results/m3.XXXXXX")
build=$(mktemp -d "${TMPDIR:-/tmp}/traceos-m3.XXXXXX")
export TRACEOS_TEST_ARTIFACTS="$results/m1-regression"
printf 'Results: %s\nBuild: %s\n' "$results" "$build"
set +e
(
    set -e
    uname -sr
    cmake -S "$root" -B "$build" -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTRACEOS_EBPF=ON
    cmake --build "$build" --parallel 2
    ctest --test-dir "$build" --output-on-failure
    python3 -B "$root/tests/verify_saved_aggregate.py" "$root/.traceos-results" "$results" "$build/traceos" aggregate
    printf 'Ubuntu may request sudo approval for one controlled overlapping capture.\n'
    sudo -v
    timeout 45s python3 -B "$root/tests/test_joint_capture.py" "$build/traceos" "$build/kernel_workload" "$results"
) 2>&1 | tee "$results/validation.log"
pipeline=("${PIPESTATUS[@]}")
set -e
status=${pipeline[0]}
if (( status == 0 )); then status=${pipeline[1]}; fi
printf '%s\n' "$status" > "$results/exit-status.txt"
printf 'Verification exit status: %s\n' "$status"
exit "$status"
