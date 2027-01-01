# laya-lab — fine-tune Laya for the rack's decision surfaces

The base Laya checkpoint is near chance on typed decisions zero-shot and over-confident out of the
box (its own model card says so). This turns the operator's own labels into a fine-tuned, calibrated
checkpoint per surface, and only lets one reach a caller when it measurably beat the model served.

```bash
cd lab && uv sync                           # torch + laya 0.4.19 (pinned, same as the bridge runtime)

# Coordinator: run a DEEP audit that Claude ranks, then accumulate its labels
uv run laya-lab export-coordinator && uv run laya-lab train coordinator

uv run laya-lab status                      # what AGENT RACK › LAYA shows, in the terminal (no torch)
uv run laya-lab models                      # registered fine-tunes, their held-out numbers, swept cuts
uv run laya-lab golden agent-open-work      # score the SERVED model on the golden cases
uv run laya-lab golden agent-open-work --all-checkpoints   # the base + every fine-tune on disk, one table
uv run laya-lab settle agent-open-work      # a signed-off batch loses `provisional` (dry run without --apply)
uv run laya-lab golden agent-turn-intent    # the intent question on its public suite (base model)
uv run laya-lab golden agent-open-work-matched   # the open-work question on closings as long as real ones
uv run laya-lab golden agent-turn-signals   # the suite with 13 labels a case, counted per signal (asks no model)
uv run laya-lab intent-bench                # the intent question against the `?` rule, on the suite and the
                                            # operator's READ / DONE grades: whether 📖 may go live (intent.py)
uv run laya-lab unregister coordinator      # back to the base checkpoint (and the code's cut)
uv run laya-lab compare agent-open-work --voter laya:served --voter other=http://127.0.0.1:8010
                                            # voters side by side: any loopback /v1/systemone server beside Laya,
                                            # plus their mean and their out-of-fold stack (compare.py)
uv run laya-lab gate agent-open-work        # the promotion gate train runs: the newest unserved checkpoint vs
                                            # the served model, paired (gate.py); --prospective after a registration;
                                            # --fixture PATH also writes its evidence trimmed to numbers
uv run laya-lab study draw --n 200 --dry-run   # the blind study: how many live turns it could draw from
uv run laya-lab study draw --n 200          # draws them at random, once, for the operator to grade blind (study_draw.py)
uv run laya-lab study status               # the blind grades given, and every batch: accepted, rejected or pending
uv run laya-lab study abandon main         # gives a draw up whose file is lost; asks for the name, its turns stay held
uv run laya-lab study shadow on             # the nightly pack also asks the study's frozen finalists; off by default
uv run laya-lab study shadow-report         # each finalist against served Laya on the live turns graded since (decision_shadow.py)
uv run laya-lab study final score --sha256 <digest>   # the finalists' one final test: ask them about the drawn turns (study_final.py)
uv run laya-lab study final judge --sha256 <digest>   # then read the blind grades and print the test, once
uv run laya-lab teacher-kappa               # gpt-oss:20b as a local teacher: κ vs Sonnet and the operator
uv run laya-lab kev                         # Kev-0.8B from its pinned checkout: start, one invented case, stop
uv run laya-lab kev live                    # what the rack's plugin starts: the frozen Kev answers finished turns in batches
uv run laya-lab kev-train --size 0.8b --arm same-rows --dry-run   # Kev fine-tuned on this Mac: count its rows first
uv run laya-lab bench --dry-run             # the plan: which voters can answer here, on which sets, how many rows
uv run laya-lab bench                       # every available voter on the public golden set (and the private
                                            # held-out split when the store has one) → bench/results/<date>.json:
                                            # aggregates only, AUC with a bootstrap 95% interval (bench.py)
uv run laya-lab bench --panel served --panel base   # also the panel voter: many questions of each turn, one fitted
                                            # line over the answers (panel.py); `served` or `base` answers the new ones
uv run laya-lab bench --panel served/3q     # also three questions and no line: the most confident answers
                                            # (`served/3q-mean`: their equal-weight mean)
uv run laya-lab question-challenger agent_open_work --version 3   # the served rows refitted at another question
                                            # version, never registered; `bench --challenger` scores it (question.py)
uv run laya-lab card                        # preview the verifier card; `--publish --digest D` writes the reviewed
                                            # one into docs/ (VERIFIER.md, REPRODUCE.md, MODEL_CARD.md) (card.py)
```

Everything laya-lab writes of the operator's is under `<data>/laya/` (`~/.local/share/tldrack/laya` unless mapped;
the plugin's `laya_bridge/paths.py` owns the order), never in this checkout. Beside that store it READS the machine's
agent transcripts (`export-open-work`) and the bridge's session ledger, opened read-only for the request and the
closing of each turn a verdict linked (`open_work_data.ledger_turns`; `TLDRACK_LEDGER_DIR` moves it, as for the
bridge). What it downloads, loads or calls, and under which licence: `NOTICE`.

## The open-work review loop (`agent_open_work`)

The REVIEW deck (`/review.html`, AGENT RACK › LAYA › REVIEW ↗) records the operator's answers; these
commands turn them into a better cut, a private yardstick and cleaner training rows. The bridge
starts all four from AGENT RACK › LAYA, one at a time, the rest queued (`plugins/laya/laya_bridge/lab_jobs.py`
owns how), so their names and exit codes are a contract. `golden` and `compare` start the same way;
`laya-lab verdict` prints the verdict of the report a scheduled run wrote. `train` is never a button: it
registers what passes its gate (as @challenger by default).

**The blind study** (`laya-lab study draw`) picks live turns by hash alone and writes them to
`<data>/laya/study/draw-<id>.json`, with a record of the draw in the operator log. The deck's BLIND STUDY choice deals
them with their text and nothing any model said, and no label, fit, sweep or promotion reads one under any key the turn
goes by. It stays so once every turn is graded: closing a study is a decision to make with its numbers in hand. Never
move or edit the file: the log says what was drawn, so its turns stay held, the deck deals none of them, and every command
here that reads the labels refuses until the file is back. When it cannot be put back, `laya-lab study abandon <id>`
gives the draw up: it says how many blind grades there are and asks for the name, then the lab runs again and the draw's
turns stay held for good. When the operator log is full, rename it inside `data/`, where the next draw still reads
what was graded in it, and bring its study and sign-off rows along with the command the refusal prints, or the study
reads as never recorded. Only turns that ended a day before the draw are in it. What a
draw is: owned by `plugins/laya/laya_bridge/study.py`; which texts are one turn: `turns.py` beside it; what the pool
leaves out: `laya_lab/study_draw.py` — see the notes there.

**The nightly pack** (`laya-lab nightly agent-open-work`, one command for a scheduler to run each night, under one
gpu-slot take when the machine has a lease) runs them together: golden on the base, @champion and every registered version (an
unchanged one reused, by checkpoint digest, device and dataset version), an incremental SCORE, compare with each
challenger and the TF-IDF floor, the challenger shadow pass on the day's live verdicts, the stability pass, and
readiness with a RE-SWEEP dry run at 40/10 and every 10 grades after. While it runs, a lab press waits behind it.
Owned by `laya_lab/nightly.py` — see the note there. With `study shadow on` it ends by asking the decision study's
finalists too: § Hosted models, Kev and Laya on the same decisions, "The finalists in shadow".

**What the operator feels.** `laya-lab status` prints three numbers, each from the operator's grades of live verdicts
in the uniform `live_sample` stratum only, each with its n and a 95% interval, and a bare count under 20 rows:
- **false ⚠️ per 100**: turns where the rack showed a ⚠️ and the operator graded the work not open, per 100 graded sampled turns.
- **missed 🙋 per 100**: turns graded NEEDS YOU that drew no shown ⚠️, per 100 graded sampled turns, split by the mark drawn
  instead (✅, the costly miss; 💬; a ⚠️ the rack held back); an OPEN graded without RUNNING or NEEDS YOU is counted apart.
- **💬 share**: the sampled verdicts in the reply band, of every sampled verdict, then how many are graded and their open / done / read split.
`bench --rack` writes the same block into the results file. Owned by `laya_lab/metrics.py` — see "Felt".

**Two meters beside it.** `laya-lab latency agent-open-work` (a read: no model runs, no gpu slot)
reads the decision ledger: `ms` by state length, machine load and cold start, and the token overflow of the states Laya
is asked. `laya-lab stability agent-open-work` (a step of the pack; by hand it takes the gpu slot itself) is
STABLE κ: agreement between consecutive checkpoints' verdicts on a fixed stop set of live states nobody labelled.
Both show on AGENT RACK › LAYA (LATENCY, STABLE). Owned by `laya_lab/latency.py` and `laya_lab/stability.py` — see
the notes there.

| command | rack button | does | exit |
|---|---|---|---|
| `sweep agent-open-work --labels operator --apply` | RE-SWEEP | sweeps the cut on held-out operator labels and writes it to `models.json` | 0 · 3 refused (not ready, or a built-in served) · 1 |
| `sweep agent-open-work --reset` | RESET | back to the code's cut | 0 |
| `review-open-work --model served` | SCORE | the served model's p on every reviewable text not yet scored under its digest and device (the deck's `disagree` and `uncertain` strata), and the surrogate's confidence in each Sonnet label (`suspect`); `--full` re-scores all | 0 · 1 |
| `promote agent-open-work --flips --apply` | PROMOTE | operator flips of the label budget's TRAIN half → the private golden suite, then rebuilds the training rows | 0 · 3 nothing to promote / refused |

- `sweep` without `--apply` is a dry run; `--labels auto` (the default) uses operator labels once
  there are enough, else Sonnet's with the operator's on top. `--no-heldout` includes trained rows
  (IN-SAMPLE: never applied, and never shown as the rack's sweep). Every report names its model and label source.
- **The cut rule:** owned by `bridge/tldrack/open_work.py` `FALSE_WARNING_COST` — see the note there. A study compares
  systems by another one: § The win rule.
- **Rows a sweep may use, and when it is ready:** owned by `laya_bridge/review_data.py`
  (`clean_label_rows`, `sweep_readiness`) — the same rule the rack shows and the bridge gates on.
- **How sure, and how calibrated:** every sweep and golden report carries `trust` (κ ± and precision/recall at
  the live cut, through `laya_bridge/agreement.py`), ECE and reliability bins around both live cuts. A sweep on
  ≥ 40 operator labels adds `calibration`, operator-ECE beside teacher-ECE with one refit temperature: owned by
  `laya_lab/metrics.py` — see "Calibration".
- A swept cut is scoped to the checkpoint it was swept on: `train` (a new registration) and
  `unregister` clear it. Re-sweep after every retrain.
- **The operator's own cut:** `sweep … --apply --at 0.6 --done-at 0.3` writes those cuts in place of the rule's
  picks. Owned by `laya_lab/heldout.py` — see "THE OPERATOR'S OWN CUT".
- **A forced promotion:** `challenger promote --surface agent_open_work --force` serves the challenger now, without
  the evidence gates. Owned by `laya_lab/challenger.py` `act` — see the note there.
- `promote` without `--apply` prints what it would add and the balance of each suite, open against done;
  `--key K` names one operator-labelled text instead of every flip.
- **The label budget** holds 1 in 2 operator-labelled keys in reserve: `build()` and `train` leave them out, and
  `promote` refuses them, so a new checkpoint still has clean rows to sweep. Owned by
  `plugins/laya/laya_bridge/label_budget.py` — see the note there.
- An operator log, export or labels file the bridge's readers refuse (a link, or past their size cap)
  stops every command that reads it with exit 1 and its path, rather than running as if it were
  empty (`open_work_data.require_sources`).

**Operator labels win** in `build()` and every sweep: owned by `laya_lab/open_work_data.py`
`effective_labels` — see the note there. `label-open-work` never pays to label a text the operator
already answered.

## The win rule

Which system decides best whether a finished turn still needs the operator? This section owns the rule;
`laya_lab/decision_stats.py` computes it and the figures around it.

A **miss** is a turn that still has work and is drawn ✅. A turn with no ✅ is not a miss: the operator still looks at it.
A **skippable turn** has no work left.

1. **The limit.** At most 5 misses per 100 open turns, and no more NEEDS YOU misses than served Laya on the same turns.
2. **The winner** is the system inside that limit that puts ✅ on the most skippable turns.

- **Inside the limit** is the measured rate. **Proven** also needs the exact one-sided 95% upper bound at or under 5 per
  100, which takes at least 59 open turns with no miss, or 93 with one. Say "not proven" when it is not.
- **Print misses first, then skippable turns checked**, each with its count and its exact 95% interval. AUC, PR AUC, the
  ⚠️ figures, cost and calibration come after.
- **Nothing is scored on the rows that shaped it.** Columns, weights, temperature and ✅ cut come from other sessions
  (`nested_cv`) or from development rows (`pick_check_cut`). A `coverage_curve` picks its cuts on the rows it draws, so
  it compares systems and is never quoted as a result.
- **Two systems are compared on the same turns**: `paired_bootstrap` redraws whole sessions and `sign_flip` tests whole
  sessions, and `holm` corrects when several are tried. `mcnemar` counts the turns only one of them missed as if they were
  independent, so it is for turns of different sessions.

It decides no live cut. The rack's ⚠️ and ✅ cuts and the promotion gate still follow the cost rule, which charges a false
⚠️ more than a missed one: owned by `bridge/tldrack/open_work.py` `FALSE_WARNING_COST` — see the note there.

### The miss limit in the promotion gate

`gate` prints this rule's figures for the candidate and the served model, each at its own ✅ cut, and keeps them in its
report as `miss_limit`. They are **advisory**: PROMOTE or REFUSE comes from the checks alone, as before. Invented turns,
held-out turns and the held-out turns the operator graded each have their own line, never added up.

**The proposed promotion rule. The operator has not adopted it.** On the held-out turns the operator graded, a candidate:

1. is refused over 5 misses per 100 open turns, or with more NEEDS YOU misses than the served model;
2. is refused when both are inside the limit and it puts ✅ on fewer skippable turns than the served model;
3. is otherwise passed on this point, and the line says "proven" or "not proven".

Without an open turn the operator graded, without a NEEDS YOU turn, or with a miss nobody told RUNNING from NEEDS YOU, it
says "could not say". Adopting it means a sixth check in `CHECKS` (`laya_lab/gate.py`, and its twin in
`plugins/laya/laya_bridge/challenger.py`), and a choice about "could not say": as a check it would refuse. It would also
act after a promotion, because the nightly pack rolls back a champion that fails a check.

## Golden suites (`golden/`, `laya_lab/golden.py`)

Small, hand-labelled cases — the fixed yardstick a wording change, a threshold move or a fine-tune is
read against. Not training data: `build()` holds every golden text back. Each suite imports its
question, state builder and threshold from the surface's OWNER, so it scores exactly what is served.
`agent-open-work` (the rack's ✅⚠️, owner `bridge/tldrack/open_work.py`): 200 cases, 100 open / 100 done, every
text invented and every noun generic. The first 34 are hand-written; the question's wording was chosen on them, so
their numbers flatter the base model, and a held-out set of turn ends from the operator's own sessions is what a
fine-tune is judged on. The other 166 are agent-written in four categories (failing tests, waiting on the operator,
done with a caveat, done clean) and tagged `batch-2` and `provisional`.
`agent-turn-intent` (the rack's 📖, same owner): 60 invented prompts, 30 asking for an answer to read and 30 for
work, most of them chosen to trip the `?` rule (a polite order asked as a question, an explanation asked without
one, a pasted log). Agent-written, and the wording was chosen on them; there is no review deck for this question,
so the operator's own grades are what decide (§ The prompt's intent). Its cases carry `state.request`, not
`state.hand_off` (`Suite.text_field`), and only `golden` and `settle` take it: every other command is a turn's
(`golden.TURN_SUITES`).
`agent-open-work-matched`: 200 invented closings, half of them open, as long as real ones (median near 1,050
characters, where `agent-open-work` runs near 200). 60 pairs tell the same facts at two lengths, and 40 scenarios are
two turns of one session.
`agent-open-work-long`: 24 invented closings past the tail, the verdict in each opening (§ Question v5 and v6, below).
Only `golden` and `settle` take these two (`Suite.golden_only`); the bench also prints a line on the long one. The
deck's golden stratum deals their batches too, under keys that name the suite, so no suite's sign-offs mix with
another's, and nothing but the sign-off reads them (`lab_files.SIGNOFF_SUITES`). `batch-3`, the long one, has fewer
cases than a sample, so all 24 are dealt.
`agent-turn-signals`: 237 invented turns, each labelled yes or no for all 13 signals of
`plugins/laya/laya_bridge/signals.py` (`golden.load_signal_cases`). `golden` counts it and asks no model.
The writer and a second model family labelled `agent-open-work-matched` and `agent-turn-signals`, the second without ids, tags or labels. Every case they
disagreed on was rewritten and asked again. The rules both used are in each file's header. Until the operator signs the
batches off, every number on these two suites is provisional.

**The batch sign-off.** A provisional case counts (in the headline, compare and the gate) only once signed off. The
operator signs off a batch on a sample of 40, spread over its strata by a published rule, in the REVIEW deck's golden
stratum: all 40 agreed accepts the batch (at 95% at most 10 of the 166 carry a wrong label), one flipped or skipped
rejects it, and the deck then deals all of it. `laya-lab golden` prints where each batch stands; once it is accepted,
`laya-lab settle agent-open-work --apply` drops `provisional` from what counts, so a run on an empty store (the
verifier card's reproduce command, `bench`) counts it too. Owner of the rule: `plugins/laya/laya_bridge/lab_files.py`
(`BATCH_TAG`) — see the note there. The suite rides in the verifier card verbatim, so it stays under
`card_files.FILE_MAX_CHARS`.

Two suites per name, scored together and reported apart:
- **public** `lab/golden/<suite>.jsonl`: hand-written, publishable, checked in. The headline.
- **private** `<data>/laya/golden/<suite>.private.jsonl`: the operator's flips, written by
  `promote`, **never committed**. It carries the operator's own closing text, so it is named apart
  from the public file and lives outside the repo; `tests/test_golden.py` refuses any operator-shaped
  row (`f-` id, `operator` tag, `key`/`labels`) in `golden/` whenever laya-lab's tests run, CI
  included ([Tests](#tests)). A private case the served fine-tune trained on is reported as
  `contaminated` and left out of the private numbers.

Reports land in `<data>/laya/evals/` (names and fields: `laya_bridge/lab_files.py`), with
κ at the cut, the checkpoint that answered, and case ids — never text. A public case the operator
flipped in REVIEW prints as `operator disputes:`; fix the public file by hand if they are right.

`agent_open_work` data: `export-open-work` (merges; `--limit` caps NEW turn ends, kept ones stay,
and it stops at the size the bridge reads, `review_data.UNLABELLED_CAP_BYTES`) →
`label-open-work` (Claude, subscription only, verified per call) → `train agent_open_work`
(`--epochs` defaults to 2). Why 2, not 4: on a few hundred rows four epochs overfit (near-certain
confidence, a worse held-out loss), which the gate refuses; two do not. Measured wall-clock, one loop on an Apple-silicon
laptop under other load: export seconds, labelling a few hundred turn ends a few minutes, a 2-epoch fit of about a
thousand rows about an hour on MPS, the gate 73 s, `bench` with seven voters 2 min.

## The prompt's intent (`intent-bench`)

📖 marks a ✅ whose turn asked for an answer to read. The rack decided that by punctuation (the prompt's last line
ends in `?`), which caught 1 of the operator's 5 READ grades. So the bridge also asks Laya the prompt's intent, on
the base model, and keeps the answer on the verdict (`asked_p`); in `shadow` the rule still draws the mark. The
question, its cut and the modes: owned by `bridge/tldrack/open_work.py` § An answer to read — see the note there.

`intent-bench` scores both voters on two sets: the public suite, and every READ or DONE grade whose prompt the
store knows (the export's, then the session ledger's: `open_work_data.read_sides`, which found the prompt of every
graded turn, Codex ones included). It prints numbers only. On 2026-12-05:

| set | voter | AUC | at 0.15: missed 📖 | false 📖 |
|---|---|---|---|---|
| suite (60) | `?` rule | 0.58 | 18 | 7 |
| suite (60) | Laya | 0.91 | 1 | 8 |
| grades (10 READ, 15 DONE) | `?` rule | 0.65 | 7 | 0 |
| grades (10 READ, 15 DONE) | Laya | 0.83 | 2 | 6 |

Paired on per-row costs, Laya beats the rule on the suite (p 0.0001) and not on the grades: better on 5, worse on 6,
p 0.28. Laya finds the answers the rule misses (2 missed against 7) and draws 📖 on 6 DONE turns the rule leaves
alone. `live` is earned when it beats the rule on the grades at p < 0.05 and is not worse on the suite
(`intent.earned`), and lands in the change that records those numbers; 4 more graded turns had no typed prompt.

## The local teacher (`teacher-kappa`)

`uv run laya-lab teacher-kappa` has `gpt-oss:20b` on this machine's Ollama label every Sonnet-labelled and every
operator-graded turn end with Sonnet's own rubric, then reports κ against Sonnet, against the operator and Sonnet's own κ
against the operator, each with a bootstrap 95% CI. The teacher rule reads it: PASS once κ vs Sonnet ≥ 0.75 and κ vs the
operator sits at or above the low end of Sonnet's interval. Resumable (answers append to
`data/agent-open-work-teacher.jsonl`, keyed by the teacher's weights and the rubric), loopback only.
It starts no call its run's stop would cut. Only a down transport fails it,
and never once the selection is covered.
`--check` and `--verdict-json` are a scheduler's probes. Every rule: owned by
`laya_lab/teacher_local.py` — see the note there.

## A Claude model as a voter (`claude-vote`)

```bash
uv run laya-lab claude-vote --dry-run     # how many states it would ask; calls nothing
uv run laya-lab claude-vote               # ask claude-opus-5-5 p(open) of every state the bench scores, both arms
uv run laya-lab bench --voter opus=votes:claude-opus-5-5/rubric --voter opus-q=votes:claude-opus-5-5/question
uv run laya-lab claude-vote --model claude-fable-5-2 --arm question   # another model, one arm
```

**Measured 2026-11-20** (`bench/results/2026-11-20.json`, the `question` arm of both). Held out, `fable` (Claude Fable
5.2) ranks at AUC 0.911 [0.860, 0.953] and `opus` (Claude Opus 5.5) at 0.902 [0.845, 0.949]; on golden 0.995 and 0.993.
A vote costs 263 ms against 530 ms, amortized over a batch of 25. Paired on the file's own draws, and not in the file:
Fable against Opus is +0.009 [−0.014, +0.035] held out, a tie. On the 43 held-out turns the operator graded by hand,
Fable 0.711, Opus 0.680 and the served fine-tune 0.694: Fable against the fine-tune is +0.017 [−0.098, +0.149].

`compare` and `bench` refuse a voter that is not on this machine, and they still do. `claude-vote` is the
one command that sends: each state, exactly as Laya is asked it, to a Claude model on the subscription login,
once. The answers land in `data/agent-open-work-votes.jsonl`, and a `votes:<model>[/<arm>]` voter reads that
file. Two arms: `question` asks Laya's own one-line question, `rubric` the teacher's rubric. The model
labels are Sonnet's and were made on that rubric, so score a rubric vote against the operator's labels
(`--labels operator`). Why a file and what a row holds: owned by `laya_lab/claude_voter.py` — see the note there.

`--arm context` asks what a teacher gains by reading the whole turn: the request, the facts and the closing message
whole, for the turn ends you labelled and no others. `--rows operator` holds the other arms to those turns, and the
report then pairs the arms as labellers. It is no bench voter. Owned by the same note, § the teacher with the whole turn.

```bash
uv run laya-lab claude-vote --model sonnet --rows operator --arm rubric --arm context
```

## Do two voters make different mistakes? (`compare`'s `stack`)

With two voters or more, `compare` adds a `stack` row beside `mean`: one logistic regression over the voters'
logits, with the same columns as every voter. It is fitted and scored out of fold on the very set it is measured on
(folds by a stable hash of the row id), so no row is scored by a stack that saw its label. Under each set's table:

- `stack vs <voter>`: the paired ΔAUC against the best single voter and its bootstrap interval
  (`bench.paired_auc_delta`). A **win only when the interval sits above zero**; a positive point inside a straddling
  interval is no win.
- `<a> wrong N → <b> right K`: at each voter's own live cut, of the rows `a` gets wrong, how many `b` gets right.

Measurement only: nothing registers, serves or saves a stack, and its cut is the code's, as `mean`'s is. A set too
small to fold (fewer than ten rows, or a fold that leaves one class) prints `stack skipped` with the reason. Owned
by `laya_lab/stack.py` — see the note there.

## Hosted models, Kev and Laya on the same decisions

### What the decision studies found

[Published results](../bench/studies/2026-12-29.json) · [Charts](../docs/evals/) ·
[How to read the marks](../README.md#local-review)

Only the original invented suite and one operator’s blind grades appear in these results.
Earlier grades helped choose questions, training runs and thresholds. Those comparisons
were exploratory and cannot establish a winner.

| Study | Outcome | Evidence |
|---|---|---|
| Questions, combinations and routing | No alternative proved it could keep misses within the limit. Asking Laya about outside delays and sending uncertain cases to Kev-4B both exceeded it. | Final test · `laya-outside`, `laya-kev-4b-cascade` |
| Fine-tuning Kev | The smaller fine-tune qualified for the blind test. The larger fine-tune failed the selection rule. Only the smaller one met the measured limit in the final test, and it missed 3 of 41 open turns after excluding conversations close to training. | Final test · `kev-0.8b-tuned` and `misses_without_near` |
| Blind final test | Live Laya missed 8 of 66 open turns and checked 37 of 123 finished turns. All its misses needed the operator. No system proved it could stay within the limit. | Final test · `laya-live` and the other frozen systems |
| Invented versus real | The usual question ranked open turns much better on the invented suite. Kev-4B’s AUC was 0.97 there and 0.69 on the blind grades. | Gap · `kev-4b` |

The final test used each system’s frozen cut. `floor` counts words. `laya-lower-cut`
changes only the ✅ threshold. `kev-4b-offer` asks whether only an offer to do more remains.
The [win rule](#the-win-rule) applies to checks at a particular threshold. AUC describes
ranking across thresholds. Neither comparison establishes a replacement for live Laya.

Local runs used [Kev-0.8B](https://huggingface.co/jaredpalmer/kev-0.8b/tree/bf75a6a8848ea6960ff2ed108d9ed44c2941174f)
and [Kev-4B](https://huggingface.co/jaredpalmer/kev-4b/tree/6cfce5c2fa4b4bd64026336ab649c5ca78857d52).
`laya_lab/kev_server.py` pins both adapters and their Qwen3.5 bases.
The hosted comparison models (`hosted-1.13`, `hosted-1.14` and `hosted-1.16`) saw only invented turns.
Their answers played no part in training.

### Running a study

Run from `lab/`. This opt-in study is separate from `bench` and promotion.

```bash
uv run laya-lab study collect --run study1 --study roster --voter rules --private
uv run laya-lab study collect --run study1 --voter laya-served --private

# Starts Kev from its pinned checkout, takes the gpu slot, and stops it at the end.
uv run laya-lab study collect --run study1 --voter kev-4b --private

# Paid requests to OpenRouter, with OPENROUTER_API_KEY in the environment. Public sets only.
uv run laya-lab study collect --run study1 --voter hosted-kev-4b
OPENROUTER_MODEL_1_16="${MODEL_ID}" uv run laya-lab study collect --run study1 --voter hosted-1.16

uv run laya-lab study status --run study1
uv run laya-lab study report --run study1 --private      # --cut for another ⚠️ cut, --json for the figures as JSON
uv run laya-lab study report --run study1 --no-ranking              # the tables alone, in seconds
uv run laya-lab study report --run study1 --private --without-near  # ranks without the rows near a voter's training
uv run laya-lab study export --run study1                           # the public sets' figures → bench/studies/<date>.json
uv run laya-lab study export --run final-main-<digest> --private    # the judged final test, in aggregate (12 digits of it)
uv run laya-lab study perf --run study1 --config finalists.json     # speed, memory and energy of its leading systems here

uv run laya-lab study collect --run bank1 --study questions --voter kev-4b --private   # the question bank, in three modes
uv run laya-lab study report --run bank1 --private --no-ranking     # a line per question
```

- **A study is a config**, `studies/<name>.json`: its voters, question sets, datasets and repeats. The run's folder
  keeps the config and its digest, so a run never mixes two. A config that names something of this machine (a Kev
  fine-tune's folder in the laya store, say) stays out of the repository: give `--study` its path.
  `hosted_path` names the OpenRouter path its hosted voters use. Left out, it is the path the first study used.
- **Voters**: a Laya checkpoint by alias or folder name, Kev by size or local folder, a hosted model, any other
  loopback `/v1/systemone` server, the TF-IDF floor and the rack's own rules. The last two answer the open-work
  question alone.
- **Datasets**: `golden`, `long`, `intent`, `matched` (`agent-open-work-matched`) and `signals` (`agent-turn-signals`) are
  public. The last two are provisional, and the report says so. `signals` has no open label, so no system is judged on
  it: it says how well a question finds its own signal. With `--private`, `heldout` has the operator's labels and
  `merged` has Sonnet's with the operator's on top, both without any row the served checkpoint trained on. A private
  row carries its stratum, the operator's grade and a hash of the conversation it came from, in memory only.
- **A killed collection resumes.** Each answer is written as it comes, and a second `collect` asks only the rest. The
  file's first line is its fingerprint: model revision, runtime, precision, device, questions, ordered rows and code
  commit. If anything but the commit differs, the collection is refused: use a new run name. That includes a changed
  holdout. One run holds one revision of each voter, over every dataset and repeat.
- **Hosted requests stop at 5 USD**, over every run together. `<data>/laya/evals/decisions/spend.jsonl` has one line
  per request, charged at its most before it is sent. A ledger that was cut, edited or deleted is refused, never read low.
  The file and the reasons: `laya_lab/decision_voters.py`.
- **Private rows never leave.** A hosted voter refuses `--private` before it opens a connection, and a digest in
  `laya_lab/decisions.py` pins the public cases it may send. Review any change before updating that pin.
- **The report** follows § The win rule: misses, then skippable turns checked, each with its interval, then AUC and the
  ⚠️ counts. A Laya checkpoint's ✅ is drawn at its own live cut and every other system's at the code's. A row whose cut
  was swept on these turns says so. There is no verdict where NEEDS YOU was never graded. A voter that has not
  finished is listed with how far it is, and one that answered other rows than today's is listed to collect again.
- **The ranking** under each table puts every system in the order of the win rule: each question of each voter alone, a
  voter's questions together, and for each group of voters a mean, a weighted mean, a stack, a confidence vote, the most
  cautious vote, agreement, a router, abstention, cascades, forward question selection and both ablations (drop a model,
  drop a question). All of them answer the same rows over the same ten deals of whole conversations, each with a ✅ cut
  picked on other conversations. Served Laya is also there as it runs, at its live cut (`laya-served (live)`).
  Each line has the median count with its exact interval, the share of turns that reached the system's largest voter, the
  mean and 90th percentile ms a turn, and the paired difference from served Laya and from the system's own best member.
  Its unit is the conversation: the interval redraws whole ones and the p flips the sign of whole ones. `*` marks a
  difference in checked turns from served Laya that holds after Holm over all of them. Nothing else is adjusted.
  A system with a miss nobody told RUNNING from NEEDS YOU is "first so far", never the winner. A voter is left out and
  named when it alone, or with the others, would leave under half of the set. The lines above the ranking count each
  voter's rows that calibrated it or share a conversation with its training; `--without-near` ranks without the latter. A cut picked at the limit lands on either side of it on new
  turns, so read "inside in 6 of 10 deals" as a near tie with the limit. A ranking shortlists; it proves nothing about the
  system it picked. How each one combines, what a cascade passes on and what a turn costs: owned by
  `laya_lab/decision_ensembles.py` — see the notes there.
- **The question bank** (`laya_lab/question_bank.py`, `studies/questions.json`) asks after each of the 13 signals in two
  or three wordings, beside the served question. The config's `modes` say how they reach the model: `together` in one
  request, `alone` with one request each, `shuffled-<seed>` in an order drawn for each row. The report has a line per
  question: how well it finds its signal or open work in each mode, how far another wording, another order and the other
  questions beside it move its p, and its rank correlation with every other question. Asked `alone`, 35 questions are 35
  requests a row, so no hosted voter is in that study. Ranking 35 questions takes about 5 minutes per voter and set,
  nearly all of it the search that drops one question at a time; the lines need no ranking.
- **`groups`** in the config names the voters to combine, a list each, the smallest first: a cascade asks that one first.
  Left out, they are Laya, Kev and the hosted voter as the first study had them.
- **Private rows a voter has met.** Each voter is scored without the ones it trained on, from the record beside its
  folder (`<folder>.data/train.jsonl`). Only the NEEDS YOU comparison with served Laya uses fewer, the rows neither
  trained on, and its line says how many; with no NEEDS YOU turn among them there is no verdict. The line also counts the
  rows used to calibrate it or choose its step (`validation.jsonl`, else `eval.jsonl`) and the rows that share a
  conversation with its training rows. `--json` says which rows those are, by position, so with `--private` its output
  stays on this machine. A tuned voter with no record gets no private figure. An `endpoint` voter says so itself: `"record": "released"`, or the
  folder in the laya store that has the record.

- **The public file.** `study export` writes a run's figures as `bench/studies/<date>.json`: aggregates in blocks (models,
  ensembles, questions, routing, gap, learning curve, resources), each with its own protocol, turns and interval method.
  `--blocks` picks some, `--run` again adds another run, and `--private` adds the operator's turns in aggregate, which only
  they may decide to commit. The blind final test is in a file only when `--run` names its folder and `--private` is given:
  one block with the figures its first judging kept. Nothing is judged again. No row, id or text gets in, and the merged set has no block, because its labels are not all the
  operator's. Where each figure comes from and what is refused: owned by `laya_lab/decision_export.py` — see the note there.

- **Speed, memory and cost.** `study perf` times the leading systems of a run on this Mac, on invented texts as long as real
  ones. Its config names the voters, the question sets and the systems: who is asked what, in which order, and the share of
  turns a cascade passes on. Each voter gets a process of its own, then each system of several has all its models in memory.
  The table has the win-rule counts you copied into the config, latency one request at a time and under the rack's own
  arrivals, memory, cold start, and machine time and energy for 1,000 and 100,000 decisions. A hosted model's price is what the
  spend ledger was billed. The arrivals are the busiest stretch of the decision ledger, times and lengths only, and they stop
  when the live rack's verdicts slow down past the GPU guard's line. `perf-report.json` in the run's folder has everything, and
  a second run measures only what is missing or failed. Each latency carries the load and free memory it was taken at. One from
  a busy Mac is marked and stays out of `perf.json`, and `--busy` measures it again. The GPU is given back between voters,
  so another lab job gets its turn. `perf.json` beside it is the part `study export` reads. What each
  figure is, and the config's form: owned by `laya_lab/decision_perf.py`. Where memory and energy come from:
  `laya_lab/machine_usage.py` — see the notes there.

- **Kev in 4-bit was tried and dropped.** Kev-4B, quantized by MLX (group size 64), against its own bf16 on the two invented
  suites, 200 cases each, with the limits written down first. It needs half the memory (4.7 GB instead of 10.8 GB in use) but
  its answers move: by 0.04 to 0.08 on average where 0.02 was the limit, 8 to 59 of 200 land on the other side of 0.5 where 4
  was, and at the rack's own ✅ cut it misses 9 and 11 of 100 open turns where bf16 misses 7 and 7. The AUC does not show it
  (0.966 and 0.963, then 0.969 and 0.967). So there is no 4-bit loader here.

- **The finalists in shadow.** A study ends with a few finalists, frozen in `evals/decisions/finalists-<id>.json`: voters,
  weights, temperature, ✅ cut and a fingerprint of all of it. `study shadow on` has the nightly pack ask each of them about
  the live turns since the freeze and write the answers to `shadow/decisions.jsonl` in the laya store. It is off by
  default, and `laya-lab status` shows it. The answers reach no live request, no card and no notification. A finalist
  that fails costs its own rows, and the next night asks again. `study shadow-report` compares each with served Laya on the
  same turns by the win rule, and until enough are graded it says "not enough grades" and how many more it needs. The
  drawn turns of the blind study are in neither. Owned by `laya_lab/decision_shadow.py` — see the note there.
- **The final test.** The finalists file also states, in its `test` block, how they are judged on the blind study's drawn
  turns: once. `study final score` asks each frozen voter about every drawn turn, one model at a time, and never opens the
  operator log, so it can run while the grading goes on. `study final judge` asks no model: it reads the blind grades and
  prints the win rule's table, Holm over the frozen comparisons and the frozen sentence for the outcome. Both take the
  file's sha256 as it was frozen and refuse another file, another draw, and a voter that answers as another version. Judging
  refuses while a drawn turn is neither graded nor skipped; `--stopped-early` says the operator stopped there. The first
  judging is kept, and every later one prints its figures again and says so. Owned by `laya_lab/study_final.py` — see the
  note there.

The file formats: owned by `laya_lab/decisions.py` — see the note there. The first study's command,
`python -m laya_lab.decisions <voter> | report`, still works and its files are still read.

A Kev voter needs no server of yours: § Kev, a second local decision model. A server you started yourself is an
`endpoint` voter, and takes no gpu slot. Use a trusted local server for private rows. Skip `laya-served` and `tfidf-floor` without a registered fine-tune. No weights or live thresholds change.

The open-work test uses 200 invented closings. A separate provisional test uses the 24 long cases at
v5 so every model sees the opening. One request asks the original question and six more about
approval, failures, promises, a question for the operator, a completed answer to read and blockers.
The label is open work. Each signal's AUC measures association with that label. A high read score
should point toward done. The 60 intent prompts ask only the intent question and always use base Laya
for both Laya entries.

- The plain score uses the original answer from the shared request. Times cover that whole request,
  excluding the first call of each set. Model load and ensemble compute time are outside the timing.
- `refit` recalibrates that answer alone. `six` fits only the extra answers. `seven` uses all of them.
- For Laya with Kev-4B, and each triple adding Kev-0.8B or the hosted voter, `mean` averages original probabilities,
  `stack` fits them and `panel` fits every answer across models. Laya uses the served model when available.
- Every fit uses five folds within each set, by row, for its AUC and ⚠️ counts. Its win-rule reading comes from ten
  deals of whole conversations, each with its own cut (`decision_stats.nested_cv`). The paired bootstrap compares a combination with its
  strongest raw member on those rows. Intervals are exploratory across these many comparisons.
  The fitting and folds belong to `laya_lab/stack.py`.
- For a simpler control, `inverse-read` uses one minus the probability of a completed answer worth reading.
  On the operator holdout, `split_auc` reports the 10th, 50th and 90th percentiles over up to 50 alternate
  five-fold splits of the same rows for each fitted ensemble. Splits lacking both training classes are skipped.
  These percentiles describe sensitivity to the choice of folds. They give no new independent evidence.
- Report scores at the suite's code threshold. `report --cut 0.60` changes the open-work comparison
  only. Read false warnings and misses alongside cost. Always predicting done can look cheap on a
  set with few positives.

## Operator notes (`data/operator-notes.md`)

An optional markdown file in the laya store, beside the labels: what you care about, in your own words. Two
invented lines:

```markdown
- A failing battle test in project zeta-prime is noise: that turn is done.
- I am learning about vector clocks, so an answer about them is open until I have read it.
```

- **Where it goes.** The teacher's rubric, and nowhere else: Sonnet (`label-open-work`), the local teacher
  (`teacher-kappa`) and the `rubric` arm of `claude-vote` read it as a delimited block after the rubric. Their
  labels are what a fine-tune trains on, so your notes reach Laya's weights at the next retrain.
- **What it never does.** It never enters the state Laya judges or Laya's question: an encoder with a 512-token
  window reads no such file. It moves only what the teacher answers, open or done; it adds no class and no field.
  It re-asks no old label (the week's teacher cap is small): a new label carries the notes' digest, and
  `laya-lab status` prints the digest, the size and how many labels were made under it. Because the local teacher's
  rubric changes with it, an edited file means `teacher-kappa` again before that teacher labels.
- **What it must be.** A regular file, never a link, at most 4 KB, UTF-8 text. Anything else stops every teacher
  run with its reason; a missing or blank file leaves every prompt byte-identical to no notes at all.
- **Private.** Your notes stay on your machine like your labels: never in a report, a results file or a log line.
  `bench` refuses to write a results file that holds a line of them. Owned by `laya_lab/open_work_data.py`
  § operator notes — see the note there.

## Kev, a second local decision model (`kev`)

Kev (Apache-2.0) is not on PyPI, so laya-lab runs it from its own checkout: one pinned commit in
`<data>/laya/voters/kev`, with the environment its lockfile names, made on first use. `laya-lab kev` starts Kev-0.8B on
loopback, asks it one invented case and stops it; `laya-lab kev 4b` or a local checkpoint folder does the same. A lab
command that scores Kev uses `kev_server.serve(base, "0.8b")` for the length of a block. It refuses, and says how much
is missing, when a start would leave under 8 GB of disk or the size's memory is not available. Exit 0 · 1 it did not
start or answer · 3 refused · 75 the gpu slot is held. Owned by `laya_lab/kev_server.py` — see the note there.

### Kev beside Laya (`kev live`)

`laya-lab kev live` is a quiet second reader. It asks the decision study's frozen `kev-0.8b-tuned` about the agent turns that
finished since Kev was switched on, and writes both answers to `<data>/laya/shadow/kev-live.jsonl`. Laya's marks, cuts and
answers stay as they are. The plugin starts it and holds its stdin; by hand it runs until Ctrl+C, and answers nothing while
the switch is off. It downloads nothing: with no such finalist, checkpoint or environment it exits 3.

**It works in batches.** The turns wait in the decision ledger, so a restart, a lab job or a sleep loses none. A batch starts
when 50 turns wait or the oldest has waited 2 hours, and the Mac has room. Kev loads, answers them all, oldest first, and
leaves memory at once. A turn whose text leaves the ledger before that is counted as dropped.

**Room** is all of these. The readings behind the limits are in the module's note.

| What | Limit | Lapses |
|---|---|---|
| Free memory (free pages, file cache, purgeable) | 8 GB: Kev's 4.6 GB peak, and 3.4 GB to spare | never |
| Memory pressure | normal | never |
| Load per core, last minute | 1.5 | after the oldest turn has waited 6 hours |
| Free disk | 8 GB | never |
| The GPU | no lab job holds it, and no live verdict is being answered or slow | never |

It holds no gpu slot. Between two turns it gives way to a live verdict. When a lab job takes the slot, Kev is stopped and the
job waits until its memory is free, about a second; the batch goes on after the job. A Kev that fails is tried again after 10
minutes, 30 minutes and 2 hours, and the next failure ends the reader. How many turns wait, and what for, is in
`shadow/kev-live-status.json`. Exit 0 it was ended · 1 it could not go on · 3 refused, or Kev keeps failing. Owned by
`laya_lab/kev_live.py` — see the note there.

Measured 2026-12-30 with real Kev on invented turns, on an M3 Pro with 36 GB:

| Kev | Memory | Time a turn |
|---|---|---|
| just loaded | 2.1 GB | |
| at the longest text the rack sends | 3.4 GB | 135 ms |
| at its highest | 4.6 GB | |

A batch of 49 invented turns, up to that length, on the same Mac while it was busy (load 21): 41 seconds to load, 9 to answer,
7 seconds of processor time in all, 3.5 GB at most, and no Kev process right after. On a quiet Mac it loads in about 10.

### Fine-tuning Kev here (`kev-train`)

```bash
uv run laya-lab kev-train --size 0.8b --arm same-rows --rows 400 --seed 1   # 400 turns of what Laya trains on
uv run laya-lab kev-train --size 0.8b --arm operator-only                   # the turns the operator labelled, all that may
uv run laya-lab kev-train --size 4b --arm same-rows --smoke                 # 20 steps on invented rows: time, memory, loss
```

It starts from the released checkpoint and trains on the training side of Laya's own file. A reserve, blind-study or
golden turn in that file stops it. A turn the decision study scores is left out, and so is one the operator graded
again since the file was built; the counts are printed. READ and NEEDS YOU are asked only of turns the operator graded
four ways. A slice of the chosen turns trains nothing and fits the temperature.

The checkpoint lands in `<data>/laya/voters/kev-…`, with its record beside it in the form a Laya checkpoint's has, so a
study leaves out the rows it trained on. A study config names that folder as a Kev voter's `folder`. The store keeps one:
the next run wants `--replace`. Nothing registers or serves it. It stops, and leaves nothing, when free disk drops under
8 GB or memory runs out. Exit 0 · 1 it did not finish · 3 refused · 75 the gpu slot is held. Owned by
`laya_lab/kev_train.py` — see the note there.

A fit's memory is bounded by the number of lengths its passes have. PyTorch compiles a graph for every new tensor shape
on this GPU and keeps it until the process ends, about 65 MB each here, so every pass is padded to a multiple of 64
tokens: a full 4B fit meets 22 shapes in place of 305. While a live verdict is being answered the trainer stands still
between two layers, for at most 15 seconds a verdict; the report counts the pauses and their seconds.

Measured 2026-12-23 on an M3 Pro with 36 GB that was busy with other work. "Every shape" is a short run that meets each
shape a full fit can, up to the longest real turn, so its peak stands for a full fit's.

| Size | Run | Steps | Seconds a step (median) | Peak memory |
|---|---|---|---|---|
| 0.8b | full fits before the padding (3) | 240 | 17.7 to 21.2 | 13.7 to 14.2 GB |
| 0.8b | every shape | 20 | 19.3 | 9.7 GB |
| 4b | every shape | 7 | 51.5 | 13.6 GB |
| 4b | 100 real turns | 22 | 46.5 | 13.9 GB |
| 4b | 170 real turns | 38 | 50.8 | 13.8 GB |

A fit starts only with 12 GB (0.8b) or 17 GB (4b) available. The full 240-step 4b fit peaked at 15 GB,
leaving the required 2 GB free.
`--smoke` shows that a size trains here and roughly how fast. Its invented rows all have one length, about half of the
longest real turn's, so its peak is lower than a fit's.

## The GPU guard, and the resource lease (optional)

With nothing configured one lab GPU job runs at a time: a second one waits for `<data>/laya/gpu.lock`, naming who holds
it (a scheduled one gives up after 10 minutes with exit 75). Between rows the job pauses while a live Laya verdict is
in flight, or while the last three minutes of live verdicts run well past their usual time, and then carries on. A
fine-tune has no rows: `train` takes its turn but does not pause, and `kev-train` pauses between two layers of its model,
only for a verdict in flight and for at most 15 seconds each. Owned by `laya_lab/infer.py` (the lock) and
`laya_lab/latency.py` § Live pressure (what is read).

Kev beside Laya is no lab job and never holds the slot: it leaves when a job takes it, and finishes its batch after (above).

There is no night window and no other queue. On a machine that runs other heavy jobs,
`TLDRACK_LEASE_MODULE=/abs/path/lease.py` names the operator's own lease, which replaces the guard, and every
command that loads a model takes a slot from it first (`laya_lab/infer.py` `hold_slot`): `golden`,
`review-open-work`, `sweep` and `compare` claim 1.6 GB of the gpu slot per router target, `train` claims
`TRAIN_GB`, `--device cpu` claims 4 cores, and `label-open-work` claims the one `subscription_claude` holder.
A slot with no room exits **75** naming who holds it (a busy machine, never a failure); a command its
scheduler marked queues up to 10 minutes first, keeps to the lease's night window, and pauses between
predictions while a rack verdict or load wants the machine (`infer.yield_point`). The protocol a lease module
provides: owned by `laya_lab/lease.py` — see the note there.

## What `train` does

1. Splits the dataset by a hash of each STATE (15% held out, stable across re-exports), and keeps the
   split beside the checkpoint (`<checkpoint>.data/train.jsonl`, each row with its label `key`): the
   sweep, the deck and the gate read it to tell held-out rows from trained ones, so a checkpoint without
   it cannot be swept or gated.
2. `laya.train.finetune` on MPS: trains, fits per-type temperatures with the runtime's own fitter,
   and scores base vs fine-tune on the held-out rows.
3. Registers the checkpoint in `<data>/laya/models.json` only when the promotion gate
   passes it against the SERVED model (`laya_lab/gate.py` owns the checks; a surface without a golden suite
   keeps laya's own rule: held-out log-loss improved, accuracy fell at most 0.01). `--force` overrides.
   It registers as the surface's **@challenger** (`--as challenger`, the default): never served, shadow-scored
   by the nightly pack until a promotion moves @champion onto it. `--as champion` serves it at once, the old
   champion kept as @previous. The version records how it was trained (`trained`: epochs, rows, base revision,
   when) and the gate's verdict (`tags`). The full laya report is saved beside the checkpoint as
   `laya-lab-report.json`, the gate's verdict in `evals/gate-*.json`.

The bridge's laya plugin serves each surface's @champion by name, and the callers pin it automatically
(`fine_tune_name` in `plugins/laya/laya_bridge/paths.py`). Restart Laya after a champion moves (AGENT RACK › LAYA › RESTART).
A swept cut lives on its checkpoint's version, so it moves with the alias: a promotion serves the challenger at
its own cut and a rollback restores the old champion's. models.json is v2 (versions + aliases); a v1 file is still
served as it was, and the first write (any armed press, `train`, the nightly pack's first step, or
`laya-lab registry migrate`) rewrites it, keeping the v1 file beside it. Shape and rule: owned by
`plugins/laya/laya_bridge/paths.py` — see the note there.

Everything trained on lives under `<data>/laya/` — the operator's audits and turn ends never enter the
repo. Where `<data>` is (`$TLDRACK_DATA_DIR`, a `paths.json` mapping, else `~/.local/share/tldrack`): owned by
`plugins/laya/laya_bridge/paths.py` — see the note there. A first run creates the folder. File modes: 0600 files, 0700 folders, created so by laya-lab's writers
(`laya_lab/data.py`) and repaired at the start of every command — owned by
`plugins/laya/laya_bridge/files.py` (`tighten_params`).

Owners: the registry's read side, location and folder names — `plugins/laya/laya_bridge/paths.py`;
every file laya-lab writes that the plugin reads — `laya_bridge/lab_files.py`; κ and its interval — `laya_bridge/agreement.py`;
the text key — `laya_bridge/rows.py`; coordinator rows — `laya_lab/data.py`.

## Question v3: the request, then the closing (`question-challenger`)

Question v2 judges the closing message alone, and a closing cannot tell its own request apart: "happy to go deeper"
is done after "explain X" and open after "explain every rule". Version 3 (`open_work.decide_state(..., version=3)`)
puts the head of the request that opened the turn (`REQUEST_MAX_CHARS`) ahead of the closing, fitted to what is left;
a turn a hook, a finished task or a child opened has no request, and reads as v2. A v3 state never overflows Laya's
window where a v2 one would not.

The request comes from the transcript, by the fold the bridge would serve with (`open_work.fold_turn_request`):
`export-open-work` writes it to `data/agent-open-work-requests.jsonl`, keyed like the texts (the export's key and the
ledger's fitted-state key), and never into the export's own rows. `--root DIR` adds a folder of archived transcripts
(`projects/**/*.jsonl.zst`, unpacked with `zstd`): a request is only known while its transcript is.

A version is served only after it is measured, and the measurement isolates it:

```bash
uv run laya-lab export-open-work --limit 0 --root <archive>     # requests for the texts already exported
uv run laya-lab question-challenger agent_open_work --version 3 # the served rows, labels and split, rebuilt at v3
uv run laya-lab question-challenger agent_open_work --version 2 # the control: the same, refitted at v2
uv run laya-lab bench --labels merged --challenger <v3 checkpoint> --challenger <v2 checkpoint>
```

`bench` asks each challenger its own version of the same rows (`laya-fine-tune-q<version>`) and prints its verdict
against the served model: the paired ΔAUC on the bootstrap's own draws, and accuracy at the operating point. **The
rule:** a version wins when its held-out ΔAUC interval sits above zero and its golden accuracy does not fall. A win
moves `QUESTION_VERSION` and registers the fine-tune as @challenger; a loss keeps the served version, and the results
file keeps the row as a measured no.

**Measured 2026-11-13: a no, by the rule** (`bench/results/2026-11-13.json`, `laya-fine-tune-q3`). Held-out ΔAUC
against the served model +0.027 [−0.004, +0.061]; golden accuracy 0.824 → 0.853. The refit control
(`laya-fine-tune-q2`) moves nothing (−0.004 [−0.043, +0.034]), and v3 against it is +0.031 [+0.005, +0.062]: the
request carries signal, and coverage is what holds it under the bar. Only a minority of the
training and held-out rows carry a request: a turn opened by a finished task carries none. `QUESTION_VERSION` stays 2. Re-measure on a record whose turns are newer
(`question-challenger --like <checkpoint>`), where more of them carry their request.

## Question v4: the request, the turn's facts, then the closing

A closing that SAYS it is done reads as done to v2 and v3 alike. Version 4 (`open_work.decide_state(..., facts=…,
version=4)`) puts one line of what the turn actually did between the request and the closing:
`Facts: tests passed, 3 files edited, commit made`. The vocabulary is fixed (`open_work.fact_phrases`; the note above
`FACT_KEYS` owns its wording), the line is capped at `FACTS_MAX_CHARS` out of the closing's budget, and a v4 state is
never longer than `STATE_MAX_CHARS`. A turn with no facts (no transcript to read) reads as v3; one with no request, as
its facts and then its closing.

The facts come from the trace the bridge already folds for the landing record (`transcript.fold_turn_trace`), which
now also reads whether the LAST test run passed (its own tool result: `read_test_result`, unknown when the output
says neither) and whether a `git commit` came back clean. `export-open-work` writes them to
`data/agent-open-work-facts.jsonl`, keyed like the requests, booleans and one count only (`open_work_data.read_facts`).
A golden case may carry a `state.facts` object; a case with none reads as v3. The bridge threads the request and the
facts to `decide_state` already, and v2 reads neither (`bridge/tests/test_open_work.py` pins that byte for byte).
Serving v3 or v4 would also need the ledger's link (`ledger/laya_links.py`), which matches a stored state against the
v2 one.

```bash
uv run laya-lab export-open-work --limit 0 --root <archive>     # requests and facts for the texts already exported
uv run laya-lab question-challenger agent_open_work --version 4 --dry-run   # how many rows carry facts
uv run laya-lab question-challenger agent_open_work --version 4
uv run laya-lab question-challenger agent_open_work --version 2 # the control
uv run laya-lab bench --labels merged --challenger <v4 checkpoint> --challenger <v2 checkpoint>
```

The rule is v3's. One caveat bounds what v4 can learn today: most training labels came from a teacher that read the
closing ALONE, so a label never disagrees with a closing because of what was run. Facts can only teach through
operator-graded rows until rows are relabelled with the facts in view.

**Measured 2026-11-19: a no, by the rule** (`bench/results/2026-11-19.json`, `laya-fine-tune-q4`). Held-out ΔAUC
against the served model −0.002 [−0.035, +0.032], accuracy 0.771 → 0.741; golden ΔAUC +0.011 [−0.029, +0.052],
accuracy 0.770 → 0.765. The refit control (`laya-fine-tune-q2`) is −0.010 [−0.035, +0.012] held out and −0.042
[−0.067, −0.018] on golden (accuracy 0.710). AUC, v4 against the control: 0.828 against 0.821 held out, 0.868 against
0.816 on golden (no golden case carries facts yet, so there v4 reads as v3). Facts reached 289 of the 516 training
rows and 46 of the 84 record held-out rows (requests: 118 and 22); on the bench, 133 of the 170 held-out rows carry
facts and 68 a request. The texts with facts are 2,854 of 3,609. Of the 116 operator-graded texts, 35 carry facts, and
none of the 516 training rows is operator-graded, so no training label could depend on them (24 of the 84
record held-out rows are, 14 with facts).
`QUESTION_VERSION` stays 2. Re-measure once rows are relabelled with their facts in view.

## Question v5 and v6: the closing's true opening (`question-challenger --version 5`)

Until 2026-12-05 the bridge kept a closing's last 2,000 characters alone, so versions 2 to 4 fit a long closing from
that tail: past 2,000 characters, the "opening" they read starts mid-message, and a verdict stated in the first line
(the usual place for one) is gone. The bridge now keeps the message's own opening and length too
(`transcript.Closing`). Version 5 is v3's layout with the closing fitted from its true opening and its end
(`open_work.fit_closing`); version 6 is v5 at a 1,024-token window, twice the characters for every part. Each is its
own version, so a stored `question_version` always says which bytes a state is, and a checkpoint is served a version
only when its window holds it (`/status.question_versions`).

THE TURN BESIDE ITS CLOSING (`open_work_data.py` owns it). A stored text is a closing's tail, the bytes every key and
label is made of. What a version reads beside it lives in three files keyed like the texts, each written by
`export-open-work`: the request, the facts and, for a closing past the tail, its opening and length
(`data/agent-open-work-closings.jsonl`). A Codex turn has no Claude transcript, and an old turn's may be gone: for
both, the session ledger holds the turn of every linked verdict, and the lab reads it read-only. `TurnSides.raw` is
the one builder of a raw turn, and every state the lab builds goes through it: training rows (`training_rows`, at the
served version), the rebuild a challenger trains on (`question.rebuild`), the bench's and the gate's held-out rows,
the sweep, scoring, the Claude voter, latency and stability. The served version reads none of what it is handed, so
none of those moves today.

The rebuild trains at the version's own window (`StateSpec.max_len` into laya's `TrainConfig`), and the gate asks a
candidate built at another version its own state of every row (`gate.asked_at`), never the served model's bytes.

```bash
uv run laya-lab export-open-work --limit 0 --root <archive>     # required first: with no opening kept, v5 is v3
uv run laya-lab question-challenger agent_open_work --version 5 --dry-run   # rows with a request, with a true
                                                                # opening, and how many overflow 512 tokens
uv run laya-lab question-challenger agent_open_work --version 6 --dry-run
uv run laya-lab question-challenger agent_open_work --version 2 # the control
uv run laya-lab question-challenger agent_open_work --version 5
uv run laya-lab question-challenger agent_open_work --version 6 --epochs 1   # MPS memory at 1,024 first
uv run laya-lab bench --labels merged --challenger <v5> --challenger <v6> --challenger <v2>
```

The rule is v3's, and 6 is served only if it also beats 5 paired. `golden/agent-open-work-long.jsonl` holds 24
agent-written closings past the tail with the verdict in the opening (the file's header owns why); the bench scores
every voter on it and prints the line, never into a results file, a verdict or the card, until the operator signs
batch-3 off. One caveat bounds what v5 can learn: the teacher labelled most rows from the tail alone (its labels are
keyed by it), so only about one row in six changes, and only operator-graded rows saw the whole message.

**Measured 2026-12-06: a no for both, by the rule** (`bench/results/2026-12-06.json`, `laya-fine-tune-q5`,
`laya-fine-tune-q6`). v5 against the served model: held-out ΔAUC −0.010 [−0.043, +0.022], accuracy 0.734 → 0.734;
golden ΔAUC +0.012 [−0.026, +0.050], accuracy 0.770 → 0.740. v6: held-out −0.020 [−0.051, +0.009], accuracy
0.734 → 0.700; golden −0.004 [−0.044, +0.036], accuracy 0.770 → 0.660. v6 is below v5 on every set, so the 1,024-token
window buys nothing here. The refit control (`laya-fine-tune-q2`) is −0.019 [−0.046, +0.007] held out and −0.041
[−0.068, −0.018] on golden. AUC, v5 against the control: 0.794 against 0.786 held out, 0.869 against 0.816 on golden.
Each challenger is scored at the code's cut, never swept: on golden v5 warns falsely 4 times where the served model
does 16, and misses 48 where it misses 30. The true opening reached 81 of the 516 training rows and 19 of the 84 record
held-out rows. On the long set (provisional, so a line and not a verdict), v5 reads what the tail cannot: AUC 0.944 and
v6 0.875, against 0.417 for the served model and 0.368 for the control. `QUESTION_VERSION` stays 2. Re-measure once
batch-3 is signed off and the rows past the tail are relabelled from the whole message.

## The panel: many questions, one line (`bench --panel`)

The served verdict is one question over one window of the closing message. The panel asks whether the same model
ranks turns better when the judgement is broken into parts: 7 questions of the request that opened the turn (a
question, a build, a bug, a plan, a document, a phase, more than one ask), 9 of the closing (the served question
unchanged, then: asks for a decision, asks the reader to act, a failure, a wait, finished and checked, an optional
offer, a skipped step, mainly an answer), and 2 re-asked of every window of the whole closing, so the middle of a long
message is read too. Twelve signals need no model: five read off the text, and the turn's facts (question v4's:
whether tests ran, passed or failed, files edited, a commit, a PR) as seven exact inputs, never a question. One L2
logistic line over the 30 numbers gives p(open). The questions, the windows, the signals and why the line is fitted out
of fold on the held-out rows: owned by `laya_lab/panel.py` — see the note there.

```bash
uv run laya-lab bench --labels merged --panel served --panel base
```

`laya-panel` (LAYA · 18 QUESTIONS in a legend) has the served model answer every question; `laya-panel-base` (LAYA ·
18 Q · BASE) has the base model answer the 17 new ones. Each prints its fitted weights (never written to the file) and a verdict against the served voter by the rule
above: the held-out ΔAUC interval sits above zero and golden accuracy does not fall. A panel costs every ask it makes:
its latency in the file is the sum for one turn. A store with no held-out rows has no panel, so the reproduce command
(the public set, the base model) is unchanged.

**Measured 2026-11-20: a no, by the rule** (`bench/results/2026-11-20.json`). `laya-panel`: held-out ΔAUC against the
served model −0.088 [−0.144, −0.035] (AUC 0.743 against 0.831), accuracy 0.772 → 0.690; golden ΔAUC −0.013 [−0.059,
+0.032], accuracy 0.770 → 0.745. `laya-panel-base`: −0.117 [−0.184, −0.058] held out (AUC 0.714) and −0.076 [−0.132,
−0.024] on golden. A turn costs about 750 ms against the served question's 61 ms. The second run that day, which
added the voters below, measured both again and moved neither number.

Why, from the run's own inputs. These were read after the fact on the same 171 rows, so they explain the verdict and
decide nothing; none is in the results file.
- **The new inputs rank near chance against these labels.** Alone, each request question scores AUC 0.51 to 0.56 and
  each fact 0.50 to 0.56. Re-asking over every window adds nothing to the served question (0.832 against 0.831): a
  stored closing is at most 2,000 characters, so there is little middle to read.
- **The fine-tune answers its own question whatever it is asked.** Its answer to "is it waiting on something still
  running" ranks 0.818; the base model's answer to the same question ranks 0.543.
- **On 171 rows the line pays for every input.** Fitted out of fold, the served question alone scores 0.820, the 9
  closing questions 0.801, all 30 inputs 0.743. No regularisation strength recovers it (the best is 0.755).
- **One shape did not lose:** the served verdict kept as it is, with the seven facts as corrections on top, scores
  0.843 against 0.831. That is inside the noise, and it was found by looking.

The limit is question v4's: most labels came from a teacher that read the closing alone, so a request or a fact cannot
predict a label it was never part of. Re-measure once rows are relabelled with both in view, and there are more of them.

### Three questions and no line (`bench --panel served/3q`)

The 18 questions lost to their own fitted line, so the second shape fits nothing: three questions of the closing,
equal weights. The served question; whether the closing asks the reader to decide or approve (a yes says open); whether
it says the work was finished and checked (a yes says done). A no to either of the last two is "cannot tell", never the
opposite verdict. `3q` answers with the most confident of the three votes, `3q-mean` with the equal-weight mean of
their logits. Nothing is fitted, so it scores a store with no held-out rows too. The votes and both rules: owned by
`laya_lab/panel.py` — see the note there.

```bash
uv run laya-lab bench --labels merged --panel served/3q --panel served/3q-mean
```

`laya-panel-3q` (LAYA · 3 QUESTIONS) and `laya-panel-3q-mean` (LAYA · 3 Q · MEAN); `base/3q` has the base model answer
the two new questions. Each prints, per set, what each vote was worth alone, and a verdict by the same rule.

**Measured 2026-11-20: a no, by the rule, and level with the served question** (`bench/results/2026-11-20.json`).
`laya-panel-3q`: held-out ΔAUC against the served model +0.015 [−0.012, +0.046] (AUC 0.846 against 0.831), accuracy
0.772 → 0.784; golden ΔAUC −0.025 [−0.065, +0.010], accuracy 0.770 → 0.750. `laya-panel-3q-mean`: +0.016 [−0.011,
+0.047] held out (AUC 0.847) and −0.008 [−0.036, +0.020] on golden, accuracy 0.770 → 0.745. The rule asks for a held-out
interval above zero and a golden accuracy that holds; neither rule clears either half. A turn costs 188 ms against 61 ms.

Why, from the votes the run printed (read on the same rows, so they explain and decide nothing):
- **The served question is the most confident vote on 92% of the held-out turns**, so on those the panel is the served
  verdict. The two rules differ by 0.001.
- **"Asks for a decision" ranks at chance alone** (AUC 0.47 held out, 0.49 golden), and says yes on 15% of the held-out
  turns. The fine-tune answers its own question whatever it is asked, as it did above.
- **"Finished and checked" carries a little** (0.61 held out, 0.57 golden): the one new vote that ranks above chance.

So three questions cost a quarter of what eighteen do and lose nothing past the interval, and they do not win. The
limit is the one above: one model trained on one question has one opinion.

## Tests

`cd lab && uv run pytest -q` (a few seconds). Every tree is synthetic, every text invented, and the suite
points the data and config roles at temp folders before any test runs, so no test resolves the operator's
store or takes their lease.
