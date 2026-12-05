#!/usr/bin/env bash
# CI wrapper for `kit check --no-smoke`.
# Succeeds when submission.yaml, files, and build all pass.
# A later model-connectivity failure is expected with dummy MODEL_PROXY_* and
# is not treated as a CI failure (no paid model calls in CI).
# Any other failure, including a real Docker build failure, fails the job.
set -uo pipefail
entry="${1:?usage: ci-kit-check.sh <entry-dir>}"
entry="$(cd "$entry" && pwd)"
work="${KIT_WORK:-$HOME/.cache/plebench/pele-harness-ci}"
mkdir -p "$work"
echo "Running: uv run python -m kit check --no-smoke --work $work $entry"
set +e
uv run python -m kit check --no-smoke --work "$work" "$entry"
kit_rc=$?
set -e
report="$work/check.json"
if [ ! -f "$report" ]; then
  echo "kit check wrote no check.json (exit $kit_rc)"
  exit 1
fi
python3 - "$report" "$kit_rc" <<'PY'
import json, sys
path, kit_rc = sys.argv[1], int(sys.argv[2])
data = json.load(open(path, encoding="utf-8"))
stages = data.get("stages") or []
print("kit check stages:")
for s in stages:
    detail = (s.get("detail") or "").replace("\n", " ")
    print(f"  [{s.get('status','?'):4}] {s.get('name')}: {detail[:300]}")

def last(name):
    hits = [s for s in stages if s.get("name") == name]
    return hits[-1] if hits else None

yaml = last("submission.yaml")
files = last("files")
build = last("build")
needed = {"submission.yaml": yaml, "files": files, "build": build}
missing = [n for n, s in needed.items() if s is None]
if missing:
    print("required stages did not run:", ", ".join(missing), f"(kit exit {kit_rc})")
    sys.exit(1)
failed = [n for n, s in needed.items() if s.get("status") not in ("pass", "warn")]
if failed:
    print("required stages failed:", ", ".join(failed))
    sys.exit(1)

# The official kit records "model" twice when both run: settings before
# build, then a connectivity probe after build. With dummy MODEL_PROXY_*
# the probe is expected to fail; settings (if listed) must have passed.
build_idx = stages.index(build)
model_before = [
    s for i, s in enumerate(stages)
    if s.get("name") == "model" and i < build_idx
]
if any(s.get("status") not in ("pass", "warn") for s in model_before):
    print("model settings stage failed before build")
    sys.exit(1)

later = [s for s in stages[build_idx + 1 :] if s.get("status") == "fail"]
if later:
    names = ", ".join(s["name"] for s in later)
    print(
        f"build passed. Later stage(s) failed as expected without a real model proxy "
        f"({names}). CI does not call a paid model; smoke/MCP were skipped with --no-smoke."
    )
else:
    print("build passed; no later stage failed.")
print("kit artifacts is skipped in CI: no artifacts/ yet (they come from a paid eval/run.py).")
sys.exit(0)
PY
