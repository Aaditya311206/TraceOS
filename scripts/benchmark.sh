#!/usr/bin/env bash
# Run as the normal desktop user. sudo applies only to the native hook checks.
set -euo pipefail
cd "$(dirname "$0")/.."
case ${1:-} in
  smoke|full) mode=$1 ;;
  *) echo "Usage: bash scripts/benchmark.sh smoke|full [--host]" >&2; exit 2 ;;
esac
[[ $# -le 2 && ( $# == 1 || $2 == --host ) && $EUID != 0 ]] || exit 2
umask 077
mkdir -p .traceos-results/native build
out=$(mktemp -d "$PWD/.traceos-results/native/m10-$mode.XXXXXX")
printf 'Results: %s\n' "$out"
finish() {
  status=$?
  trap - EXIT
  printf '%s\n' "$status" >"$out/exit-status.txt"
  printf 'Results: %s\nExit status: %s\n' "$out" "$status"
  exit "$status"
}
trap finish EXIT
exec 9>build/m10.lock
flock -n 9 || { echo 'Benchmark already active.' >&2; exit 1; }
(( $(df -PB1 . | awk 'END {print $4}') > 6*1024*1024*1024 )) || { echo 'Need 6 GiB free.' >&2; exit 1; }
export TRACEOS_API_VENV=${TRACEOS_API_VENV:-$PWD/build/m8-venv}
export PYTHONDONTWRITEBYTECODE=1
args=()
if [[ $mode == full ]]; then args+=(--full); fi
if [[ ${2:-} == --host ]]; then args+=(--host); fi
build=build/m10-release
prepare() {
  python3 -c 'import psutil'
  test -x /usr/bin/time
  "$TRACEOS_API_VENV/bin/python" -c 'import fastapi, uvicorn'
  timeout 120 cmake -S . -B "$build" -DTRACEOS_EBPF=ON -DTRACEOS_SANITIZE=OFF -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
  timeout 400 cmake --build "$build" -j2
  (cd frontend && timeout 90 ./node_modules/.bin/vite build)
}
prepare >"$out/build.log" 2>&1
status=0
stage() {
  local name=$1 seconds=$2 code
  shift 2
  echo "Running $name"
  timeout -k 20 "$seconds" "$@" >"$out/$name.log" 2>&1 && code=0 || code=$?
  echo "$code" >"$out/$name-status.txt"
  if ((code)); then echo "$name failed ($code), see $name.log"; status=1; fi
}
if [[ ${2:-} == --host ]]; then sudo -v; fi
stage measure 1200 python3 bench/measure.py "$out" "${args[@]}"
stage replay 240 python3 bench/evidence.py "$out"
if [[ ${2:-} == --host ]]; then
  sudo -v
  stage stress 500 python3 bench/host.py "$out" stress
  if [[ $mode == full ]]; then
    for design in lower higher; do
      sudo -v
      stage "$design" 1020 python3 bench/host.py "$out" "$design"
    done
    stage score 60 python3 bench/host.py "$out" score
    sudo -v
    temp=$(mktemp -d "$out/demo-tmp.XXXXXX")
    stage demo 360 env TMPDIR="$temp" bash scripts/demo.sh --scenario lock --pairs 2
    rm -r -- "$temp"
  fi
fi
stage report 60 python3 bench/bench_report.py "$out"
stage verify 60 python3 bench/verify.py "$out"
exit "$status"
