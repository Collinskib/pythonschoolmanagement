#!/bin/bash
# Deploy script — run on the cPanel server (called by GitHub Actions or manually)
set -e

DEPLOYPATH=/home/jxfkouen/mwalimu_ease/
REPOPATH=/home/jxfkouen/repositories/mwalimu_ease/

cd "$REPOPATH"
if [ "${1:-}" != "--no-pull" ]; then
    git pull origin main
fi

# NOTE: leading '/' anchors excludes to the transfer root — bare patterns
# like 'public/' would also exclude templates/portal/public/ etc.
rsync -av --delete \
    --exclude='/.git/' \
    --exclude='/.cpanel.yml' \
    --exclude='/deploy.sh' \
    --exclude='/.env' \
    --exclude='/db.sqlite3' \
    --exclude='/media/' \
    --exclude='/uploads/' \
    --exclude='/data/' \
    --exclude='/logs/' \
    --exclude='/staticfiles/' \
    --exclude='/public/' \
    --exclude='/tmp/' \
    --exclude='/venv/' \
    --exclude='/env/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    "$REPOPATH" "$DEPLOYPATH"

source /home/jxfkouen/virtualenv/mwalimu_ease/3.13/bin/activate
pip install -r "$DEPLOYPATH/requirements.txt"
cd "$DEPLOYPATH"
# Production must never run with DEBUG=True. Besides the security risk, Django
# deliberately serves unhashed static URLs in DEBUG mode, which defeats the
# immutable asset caching below and was visible in the PageSpeed cache audit.
if [ -f .env ]; then
    sed -i 's/^DEBUG=.*/DEBUG=False/' .env
fi
python manage.py migrate --noinput
python manage.py collectstatic --noinput

# Apache serves /static/* via a legacy Alias to staticfiles/ (the old
# STATIC_ROOT), not the Passenger docroot public/static/ — keep the alias
# target in sync with the fresh collectstatic output or stale assets linger.
mkdir -p staticfiles
rsync -a --delete public/static/ staticfiles/
echo "sw.js served version: $(grep -m1 CACHE_VERSION staticfiles/sw.js || echo 'missing')"

# Cache static assets at the Apache layer. collectstatic emits hashed copies
# (name.<12-char-hash>.ext) which are safe to cache immutably for a year;
# plain compatibility filenames get one day plus revalidation so deploys do
# not strand users on week-old application code.
cat > staticfiles/.htaccess <<'EOF'
<IfModule mod_deflate.c>
  AddOutputFilterByType DEFLATE text/css text/javascript application/javascript application/x-javascript application/json application/manifest+json image/svg+xml
</IfModule>

<IfModule mod_headers.c>
  <FilesMatch "\.(css|js|png|jpe?g|webp|avif|svg|woff2?|ttf|ico)$">
    Header set Cache-Control "public, max-age=86400, must-revalidate"
  </FilesMatch>
  <FilesMatch "\.[0-9a-f]{12}\.(css|js|png|jpe?g|webp|avif|svg|woff2?|ttf|ico)$">
    Header set Cache-Control "public, max-age=31536000, immutable"
  </FilesMatch>
</IfModule>
EOF
cp -f staticfiles/.htaccess public/static/.htaccess

# Let Apache serve /favicon.ico and /manifest.json directly instead of
# consuming Passenger entry processes. This cPanel app's document root is
# ~/public_html (with ~/mwalimu_ease as the Passenger app root), so copy the
# small root files there as well as the legacy public/ layout.
mkdir -p public
cp -f static/icons/favicon.ico public/favicon.ico
cp -f static/manifest.json public/manifest.json
cp -f static/manifest-mobile.json public/manifest-mobile.json

WWWROOT=/home/jxfkouen/public_html
if [ -d "$WWWROOT" ]; then
    cp -f static/icons/favicon.ico "$WWWROOT/favicon.ico"
    cp -f static/manifest.json "$WWWROOT/manifest.json"
    cp -f static/manifest-mobile.json "$WWWROOT/manifest-mobile.json"
    [ -f /home/jxfkouen/mwalimu_ease/public_html.htaccess.pre-static-assets ] || \
        cp -f "$WWWROOT/.htaccess" /home/jxfkouen/mwalimu_ease/public_html.htaccess.pre-static-assets 2>/dev/null || true
    python - <<'PYHTACCESS'
from pathlib import Path

path = Path('/home/jxfkouen/public_html/.htaccess')
if not path.exists():
    raise SystemExit('public_html/.htaccess is missing; refusing to replace cPanel Passenger configuration')
text = path.read_text()
start = '# MWALIMU STATIC ASSETS BEGIN'
end = '# MWALIMU STATIC ASSETS END'
block = '''# MWALIMU STATIC ASSETS BEGIN
<IfModule mod_rewrite.c>
  RewriteEngine On
  RewriteCond %{HTTP_USER_AGENT} Mobi|Android|iPhone|iPad|iPod [NC]
  RewriteRule ^manifest\.json$ manifest-mobile.json [L]
</IfModule>

<FilesMatch "^manifest(-mobile)?\.json$">
  ForceType application/manifest+json
</FilesMatch>

<IfModule mod_headers.c>
  <FilesMatch "^manifest(-mobile)?\.json$">
    Header set Cache-Control "public, max-age=86400, must-revalidate"
    Header merge Vary "User-Agent"
  </FilesMatch>
  <Files "favicon.ico">
    Header set Cache-Control "public, max-age=86400, must-revalidate"
  </Files>
</IfModule>
# MWALIMU STATIC ASSETS END'''
if start in text and end in text:
    before = text.split(start, 1)[0].rstrip()
    after = text.split(end, 1)[1].lstrip()
    text = before + '\n\n' + block + '\n' + after
else:
    text = text.rstrip() + '\n\n' + block + '\n'
path.write_text(text)
PYHTACCESS
fi

# Cap the Passenger worker pool well below the account's 20-process EPROC
# limit so a burst of page loads/uploads can never trip the cap and take the
# whole site down. Write to both possible app docroots (cPanel layouts differ).
cat > public/.htaccess <<'EOF'
PassengerMaxPoolSize 6
PassengerPoolIdleTime 120
PassengerMaxRequests 5000
EOF
cp -f public/.htaccess .htaccess

mkdir -p media/hub_resources media/hub_member_docs uploads data tmp && touch tmp/restart.txt
echo "Deployed $(git -C "$REPOPATH" rev-parse --short HEAD)"
