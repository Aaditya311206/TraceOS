#!/usr/bin/env bash
set -Eeuo pipefail

root=$(cd -- "$(dirname -- "$0")/.." && pwd)
mode="${1:-normal}"
case "$mode" in
    normal) sanitize=OFF ;;
    sanitize) sanitize=ON ;;
    *) printf 'Usage: bash scripts/verify-m1.sh [normal|sanitize]\n' >&2; exit 2 ;;
esac
[[ $(uname -s) == Linux ]]
mkdir -p "$root/.traceos-results"
results=$(mktemp -d "$root/.traceos-results/m1-$mode.XXXXXX")
build=$(mktemp -d "${TMPDIR:-/tmp}/traceos-m1-$mode.XXXXXX")
export TRACEOS_TEST_ARTIFACTS="$results"
printf 'Results: %s\n' "$results"

set +e
(
    set -e
    uname -sr
    cmake -S "$root" -B "$build" -DCMAKE_BUILD_TYPE=RelWithDebInfo "-DTRACEOS_SANITIZE=$sanitize"
    cmake --build "$build" --parallel 2
    ctest --test-dir "$build" --output-on-failure
    printf 'Build directory: %s\n' "$build"
) 2>&1 | tee "$results/validation.log"
pipeline=("${PIPESTATUS[@]}")
set -e
status=${pipeline[0]}
if (( status == 0 )); then status=${pipeline[1]}; fi
printf '%s\n' "$status" > "$results/exit-status.txt"
printf 'Verification exit status: %s\n' "$status"
exit "$status"
