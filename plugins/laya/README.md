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

## The votes beside Laya

Two silent extra votes on each agent turn that finishes, each behind its own switch, both off by default: **Kev**, the
decision study's frozen `kev-0.8b-tuned` on this machine, and **Opus 5.6** (`claude-opus-5-6`), on the operator's Claude
subscription. The turns where the three disagree are listed to grade. Laya keeps every mark, cut, label and answer, and a vote
is never a training label. What is compared, what counts, the order, the sample and the score: owned by
`laya_bridge/votes.py`; what is Kev's alone: `laya_bridge/kev_votes.py` — see the notes there. Wire shapes:
`schemas/src/laya-review.ts` § The votes beside Laya.

**Opus says ✅ under p 0.5.** That is the plain midpoint and no tuned cut, so its line in the score is not what a tuned Opus
would reach. Kev's cut is the one it was tested at.

| route | guard | what |
|---|---|---|
| `GET /votes` | policy | `{voters: {kev, opus}, ungraded}`: both statuses (below), and how many differing turns in the list have no answer, `null` when a votes file does not read. Always the number `GET /review/votes` lists; counted without building the deck, a few milliseconds also right after a turn or a vote (`laya_bridge/vote_count.py`). It starts nothing and makes no call |
| `POST /votes` | policy + JSON | `{voter: "kev" or "opus", on: true or false}` → the body of `GET /votes`. One press, one switch: the other voter's is never touched (`laya_bridge/voters.py`). Refusals as `POST /kev` has them. Opus on also needs the operator's own press, `403 not_operator` without it: the page sends the decision secret (`bridge/tldrack/decision_secret.py`) |
| `GET /review/votes` | policy | `{rows, total, score, sources}`, up to `limit` (1–200, default 100), in the order below. A votes file that does not read is named in `sources` (`kev_live`, `opus_votes`): the score is `null` then, and the other voter's turns are still listed |
| `GET /kev`, `POST /kev`, `GET /review/kev` | the same | the same list, count and switch with Kev as the only other voter, for a page from before the three above (next table) |

The routes for an older page:

| route | what |
|---|---|
| `GET /kev` | `{status: {state, why, memory_bytes}, ungraded}`. `state`: `unavailable` (no lab environment, finalist or checkpoint: a page shows no switch and no list) · `off` · `starting` · `on` · `asleep` (unloaded after no turns) · `paused` (a lab job has the gpu) · `short_of_memory` · `failed`. A reader that waits for batches is told in these words: `voting` is `on`, `waiting_for_batch` is `asleep`, `waiting_for_mac` is `paused`. `ungraded`: always the number `GET /review/kev` lists; counted without building the deck, a few milliseconds also right after a turn (`laya_bridge/vote_count.py`). It starts nothing |
| `POST /kev` | `{on: true}` or `{on: false}` → the body of `GET /kev`. Off answers once Kev's memory is free. `409 unavailable` for on where it cannot run, `409 settings_unreadable` when `lab-settings.json` does not read; neither changes anything. `503 settings_unwritable`: likewise. `503 still_running`: it is switched off, and a process of Kev's did not end; off again tries once more |
| `GET /review/kev` | `{rows, total, score, sources}`, up to `limit` (1–200, default 100): unanswered turns first, newest first, with a sample of the turns where both agree, then the answered ones. A row is a `/review/recent` row with `laya_checked` and `kev` |

**A voter's status**: `state`, `why` (one plain sentence or null), `since` (when it was switched on), `waiting` (finished turns
it has not answered), `dropped` (turns it gave up: their text aged out, or Opus was asked about them twice in vain) and
`last_vote_at`. Kev adds `memory_bytes`; Opus adds `calls_today` and `votes_today`, of this machine's local day.

| `state` | who | what |
|---|---|---|
| `unavailable` | both | it cannot run on this machine: a page shows nothing of it |
| `off` | both | its switch is off: nothing runs, and nothing is sent |
| `waiting_for_batch` | both | it saves turns up until a batch is worth it |
| `waiting_for_mac` | Kev | a batch is ready, and the Mac has no room for it now |
| `waiting_for_plan` | Opus | a batch is ready, and the Claude plan has no room for it now |
| `voting` | both | it answers a batch, loading Kev included |
| `failed` | both | it stopped, `why` says the reason, and the switch starts it again |

**A row of the list** is a `/review/recent` row with `laya_checked`, `kev` and `opus` (each `null` or its p, cut, ✅ and
time), `waiting` and `group`. A voter that is `null` and named in `waiting` has not answered yet; `null` and not named, it was
not asked, because it was off when the turn finished or is off now. Neither counts as agreeing. `group` is also the order of the ungraded
turns: `missed` first (Laya said ✅ and Opus did not, whatever Kev said or has not said yet), then `differ` and `agreed` (the
sample of turns where all that answered agree) together. Graded turns come last. Each part is newest first.

**The score** has three lines, `kev` (Laya and Kev), `opus` (Laya and Opus) and `all` (all three). Each counts only turns that
every voter in it answered, so with one voter on, its own line still counts.

**A grade takes the existing route**: `POST /review/answer` with the row's `key` and `reference_open`, and `via: "votes"`,
taken back by `POST /review/undo`. It is an operator label like any card's, and its row in the answer log keeps the `via`,
because these turns were picked for being hard: a reader that wants a fair sample can leave them out. A grade given through an
older page, or before the key, has none (`laya_bridge/review_log.py`: VIA).

A turn that a blind study holds, open or abandoned, is in no list, no count and no score. A turn whose text has aged out
of the ledger leaves the list and stays in the score.

**The vote rows**, one line per turn in `<data>/laya/shadow/kev-live.jsonl` (`lab_files.kev_live_row`) and
`<data>/laya/shadow/opus-votes.jsonl` (`lab_files.opus_vote_row`), at most 8 MB each, oldest rows go first
(`lab_files.add_votes`). Ids, names and numbers only; the text stays in the ledger. The bench's own Claude votes are another
file, `data/<stem>-votes.jsonl`.

| field | in | what |
|---|---|---|
| `v` | both | 1 |
| `decision_id`, `key`, `at` | both | the ledger's decision, the turn's text key, when it ended |
| `question_version` | both | the question version Laya was asked at |
| `served_model`, `served_checkpoint`, `served_p`, `served_done_threshold` | both | Laya's answer and its ✅ cut, as served that moment (cut `null`: served with none, so no ✅) |
| `finalist`, `fingerprint`, `cut` | Kev | the frozen Kev and its ✅ cut |
| `model`, `prompt` | Opus | the model that answered, by its full id, and the digest of the prompt it was asked with |
| `p` | both | the voter's answer |
| `scored_at`, `ms` | both | when it answered, and how long it took in milliseconds (Opus: the turn's share of its call) |

**The settings** are `kev_live` and `opus_votes` in `<data>/laya/lab-settings.json`, `true` or `false`; absent or unreadable is
off. `kev_live_since` and `opus_votes_since` say when each was switched on: a voter answers only turns that finished since
then, and off and on again starts afresh. The bridge lists both switches as `laya.votes.kev` and `laya.votes.opus`
(`tldrack settings`), where an agent may ask for one and only the operator's press applies it. That file has other keys, and one writer that keeps them:
`laya_bridge/lab_settings.py`.

**What each is doing** is in `shadow/kev-live-status.json` and `shadow/opus-votes-status.json` (`lab_files.voter_status`), the
status above with the `pid` of the process that said it.

**Kev's reader** is `laya-lab kev live`, which only this plugin starts; what it prints goes to `shadow/kev-live.log`, emptied
at each start. A setting left on starts it again with the bridge, and the bridge ends it when it closes. A crashed reader is
started again after 5, 30 and 120 seconds, and then not any more: `failed` says why until it is switched on again. How it
is started, ended and restarted: owned by `laya_bridge/kev_live.py` — see the note there.

**Opus's voter** (`laya_bridge/opus_votes.py`) is one thread of this plugin, there only while its switch is on. It saves
finished turns up and asks about 25 at once, or fewer when the oldest has waited 2 hours: one call at a time, at most 60 a
day, counted across restarts. A turn that waited 7 days is dropped.

- **What leaves this Mac**: the closing message of each turn as Laya read it, Codex turns included, and Laya's question. It
  goes to Anthropic only. The rack's own pass for credentials goes over it first, and where a long message was cut, a long
  word at the cut is left out, since it can be half of one. Never the request, a note, a grade, an id,
  a path or a session name, and never a turn that a blind study holds. A turn written for another agent, such as a LEAD's
  worker answering its lead, is not sent either, since the deck has no card for it. It counts neither as `waiting` nor as `dropped`.
- **What pays**: a Claude login that bills the subscription, and nothing else. It waits while the account is at 70% of its 5
  hours or 80% of its week, so your own work comes first. When nobody has read the plan in the last hour, it makes one call
  an hour. At a limit it waits for the reset.
- **The call** has no tool, no project file, no hook and no session on the rack. Off ends one that is running and keeps
  nothing of its answer.
- **When it goes wrong** it tries again after 5 minutes, 30 minutes and 2 hours. Then it is `failed` until you press the
  switch. An answer from another model, or a call that was not on the subscription, is `failed` at once.

The plugin asks through the bridge (`context.subscription_calls`): owned by `bridge/tldrack/subscription_calls.py` — see the
note there. On a bridge without it, Opus is `unavailable`.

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
`review_log`, `turns`, `study`, `signals`, `label_budget`, `review_data`, `review`, `lab_files`, `lab_settings`, `votes`, `voters`, `claude_votes`, `live_turns`, `opus_votes`, `kev_votes`, `kev_live`, `vote_count`, `lab_jobs`, `ops`, `challenger`, `card_files`,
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
  file of their own there, `shadow/decisions.jsonl`, which nothing in this plugin opens; the votes beside Laya have two more (above).
- **File modes**: at mount the plugin tightens the operator's files under `laya/` to 0600 and their
  folders to 0700 (`files.tighten_params`), and logs each path it changed.

The why behind each of these is owned by `laya_bridge/runtime.py` and `laya_bridge/paths.py`.

## Enable

`plugins/laya` is in the bridge's default plugin list (plugins/README.md). On a bridge that lists its plugins by
hand, add the directory, restart the bridge, then run `tldrack laya install` (or `POST /install`).
