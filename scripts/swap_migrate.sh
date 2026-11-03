#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

# Find the project's Python executable from common virtualenv locations or VIRTUAL_ENV
if [ -n "${VIRTUAL_ENV:-}" ]; then
  PY="$VIRTUAL_ENV/bin/python"
elif [ -x "$ROOT_DIR/venv/bin/python" ]; then
  PY="$ROOT_DIR/venv/bin/python"
elif [ -x "$ROOT_DIR/.venv/bin/python" ]; then
  PY="$ROOT_DIR/.venv/bin/python"
elif [ -x "$ROOT_DIR/env/bin/python" ]; then
  PY="$ROOT_DIR/env/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
else
  echo "No python executable found. Activate your virtualenv or install python3." >&2
  exit 1
fi

echo "Using python: $PY"

# Run makemigrations and migrate for the swap app using the venv/python selected
"$PY" manage.py makemigrations swap --noinput
"$PY" manage.py migrate --noinput

echo "Migrations applied for 'swap'."
