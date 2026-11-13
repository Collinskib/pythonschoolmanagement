---
trigger: always_on
description: Review and invoke matching skills before starting any task
---

# Skill selection before execution

Before doing any work — writing code, editing files, building UI, writing
content, or running workflows — review ALL available skills (the session's
available-skills list plus anything discoverable via the `skill` tool's
list/search) and pick every skill whose description matches the task.

- Invoke matching skills at the start of the session, in parallel when
  several apply — do not stop at the single most obvious one.
- Check built-in, repository (`.devin/skills/`), plugin, and user-level
  (`~/.config/devin/skills/`) skills, not just project ones.
- A matching skill takes precedence over improvising: e.g. frontend design
  or polish → `impeccable`, video/audio work → `ffmpeg-video-editor`,
  SEO → `seo-optimizer`, naturalizing AI-sounding copy → `humanizer`,
  Devin CLI config questions → `devin-cli`.
- If no skill fits, proceed normally — but say so briefly rather than
  silently skipping the check.
