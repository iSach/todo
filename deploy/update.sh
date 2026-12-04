#!/usr/bin/env bash
# Pull-based deploy: fetch main; if it moved, run the tests, then switch and restart.
# A failing commit is never deployed. No GitHub credentials needed (public repo).
set -euo pipefail
cd "$HOME/todo"
git fetch -q origin main
new=$(git rev-parse origin/main); old=$(git rev-parse HEAD)
[ "$new" = "$old" ] && exit 0
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git worktree add -q --detach "$tmp/wt" "$new"
if ! (cd "$tmp/wt" && python3 -m unittest discover -q tests >/dev/null 2>&1); then
  echo "todo: tests failed on ${new:0:7}, staying on ${old:0:7}" >&2
  git worktree remove --force "$tmp/wt"; exit 1
fi
git worktree remove --force "$tmp/wt"
git reset -q --hard "$new"
systemctl --user restart todo
echo "todo: deployed ${new:0:7}"
