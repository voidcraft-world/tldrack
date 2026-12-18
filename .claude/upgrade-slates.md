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
