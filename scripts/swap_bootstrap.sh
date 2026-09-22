#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

# Find python similar to swap_migrate.sh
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

# Bootstrap a test SwapperUser and a SwapRequest if not present
"$PY" manage.py shell <<'PYCODE'
from swap.models import SwapperUser, SwapRequest
email='test@example.com'
if not SwapperUser.objects.filter(email=email).exists():
    u=SwapperUser(full_name='Test User', email=email)
    u.set_password('secret')
    u.save()
    print('Created user:', u.id)
else:
    u=SwapperUser.objects.get(email=email)
    print('User exists:', u.id)

if not SwapRequest.objects.filter(swapper=u).exists():
    sr=SwapRequest(swapper=u, current_county='Nairobi', current_sub_county='Westlands', current_school_name='Westland Primary', preferred_county='Nairobi', preferred_sub_county='Kasarani')
    sr.save()
    print('Created SwapRequest:', sr.id)
else:
    print('SwapRequest exists for user')
PYCODE

echo "Bootstrap complete. Credentials: test@example.com / secret"
