# Upgrade history

Selection and recording rules live in [random-upgrade](skills/random-upgrade/SKILL.md).

## 2026-12-18 · 25 candidates

1. **Quick fix** — `README.md` now describes the experimental script runner and its default.
2. **Quick fix** — `.claude/skills/plan/SKILL.md` distinguishes starting a session from drafting a request.
3. **REJECTED** — Replacing filename checks in `scripts/maintenance.py` with literal repository paths
   raised flags from 10 to 12 across 29 documentation images. Both extra files appear by name in
   `docs/img/readme/edited-manifest.json`. Exact paths distinguished a same-name thumbnail in a
   synthetic pair but missed a relative link. Keep the current advisory check.
4. **Refactor** — `scripts/duplication.py` shares Vue block extraction while retaining line numbers and case rules.
5. **Feature** — `ui/src/plans/PlansPage.vue` searches active and completed plans by title and path.

## 2026-12-21 · 25 candidates

1. **Quick fix** — `plugins/claude-skills/README.md` separates skill linking from hook installation.
2. **Quick fix** — `android/README.md` describes the optional HTTPS fallback and default phone plugin.
3. **Quick fix** — `ui/src/agent-rack/AgentHistoryPane.vue` ties the refresh interval to Session ledger ingest.
4. **Quick fix** — `plugins/worktree/README.md` shows how to check the default plugin before configuring it.
5. **Quick fix** — `bridge/tldrack/features.py` names the History button **Refresh index**.
6. **ADOPT** — Recommend streaming `os.scandir` for `skill_stats` in `plugins/claude-skills/claude_skills/scan.py`.
   The scanner stays unchanged in this draw. Compared with listing the directory first, the streaming
   version returned the same newest timestamp and skill size in 20 paired runs per flat synthetic directory.
   At 80 files, median time fell from 0.97 to 0.57 ms and median peak traced allocation from 35.8 to 1.8 KiB.
   At 1,600 files with the same 400-entry cap, the results were 6.75 to 2.47 ms and 793.9 to 1.8 KiB.
   Timings excluded memory tracing. Check nested trees, symlinks and unreadable entries before changing production.
7. **Refactor** — `plugins/devices/devices_plugin/history.py` isolates chart arithmetic from history storage.
   Tests cover time boundaries, missing values and rounding.
8. **Feature** — `ui/src/decisions/DecisionsPage.vue` filters for blocking decisions while keeping held runs,
   overall counts and draft answers.
