#!/bin/bash
# Deploy script — run on the cPanel server (called by GitHub Actions or manually)
set -e

DEPLOYPATH=/home/jxfkouen/mwalimu_ease/
REPOPATH=/home/jxfkouen/repositories/mwalimu_ease/

cd "$REPOPATH"
git pull origin main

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
python manage.py migrate --noinput
python manage.py collectstatic --noinput

# sw.js staleness diagnostics — the live file once served an old CACHE_VERSION
# even after a clean deploy; log every copy on disk so the GH Actions output
# shows exactly which path Apache is reading.
echo "--- sw.js diagnostics ---"
grep -m1 CACHE_VERSION "$REPOPATH/static/sw.js" || true
git -C "$REPOPATH" status --short static/sw.js || true
grep -m1 CACHE_VERSION "$DEPLOYPATH/static/sw.js" || true
grep -m1 CACHE_VERSION "$DEPLOYPATH/public/static/sw.js" || true
find /home/jxfkouen -maxdepth 4 -name 'sw*.js' 2>/dev/null | while read -r f; do
    echo "$f -> $(grep -m1 CACHE_VERSION "$f" 2>/dev/null || echo '?')"
done
echo "--- end sw.js diagnostics ---"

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
