#!/usr/bin/env bash
# Daily Mwalimu Ease blog generator, run by cron.
# Prompt lives in .devin/daily-blog-prompt.md; per-day logs in logs/.
# Override volume/status without editing:  POST_COUNT=2 POST_STATUS=draft ./scripts/daily-blog.sh
set -u
export HOME="${HOME:-/home/collins}"
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
cd /home/collins/Documents/mwalimu_ease || exit 1

mkdir -p "$PWD/logs"
LOG="$PWD/logs/daily-blog-$(date +%F).log"

export POST_COUNT="${POST_COUNT:-3}"
export POST_STATUS="${POST_STATUS:-published}"

{
  echo "===== $(date -Is) daily blog run (count=$POST_COUNT status=$POST_STATUS) ====="
  devin -p "$(cat .devin/daily-blog-prompt.md)" \
      --permission-mode smart \
      --respect-workspace-trust false
  echo "===== exit=$? $(date -Is) ====="
} >> "$LOG" 2>&1
