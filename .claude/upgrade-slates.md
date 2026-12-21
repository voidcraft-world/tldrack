# Upgrade history

Selection and recording rules live in [random-upgrade](skills/random-upgrade/SKILL.md).

## 2026-12-21 · Reliability · 25 candidates

1. **Quick fix** — `plugins/phone-link/tests/test_adb.py` covers a device list interrupted mid-payload.
2. **Quick fix** — `bridge/tests/test_launch_directories.py` checks that a seventeenth shortcut leaves all 16 intact.
3. **Quick fix** — `plugins/agent-canvas/README.md` starts with the default plugin state.
4. **Quick fix** — `plugins/coordinator/README.md` explains how accounts share the audit limit.
5. **Quick fix** — `lab/README.md` points to the built Review page.
6. **ADOPT** — Recommend ranking for `auc` in `lab/laya_lab/metrics.py`. On 20 paired runs each at
   100, 500 and 2,000 synthetic rows, binary searches on sorted negative scores matched all 60
   pairwise results. Scores came from 101 equally spaced values with seed 24. Ties earned half
   credit and single-class and empty inputs returned no score. Median times in ms fell from
   0.096 to 0.015, 3.594 to 0.119 and 63.483 to 0.332 respectively. Production scoring is unchanged.
7. **Refactor** — `plugins/devices/devices_plugin/power.py` selects one Linux battery for charge and temperature.
8. **Feature** — `bridge/tldrack/ledger/cli.py` adds `tldrack ledger search QUERY --json` with the same order and limit.

## 2026-12-21 · Discoverability · 25 candidates

1. **Quick fix** — `plugins/coordinator/tests/test_rank.py` verifies all three ranking wrappers.
2. **Quick fix** — `plugins/laya/README.md` explains unanswered, borderline and session filters.
3. **Quick fix** — `schemas/README.md` lists the canvas, launch directories, plan and script run modules.
4. **Quick fix** — `plugins/laya/tests/test_agreement.py` distinguishes false positives from false negatives.
5. **Quick fix** — `ui/README.md` lists Training and Plans.
6. **ADOPT** — Recommend checking the byte before the window in `plugins/coordinator/coordinator/tail.py`.
   Among 100 synthetic transcripts, 25 each started the window on a record boundary, inside text,
   inside a UTF-8 character or at a nested object. The current reader lost one valid record on
   each of the 25 aligned windows. The alternative lost none. Neither returned a spurious record.
   Median time rose from 114 to 143 microseconds. The reader remains unchanged.
7. **Refactor** — `plugins/coordinator/coordinator/sources.py` shares stable ordering and the cap across transcript readers.
8. **Feature** — `ui/src/agent-rack/AgentArtifactShelf.vue` counts unopened revisions across rack tabs.

## 2026-12-21 · Efficiency · 25 candidates

1. **Quick fix** — `schemas/tests/script-runs.test.ts` checks the recent list at and beyond its limit.
2. **Quick fix** — `tests/test_bundle_size.py` covers remote assets and files outside the build.
3. **Quick fix** — `plugins/agent-canvas/tests/test_artifacts.py` verifies replacement on a full shelf.
4. **Quick fix** — `bridge/README.md` separates checking for updates from confirming an update.
5. **Quick fix** — `bridge/tests/test_events.py` verifies that a stalled client cannot drop another client's events.
6. **ADOPT** — Recommend lazy gzip caching in `scripts/bundle_size.py`. Across ten paired runs on one
   nine-page build, reusing sizes across pages and the total reduced calls from 333 to 184 per run
   and median time from 488 to 326 ms. Every page count and the total matched in every run.
   The production measurement is unchanged.
7. **Refactor** — `bridge/tldrack/session_costs.py` separates session and mission totals from display rounding.
8. **Feature** — `ui/src/settings/settings-tabs.ts` makes Training, Plans and Decisions searchable in Help & tools.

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
