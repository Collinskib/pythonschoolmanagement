Work fully autonomously — NEVER ask the user questions (non-interactive run). Pick the most reasonable option yourself and document your assumptions in the audit report. If prior audit/work output already exists in .devin/ or uncommitted files, continue from it rather than restarting.

Execute the project in content.md: the Mwalimu Ease Content Intelligence and SEO Expansion Revamp.

Work autonomously through the phases. Phase 1 audit first:
- archived strategy: .devin/archive/content-strategy-v1.md
- published articles: https://mwalimuease.com
- agent workflows: .devin/ and .github/workflows/
- publishing history: .devin/blog-tracker.json
- GSC/GA4 data: scripts/google-seo.sh (credentials are already in ~/.config/claude-seo/ and CLDSEO_* env vars are set)

Write the audit report, then implement the topic discovery engine, opportunity database, scoring, production workflows and quality controls the spec calls for. BLOG_API_TOKEN is set for publishing when needed. Commit progress as you go AND push every commit to origin main immediately — the runner is ephemeral and unpushed work is lost. (GH_TOKEN is set; `git push` works.) Report what is operational vs incomplete when done.
