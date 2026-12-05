#!/usr/bin/env bash
# Install repo hooks into .git/hooks (hooks themselves are not versioned there).
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
hookdir="$root/.git/hooks"
if [ ! -d "$hookdir" ]; then
  echo "install-hooks: no .git/hooks at $hookdir"
  exit 1
fi
cp "$root/scripts/hooks/pre-push" "$hookdir/pre-push"
chmod +x "$hookdir/pre-push"
echo "installed $hookdir/pre-push (secret scan + scripts/test.sh --fast)"
