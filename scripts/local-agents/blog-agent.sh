#!/usr/bin/env bash
# Local replacement for .github/workflows/agent-blog.yml
# Runs the Mwalimu Ease daily-blog Devin agent on this machine.
# Schedule (EAT): every 2h 06:00-22:00 — 9 runs/day, 1 post each.
# Retries on failure (auto-restart): 3 attempts, 5min then 15min backoff.
set -u

REPO="/home/collins/Documents/mwalimu_ease"
LOGDIR="$REPO/logs/agents"
mkdir -p "$LOGDIR"

export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
export BLOG_API_TOKEN="$(grep -E '^BLOG_API_TOKEN=' "$REPO/env" | tail -1 | cut -d= -f2- | tr -d '"')"
export POST_COUNT="${POST_COUNT:-1}"
export POST_STATUS="${POST_STATUS:-published}"
export GH_TOKEN="$(gh auth token 2>/dev/null || true)"

# Google SEO creds already live at ~/.config/claude-seo/ on this machine.

exec 9>"$LOGDIR/.blog-agent.lock"
flock -n 9 || { echo "$(date -Is) another blog-agent run is active — skipping" >> "$LOGDIR/blog-agent.log"; exit 0; }

cd "$REPO" || exit 1

# desktop notification (works from cron via the user session bus)
notify() {
  DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus" DISPLAY="${DISPLAY:-:0}" \
    notify-send -u "$3" -a "Mwalimu Agents" -i emblem-default "$1" "$2" 2>/dev/null || true
}

MAX_TRIES=3
BACKOFF=(300 900)   # 5 min, then 15 min
rc=1
for ((try=1; try<=MAX_TRIES; try++)); do
  {
    echo "===== blog-agent run $(date -Is) — attempt $try/$MAX_TRIES ====="
    devin --print \
        --prompt-file .devin/daily-blog-prompt-cloud.md \
        --respect-workspace-trust false \
        --permission-mode dangerous
    rc=$?
    echo "===== attempt $try exit $rc $(date -Is) ====="
  } >> "$LOGDIR/blog-agent.log" 2>&1
  [ "$rc" -eq 0 ] && break
  [ "$try" -lt "$MAX_TRIES" ] && sleep "${BACKOFF[$((try-1))]}"
done

if [ "$rc" -ne 0 ]; then
  echo "$(date -Is) blog-agent FAILED after $MAX_TRIES attempts (last exit $rc)" >> "$LOGDIR/blog-agent.log"
  notify "Blog agent FAILED" "exit $rc after $MAX_TRIES attempts — see logs/agents/blog-agent.log" critical
else
  notify "Blog agent OK" "run finished at $(date +%H:%M) (attempt $try)" normal
fi

# keep last 2000 lines of log
tail -n 2000 "$LOGDIR/blog-agent.log" > "$LOGDIR/.blog.tmp" && mv "$LOGDIR/.blog.tmp" "$LOGDIR/blog-agent.log"
exit "$rc"
