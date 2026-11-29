#!/usr/bin/env bash
# Local replacement for .github/workflows/agent-feedback.yml
# Runs the Mwalimu Ease feedback-sync Devin agent on this machine.
# Schedule (EAT): every 4 hours.
# Retries on failure (auto-restart): 3 attempts, 5min then 15min backoff.
set -u

REPO="/home/collins/Documents/mwalimu_ease"
LOGDIR="$REPO/logs/agents"
mkdir -p "$LOGDIR"

export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
export FEEDBACK_DEV_API_TOKEN="$(grep -E '^FEEDBACK_DEV_API_TOKEN=' "$REPO/.env" | tail -1 | cut -d= -f2- | tr -d '"')"
export GH_TOKEN="$(gh auth token 2>/dev/null || true)"

exec 9>"$LOGDIR/.feedback-agent.lock"
flock -n 9 || { echo "$(date -Is) another feedback-agent run is active — skipping" >> "$LOGDIR/feedback-agent.log"; exit 0; }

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
    echo "===== feedback-agent run $(date -Is) — attempt $try/$MAX_TRIES ====="
    devin --print \
        --prompt-file .devin/feedback-sync-prompt-cloud.md \
        --respect-workspace-trust false \
        --permission-mode dangerous
    rc=$?
    echo "===== attempt $try exit $rc $(date -Is) ====="
  } >> "$LOGDIR/feedback-agent.log" 2>&1
  [ "$rc" -eq 0 ] && break
  [ "$try" -lt "$MAX_TRIES" ] && sleep "${BACKOFF[$((try-1))]}"
done

if [ "$rc" -ne 0 ]; then
  echo "$(date -Is) feedback-agent FAILED after $MAX_TRIES attempts (last exit $rc)" >> "$LOGDIR/feedback-agent.log"
  notify "Feedback-sync agent FAILED" "exit $rc after $MAX_TRIES attempts — see logs/agents/feedback-agent.log" critical
else
  notify "Feedback-sync agent OK" "run finished at $(date +%H:%M) (attempt $try)" normal
fi

tail -n 2000 "$LOGDIR/feedback-agent.log" > "$LOGDIR/.fb.tmp" && mv "$LOGDIR/.fb.tmp" "$LOGDIR/feedback-agent.log"
exit "$rc"
