#!/usr/bin/env bash
# Local secret scan for hooks and gitops-push. Fails on token-like strings in
# tracked files, or if a .env file is tracked. Tooling and docs that mention
# the pattern names are excluded so this script does not flag itself.
set -euo pipefail
cd "$(dirname "$0")/.."

# Split so this file does not contain a complete live-looking token prefix run.
p1='ghp_''[A-Za-z0-9]{20,}'
p2='github_pat_''[A-Za-z0-9_]{20,}'
p3='sk-''[A-Za-z0-9]{20,}'
p4='AKIA''[0-9A-Z]{16}'
p5='-----BEGIN ([A-Z]+ )?PRIVATE KEY-----'
pat="$p1|$p2|$p3|$p4|$p5"

excludes=(
  ':!scripts/secret-scan.sh'
  ':!scripts/gitops-push.sh'
  ':!scripts/hooks/*'
  ':!context/gitops.context.md'
)

tracked_env=$(git ls-files | grep -E '(^|/)\.env($|\.)' || true)
if [ -n "$tracked_env" ]; then
  echo "secret-scan: tracked .env file(s):"
  echo "$tracked_env"
  exit 1
fi

# Also refuse a .env in the commit range / unstaged add (hooks may run mid-commit).
if git diff --name-only --cached 2>/dev/null | grep -E '(^|/)\.env($|\.)' >/dev/null; then
  echo "secret-scan: a .env file is staged"
  exit 1
fi

set +e
hits=$(git grep -I -n -E "$pat" -- . "${excludes[@]}" 2>/dev/null)
rc=$?
set -e
# git grep exit 1 means no matches; 0 means hits; >1 is an error
if [ "$rc" -gt 1 ]; then
  echo "secret-scan: git grep failed ($rc)"
  exit 1
fi
if [ "$rc" -eq 0 ]; then
  echo "secret-scan: possible secret in tracked files:"
  echo "$hits"
  exit 1
fi
echo "secret-scan: ok"
