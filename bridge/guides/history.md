# Playbooks, project map and ledger

## Playbooks

A procedure the operator repeats, as steps on a board, and its runs (wire: `schemas/src/playbooks.ts`; package map: `tldrack/playbooks/__init__.py`). Off by default (`features.py` `playbooks`): off, every route is a 503 `off` that names the feature, no step starts, and an open run waits. `GET /playbooks` is the list with every open run and the saved launch directories; `?id=`, `?run=`, `?runs=` and `?draft=` answer one playbook, one run, its past runs and one draft. `POST /playbooks/action` is the operator's every press, behind the decision secret. Owned by `tldrack/playbooks/routes.py` — see the note there.

- **Only the operator's RUN starts a playbook run, and only the engine starts its steps**: no timer, no CLI verb, no session's door. STOP starts no more steps and closes no session. CLOSE SESSIONS closes only idle ones. A `done` step's session closes by itself (switch `playbook_close`), nothing else without a press. Owned by `tldrack/playbooks/engine.py` — see the note there.
- **DELETE removes a playbook whole**, with its versions, runs and drafts; archive only hides it. Owned by `tldrack/playbooks/store.py` — see the note there.
- **A step's agent** has `tldrack playbook brief`, `sub`, `caveat`, `ask` and `done`, over `POST /playbook/step {verb}`: its pane says which step it is, never the request. Owned by `tldrack/playbooks/step_routes.py` — see the note there; the brief's words: `playbooks/brief.py`.
- **A draft** is a playbook that any session proposes (`tldrack playbook guide`, `check`, `show`, `propose`; `POST /playbook/draft`). It is stored apart and never runs: only the operator's `accept` makes it a playbook or a version of one. Owned by `tldrack/playbooks/store.py` — see the note there.
- **DESCRIBE IT** (`describe`) starts one session in a saved directory that asks, writes and proposes a draft. Owned by `tldrack/playbooks/ask.py` — see the note there. The list's `writers` are those sessions (`playbooks/writers.py`). With a playbook's id it is ASK, and its session stays listed while it lives.
- **JOIN** (`join`) adds the new steps of a draft to the open run of its playbook, once, and with `save` accepts the draft too. Nothing else changes what a run was asked.
- **A loop** repeats its steps on `done --again`, so a settled step can wait again. It and JOIN: owned by `tldrack/playbooks/store.py` — see the note there.
- **`GET /playbooks/skills?directory=`**: the skills a session there would have. RUN names those that are `missing`. Owned by `tldrack/playbooks/skills.py` — see the note there.
- **A step's question** (`needs: asks` with its `line`) comes from `/hook`, for a Claude dialog, or from `ask`. It is in memory only, and the answer is given in the session, never on the board. Owned by `tldrack/playbooks/questions.py` — see the note there.
- **RUN approves what the steps say.** That is an instruction to their agents, not a lock: never write that the rack enforces it.
- **A run only ever adds lines to a step's `caveats` and `usual`**, by KEEP or, with `learn: auto`, once it is `done`: never widen
  that. Owned by `tldrack/playbooks/learned.py` — see the note there.
- **A run's text stays on these routes**: never in a log, push, snapshot, event or hook reply. Its two titles alone are on the step's own row (`playbook`), and the playbook's title with a count of steps on the row of every session that works for it (`playbook_group`): `engine.py` `on_rows`.

## The project map

What one project's LEAD runs led to, who decided what, and what is open (wire: `schemas/src/project-map.ts`; package map: `tldrack/project_map/__init__.py`). Off by default (`features.py` `project_map`), then per enrolled repository. `POST /map {op, …}` takes every op, reads too. `GET /map` lists the projects that are on. The order of the refusals, and a new part's line: owned by `tldrack/project_map/routes.py` — see the note there.

- **A run is read only when somebody opens it**: no timer, hook, snapshot, event or end of a run may ask the map anything. Owned by `tldrack/project_map/reads.py` — see the note there.
- **A session reads the one project it works in**, and hears `unknown_project` of any other. Owned by `tldrack/project_map/access.py` — see the note there.
- **A worker's or LEAD's reply is the same bytes with a lesson and without it**: findings, reviews and lessons are never stored here, only ops of the operator's read them. Owned by `tldrack/project_map/visibility.py`.
- **Only the operator settles an idea (`ideas.py`), moves a feature (`features.py`) or reads or changes a goal (`goals.py`).**
- **Only the operator sees, approves or declines a follow-up's text, and approving starts nothing**: owned by `proposals.py`.
- **An approved text reaches its plan step only by `tldrack plan note --handoff`, once**: owned by `handoff.py`.
- **Only a result the operator read answers an approved text's question; a note, draft, run or merge never does**: owned by `followup.py`.
- **Text of the map stays on this route**: never in a log, push, snapshot, event, hook reply or refusal.
- **Only the operator erases a text, after a preview, and it is the one edit of an event**: what goes and what stays is owned by `erase.py`, how the words are known again by `erased.py`, the write and the file by `store.py` (`erase_text`). Whatever answers with words of another store covers them first: `MapStore.cover_of`.
- **A card is what a turn says came of its own work** (`tldrack turn result`): whose it is and which turn is proved, never asked. Owned by `tldrack/project_map/card_routes.py` — see the note there.
- **Opening a card settles it; its turn's words are the operator's alone**: owned by `card_links.py`.
- **Worth reading is neither done nor seen, and only a press takes a day's slot**: owned by `digest.py`.
- **Nothing but a trial's own comparison reads what it collects**, and replies need a second consent: `metrics.py`, `reply_sample.py`.
- **No lead or worker is told a step's side in the brief comparison**: owned by `assignment.py`.

Tests: `tests/test_map_*.py`, `tests/test_turn_result.py`.

## Agent ops and the session ledger

- **Attention metrics** (`rack_metrics.py`): a local SQLite file, `GET /rack-metrics`, `POST /rack-metrics/event|settings`. The bridge writes its own attention signals there through `SignalQueue`, so no hook waits on SQLite.
- **Costs** (`session_costs.py`): `POST /usage` also books each conversation's cost per day; `GET /costs` rolls it up per session, mission and fixer against `TLDRACK_FIX_CAP_USD`.
- **Rack stats** (`rack_stats.py`, `rack_load.py`): the bridge's OWN model calls, CPU and memory, behind `GET /stats`. A new headless call names its `feature` there.
- **Error fixers** (`error_fix.py`): `POST /errors/fix` takes one reported error row, writes a brief that fences the row as data, and starts a fixer through the `worktree` plugin; 429 past the budget.
- **Decisions** (`decisions.py`): `PostToolUse` is relayed for `AskUserQuestion` ONLY (`CLAUDE_MATCHED_HOOKS`), so each answer is recorded in the `decisions` store. `GET /decisions`, `POST /decisions/import`, `tldrack decisions import|status`. The import reads only the globs in settings `decision_docs`.
- **Session ledger** (`tldrack/ledger/`; why: its `__init__.py`): every agent conversation on this machine, kept past the CLI's own transcript cleanup. The bridge runs `ingest` on a timer in a `nice`d child (`ledger/scheduler.py`). It writes the `ledger` store only; it reads transcripts and rollouts and never changes their writers' retention.
  - `GET /ledger/status`, `POST /ledger/ingest`; `GET /ledger/search`, `/ledger/conversation`, `/ledger/threads` serve indexed text with no-store responses behind the expensive-route guard (`ledger/reader.py`; `tests/test_history_reader.py`). A search is a literal substring; the full-text index only narrows what it runs over (`fts_phrase`).
  - `GET /ledger/rack-search?q=…&s=<session>…` is the rack search box's chat half: which live sessions said every term (`ledger/rack_search.py`; the grammar: `ledger/search_terms.py`).
  - Each ingest links every `laya` verdict to the turn it judged (`ledger/laya_links.py`).
  - `tldrack ledger rack-calls` measures how much of each cohort's context (LEAD, worker, plain) is rack call output: the baseline a script runner is judged against. Counts, bytes and verbs only. The protocol: owned by `ledger/rack_calls.py` — see the note there.
  - `tldrack ledger trial-arms` is the ended runner trial, arm by arm, on that protocol: rack calls, returned bytes, turns, cost and runner use, with missing measurements and pre-trial conversations counted as such. The arms come from the side source `trial-arms`, the costs from `session-costs`, one row per conversation copied from `session_costs.py` at every ingest and kept after that store forgets it (`ledger/side_ledgers.py`). Owned by `ledger/trial_arms.py` — see the note there.
  - **Who a judged turn was for**, the operator or another agent (a LEAD's worker answering its lead), is one rule over those links: owned by `ledger/addressee.py` — see the note there. The `laya` plugin reads it through the context's `turn_addressees` and leaves the agents' turns off the REVIEW deck.
- `record_transition` and the notifier's sends also append to an activity log (`activity_log.py`, pointers only), so dwell time outlives the ring buffer.
