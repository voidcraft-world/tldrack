# laya — Laya decisions on this machine

A tldrack plugin that runs [Laya](https://huggingface.co/convaiinnovations/laya)
(`convaiinnovations/laya`, Apache-2.0) locally and answers `/v1/systemone` decisions — typed
`noul` / `choice` / `score` questions with probabilities — over the bridge's loopback port. It also
keeps the decision ledger and serves the REVIEW deck and AGENT RACK › LAYA.

Laya is a ~420M encoder (ModernBERT-large plus a 2-layer decision head), not an LLM: it never
writes text, it scores answers. A warm decision is sub-second; `laya-lab latency` reads the real
figure off this machine's own ledger.

## First run

```bash
tldrack laya install     # the runtime venv, then the base model (about 800 MB), then serve it
tldrack laya status      # what is serving, and how far a first fine-tune is
```

Nothing is trained and nothing is configured: a first run serves the public base checkpoint, and
`/status` says so (`serving.base_only`). The same status counts the operator's own labels toward a
first fine-tune (`serving.first_fine_tune`: the REVIEW deck's AGREE / FLIP grades, 40 with 10 of each
class). Until then every verdict is the base model's, at the code's cut. Third-party licences:
`lab/NOTICE`.

## Routes (`/plugin/laya/…`)

Wire shapes: `schemas/src/decide.ts` (decide, ledger) and `schemas/src/laya-review.ts` (everything else).

| route | guard | what |
|---|---|---|
| `GET /status` | host | `state` (`not_installed` · `installing` · `stopped` · `starting` · `ready` · `failed`), served models, `model_ids`, device, last error, `thresholds` (swept cuts of the LOADED checkpoint), `question_versions` (per surface, the question version and token window of the LOADED checkpoint: `lab_files.py` `question_versions_view`), `serving` (`ready`, `base`, `base_only`, `fine_tunes`, `first_fine_tune`: `runtime.py` `_serving`) |
| `POST /decide` | host | a decide request (+ optional `ledger` tag, never forwarded) → Laya's answers + `decision_id`, `model_id`, `checkpoint` (a basename); `503 warming` / `not_installed`; `400 bad_request` names the field |
| `POST /react` | host | `{decision_id, action}` → `{ok, decision_id, action, duplicate}`; `409 unknown_decision`, `503 no_ledger` |
| `POST /landing` | host + native | where a rack verdict landed, `{decision_id, surface, class, held, running, trace}` → `{ok, decision_id, duplicate}`; `400 bad_request` names the field, `403 forbidden` for a browser or proxied caller, `409 unknown_decision`, `503 no_ledger` |
| `POST /start` · `/stop` · `/install` | policy | warm it / free its memory / install in the background: `uv sync --project runtime --locked`, then the base model (`install.py`) |
| `POST /restart` | policy | stop and start laya-serve, so a newly registered checkpoint loads |
| `GET /ops` | policy | AGENT RACK › LAYA in one body (`ops.py`); never 503s: missing params leave arrays empty and say why |
| `GET /training` | policy | the TRAINING page in one body (`training.py`): every snapshot of `?surface=` on disk, the rows a promotion gate scored each one and the served model on (a label and two probabilities a row: no id, no text), and the last retrain run that found nothing owed. Never 503s |
| `POST /lab` | policy + JSON | `{verb, surface}` → its lab job started now (`202`, `session`) or queued behind the running one (`202`, `queued: n`); `409 busy` only for that same verb running (below) |
| `GET /card` · `POST /card/publish` | policy (+ JSON) | the verifier card's preview, and `{digest}` → the reviewed card written into this checkout's `docs/` (`written`; `url` stays, empty: nothing is published anywhere) |
| `GET /review/queue` | policy | stats for every surface + up to `limit` (0–50) cards of one |
| `GET /review/item` | policy | one card by `surface` + `key` |
| `GET /review/recent` | policy | the newest `limit` (1–200, default 100) live verdicts of one surface, with the operator's answers; `after` (the last page's `summary.next`) starts strictly after that page's last row, and `offset` (0–100,000) skips that many more |
| `POST /review/example` | policy + JSON | set or remove a Great example star (`surface`, `key`, `great_example`); curation owned by `laya_bridge/review_log.py` |
| `POST /review/answer` · `/review/undo` | policy + JSON | the operator's AGREE / FLIP / SKIP (one press may grade a wave), and UNDO |
| `POST /review/retest` | policy + JSON | the operator's blind second look at a text they graded, `{surface, key, of, open, needs?}` → `{retest, stats}`; a `retest` row, never an answer; `409 retest_stale` · `already_retested` · `not_due`. Owner: `laya_bridge/review.py` `retest` |
| `POST /review/study` | policy + JSON | the operator's blind grade of a turn the study drew, `{surface, key, open, needs?}` (`open` null is a SKIP) → `{study, stats}`; a `study` row, never a label; `409 not_drawn` · `already_answered`. The cards come from `GET /review/queue?stratum=study` (`studies`). Every other route answers `409 study_held` for a drawn turn. A draw whose file is not the one the operator log recorded deals nothing and still holds its turns (`stats.study.faults`), until its file is back or `laya-lab study abandon` gives it up. Owner: `laya_bridge/study.py` |
| `POST /review/signoff` | policy + JSON | AGREE or FLIP of one proposed label of one invented case, `{surface, case_id, signal, proposed, answer}` → `{signoff, stats}`; `409 not_sampled` · `claim_changed` · `already_answered`. The same lane deals them (`signoffs`). A flip rejects its batch for good, undone or not, and a batch of fewer than 40 different texts is never dealt. Owner: `laya_bridge/signals.py` |
| `/review/rack` | in process only (`rack_grade(body, headers)`), never mounted | the agent rack's grade of one live verdict, `{decision_id, open}`, from the ⚠️'s own menu: an operator answer in stratum `rack`; `409 already_answered` keeps a standing OPEN or DONE answer, and a skip is replaced. The headers are those of the press, and pass the policy and JSON checks before a row is written. Owner: `laya_bridge/review.py` `rack`; who may call: `laya_bridge/plugin.py` |
| `watch_labels(listener)` | in process only, never mounted | the bridge subscribes once: every label write (`/review/answer`, `/review/undo`, a rack grade) hands it `[{surface, decision_id, open, needs}]`, what now stands per decision of each text it touched (`open` null: none stands), so the rack row drawing that decision's mark repaints. Owner: `laya_bridge/review.py` `label_changes`; the rack side: tldrack `open_work.py` § The operator's label |
| `study_holds(state_hashes)` | in process only, never mounted | which of these judged states are a turn an open blind study drew, under any key it goes by (`laya_bridge/turns.py`), so the rack's ⚠️ menu offers no grade there. Owner: `laya_bridge/study.py`; the rack side: tldrack `open_work.py` `study_held` |
| `judged_before(conversation, state_hash)` | in process only, never mounted | has the ledger already judged this agent-rack turn end (`true`/`false`, `null` when it cannot say): the rack asks before judging a turn end its bridge missed. Owner: `laya_bridge/ledger.py` `Ledger.judged`; why: tldrack `open_work.py` `ledger_judged` |

Anything else is `404 {error: "not found"}`.

## Guards

- Which entry sees headers, the two guards and the in-process pair: owned by `laya_bridge/plugin.py` — see the note there.
- The policy (the operator's origins, the bridge's own page, the dev server), and what counts as a native caller: owned by `laya_bridge/guard.py` — see the note there.
- The policy-route envelope (`error == message`): owned by `laya_bridge/envelope.py` — see the note there.

## The decision ledger

Files, modes, rotation, `KEEP_TEXT` and `RACK_SURFACES`: owned by `laya_bridge/ledger.py` — see the note there.
The landing record beside it (where each rack verdict landed, and why it is no tag field): owned by
`laya_bridge/landing.py` — see the note there.

## The REVIEW deck

The deck page (`/review.html`) reads `/review/*`. On `GET /review/recent`, use `todo=1` to
exclude answered texts before paging and `order=edge` to put verdicts nearest a decision
threshold first. Combine them to review unanswered borderline cases. Use `subject` and
`since` (epoch seconds) to narrow the list to a session.

Strata, cards and stats: owned by
`laya_bridge/review_data.py`; the operator's answer log: owned by `laya_bridge/review_log.py` — see
the notes there.

## Kev beside Laya

A silent second vote: while the operator has it switched on, the decision study's frozen
`kev-0.8b-tuned` also answers each agent turn that finishes, and the turns where its ✅ differs from Laya's are listed to
grade. Off by default. Laya keeps every mark, cut, label and answer. What it compares, what counts, the sample and the
score: owned by `laya_bridge/kev_votes.py` — see the note there. Wire shapes: `schemas/src/laya-review.ts` § Kev beside Laya.

| route | guard | what |
|---|---|---|
| `GET /kev` | policy | `{status: {state, why, memory_bytes}, ungraded}`. `state`: `unavailable` (no lab environment, finalist or checkpoint: a page shows no switch and no list) · `off` · `starting` · `on` · `asleep` (unloaded after no turns) · `paused` (a lab job has the gpu) · `short_of_memory` · `failed`. `ungraded`: the differing turns in the list with no answer, always the number `GET /review/kev` lists; counted without building the deck, a few milliseconds also right after a turn (`laya_bridge/kev_count.py`). It starts nothing |
| `POST /kev` | policy + JSON | `{on: true}` or `{on: false}` → the body of `GET /kev`. Off answers once Kev's memory is free. `409 unavailable` for on where it cannot run, `409 settings_unreadable` when `lab-settings.json` does not read; neither changes anything. `503 settings_unwritable`: likewise. `503 still_running`: it is switched off, and a process of Kev's did not end; off again tries once more |
| `GET /review/kev` | policy | `{rows, total, score, sources}`, up to `limit` (1–200, default 100): unanswered turns first, newest first, with a sample of the turns where both agree, then the answered ones. A row is a `/review/recent` row with `laya_checked` and `kev` |

**A grade takes the existing route**: `POST /review/answer` with the row's `key` and `reference_open`, taken back by
`POST /review/undo`. There is no other way to grade here, so it is an operator label like any card's.

A turn that a blind study holds, open or abandoned, is in no list, no count and no score. A turn whose text has aged out
of the ledger leaves the list and stays in the score.

**The pair row**, one line of `<data>/laya/shadow/kev-live.jsonl` per turn (`lab_files.kev_live_row`; at most 8 MB, oldest
rows go first). Ids, names and numbers only; the text stays in the ledger:

| field | what |
|---|---|
| `v` | 1 |
| `decision_id`, `key`, `at` | the ledger's decision, the turn's text key, when it ended |
| `question_version` | the question version Laya was asked at |
| `served_model`, `served_checkpoint`, `served_p`, `served_done_threshold` | Laya's answer and its ✅ cut, as served that moment (cut `null`: served with none, so no ✅) |
| `finalist`, `fingerprint`, `p`, `cut` | the frozen Kev, its answer and its ✅ cut |
| `scored_at`, `ms` | when Kev answered, and how long it took in milliseconds |

**The setting** is `kev_live` in `<data>/laya/lab-settings.json`, `true` or `false`; absent or unreadable is off. That file
has other keys, and one writer that keeps them: `laya_bridge/lab_settings.py`.

**The reader** is `laya-lab kev live`, which only this plugin starts. It writes the pair rows and says what it is doing in
`shadow/kev-live-status.json` (`lab_files.kev_live_status`); what it prints goes to `shadow/kev-live.log`, emptied at each
start. A setting left on starts it again with the bridge, and the bridge ends it when it closes. A crashed reader is
started again after 5, 30 and 120 seconds, and then not any more: `failed` says why until it is switched on again. How it
is started, ended and restarted: owned by `laya_bridge/kev_live.py` — see the note there.

## Lab jobs

Each lab verb (`challenger-sweep`, `sweep`, `sweep-reset`, `score`, `promote`, `golden`, `compare`, `retrain`) runs one fixed
`laya-lab` command in tmux session `laya-<verb>`. One lab job runs at a time; a press while one runs waits in
`<data>/laya/lab-queue.json` and the job row reads `queued` with its place. The drain thread in `plugin.py`
(`LabDrain`) starts the next one when the running job ends, with nobody watching, and a queue survives a bridge
restart. `train` and `label-open-work` are never lab verbs; `retrain` is the gated retrain, started off schedule, and
ends in a @challenger or in nothing. The argv table, the two spawners, the queue, the pane
marks and that guard: owned by `laya_bridge/lab_jobs.py` — see the note there.

## Settings

The operator's `settings.json` (the config directory), under `plugins.laya` (plugins/README.md § What the context carries). Every key is
optional, and the default is the safe one.

| Key | Default | Set |
|---|---|---|
| `evals_dir` | lab jobs start in tmux by themselves | an absolute directory holding an eval runner (`evals/cli.py`, `registry/`): each lab job is started through it, so it is also a run in that runner's ledger (`lab_jobs.py`) |
| `card_repo` | `voidcraft-world/tldrack` | the `owner/name` a verifier card's pull request goes to; a fork's operator names their own fork. laya-lab reads the same key from this file (`card_files.configured_repo`), and a card written for another repository is refused as stale |

Browser origins are the bridge's own setting (`allowed_origins`), not this plugin's: `guard.py` reads them from the
context.

## Where the data is

`<data>/laya/` (`paths.laya_dir` owns the order: `paths.json` `stores.laya`, `$TLDRACK_DATA_DIR/laya`, the
default `~/.local/share/tldrack/laya`). The plugin creates it at mount; laya-lab, from its own venv, resolves the same
folder.

## Pure modules

`rows`, `agreement`, `files`, `paths`, `wire`, `ledger`, `landing`, `envelope`, `review_surfaces`,
`review_log`, `turns`, `study`, `signals`, `label_budget`, `review_data`, `review`, `lab_files`, `lab_settings`, `kev_votes`, `kev_live`, `kev_count`, `lab_jobs`, `ops`, `challenger`, `card_files`,
`install`, `env_names`, `model_env` and `training` import ONLY the stdlib and each other:
laya-lab imports them from its own venv, which has no bridge SDK. So the shared rules — the state
key, κ, the operator-log fold, the label rules, the operator-label budget, every laya-lab file format — have one owner here,
and laya-lab never forks them. Only `guard`, `runtime` and `plugin` import `voidcraft_world_bridge`;
`ops.ops_state` takes the runtime's facts as arguments. Enforced by `tests/test_purity.py` and
`lab/tests/test_bridge_imports.py`.

## How it runs

- **Its own venv** (`runtime/`, `laya[serve]==0.4.19`): plugins are stdlib-only, so this one only
  spawns `laya-serve` and speaks HTTP to it.
- **Loopback + a per-spawn key**: `LAYA_HOST=127.0.0.1` (laya-serve defaults to 0.0.0.0), and the
  bearer key never leaves the plugin. Everything else reaches Laya through the bridge's guards.
- **No Hub kernels**: every process that loads a model runs with `USE_HUB_KERNELS=NO`, whatever the shell exports
  (`laya_bridge/model_env.py` owns the why).
- **English checkpoint only** at start (`LAYA_MODELS=english`); stops itself after 15 idle minutes.
- **Fine-tunes**: each surface's @champion in `<data>/laya/models.json` (written by laya-lab, `lab/`)
  is served by name — a caller pins one with `"model": "tldrack-paste"` (a legacy `voidcraft-` name, from before step 6.8, reads as the same model for one release: `served_name` in `paths.py`). A @challenger is never loaded:
  laya-lab's nightly pack scores it in shadow (`shadow/<surface>.jsonl`, read through `lab_files.read_shadow`). The decision study's finalists have a
  file of their own there, `shadow/decisions.jsonl`, which nothing in this plugin opens; Kev beside Laya has another (above).
- **File modes**: at mount the plugin tightens the operator's files under `laya/` to 0600 and their
  folders to 0700 (`files.tighten_params`), and logs each path it changed.

The why behind each of these is owned by `laya_bridge/runtime.py` and `laya_bridge/paths.py`.

## Enable

`plugins/laya` is in the bridge's default plugin list (plugins/README.md). On a bridge that lists its plugins by
hand, add the directory, restart the bridge, then run `tldrack laya install` (or `POST /install`).
