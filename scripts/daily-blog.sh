#!/usr/bin/env bash
# Daily Mwalimu Ease blog generator, run by the mwalimu-blog.timer systemd unit.
# Prompt lives in .devin/daily-blog-prompt.md; per-day logs in logs/.
# Override volume/status without editing:  POST_COUNT=2 POST_STATUS=draft ./scripts/daily-blog.sh
#
# Exit contract: 0 = today's quota is in the tracker; 1 = incomplete —
# the systemd service retries on non-zero (Restart=on-failure) and a
# retried run resumes from the tracker, producing only what's missing.
set -u
export HOME="${HOME:-/home/collins}"
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
cd /home/collins/Documents/mwalimu_ease || exit 1

mkdir -p "$PWD/logs"
LOG="$PWD/logs/daily-blog-$(date +%F).log"

export POST_COUNT="${POST_COUNT:-3}"
export POST_STATUS="${POST_STATUS:-published}"

count_today() {
  "$PWD/venv/bin/python" - "$1" "$POST_STATUS" <<'PY'
import json, sys
today, want = sys.argv[1], sys.argv[2]
try:
    data = json.load(open('.devin/blog-tracker.json'))
except Exception:
    data = []
print(sum(1 for e in data if e.get('date') == today and e.get('status') == want))
PY
}

TODAY="$(date +%F)"
ALREADY="$(count_today "$TODAY")"
if [ "$ALREADY" -ge "$POST_COUNT" ]; then
  echo "===== $(date -Is) already done: $ALREADY/$POST_COUNT posts today — skipping =====" >> "$LOG"
  exit 0
fi

{
  echo "===== $(date -Is) daily blog run (count=$POST_COUNT status=$POST_STATUS) ====="
  devin -p "$(cat .devin/daily-blog-prompt.md)" \
      --permission-mode smart \
      --respect-workspace-trust false
  rc=$?
  echo "===== devin exit=$rc $(date -Is) ====="
} >> "$LOG" 2>&1

DONE_COUNT="$(count_today "$TODAY")"

if [ "${rc:-1}" -eq 0 ] && [ "$DONE_COUNT" -ge "$POST_COUNT" ]; then
  echo "===== done: $DONE_COUNT/$POST_COUNT posts today =====" >> "$LOG"
  exit 0
fi
echo "===== incomplete: $DONE_COUNT/$POST_COUNT posts today (devin rc=${rc:-?}) — retryable =====" >> "$LOG"
exit 1
