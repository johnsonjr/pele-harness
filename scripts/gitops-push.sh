#!/usr/bin/env bash
# Local GitOps gate: clean tree, fast tests, secret scan, integrity tests, then
# push origin main over HTTPS. Does not print credentials.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  echo "usage: scripts/gitops-push.sh"
  echo "Requires a clean main branch and PELE_GH_TOKEN in the environment (never printed)."
  exit 0
fi

branch=$(git branch --show-current)
if [ "$branch" != "main" ]; then
  echo "gitops-push: refuse to push from '$branch' (only main)"
  exit 1
fi
if [ -n "$(git status --porcelain)" ]; then
  echo "gitops-push: refuse a dirty tree. Commit or stash first."
  git status --short
  exit 1
fi
if ! git rev-parse --abbrev-ref --symbolic-full-name @{u} >/dev/null 2>&1; then
  echo "gitops-push: no upstream; will push to origin main"
fi

echo "== secret scan =="
scripts/secret-scan.sh

echo "== tests (fast) =="
scripts/test.sh --fast

echo "== integrity write-deny =="
PY="${PY:-.venv/bin/python}"
"$PY" -m pytest -q -p no:cacheprovider tests/test_integrity.py

sha=$(git rev-parse HEAD)
echo "== push origin main ($sha) =="
# Checks already ran; skip the hook so we do not run the suite twice.
# Raw \`git push\` still goes through the hook once it is installed.
git push origin main --no-verify
echo "pushed $sha"
echo "actions: https://github.com/johnsonjr/pele-harness/actions"
echo "commit:  https://github.com/johnsonjr/pele-harness/commit/$sha"
