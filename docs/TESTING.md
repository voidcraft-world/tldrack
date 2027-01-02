# How this tree is tested

The one owner of how tldrack is tested: every kind of test, where its code lives, what runs it, whether it
can fail a pull request, and where its number is kept. A workflow, a script or a test that needs one of these
rules points here in one line; the why lives here, once.

`tests/test_workflows.py` holds the layout below to the letter. A rule it cannot read (a budget, a slack, a
name) is held by the kind that owns it.

## The kinds

**Mode.** A *gate* fails a pull request that its change selects (§ What runs). A *report* runs beside it, shows its
findings in the run summary and keeps its job green. A *weekly* kind never runs on a pull request: `scripts/weekly.py` runs
it, started by a job on the operator's Mac that they install themselves (`python3 scripts/weekly.py --install`
prints it). The separate maintenance workflow schedules its own short probes on GitHub.

**A report joins the gate** when the condition its row names holds on `main`, and only while it passes
there: a gate that is red on `main` fails every pull request. Joining is deleting its one line (§ The layout,
rule 5), in a pull request that shows the runs and is red once with the kind's planted break.

Every kind below is built. The command is what to type at the root of a checkout, or in the directory named.

| Kind | Its code lives in | Its command | Run by | Mode today | Its number is kept in |
|---|---|---|---|---|---|
| What a change needs | `scripts/select_checks.py`, `scripts/project_reads.py` | `python3 scripts/select_checks.py --base <commit>` | `ci.yml` `select`, and `ci-ok` | gate | none |
| Purity | `tests/test_purity.py` | `python3 tests/test_purity.py` | `ci.yml` `purity`; the edit hook | gate | `tests/purity-baseline.json` |
| Source checks | [Local verification](#local-verification) | `python3 scripts/verify.py --source` | `ci.yml` `lint` | gate | zero findings |
| Architecture | `scripts/architecture.py` | `python3 scripts/verify.py --architecture` | `ci.yml` lint, archive check in `release-install.yml` | gate on boundaries, Laya contract and package contents, report cycles and API changes | `tests/schema-api-baseline.json` |
| Maintenance | `scripts/maintenance.py` and `scripts/quality.py` | `python3 scripts/verify.py --maintenance` | `maintenance.yml` | advisory, scanner failures fail | `tests/suppressions-baseline.json` |
| Mutation, stability and tool versions | `scripts/quality.py` | `python3 scripts/verify.py --weekly` | `maintenance.yml` Mondays or manual dispatch | advisory, consistent test failures fail | job summary |
| Vue components | `ui/tests/components/` | `npm run test:components` in `ui/` | `ci.yml` `node (ui)` | gate | `ui/tests/components/missed-lines.json` |
| Accessibility | `ui/tests/e2e/accessibility.e2e.ts` | `npm run test:accessibility` in `ui/` | `journeys.yml` | advisory | job summary |
| Android lint | `scripts/quality.py` | `python3 scripts/quality.py android-lint` | `android.yml` | advisory | Gradle lint XML |
| Unit, per project | each project's tests (`scripts/projects.py` owns what a project is) | `python3 scripts/projects.py --run <dir> --kind python` (or `node`) | `ci.yml` `python` and `node`, and `newest` for a project tested at its floor; the edit hook | gate | none: pass or fail |
| Types | `scripts/typecheck.py`; each Node project's `typecheck` script | `python3 scripts/typecheck.py`; `npm run typecheck` in `ui/` or `schemas/` | `ci.yml` `python` and `node` | gate | `tests/mypy-baseline.json`; zero for TypeScript |
| The root's own tests | `tests/` (this layout's test among them) | `uvx --from pytest==9.2.0 pytest -q tests` | `ci.yml` `purity` | gate | none |
| Android unit | `android/app/src/test` | `./gradlew testDebugUnitTest` in `android/` | `android.yml` | gate | none |
| Install and first run | `scripts/first_run.py`, then `scripts/dev_rack.py` against what it installed | `python3 scripts/first_run.py`; `python3 scripts/dev_rack.py selftest` | `install.yml`: Linux when selected, macOS in the full set and by hand only (§ The layout, rule 11) | gate | none |
| Workflow audit | `.github/zizmor.yml` | `uvx zizmor@1.33.1 --config .github/zizmor.yml .github/` | `zizmor.yml` | gate | none: zero findings |
| Known vulnerabilities | `osv-scanner.toml` | osv-scanner 2.7.1: `osv-scanner scan source --config osv-scanner.toml --lockfile <file>`, once per tracked lockfile | `osv.yml`, and on its own schedule every Monday | gate | none: zero advisories outside the dated ignore file |
| Code scan | `.github/codeql/config.yml` | none: GitHub's CodeQL action, in `codeql.yml` | `codeql.yml` | gate: a result at level `error`, or with a security severity of 7.0 and up, fails, GitHub's own bar (`codeql.yml` owns why) | GitHub's code-scanning alerts |
| Release install | `scripts/install_check.py` | `python3 scripts/pack.py`, then `python3 scripts/install_check.py dist/release/` | `release-install.yml`: `mode: local` from `ci.yml` and before `release.yml` publishes (a rebuild of the same commit), `mode: released` after it | gate | none |
| Coverage | `scripts/covered.py` | `python3 scripts/covered.py --check` | `ci.yml` `python` and `node`: the test run itself counts, and `coverage` adds up a split suite | report; a gate once three runs on `main` print the same numbers and pass | `tests/coverage-baseline.json`, per source file |
| Context budget | `scripts/context_budget.py` | `python3 scripts/context_budget.py --check` | `ci.yml` `lint`, among the source checks | gate | `tests/context-baseline.json`, per text |
| Bundle size | `scripts/bundle_size.py` | `npm run build` in `ui/`, then `python3 scripts/bundle_size.py --check` | `size.yml` | gate: five runs in a row on `main` printed the same bytes | `tests/size-baseline.json` |
| Browser journeys | `ui/tests/e2e/*.e2e.ts` | `npm run test:e2e` in `ui/` | `journeys.yml`, in six shards | report until seven green days on `main`: the earliest is 2026-12-11 01:51 UTC, seven days after its first green run there, then a gate | none: pass or fail |
| `/snapshot` contract | `schemas/tests/fixtures/snapshot-keys.json` | inside the unit suites of `bridge` and `ui` | the `python` and `node` jobs | gate | the key list itself |
| Property, fixed seed | `test_property_*.py`, `property-*.test.ts` | inside the unit suites | the `python` and `node` jobs; the edit hook | gate | none |
| Property, long random | the same files, a random seed | `python3 scripts/weekly.py --only property` | weekly, on a Linux host | weekly | the failing seed, in the weekly report |
| Speed | `scripts/speed.py` | `python3 scripts/speed.py --machine <label> --check` | weekly, on a Linux host | weekly | `tests/speed-baseline.json`, per machine label |
| Soak | `scripts/soak.py` | `python3 scripts/soak.py` (12 hours; `--minutes 5` for a short run) | weekly, on a Linux host | weekly | none: its counts must stay flat within one run; the weekly verdict keeps each judged series' slope per hour |
| Upstream drift | `scripts/drift.py` | `python3 scripts/drift.py --cli claude` (and `--cli codex`); each spends one short turn | weekly, on the operator's Mac | weekly | the events and key types the bridge reads, written in `scripts/drift.py` |

**The weekly run** is `scripts/weekly.py`: drift here, then speed, the long property run and the soak on a
Linux host. Its verdict carries the soak's slope per hour for every judged series, pass or fail, so next
week's numbers read against this week's noise. Drift's real turn never reaches the operator's ledger: the
ledger leaves a file born less than 15 minutes ago for a later pass, and the turn's files are born, read and
removed inside that. The budget and the refusal: owned by `scripts/drift.py` — see the note there.

**A speed case** is one question about a busy rack, asked by hand, before and after a change that claims to make something
faster. It has no baseline, gates nothing and never runs in CI:

```bash
(cd ui && npm ci --ignore-scripts)    # once: a case builds the page of this checkout
python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case fixture
python3 scripts/speed.py --machine <label> --case compare    # print the newest table or pair again, and measure nothing
```

Each run fills a sealed rack of its own with the same 50 rows, 250 linked worktrees, 40 plans, LEAD run and playbook
(`scripts/speed_fixture.py`). Its raw result stays in a private store outside the repository and is paired with the newest one
that may be compared: two of one product say how much this machine's numbers move by themselves. `all` runs every case, and a case
whose module is not there yet is `MISSING` and fails. Do not edit the checkout during a run: it would no longer time one
product, so it fails. The contract for a new case: owned by `scripts/speed_cases.py` (see the note there).

`--case browser` opens the rack, PLANS and PLAYBOOKS in the installed Chrome, headless, and types and scrolls there with real input:
one tab and two, with the 3D view on and off. Its traces stay in the private store and open in Chrome's Performance panel. What it
measures: owned by `scripts/speed_browser.py`.

`--case freshness` also needs a browser: Google Chrome, or `TLDRACK_E2E_BROWSER=bundled`. It changes five sources as they really
change and times each one until its own row is painted. A run takes minutes, because the rack asks GitHub about open pull requests
once a minute. What its times mean, and which failure is the product's: owned by `scripts/speed_freshness.py` (see the note there).
`--case terminals` presses a row, a profile and the island of + NEW in the same browser and types at once. It says when the right terminal is
painted and when its process read the first key, and fails if any other session read one. The agent is a stand-in that runs nothing.
What each part of a wait is: owned by `scripts/speed_terminal.py` (see the note there).

`--case bridge` says where the bridge's time goes, about six minutes a run. `python3 scripts/speed_bridge.py` then prints what each
route did in its newest block and who started which command. What it measures: owned by `scripts/speed_bridge.py`.

`--case waits --base <checkout>` holds an older checkout to this one: a short share of the cases above on both, in turn, and one table of
what the operator waits for. The older one needs its own `npm ci --ignore-scripts` in `ui/`. `--case compare` prints that table again
from the store. The control and the verdicts: owned by `scripts/speed_compare.py` (see the note there). The table of 2026-12-29:
[rack results](performance/rack-results.md).

Every kind that needs a rack runs it sealed (§ The sealed rack). A new kind whose code is not built yet gets a
stub workflow that passes and names the change that builds it; none is a stub today.

### Development agent benchmark

`scripts/development_eval.py` compares a model on 20 synthetic tasks. Four per skill exercise dependency graphs,
canvas documents, managed worktrees, LEAD decisions and script repairs. Check the prompts and grade a single
answer offline before using a provider.

```bash
python3 scripts/development_eval.py --list
python3 scripts/development_eval.py --preview gated --with-skill
echo '{"actions":["A","C"]}' | python3 scripts/development_eval.py --score gated
```

Only `--run` invokes a provider. The built-in adapter uses Claude Code in bare print mode with
`ANTHROPIC_API_KEY`, tools and skill discovery disabled, in a fresh temporary directory per trial.
The example below spends usage on **two calls**. Omit the case filter and use the default three repetitions
for 120 calls. Each prompt contains the exercise and, in the guided arm, the named skill's committed
`SKILL.md` at HEAD. Check the preview before sending it. Only benchmark trusted commits.
The harness stores no transcripts and prints no provider responses. Provider retention policies still apply.

```bash
python3 scripts/development_eval.py --run --case gated --runs 1 --model sonnet --max-usd 0.50
```

A trusted executable passed as `--runner PATH` can use another model. It runs as you with your environment
except for tmux pane identity. It reads the plain prompt on stdin and writes a single JSON object to stdout. For example,
`{"result":"{\"actions\":[\"A\",\"C\"]}","total_cost_usd":0}` represents a free local trial.
Specify the cost in dollars for every call. The harness checks the limit **between** trials and passes
the remaining allowance to Claude. The last call can overshoot. Set provider limits separately.
A missing or invalid cost, a timeout or a runner error stops the experiment.

Both arms run the same tasks. Their order alternates. Each trial has one answer and no repair turn.
The JSON report gives the first-attempt passes, total passes, cases passing every repetition (`reliable`),
elapsed seconds and reported dollars for each arm, overall and per skill. The delta subtracts the unguided totals from the guided
ones and is absent on partial comparisons. Pin the commit and model when comparing experiments.
The graders check exact structured outcomes, ignore dependency ordering and validate canvas answers through
the plugin. No model output is executed. These measure adherence to supplied guidance on small development
tasks. For discovery, see Natural skill activation below.

Exit 0 means all guided answers passed, 1 means at least one failed, 2 means incomplete. Paid trials never run
in CI. The root tests use a local stub and cover both scoring and failure handling.

### Natural skill activation

A well-written skill can help once supplied and still go unused on a real request. The activation experiment
counts which skills Claude actually calls. The development benchmark above grades the answer. Run both
before changing a description based on a small sample.

Start offline. The default suite in `tests/skill-activation.json` has two positive prompts and two close
negatives for each of seven skills. For example, setting up a parallel checkout should trigger the
worktree skill. Explaining a git term should leave it alone.

```bash
python3 scripts/development_eval.py --activation --list
python3 scripts/development_eval.py --activation --preview isolate-change
python3 scripts/development_eval.py --activation --repo ../example --cases tests/skill-activation.json --list
```

For another repository, commit the case file and `.claude/skills/<name>/SKILL.md` to its HEAD.
Use synthetic text and non-sensitive case ids. The case file uses this shape.

```json
{
  "format": "skill-activation/1",
  "cases": [
    {"id":"graph","skill":"chart","prompt":"Plot the trend in these measurements.","expect":true},
    {"id":"title","skill":"chart","prompt":"Correct the typo in this graph title.","expect":false}
  ]
}
```

Give each independently labelled case a unique lowercase id. The target skill and expected action stay
out of the prompt. A skill with `disable-model-invocation: true` takes negative probes only. An explicit
slash command tests a different path. The experiment supports plain single-line descriptions, optional
`when_to_use` and invocation flags. File-scoped skills need their matching workspace and are rejected.

**The following command spends usage** on four calls through Claude Code with `ANTHROPIC_API_KEY`.
The full default run is 168 calls. Set provider limits and review prompts and descriptions first.

```bash
python3 scripts/development_eval.py --activation --run --case isolate-change --case git-concept --runs 1 --max-usd 0.50
```

Each pair runs identical text with discovery disabled and enabled in alternating order. Every process
gets a temporary home and project. The enabled project contains all the suite's skills even when
`--case` selects just one prompt. Only discovery metadata is copied. A short inert body replaces each
skill's commands, hooks and instructions. The CLI exposes only the Skill tool. This mode needs normal
[skill reminders](https://code.claude.com/docs/en/headless#bare-mode). The disabled process has no staged
skills and gets `--disable-slash-commands`.

The report counts an assistant `tool_use` for the named Skill once per trial, even on retries. Text claiming
a call, a matching tool result and a call to a different skill do not establish a hit. Each case labels
only its target. The `called` list includes other suite skills for inspection. A hit measures selection,
without judging whether the invoked skill completed or improved the answer.

Read `by_skill.<name>.arms.with` alongside `without`. Precision is the fraction of calls on positives,
recall the fraction of positives that triggered and false positive rate the fraction of negatives that
triggered. A zero denominator gives `null`. Check `false_positive_cases` and the trial ids to refine
ambiguous descriptions. The disabled control should have no calls. Exit 0 means every enabled probe
matched its label, 1 means a mismatch and 2 means incomplete. Check `stopped` and `measured` before
comparing partial results. Timeouts, malformed streams, an unexpected tool inventory and missing costs
stop the experiment. Reports omit prompts, arguments and provider replies.

An offline `--runner PATH` for activation reads the same plain prompt from stdin. It sees the temporary
project, with no inherited credentials, and writes Claude print-mode newline-delimited JSON. A
`system/init` event lists `tools` and `skills`, then `assistant` events carry `message.content` blocks.
A call has `{"type":"tool_use","name":"Skill","input":{"skill":"chart"}}`. End with a successful
`result` event with `is_error: false` and `total_cost_usd`. See `tests/test_development_activation.py`.

To inspect the same probes in [Claude's native plugin evaluator](https://code.claude.com/docs/en/plugin-evals),
export into a new directory outside the checkout. Export is offline and writes synthetic prompts, skill
descriptions and per-skill `tool_used` graders. The separate native run **spends usage**, writes reports
locally and uses plugin namespacing. Compare invocation grader verdicts directly. These cases contain
no quality grader, so the native score delta cannot measure answer improvement.

```bash
python3 scripts/development_eval.py --activation --export-plugin ../activation-probes
claude plugin validate ../activation-probes
claude plugin eval ../activation-probes --case isolate-change --ablation with-without --runs 1 --max-cost-usd 0.50 --no-scaffold --no-publish
```

## What runs

A pull request runs what its change can break, and the merge after it runs the same. The full set runs every night.

| When | What runs |
|---|---|
| A pull request | `purity` and `lint`, on everything, and what `scripts/select_checks.py` chooses for the changed files |
| A push to `main` | the same selection: a merge is compared with what `main` was, so it is the pull request's own change |
| Every night, 08:37 UTC (`full.yml`) | the full set and the macOS leg, unless `main`'s commit already has a green full run |
| By hand, on any branch | the full set: `gh workflow run full.yml --ref <branch>` |
| Before a release | nothing by itself: `scripts/release.py` refuses a commit with no green full run and prints the command |

**What is chosen, and why, is in the run summary** of every run, one line per job. To see it before you push:
`python3 scripts/select_checks.py --base origin/main`. The rules, file by file, are owned by that script's docstring. In
one line each: a project runs when its files change or a file it reads does; the journeys when the bridge, the UI or the
schemas do; a document only runs the suites that read it; a workflow, `scripts/`, a lockfile, a file nothing can place and a
pull request from a fork run everything.

**No dependency is written down by hand.** `scripts/project_reads.py` reads them from the source, and every suite's job then
asks the kernel which tracked files the suite opened. One that would not have selected that suite fails the job by name: the
answer is to name the path where it is used, or to add it to `reads` in the project's manifest (`[tool.tldrack]`).

**`ci-ok` compares the run with the choice.** A job left out on purpose passes. A job that was chosen and was skipped,
cancelled or red fails.

**A red night** reaches the operator as GitHub's own notice of a failed run, under the workflow name `full`. Its `report` job is
named for the pull requests merged since the last green run, and its summary lists every commit and every failed job. A macOS job
that GitHub gave no runner says so: `gh run rerun <run> --failed`. Owned by `scripts/full_run.py`.

## The layout

Every rule here is checked by `tests/test_workflows.py`, which reads the workflow files as text.

1. **`ci.yml` is the only workflow a pull request starts.** It alone declares `pull_request`, and no
   workflow declares `pull_request_target`. A second workflow on `pull_request` would be a check outside
   `ci-ok`, required by nobody.
   `full.yml` starts the same file as a called workflow, with `everything` set: one gate, two ways in.
2. **One reusable file per kind** in `.github/workflows/`, named for the kind (`android.yml`). It declares
   `workflow_call` (the gate calls it) and `workflow_dispatch` (anyone can run it alone), and
   `permissions: contents: read` at the top. It declares no `concurrency`: a called workflow's
   `github.workflow` is its caller's, so the same group in the called file cancels its own caller. It
   receives no `secrets: inherit`; a secret a kind needs is passed by name. Its jobs carry their limits
   (the rule on limits, below). Its header names its planted break.
3. **One stanza per kind in `ci.yml`**: `<kind>: uses: ./.github/workflows/<kind>.yml`, with `needs: select`, the `if:`
   that reads its own name in the selection, and no other `needs`, so every kind runs side by side. On the pull request it shows as `<kind> / <job>`. Only the `codeql` stanza
   adds a permission, `security-events: write`, which CodeQL needs to upload its results; every other job
   keeps the top level's `contents: read`.
4. **`ci-ok` needs every other job of `ci.yml`, and nothing else**, and runs `if: always()`. GitHub counts a
   skipped required check as passed, so without `always()` a failed need would skip `ci-ok` and let the
   pull request through. It passes when each need did what `select` chose (§ What runs).
   `ci-ok` is the one check to require on `main`; the ruleset that requires it is the operator's to turn on.
5. **A report keeps its job green with one line**: `continue-on-error: true` on the step that judges, in its
   own kind file. A caller's stanza cannot carry `continue-on-error`, and on the step the job's result is
   `success` beyond doubt, which is what `ci-ok` reads. Joining the gate is deleting that one line, so it
   never touches `ci.yml`.
6. **The release install has two modes, and the release calls it twice.** `mode: local` packs both
   tarballs on its own runner from the checked-out commit (`scripts/pack.py`) and installs those;
   `mode: released` installs the published release `tag` from its own URLs. Nothing travels between
   runners. `ci.yml` calls it with `local`. `release.yml` calls it with `local` in a job its `release` job
   needs, so a failed install publishes nothing, and with `released` in a job that needs `release`. The
   first call is a rebuild of the same commit, not the same bytes `release` uploads. That is enough:
   both run `scripts/pack.py` on the same commit, so what is built, stamped and checked is the same, and
   the bytes that ship are held twice after that, by `release`'s own `SHA256SUMS` check and by the
   `released` call.
7. **No job reads files another job made; a job may upload evidence of its own failure.** No workflow
   downloads an artifact, by any action or by `gh run download`: a job that tests what another runner built
   tests bytes nobody rebuilt, and a check that passes on handed-over bytes says nothing about the commit.
   (The `coverage` job reads job outputs, strings: line numbers for a report, and nothing that runs.)
   An upload hands nothing on, so one is allowed for the one thing a job log cannot hold, the evidence of a
   failure (a screenshot, a trace, a whole log), and only in this shape:
   - only `actions/upload-artifact`, and only under `if: failure()`, so a green run leaves nothing behind;
   - `retention-days` of 7 or less: evidence is read the week it fails, then it goes;
   - a `name` that holds the job's name, so two failing jobs never collide and a reader knows its source;
   - every `path` relative to the job's workspace or under `${{ runner.temp }}` or `${{ github.workspace }}`,
     with no `..`, no other variable and no home directory. An uploaded file is public on a public
     repository: only what this job's runner made in this job may go up, never a file the machine already
     held.

   `${{ runner.temp }}`, like every `runner.` value, exists only once a job is on its runner: write it in a
   step (its `env:`, `with:` or `run:`, or `$RUNNER_TEMP` in the shell), never in a job's or the workflow's
   `env:`, where GitHub rejects the whole file as a workflow file issue and no job runs at all.
8. **Every action is pinned** to a 40-character commit SHA with a `# vN` comment beside it (Dependabot keeps
   the comment true). A tool's version is written into its command, as `ruff@0.17.7` is.
9. **An apt step fails in minutes, as apt.** A step that installs from apt (it names `apt-get`, `apt install`
   or an `--install-line`) does it through `scripts/ci_apt.py run`, which writes the job's one apt
   configuration file and fetches with bounded retries before the line runs, and every line of it that names
   `apt-get` is that call. It carries a `timeout-minutes` of its own, under its job's (under the gate's
   ceiling where the job sets none), sized so a slow fetch that would pass still passes: the step's comment
   says how its number was chosen. The guard's early attempts are short, and each one after a slow one asks
   the next mirror of the image's own list; its last runs until that limit, so a list too slow even for it
   fails the step that met it, by name, instead of a job cancelled at its ceiling. Nothing runs Playwright's
   `--with-deps`, which is apt outside the guard. Why a wall clock and not apt's own timeouts, how a retry
   takes another mirror, and what that leaves unfixed: owned by `scripts/ci_apt.py` — see the note there.
10. **Every job that runs on a runner ends within the gate's ceiling**: it carries `timeout-minutes` of 10
   or less, in every workflow, `release.yml` included. Without one, GitHub's own limit is 6 hours: on
   2026-12-05 the lab's `python` job hung on `main` and held that run, and its red `ci-ok`, for all 6. A
   stanza that calls a kind file runs nothing itself, and GitHub refuses a limit there; the kind's jobs
   carry their own.
11. **The macOS leg of `install.yml` runs in the full set and by hand, never on a pull request or a merge.** The Linux leg
   runs whenever the kind does. GitHub's free macOS runners are scarce: a
   job that waits about 15 minutes in their queue is cancelled before any step runs, and `ci-ok` rightly
   counts a cancelled need as failed, so the queue blocked pull requests that had nothing wrong, and then turned `main` red: 20 of the 40 finished runs there up to
   2026-12-28, nearly all between 14:00 and 21:00 UTC. The night runs at 08:37 for that. The leg is left out of the matrix, not
   excused: `ci-ok` keeps its rule, and the job has no `continue-on-error`. The cost is that a break
   only macOS shows is found the night after the merge. For a change that could cause one, run the leg on
   the branch first: `gh workflow run install.yml --ref <branch>`.
12. **Who edits what.** A kind's own file is edited by the change that builds or changes that kind. `ci.yml`, `full.yml`,
   `release.yml`, this file and `tests/test_workflows.py` change only together, when the layout itself
   changes: a new kind is a new file, a new stanza, a new row above, a new name in that test and a rule in `scripts/select_checks.py`.

`tldrack lead merge` reads a pull request's checks: a called workflow's jobs are part of the caller's run and show among
its checks, and a job left out shows as skipped, which it counts as passed. `scripts/release.py` reads the run of the
workflow `full` on a commit, because a green `ci` run there says only that the last merge broke nothing it could reach.

## Names

- **Browser journeys** are `ui/tests/e2e/*.e2e.ts`, run together by `npm run test:e2e` and `journeys.yml`. The
  `ui` project's `test` script reads `tests/unit/*.test.ts`, and the edit hook and `npm test` run that
  script, so neither ever starts a browser. A journey file never ends in `.test.ts`.
- **Property tests** are `test_property_*.py` and `property-*.test.ts`, inside the normal suites, so the
  edit hook and the gate run them. In those runs the seed is fixed. `TLDRACK_PROPERTY_SEED=random` (the
  weekly run) draws one and prints it first; any other value is that seed, which is how a weekly failure is
  replayed.

## Numbers

- **A number that should only improve is a baseline** in `tests/<name>-baseline.json`, held by
  `scripts/ratchet.py`: a rise fails, `--tighten` banks a drop, `--record` writes a rise on purpose and the
  commit says why. No baseline is edited by hand.
- **Coverage is counted in missed lines, per source file**, the grain three runs showed stable
  (2026-12-03):
  - **Python** counts the package's source only (`coverage run --source=<package>`). Three runs of the
    bridge's suite gave every source file the same count. Without `--source`, pytest's temporary files
    enter the report under a new path each run, and a test file's own count moved with a retry's timing,
    so tests are never counted.
  - **Vue** uses Vitest with V8 and Vue Test Utils. The report checks every component in `ui/src`.
    Each exercised file has its own maximum missed lines. From `ui/`, run
    `npm run test:components -- --tighten` to bank gains. Only use `--record` to replace
    the limits after reviewing regressions. Removing a component test can drop a file to
    zero covered lines, which also fails if that file was previously exercised.
  - **Node** counts from each file's set of covered lines, which was identical over three runs. The raw
    lcov is not byte-stable (hit counts and anonymous function names move), so it is never compared or
    kept. Node's coverage reads `.ts` by line and does not count `.vue` files.

  The slack is zero: if two runs disagree, the grain is wrong, not the slack.
  - **The baseline is the gate's runner's, and a file that moves there is held out.** The three stable runs
    above were on a Mac; on the Linux runner a few files' counts move between runs of one tree (their tests
    reach a real tmux server, or race a timer). Each is held out of the judging by name with its reason and
    printed as not judged in every summary, and the baseline is recorded from a full run, never a laptop:
    owned by `scripts/covered.py` — see the note there.
- **Bytes** are the gzip bytes each page loads first, per page. A rise within 2% or 2 KiB of the baseline,
  whichever is larger, is not counted, so a small change to a page does not need a `--record`.
- **Context bytes** are the UTF-8 bytes of each text the rack puts into an agent's context (a guide, a skill,
  a hook's answer, a first prompt), per text. The same tree always gives the same bytes, so the slack is zero:
  a text one byte longer takes a `--record`, and its commit says what the agent gains for it. What is counted
  and how a built text is measured: owned by `scripts/context_budget.py` — see the note there.
- **Milliseconds** are the median of the run's repeats, compared only with a baseline of the same machine
  label. A rise within 20% is not counted.
- **The soak's counts**, what flat means and the warm-up: owned by `scripts/soak.py` — see the note there.
- **Raw reports go to the run summary** (`$GITHUB_STEP_SUMMARY`), and a weekly run's to its own directory in
  the rack's state directory: never the tree, and never `bench/results/`, which the evals page bundles
  whole.
- **A machine is a generic label**: `<os>-<arch>-<cores>c`, as in `linux-x86_64-8c` or `macos-arm64-10c`,
  from `platform.system()`, `platform.machine()` and `os.cpu_count()`. Never a host name. A run on a label
  the baseline lacks records it and compares nothing.

## Budgets

- **The gate's wall-clock.** On 2026-12-29, with the runner pool free: 2 min 32 s for a document,
  2 min 28 s for one plugin and 5 min 10 s for everything. `purity` is the floor of the first two. The ceiling is **10 minutes**, held per job by its `timeout-minutes`. The stanzas run side by side, so the gate takes as
  long as its slowest kind plus `ci-ok`. A kind whose job would break the ceiling becomes weekly: a report
  still holds `ci-ok` until it ends, so making it a report saves no time.
- **A job's tests: 4 minutes.** The `Test` step of every `python`, `newest` and `node` job, and the root's own tests in
  `purity`, run under `--budget 240` (`scripts/projects.py`): past it the job is red though every test passed, and the log names the job, its
  seconds and its slowest tests. The bridge's suite grew test by test until, on 2026-12-23, a pull request's job
  was cancelled at the ceiling: nothing had failed, a cancelled job keeps no log, and nobody had been told on the
  way there. 240 seconds leaves the job's setup and a runner half as fast again inside the ceiling. The step also
  carries `timeout-minutes: 7`, so a hang fails as that step, with its log, before the job is cancelled. The
  same run counts coverage, so no suite runs twice. **Installing is not testing**: it is a step of its own before the clock starts.
  On 2026-12-28 the lab's suite was red at 424 seconds and had finished in 70: the rest was `uv run` downloading torch and its
  CUDA libraries, which no test of the lab loads and CI no longer installs (`test-without`, owned by `scripts/projects.py`).
  A runner can be half as fast as the next one: on 2026-12-29 the bridge's same tests took 136 seconds in one job and 272 in
  another. So the budget needs that much room, and the bridge is split over two jobs (`test-jobs`), whose counts the `coverage`
  job adds up.
  **When it fails**, read the slowest tests first: a real sleep, a server stopped at its default poll, a sequence
  rebuilt per test. Only a suite that is long because it is large takes a higher `test-shards` (the project's
  `pyproject.toml`), which splits its tests over more processes of the same job, up to a runner's four cores, and past that a `test-jobs`, which adds a runner.
  Raising the number is neither.
- **A job's journeys: 4 minutes too.** `journeys.yml` runs them in six jobs, each a share of about the same
  measured time (`scripts/ci_journeys.py` owns how), and the step `The journeys' budget` fails a share past 240 seconds with what each of its journeys took. It is red
  while the kind is still a report. One job ran all 14 in 233 to 353 seconds of a 360-second limit on 2026-12-23, and
  a pull request that changed no journey was then stopped there. The longest single waits are the pages' own polls (up to
  15 seconds), which the journeys are there to see, so the shares run side by side instead. 240 leaves a share 2 minutes
  under the limit, which now only ends a hang.
  **When it fails**, read the slowest journey first: a wait longer than what it waits for, a reload that starts a
  poll over. When every journey with a rack page open is slower and the others are not, it is the page: on 2026-12-29
  the 3D view, drawn on a runner's CPU, had taken `session-switch.e2e.ts` from 30 seconds to 80 and two shares past 240, with
  every test passing. A journey's pages now open without it unless the journey asks: owned by `ui/tests/e2e/harness.ts` — see the
  note there. A journey can also end long before its process does: on 2026-12-30 a test in `session-switch.e2e.ts` gave up on a
  socket held for a minute, and the timer kept the process 52 seconds after the last test. Compare the last test's time in the
  log with the journey's. When one share is long and the others are not, the times they are dealt by are old: `weigh`
  writes newer ones. When all six are near 200, add a share to the `shard` list of `journeys.yml`: on 2027-01-01 six hold about
  175 each, and eight would hold 130. Raising the number is neither. The same tests can take half as long again on a slow runner.
- **Property tests may add 5 seconds** to a suite the edit hook runs, at the fixed seed. A property that
  needs more examples to mean something runs them in the weekly random run.

## Advisories

osv-scanner gates a pull request that changes a lockfile, and runs on `main` every night and every Monday. An advisory is
published against a version already in the tree, so a check that looks only when a lockfile changes would leave it there: the
night finds it, within a day of a merge, and Monday finds it while `main` stands still. It used to run on every pull request,
which then went red for something it did not touch. The way through is an entry in `osv-scanner.toml`: the advisory's id, a reason,
and an `ignoreUntil` date at most 30 days out. An expired entry fails again, so an ignore is a decision with
a date, never a silence.

## The planted break

Every check is proven red once before it is trusted. The pull request that adds or changes a check plants
the break, pastes the failing line or links the failing run, and removes the break before its last push; a
pull request never merges with its planted break in it. A kind file's header names its break on a line that
starts `# Planted break:`, so anyone can prove it red again. A break that would touch the live rack runs as
a scratch edit on a sealed rack and is never pushed.

## The sealed rack

Any test that starts a rack uses `scripts/dev_rack.py`, which owns the seal: its own ports (never 7681 or
7682), its own directories, its own tmux server, one shell profile. No test starts a bridge by hand or makes
a session on the default tmux server, where it would be a row on the operator's live rack.

A rack whose reviewer is a test double: `--tldrack "uv run --project bridge python scripts/review_double.py"`. What a test controls, and why no other bridge can do it: owned by
`scripts/review_double.py`. A journey takes one with `start_rack({ reviewer: 'double' })` and switches
`adversarial_review` or `lead_lessons` on itself: `reviews.e2e.ts`, `lead-review.e2e.ts` and `lessons.e2e.ts` do, and
`auto-reviews.e2e.ts` runs the automatic ones, from a session's `gh pr create` to the bug on FINDINGS. With
`lesson_draw` too, `POST /lead/spawn` starts a double of `claude` or `codex` and the bridge types it its brief, and a FIX on
the findings page starts one that reads `tldrack fix brief` (`fix-jobs.e2e.ts`, and `fixes.e2e.ts` for all of it, from the
reports to what is resolved, and `lesson-cards.e2e.ts`, one lesson from REFLECT to MARK FIXED, by keys and on a phone). The `gh` of such a rack is a double too, so no journey asks GitHub: it says of each pull request what
the journey named with `review_double.github`. The steps
of a playbook run are the same doubles, started by the bridge's own engine: each runs `tldrack playbook brief` by itself, and
the journey types its `ask` and `done` into its pane (`playbooks.e2e.ts`, `playbooks-learned.e2e.ts`, `playbooks-ask.e2e.ts` for a step that joins an open run, and
`accessibility.e2e.ts` for a board that runs). So is the session that REFLECT or MAKE A LESSON starts, which sends the answer the journey left
for it (`lessons.e2e.ts`, `problem-lesson.e2e.ts`). A double proves the transport and never what a model finds, nor whether a
lesson is any good. The invented cases and the
score to hold a real answer to: `scripts/review_cases.py`. Two scripts ask a real model, only with `--send`, and no test
runs either with a login: `scripts/review_trial.py`, now at its second round of at most two calls, and
`scripts/lesson_backtest.py`.

## The lesson backtest

`scripts/lesson_backtest.py` drafts lessons from old LEAD runs and checks them against the runs that came after. Its commands,
in order: `select`, `draft`, `check`, `page`, `score`, `import`. Each takes `--help`. What each one promises is owned by the script's
docstring. See the note there. `draft` and `check` send nothing without `--send`, and what they write is the text of real
runs: it stays under `<state>/lesson-backtest/` and never enters a tree, a commit or a pull request.

**Do not update the checkout between `select` and the last `check`.** After any change to `bridge/tldrack/lessons/` or to what
the check asks, `draft` and `check` refuse to send under that `--name`. What was drafted stays, and `page` and `score` still run.

**Only the operator runs `import --write`.** It is the one command of the script that writes to the rack's store: it puts there
the lessons that were kept on the page. Its time is after the choices are exported and the bridge has started once on code that
has the lessons' store. Without `--write` it changes nothing and says what it would import. An agent runs neither on a live store.

`bridge/tests/test_lesson_backtest.py` runs all of it on an invented store with a scripted client. It is in the bridge's
project because it needs the package and its test bench. The page's own script runs there under node, against
`bridge/tests/fixtures/lesson_page_harness.cjs`.

## The lesson comparison

Whether lessons help is decided by a rule that was written before any real result was read: which steps count, how many are
needed, and what may be said at each point. The docstring of `bridge/tldrack/lessons/compare.py` is that protocol and owns it.
See the note there. Do not change it because of a result you have seen.

`schemas/tests/fixtures/lesson-comparisons.json` holds what `GET /lessons/comparison` answers for each state, from invented racks.
`bridge/tests/test_lesson_routes.py` builds each rack and gets that reply over HTTP, and the page's tests draw it.

`bridge/tests/test_lesson_compare.py` holds the rule to its promises with fixed seeds. With no effect it claims one in about 5%
of 1,000 invented comparisons. With a planted effect of 20 points it finds one in about 80%. Each try runs the whole rule, the
number of steps included. A change to the arithmetic that leaves those two ranges is a wrong change: do not widen them. No test
reads a real store, and real figures never enter a commit or a pull request.

## Local verification

Install the pinned Node tools once from the checkout root with `npm ci --ignore-scripts`,
`npm ci --prefix schemas` and `npm ci --prefix ui`. Use Node 26 and uv as in CI.
Run `python3 scripts/verify.py --list` to inspect the commands without running them.

| Command | Scope |
|---|---|
| `python3 scripts/verify.py` | All local checks, including unit tests, types, coverage, install, browser journeys, packaging and size |
| `python3 scripts/verify.py --quick` | Purity, Ruff lint and layout, standard Oxlint |
| `python3 scripts/verify.py --lint` | All source checks plus the workflow audit |
| `python3 scripts/verify.py --source` | The lint job in CI. Ruff, both Oxlint passes, Vue ESLint, Prettier, duplication, repository scans, the context budget and hosts looked for inside a URL (`scripts/url_checks.py`) |
| `python3 scripts/verify.py --scans` | Gitleaks, Knip, documentation, Python, history and Deptry |
| `python3 scripts/verify.py --architecture` | Python imports, shared contracts, schema declarations and release contents |
| `python3 scripts/verify.py --maintenance` | Documentation drift, aging code, unused assets, tests, exceptions, suppressions, spelling and Markdown |
| `python3 scripts/verify.py --weekly` | Bounded mutation and repeat runs plus public tool version lookups |
| `python3 scripts/verify.py --deep` | Weekly probes, Android lint, mypy baseline health, component coverage and a sealed accessibility journey |
| `python3 scripts/verify.py --dupes` | Block, message and explanation duplicates only |
| `python3 scripts/verify.py --tests` | Unit tests. Add `--project ui`, `--project bridge` or `--project .` for one project or the root |
| `python3 scripts/verify.py --fix` | Write safe Ruff fixes and format Python and UI source, then run lint. Review the diff |

A worker's `tldrack lead ready` runs `--source` first, and the Python test files the branch changed
(`python3 scripts/project_reads.py --changed origin/main`), and is refused once for a commit that fails either
(`.claude/hooks/ready_gate.py` owns when and why).

Independent checks run two at a time. Use `--jobs 1` to serialize them and `--verbose` for successful output.
The summary sorts failures first. Use `--details` for each scanner location and symbol.
Knip counts files separately from exported values and types. The default diagnostics keep
the beginning and end of a long failure. Use `--verbose` for all lines. Tables use Rich when
available and a plain layout on minimal Python installations. A failed check sets the exit status even if later
checks pass. A check that reads what an earlier one made (the Android count, the sealed dev rack, the
archive comparison, the release install) is not run once that one fails: it shows as SKIPPED and names
the check it waited for, because it would fail on a missing file or pass on what an older run left behind.

The full run uses the local OS, requires an Android toolchain, Playwright Chromium, the
Quickstart tools and `osv-scanner` on PATH. A program that is not on PATH is named before its check
starts. The Android tests and lint find the SDK and JDK 21 themselves when the shell names neither: `ANDROID_HOME`
or `sdk.dir` in `android/local.properties` wins, then Android Studio's directory, then Homebrew's
command-line tools; on macOS the JDK comes from `java_home`. A worktree has no `local.properties`, so
without this a machine that builds from its main checkout fails there on the SDK alone.
The first install runs in a scratch copy of tracked files, under `/tmp` where there is one: the sealed
rack keeps its tmux socket below that root, and a socket path has a hard limit that macOS's own temp
directory already spends. Stage new source files first.
Coverage is read against the Linux runner's baseline (§ Numbers), so a Mac names the few files whose
count is the platform's and not the change's. The workflow audit uses online checks when a GitHub token is available.
CodeQL and the cross-platform matrix run in GitHub Actions. The long-running `scripts/weekly.py` checks and publishing are separate.

### Repository scans

Run `python3 scripts/verify.py --scans` from the root after the three npm installs above.
Use Python 3.14 and Gitleaks 8.30.1 on PATH. The same batch runs during source checks.
Existing purity, CodeQL and OSV checks remain separate.

| Check | What to review | Policy |
|---|---|---|
| Deptry | Each Python source project. The lab reads three local siblings through `lab/laya_lab/siblings.py`. Lockfile matches can identify indirect dependencies without importing them. | Missing imports fail. Unused, dev-only and indirect dependencies report |
| Gitleaks | Tracked working files, including test fixtures. Symlinks contribute their link text. No Git history or untracked files. | New hits and scanner errors fail |
| Markdown | Inline local links and images, plus Markdown heading fragments. Code examples and external URLs are skipped. | Missing paths fail, fragment guesses report |
| Knip | Unused files, exports, types, dependencies and import cycles in the UI and schemas | Report |
| Python | Private module functions with no static references anywhere in the tree, and I/O a loop repeats unchanged on every pass | Report |
| Git history | Frequently edited files and pairs often edited together | Context: shown as INFO, never counted as a finding |

Gitleaks prints rule, file and line only. Each reviewed fixture in `tests/gitleaks-baseline.json`
matches its path, rule and SHA-256 of the complete line once. Replacing the value or adding another
copy triggers review. Keep exceptions limited to verified synthetic data.

The two Knip configs declare the CLI and schema exporter launched by subprocesses.
The UI also loads Roboto through CSS and pairs a declaration file with the evals exporter.
Review candidates before deleting anything. Published exports, dynamic calls, plugins and CSS imports
can look unused. Run `python3 scripts/repository_scan.py --history --json` for all rows. The last two
numbers in a co-change row are shared commits and the smaller file count. A pair needs at least four
shared commits and half the smaller count. A hotspot needs ten edits. The scan considers up to 500
available non-merge commits and ignores changes touching over 15 files. Shallow clones have less evidence.
Both history tables describe the tree's past and nothing in the change at hand, so they never set the
exit status or the finding count: a row that is always yellow would hide the day a real one joins it.

Repeated I/O is a read, write, fetch or subprocess call inside a `for` over items that uses nothing the
loop binds, so every pass does the same work. One call per item is what such a loop is for and is not
reported, nor is a call under an `if` that tests the item. A `while`, and a `for` that binds no name,
are polls and retries: repeating the call is their point.
Exit 1 is advisory for this script and Knip. Incomplete scans fail and strict link violations exit 3.

The duplicate scanner uses weak mode with a minimum of six lines and 50 tokens. It looks for repeated
messages within files and similar explanations across files. Tests, dependencies and build output are
excluded. `npm run duplicates` reports locations. The verifier uses `--strict` so a finding fails the check.

### Reviewing maintenance findings

The ordinary source check runs actionlint with ShellCheck, scans the shell entry points
and enforces static package boundaries. Imports under functions or type-only branches
are excluded from startup cycles. The Laya checks compare selected enum values and
request fields across Python, TypeScript and Kotlin. Review a public API change in
the source and regenerate the declaration hashes with
`python3 scripts/architecture.py --record-api`. The release job compares both tarballs
with their allowed contents after packaging.

The result table distinguishes a failed check from advisory findings. REGRESSION and
IMPROVED compare a measured count to its recorded limit. SKIPPED means a prerequisite
was absent. A scanner crash or malformed report fails verification. Use `--details`
for locations and reasons.

- Maintenance reports TODOs at least 90 days old, files of at least 500 lines growing
  by 200 or more over the last 50 first-parent commits, asset names missing from source,
  switches with no consumer, stale settings, CLI examples and environment docs, duplicate
  tests, skip markers and expired exceptions. Git history, literal references and static
  analysis have limits. Confirm candidates before deleting anything.
- Typos and markdownlint inspect tracked files. RUF100 includes rules disabled by
  configuration. Retain useful reasons and bank reductions with
  `python3 scripts/quality.py suppressions --tighten`. Unused type ignores count
  against the normal mypy baseline.
- Mutation testing changes only a disposable copy of the baseline comparison function.
  The repeat probe compares individual outcomes across three executions of the verifier,
  repository scan and ratchet tests. These probes sample the suite.
- The version check sends public tool names to PyPI. A self-hosted Renovate instance
  can use `.github/renovate.json` to group command pins separately from Dependabot.
  Enabling that service is optional. Checksum-pinned release binaries still need review.
- Deep checks need the normal project installs, Chromium and the sealed rack prerequisites.
  Set `ANDROID_HOME` for Android lint. The full run uses the existing mypy gate and
  collects accessibility results from the browser journeys once. Axe stores only screen
  names, rule metadata and counts in `ui/output/accessibility.json`.
