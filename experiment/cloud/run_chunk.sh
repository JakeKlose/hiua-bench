#!/usr/bin/env bash
# One campaign chunk: sync, run, report, commit, push.
# The LAST line printed is always "STATUS: <more_work|quota_exhausted|complete|blocked|campaign_over>".
#
#   bash experiment/cloud/run_chunk.sh [minutes]      (default 7; keep under the 10 minute tool limit)
#
# Credentials: none in the repo or the environment. The Groq key is a network secret on the
# cloud environment and the egress proxy injects it. Optional HIUA_COMMIT_TRAILER is appended
# to the commit message (attribution lines of the session that runs the chunk).
set -u
BRANCH="claude/research-development-918qj3"
MINUTES="${1:-7}"
cd "$(dirname "$0")/../.." || { echo "STATUS: blocked"; exit 0; }

git config merge.ours.driver true
cur="$(git rev-parse --abbrev-ref HEAD)"
if [ "$cur" != "$BRANCH" ]; then
  git fetch origin "$BRANCH" && git checkout -B "$BRANCH" "origin/$BRANCH" || { echo "cannot check out $BRANCH"; echo "STATUS: blocked"; exit 0; }
fi

sync() {  # bring in work pushed by other runs; union/ours merge drivers keep the stores consistent
  git fetch origin "$BRANCH" 2>&1 | tail -1
  git merge --no-edit FETCH_HEAD 2>&1 | tail -1
}
sync

python3 -c "import groq, numpy, pandas, scipy, modal" 2>/dev/null \
  || pip install -q -r experiment/requirements.txt 2>&1 | tail -2

out="$(cd experiment && python3 cloud/runner.py run --max-minutes "$MINUTES" 2>&1)"
echo "$out" | tail -8
status="$(echo "$out" | grep '^STATUS: ' | tail -1)"
[ -n "$status" ] || status="STATUS: blocked"

(cd experiment && python3 cloud/runner.py report 2>&1 | tail -1)

git add experiment/cloud
if ! git diff --cached --quiet; then
  n="$(wc -l < experiment/cloud/data/trials.jsonl 2>/dev/null || echo 0)"
  msg="cloud campaign: chunk $(date -u +%Y-%m-%dT%H:%MZ) (${status#STATUS: }, ${n} trial rows)"
  [ -n "${HIUA_COMMIT_TRAILER:-}" ] && msg="$msg"$'\n\n'"$HIUA_COMMIT_TRAILER"
  git commit -q -m "$msg" && echo "committed: ${msg%%$'\n'*}"
fi

pushed=0
for wait in 0 2 4 8 16; do
  sleep "$wait"
  if git push -u origin "$BRANCH" 2>&1 | tail -1; [ "${PIPESTATUS[0]}" -eq 0 ]; then pushed=1; break; fi
  sync
done
[ "$pushed" -eq 1 ] || echo "WARNING: push failed; results are committed locally only"

echo "$status"
