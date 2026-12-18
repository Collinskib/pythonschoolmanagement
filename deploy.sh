#!/bin/bash
# Deploy script — run on the cPanel server (called by GitHub Actions or manually)
set -e

DEPLOYPATH=/home/jxfkouen/mwalimu_ease/
REPOPATH=/home/jxfkouen/repositories/mwalimu_ease/

cd "$REPOPATH"

# GitHub Actions (SSH) and cPanel's deployment tasks both invoke this script
# for the same push. Serialize runs: overlapping rsync --delete passes race
# and corrupt the target tree (seen in production as rsync error 23 on a
# vanished temp file under staticfiles/, which killed the run before the
# Passenger restart).
LOCKFILE="$HOME/.mwalimu_ease.deploy.lock"
if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCKFILE"
    flock -w 600 9 || { echo "deploy: timed out waiting for the deploy lock" >&2; exit 1; }
fi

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

# Let Apache serve /static/* and /favicon.ico directly (public/ = Passenger
# DocumentRoot on cPanel) instead of consuming Passenger entry processes.
mkdir -p public && cp -f static/icons/favicon.ico public/favicon.ico

# Cap the Passenger worker pool well below the account's 20-process EPROC
# limit so a burst of page loads/uploads can never trip the cap and take the
# whole site down. Write to both possible docroots (cPanel layouts differ).
cat > public/.htaccess <<'EOF'
PassengerMaxPoolSize 6
PassengerPoolIdleTime 120
PassengerMaxRequests 5000
EOF
cp -f public/.htaccess .htaccess

mkdir -p media/hub_resources media/hub_member_docs uploads data tmp && touch tmp/restart.txt
echo "Deployed $(git -C "$REPOPATH" rev-parse --short HEAD)"
