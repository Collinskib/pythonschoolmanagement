#!/usr/bin/env bash
# Mwalimu Ease — Google SEO data access for agents (read-only).
# Wraps the blog-google runner from the Devin plugin cache; resolves the
# newest installed version each call so plugin upgrades don't break this.
# Credentials live in ~/.config/claude-seo/ (service account, API key, GA4 id).
#
# Usage:
#   scripts/google-seo.sh gsc [--days 28] [--dimensions query,page] ...
#   scripts/google-seo.sh gsc-sites | gsc-sitemaps
#   scripts/google-seo.sh inspect <url>
#   scripts/google-seo.sh pagespeed <url> | crux <url>
#   scripts/google-seo.sh ga4 [organic|top-pages|device|country] [--days N]
#   scripts/google-seo.sh auth
#
# NEVER use this for indexing_notify — blog posts are ineligible for the
# Indexing API (JobPosting/livestream pages only).
set -u

RUN="$(
  ls -d "$HOME"/.local/share/devin/cli/plugins_cache/cache/github.com_AgriciDaniel_claude-blog-b3daf4b8/*/skills/blog-google/scripts/run.py \
        "$HOME"/.local/share/devin/cli/plugins/cache/github.com_AgriciDaniel_claude-blog-b3daf4b8/*/skills/blog-google/scripts/run.py \
        2>/dev/null | sort -V | tail -1
)"
if [ -z "$RUN" ]; then
  echo "google-seo: blog-google runner not found in plugin cache" >&2
  exit 1
fi

sub="${1:-}"; shift || true
case "$sub" in
  gsc)           python3 "$RUN" gsc_query query --json "$@" ;;
  gsc-sites)     python3 "$RUN" gsc_query sites --json "$@" ;;
  gsc-sitemaps)  python3 "$RUN" gsc_query sitemaps --json "$@" ;;
  inspect)       python3 "$RUN" gsc_inspect "${1:?url required}" --json ;;
  pagespeed)     python3 "$RUN" pagespeed_check "${1:?url required}" --json ;;
  crux)          python3 "$RUN" crux_history "${1:?url required}" --json ;;
  ga4)           report="${1:-organic}"; [ "$#" -gt 0 ] && shift; python3 "$RUN" ga4_report --report "$report" --json "$@" ;;
  auth)          python3 "$RUN" google_auth --check --json ;;
  *)             echo "usage: google-seo.sh {gsc|gsc-sites|gsc-sitemaps|inspect <url>|pagespeed <url>|crux <url>|ga4 [report]|auth}" >&2; exit 2 ;;
esac
