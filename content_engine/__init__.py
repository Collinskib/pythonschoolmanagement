"""Mwalimu Ease content intelligence engine.

Discovers, deduplicates and scores content opportunities for
mwalimuease.com, then syncs them to the site-side opportunity database
(`portal.ContentOpportunity`) over the token-authenticated JSON API.

Stdlib only — the engine runs inside the daily GitHub Actions agent job
where the only reliable Google API path is `scripts/google-seo.sh`
(the plugin-cache runner with its own venv). Everything here degrades
gracefully: a dead channel never fails a run, it just narrows discovery.
"""

__version__ = "1.0.0"
