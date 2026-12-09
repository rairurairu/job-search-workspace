---
name: update-facts
description: Update verified candidate facts, reusable project or experience bullets, and interview stories.
---

Use `profile/candidate.yaml` for identity, contact, education, summaries, and skills. Use `profile/components.yaml` for project variants, experience, and role archetypes. Record evidence for a new metric or attribution in `evidence/` when available. Use `evidence/interview-stories.md` for interview examples.

Keep original sources and dates for changed claims. Mark private project entries with `private: true` and omit private links from application drafts. Update any archetype or default order that references an ID you rename. Refresh local outputs with `python tools/sync_outputs.py`. Rebuild a draft application when requested, preserving submitted packages.
