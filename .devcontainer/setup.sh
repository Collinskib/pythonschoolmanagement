#!/usr/bin/env bash
# Runs once when the codespace is created.
set -e

# --- Devin CLI ---
if ! command -v devin >/dev/null 2>&1; then
  curl -fsSL https://cli.devin.ai/install.sh | bash
fi
export PATH="$HOME/.local/bin:$PATH"
grep -q '.local/bin' ~/.bashrc 2>/dev/null || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc

# --- Project deps (venv convention matches local dev + AGENTS.md) ---
if [ ! -d venv ]; then
  python -m venv venv
fi
venv/bin/pip install -r requirements.txt

echo ""
echo "============================================================"
echo " Codespace ready."
echo ""
echo " Sign Devin CLI in (headless-friendly flow):"
echo "   devin auth login --force-manual-token-flow"
echo ""
echo " Then run agents in separate terminals/tmux panes:"
echo "   devin        # one agent session per terminal"
echo "============================================================"
