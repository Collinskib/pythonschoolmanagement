#!/usr/bin/env bash
# Rebuild the small Tailwind bundle used only by the public landing page.
# The full tailwind.css remains the default for authenticated portal pages.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cat > "$WORK/input.css" <<'CSS'
@tailwind base;
@tailwind components;
@tailwind utilities;
CSS
cat > "$WORK/landing.config.js" <<JS
const base = require('$ROOT/tailwind.config.js');
module.exports = {
  ...base,
  content: [
    '$ROOT/templates/portal/base.html',
    '$ROOT/templates/portal/public/landing.html',
    '$ROOT/templates/portal/partials/navbar_public.html',
    '$ROOT/templates/feedback/widget.html',
  ],
};
JS
npx -y tailwindcss@3.4.10 -c "$WORK/landing.config.js" -i "$WORK/input.css" -o "$ROOT/static/css/landing-tailwind.css" --minify
