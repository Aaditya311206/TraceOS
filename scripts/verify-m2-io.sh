#!/usr/bin/env bash
set -Eeuo pipefail

root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $(uname -s) == Linux ]]
mkdir -p "$root/.traceos-results"
results=$(mktemp -d "$root/.traceos-results/m2-io.XXXXXX")
build=$(mktemp -d "${TMPDIR:-/tmp}/traceos-m2-io.XXXXXX")
export TRACEOS_TEST_ARTIFACTS="$results/m1-regression"
printf 'Results: %s\nBuild: %s\n' "$results" "$build"

set +e
(
    set -e
    uname -sr
    cmake -S "$root" -B "$build" -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTRACEOS_EBPF=ON
    cmake --build "$build" --parallel 2
    ctest --test-dir "$build" --output-on-failure
    printf 'Ubuntu may request sudo approval to attach the controlled kernel probes.\n'
    sudo -v
    timeout 150s python3 -B "$root/tests/test_io_network.py" "$build/traceos" "$results"
) 2>&1 | tee "$results/validation.log"
pipeline=("${PIPESTATUS[@]}")
set -e
status=${pipeline[0]}
if (( status == 0 )); then status=${pipeline[1]}; fi
printf '%s\n' "$status" > "$results/exit-status.txt"
printf 'Verification exit status: %s\n' "$status"
exit "$status"
