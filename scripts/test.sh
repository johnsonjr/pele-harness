#!/usr/bin/env bash
# Single test entry point for pele-harness (offline: no Docker, no model, no cost).
#   scripts/test.sh                 full suite + line/branch coverage
#   scripts/test.sh --fast          full suite, no coverage (for hooks and gitops-push)
#   scripts/test.sh --flake N       run the full suite N times and compare outcomes
#   scripts/test.sh --mutation      mutmut on harness.py (slow)
#   scripts/test.sh -- <pytest args>   pass extra args to pytest
set -uo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"
if [ ! -x "$PY" ]; then
  uv venv -q --python 3.12 .venv && uv pip install -q --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
fi
mode=cov; n=3; extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    --fast) mode=fast; shift;;
    --flake) mode=flake; n="${2:-3}"; shift 2;;
    --mutation) mode=mutation; shift;;
    --) shift; extra=("$@"); break;;
    *) extra+=("$1"); shift;;
  esac
done
case "$mode" in
  cov)
    "$PY" -m pytest --cov --cov-branch --cov-report=term --cov-report=json:coverage.json "${extra[@]}";;
  fast)
    "$PY" -m pytest -q -p no:cacheprovider "${extra[@]}";;
  flake)
    rc=0; rm -f /tmp/pele_flake_*.txt
    for i in $(seq 1 "$n"); do
      HYPOTHESIS_PROFILE=ci "$PY" -m pytest -q -p no:cacheprovider -rA "${extra[@]}" \
        | grep -E '^(PASSED|FAILED|XFAIL|XPASS|ERROR|SKIPPED)' | sed 's/ - .*//' | sort > /tmp/pele_flake_$i.txt
      echo "run $i: $(cut -d' ' -f1 /tmp/pele_flake_$i.txt | sort | uniq -c | tr '\n' ' ')"
    done
    for i in $(seq 2 "$n"); do
      if ! diff -q /tmp/pele_flake_1.txt /tmp/pele_flake_$i.txt >/dev/null; then
        echo "FLAKY: run 1 vs run $i differ:"; diff /tmp/pele_flake_1.txt /tmp/pele_flake_$i.txt; rc=1
      fi
    done
    [ $rc = 0 ] && echo "flake check: identical outcomes across $n runs"; exit $rc;;
  mutation)
    "$PY" -m mutmut run "${extra[@]}"; "$PY" -m mutmut results;;
esac
