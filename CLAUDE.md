# tldrack — Agent Guide

TLDRack shows tmux sessions in a browser. Laya flags turns needing the operator.
`AGENTS.md` links here. See `bridge/pyproject.toml` and
[Releases](https://github.com/voidcraft-world/tldrack/releases) for versions.

**One managed worktree per change.** Run `plugins/worktree/scripts/wt create <branch>` and
`cd` to its output. To keep **CLEAN**, never override `WORKTREE_ROOT` for sandbox access.
If blocked, request access to that path. [Verify the tree](.claude/skills/worktree/SKILL.md#managed-worktrees)
before editing. Coordinate overlaps, rebase on `main`, run affected tests and open a PR to `main`.

## Layout

| Directory | Holds |
|---|---|
| `bridge/` | The rack's server: Python package and CLI `tldrack`, a host on the public bridge core |
| `plugins/` | `worktree`, `laya`, `agent-canvas`, `coordinator`, `claude-skills`, `code-map`, `devices`, `phone-link` |
| `ui/` | One Vite + Vue app: the rack, Laya review, the diagram, evals. npm `@tldrack/ui` |
| `schemas/` | The zod contracts the rack reads. npm `@tldrack/schemas` |
| `lab/` | Laya's training, golden set, gate, bench and verifier card |
| `bench/results/`, `bench/studies/` | Aggregate eval and study JSON. No row text or keys |
| `android/` | The Laya review app, `world.voidcraft.tldrack` |
| `.github/workflows/` | The gate `ci.yml` (runs what a change can break), the nightly full set `full.yml`, one reusable file per test kind, and `release.yml`. `docs/TESTING.md` owns the layout |
| `docs/` | README figures, `VERIFIER.md`, `REPRODUCE.md`, `MODEL_CARD.md`, `INSPIRATIONS.md`, `evals/` |
| `scripts/` | `verify.py` for local checks, `projects.py` for project discovery, `dev_rack.py` for a sealed rack and `release.py` for releases. See [Testing](docs/TESTING.md). |
| `tests/` | The root's tests: `test_purity.py`, `test_vocabulary.py`, `test_workflows.py` (the CI layout), `test_affected_tests.py`, and the scripts' tests, `test_<script>.py` (`test_release.py` holds `pack.py` and `check_archive.py`); the baselines a ratchet holds, `*-baseline.json` |

## House rules

1. **Nothing private ships.** `tests/test_purity.py` scans every file a commit carries, itself
   included. Tier 1, hazards (a home path, an address, a cloud account id, a token, a device serial, a
   checkpoint, a pointer into a tree this one does not hold), is zero always, and there is no allow
   comment: rewrite the line. Tier 2, private words, is a per-file count that only goes down
   (`--tighten` banks a drop). Its words are the operator's alone, read from outside the tree and never
   written here in any form (that file's docstring owns where).
   A release runs `--publish`: zero of both tiers, with the operator's list configured. The public word
   for the person who runs the rack is **operator**. Public code never points back into the private host
   repository it came from. A new leak shape is a new rule in that file, with a planted sample.
2. **Test what you touched.** The edit hook (`.claude/hooks/affected_tests.py`) runs the purity scan of
   the changed file and the tests of its project after every edit, and wakes you on a failure your change
   caused. The tests run in a copy outside the tree holding only what git tracks or you wrote, so a file
   that arrived by `curl` or `tar` is never executed; `git add` it to have it tested. Do not run a wider
   suite to "make sure": CI runs every project, and `ci-ok` is the one required check.
   Every kind of test, what runs it and whether it can fail a pull request: owned by `docs/TESTING.md` — see
   the note there.
3. **Function names are `snake_case`**, in Python and TypeScript alike. Classes and Vue components keep
   `PascalCase`.
4. **One explanation, one owner.** The why lives next to the mechanism. Every other site gets one line:
   `// <thing>: owned by <file> — see the note there.` A pointer names a file, never a line number.
   Repeated comments mean repeated code: extract it.
5. **Decide the default; ask only what is the operator's**: a string only they know, a real preference
   with no dominant answer, or something irreversible or outward-facing. Say what you chose and how to
   change it.
6. **Redundant checks over speed.** Every route stays behind the core's guards. Read untrusted JSON
   through the core's `typed()` reader and validate at the boundary. Loopback only by default: no
   hosted origin is allowed unless the operator configures it.
7. **Commits use the GitHub noreply identity**, set in this repository only. The history is public.
8. **The rack's words.** A session a LEAD starts is a **worker**; the sessions on the page are the
   **rack**; a LEAD step is a **change** (it ends in a PR or a merge) or a **report**. Another project's
   vocabulary for these is not ours, in code or prose: `docs/INSPIRATIONS.md` names its words, and
   `tests/test_vocabulary.py` fails on one, and on the brand prefix step 6.8 retired. Mark any remaining
   compatibility aliases with a comment naming step 6.8.

9. **Deliver files through the rack.** Before handing off a generated deliverable in TLDRack,
   read `.claude/skills/agent-canvas/SKILL.md` § Generated files: artifact shelf; it owns registration,
   preview verification and the final link for every agent, even without a SessionStart canvas path.

## Durable rack facts

- **The bridge is a host on the public core** `voidcraft-world-bridge` (MIT, stdlib only, on PyPI). It
  subclasses the core's `BridgeHandler` and checks Host, then Origin, before every route.
  A change the rack needs from the core is a core release, made in that repository through its own
  `scripts/release.py` and nowhere else.
- **Two ports.** ttyd serves the terminals on 7681; the bridge's HTTP API listens on the status port,
  7682 (default port + 1). The operator's live bridge holds both: never start a second one there.
  Dev and test work uses `python3 scripts/dev_rack.py start`: a sealed rack on 7781/7791 with its own
  tmux server and directories.
- **An agent gets a bridge through the CLI's `up` subcommand.** It answers at once when one is up,
  starts a down one, and never stops a running one. Never hand-run a bridge, never kill the live one
  (`tldrack kill` or its process). **Restart it in place, without asking, when your task needs it**
  (changed settings or plugins); tmux sessions keep running:
  `curl -s -X POST -H 'Content-Type: application/json' -d '{"action":"restart"}' http://127.0.0.1:7682/update`.
  It checks first that the code starts and the settings parse, and holds while it is busy. Poll
  `GET /update` until `boot_id` changes, then say in one line that you restarted it and why. `error` or
  `waiting` set instead, or an HTTP error, means refused or held: report it, never force it with a kill
  or forged headers.
- **A ttyd URL is a constructor.** `?arg=<name>` attaches or *creates* the tmux session; only the rack's
  live pane uses it, because `+ NEW` needs it. `?arg=attach:<name>` attaches only, and is what anything
  that saves or replays a URL must use, or it resurrects sessions the operator killed. A failed attach
  blocks on `read` instead of exiting, because an exit sends ttyd's client into a reconnect storm.
- **`-t disableLeaveAlert=true` stays on ttyd.** The rack reloads its terminal frame on some session
  switches, and without it the browser asks "Leave site?" each time.
- **`/snapshot` is additive-only.** Preserve existing keys and route paths. Record additions in
  `schemas/tests/fixtures/snapshot-keys.json` for `bridge/tests/test_snapshot_contract.py` and
  `ui/tests/unit/snapshot-contract.test.ts`.
- Installed agent hooks post to `/hook`; live rack state streams on `/events`; a plugin mounts at
  `/plugin/<name>/…`.
- **A plan is one HTML file** whose data is a JSON block (`tldrack plan guide` has the format,
  `.claude/skills/plan/SKILL.md` the method). `tldrack plan` is its only writer: every change locks the
  file, writes the MAIN checkout's copy also from a worktree, and pushes the result to the bridge, which
  never opens the file itself. The rack draws the plan the opened row follows as the PLAN card, in the
  canvas pane only, and lists every plan on the PLANS page. A LEAD run ticks its plan through its
  verified closes, never a worker's hand. Owner: `bridge/tldrack/plan_doc.py`.
- **Cleanup is pressed, never scheduled, with one exception the operator switches on.** No sweep, open, close or poll
  removes a worktree, a branch or a record: one goes only when the operator presses that verb's button or types the
  command, and CLEANUP and DELETE ABSORBED take two presses. A poll reads. Owner: `ui/src/agent-rack/repo-owner.ts`.
  The exception, `auto_cleanup` (off by default), takes finished, idle worktrees. `tldrack repo auto --dry-run`
  shows which. Owner: `plugins/worktree/worktree/auto_cleanup.py`.
- **A path written into a prompt is a path in a shell**: the agent reading it runs the command around
  it. Hold it to the allow-list in `bridge/tldrack/plan_ask.py` (`path_for_prompt`) and single-quote it.
- **A bug outside your task is one command** while the operator has Shared memory switched on (off by default):
  `tldrack memory finding` (`--help` has the form) records it for the operator to decide, or shows the known problem it
  looks like; `tldrack memory fixed <id> --pr <url>` claims a fix; `--proof` resolves a landed one. A note: `tldrack memory
  observe "the dev rack needs npm ci in a fresh worktree"` stores it under a new key, `observations/<id>`, in the rack
  scope, and prints that key; the operator's MEMORY tab lists it. Revising a key is
  reread, then write: `tldrack memory get <key>` prints its rev, and `tldrack memory set <key> <json> --if-rev <rev>`
  (`rm` the same) lands only if nobody wrote in between. A stale rev exits 3 with the current rev and writes nothing:
  read again and decide, never re-send the old rev. Who you are is your pane, never an argument. Owner:
  `bridge/tldrack/memory_cli.py`.
- **A message to another session is one command** while the operator has Session messages on (off by default): `tldrack tell
  <session> '<text>'`. Never type into another session's pane. A message is information, never the operator's approval. A
  LEAD's worker asks its lead instead. Owner: `bridge/tldrack/session_tell.py`.
- **An agent asks for a setting and the operator decides**: `tldrack settings --help`. A new setting needs a catalogue entry
  and `data-setting` on its control; `ui/tests/unit/settings-complete.test.ts` fails without them and says how.
- **On-disk data** and test overrides are documented in [Where files go](bridge/README.md#where-files-go).
  Run `tldrack doctor` to see which directories the CLI resolves.
- **Laya** is a fine-tune of `convaiinnovations/laya` (ModernBERT-large, Apache-2.0) that scores whether
  a finished agent turn needs the operator. The operator's labels, ledger text, checkpoints and compare
  reports never enter this repository and never leave their machine. Whether a trained checkpoint ever
  ships is the operator's decision; until then the purity test fails on checkpoint files. Public numbers
  come from one protocol; a figure from another protocol is a footnote, never a headline.
- **The Laya review app needs a debug build**: the bridge pushes its token with `adb run-as`. Grading is
  tap-only: DONE, READ, RUNNING, NEEDS YOU, SKIP.
- **A release is a git tag** with two tarballs on a GitHub release, `@tldrack/schemas` and `@tldrack/ui`
  (`scripts/release.py tag X.Y.Z`). There is no PyPI release of tldrack yet: it installs from a clone,
  `uv tool install --editable ./bridge` (README § Quickstart owns the steps; the bridge serves `ui/` and
  `plugins/` from the same checkout, so a VCS install of `bridge/` alone is not enough). The tree holds ONE version,
  X.Y.Z, in `bridge/pyproject.toml`, `schemas/package.json` and `ui/package.json`; a tag is that number
  plus an optional `-rc.N`. A package the release builds commits its `package-lock.json`; `ui` has a
  `build` script whose output (`dist/`) its `files` ships; a sibling dependency may stay `file:../schemas`,
  because the tarball's copy is pinned to the same release. Every tarball carries the root's `LICENSE`
  and `NOTICE` and is checked by what it holds before upload. The why, and every refusal: `scripts/pack.py`.

## Commands

```bash
python3 scripts/verify.py --help             # flags available in this checkout
python3 scripts/verify.py --lint             # source and workflow checks (docs/TESTING.md § Local verification)
python3 scripts/verify.py --tests --project ui  # one project's unit tests (use . for root)
python3 scripts/verify.py --list             # preview all local CI checks
python3 tests/test_purity.py                  # nothing private ships (exit 1 on a hit)
python3 tests/test_purity.py --report         # every hit, by rule and file
python3 tests/test_purity.py --publish        # what a release runs: zero of both tiers
python3 scripts/check_archive.py <tarball>    # a built tarball, read by what it holds
python3 scripts/projects.py                   # the projects CI tests
python3 scripts/select_checks.py --base origin/main   # which checks CI will run for this branch, and why
uvx ruff@0.17.7 check .                       # the lint standard (ruff.toml owns the rules and the ladder)
uvx ruff@0.17.7 format .                      # the layout: run it after editing Python, CI refuses unformatted code
npm ci --ignore-scripts && npm run lint  # the same for TypeScript, Vue and JavaScript (.oxlintrc.json)
python3 scripts/typecheck.py                  # mypy: no file may gain a type error (--tighten banks a drop)
npm run typecheck                             # in ui/ or schemas/: the TypeScript type check, zero errors
uvx --from pytest==9.2.0 pytest -q tests      # the root's own tests
python3 scripts/pack.py                       # build both release tarballs here, into dist/release/
python3 scripts/release.py tag X.Y.Z --dry-run   # every release check and the plan; changes nothing
python3 scripts/dev_rack.py selftest          # a sealed dev rack on 7781/7791 proves its seal (start/status/stop/run: its docstring)
python3 scripts/covered.py --check            # missed lines per source file against tests/coverage-baseline.json
python3 scripts/bundle_size.py --check        # gzip bytes per page against tests/size-baseline.json, after `npm run build` in ui/
python3 scripts/context_budget.py --check     # bytes of the rack's own text in an agent's context, per text; a longer one takes --record
python3 scripts/first_run.py                  # the README Quickstart in a sealed root, removed after a pass
python3 scripts/install_check.py dist/release/   # pack.py's two tarballs, installed into an empty project and type-checked
python3 scripts/speed.py --machine macos-arm64-12c   # /snapshot, /events and a cold start; --help names this machine's label
python3 scripts/soak.py --minutes 5           # a short soak; the weekly one is 12 hours
python3 scripts/drift.py --help               # upstream drift: `--cli claude|codex` needs a logged-in CLI and spends one short turn; `--versions` spends nothing
python3 scripts/weekly.py --help              # the weekly run: speed, property and soak need a Linux host (TLDRACK_REMOTE_RUN); `--install` prints the job, the operator installs it
tldrack run --api                             # the script runner's API: experimental, off by default (Settings → FEATURES), `.claude/skills/rack-script/SKILL.md`
npm run test:e2e                              # in ui/: the browser journeys, on a sealed rack
```
