# @tldrack/schemas

The zod contracts that tldrack's bridge, plugins and pages agree on. Each wire the rack reads has one TypeScript
owner here. The Python side keeps a twin of each, and `tests/twins.test.ts` reads those twins so the two cannot
drift apart.

```ts
import { decideRequestSchema, read_systemone_response } from '@tldrack/schemas/decide.ts';
import { benchResultsSchema } from '@tldrack/schemas/bench-results';
```

Every module imports `zod` and its own siblings, nothing else, so a browser page, a Node CLI or a host's server
can load any of them. Responses use zod's default strip, so a newer bridge never breaks an older page. Requests
and on-disk rows are strict. `project-map` is strict in its replies too: its header says why.

| Module | Holds |
|---|---|
| `decide` | Typed decisions: questions, answers, the `/v1/systemone` reader, surface names, the rack's surfaces, the Laya ledger and landing rows |
| `laya-review` | The Laya REVIEW deck, its RECENT list, OPS state and the operator's answer log |
| `bench-results` | One eval results file, `bench/results/<date>.json`. Aggregates only |
| `study-results` | One decision study's figures in blocks, `bench/studies/<date>.json`, each with its own protocol and turns. Aggregates only |
| `agent-canvas` | Typed canvas documents, blocks and questions |
| `launch-directories` | Saved project shortcuts and the default launch directory |
| `plan` | Plans, progress, plan requests and session checklists |
| `playbook-session` | What a session's row says of the playbook step it holds: ids and the two titles |
| `playbooks` | Procedures the operator repeats, as steps on a board (`/playbooks`): playbooks and their versions, playbook runs and the state changes of their steps, the operator's actions, the verbs of a step's agent, drafts, and what a run learned. No route serves it yet |
| `project-map` | What a project's work led to: sources, results, decisions and ideas, the links between them and how each is known, a selection, the requests and replies about them, and the rules of what may be said. It keeps missing evidence, unavailable sources and open questions apart. The bridge serves the projects and their enrollment, the runs, a selection, a source, a history and a search at `/map`. The requests about ideas are `unsupported` there for now |
| `map-cards` | What a turn says came of its own work: the card that `tldrack turn result` writes at `/turn/result`, its receipt and its refusals, and the ops of `/map` about cards: one result with the sources that it cites, how a card stands and what else its session left, the list of cards, and the messages of a turn, which only the operator reads |
| `map-catch-up` | The operator’s digest and complete history between review boundaries, with the latest worker investigation and any gaps |
| `map-digest` | What is worth reading today of a project of the map: at most so many cards a day over all projects, each with its reason, whether it was seen, and the limit. Ops of `/map`, for the operator alone |
| `map-timeline` | Operator-only feature history at a date, with a decision tree and dated file references |
| `map-direction` | How wide and how deep the work of a project of the map went, over two windows of the same length: the features that it touched of all that there are, the decisions and checks of each in their order, the own work of each and that with all below it, where shared work counts once, what does not count with why, and what only a moved border changed. Ops of `/map`, for the operator alone |
| `map-features` | The features of a project of the map: the operator's list with its versions, the path globs and overrides of each, what belongs to them and what to none, what another list would move, and the acceptance of one. Ops of `/map`: a session may look and try, and only the operator accepts |
| `map-cases` | Which cases of a goal of the map something shows, which nothing does and which cannot be told: each record beside a case with what the operator made of it, when and how it was measured, and where it is, and what is near a case and was not read against it. Ops of `/map`, for the operator alone |
| `map-goals` | What a project of the map is for: the operator's goals with their cases, what each leaves out, whom it is with and what it links, in the order that is their priority, as they are or as they were when a decision was made, and how each is written down, revised, split, ordered and undone. Ops of `/map`, for the operator alone |
| `map-idea-links` | Operator-only links from questions to goals and findings. Each link can be removed without changing either record. |
| `map-links` | Inspect visible evidence for a link and record or undo an operator correction |
| `map-erase` | Erase one text of a project of the map for good, in every version of everything that says it: a preview with each place that has the words and what the erase does not reach, and the press that puts a marker with the time there. There is no undo. Ops of `/map`, for the operator alone |
| `map-older` | The texts of a thing of the map that only an earlier version has, each with the address that `map-erase` takes, so that the operator can choose one to erase. An op of `/map`, for the operator alone |
| `map-near` | Evidence near a repository path for `tldrack map near <path>`. The caller’s pane determines the project |
| `map-playbook` | The operator chooses a playbook version and saved directory for an approved check. A project pane submits the draft, and its receipt opens it for review in PLAYBOOKS. Ops of `/map` |
| `map-proposals` | One follow-up of a goal of the map as a text that the operator can hand on: the words that may travel, the evidence for and against, who else asks the same, the plan step that would get it, and each approved version with what of it no longer holds. An approval starts nothing. Ops of `/map`, for the operator alone |
| `map-handoff` | One approved text on its way to a plan step: what the operator is shown before the command is run, and what `tldrack plan note --handoff` is given for the reference. Neither op changes anything. Ops of `/map` |
| `map-followup` | What came of an approved text, back beside its question: the words as they were approved, the work and playbooks that it reached, the results with the operator's readings, what that changed of the case, what is uncertain and what is next. It changes nothing, and only a result that the operator read answers. An op of `/map` |
| `map-questions` | The question of a project of the map that is worth answering next, and at most two about something else: what is at stake, why now, the check, what either outcome leads to, when to stop, and what put it first. It also counts what was left out, by why. An op of `/map`, for the operator alone |
| `map-return` | Where the operator left a project of the map: the last question or piece of evidence that they opened, and the revision that they reviewed it to. The two move apart, each at a revision of its own, and each can be undone, cleared or forgotten. Ops of `/map`, for the operator alone |
| `map-revisit` | The closed branches of a project of the map that something contrary came against since: why each was closed, the new fact and how it is known, what is still not shown, and the next check. An invitation that changes nothing, and how the operator dismisses one or brings it back. Ops of `/map`, for the operator alone |
| `map-trial` | The trial of the map in one project: its rules, the finished work that it is judged by and what that still lacks, how each case was read, what the operator said of a record, and the separate consent to look at later replies. Ops of `/map`, for the operator alone |
| `map-tried` | What a result of the map was tried against: the findings, the reviews and the lessons of its runs, each with its verdict, the reason and what both rest on. An op of `/map`, for the operator alone: no worker or LEAD learns that there is any |
| `project-map-ids` | The project and record ID patterns for links. `project-map` also exports both. |
| `script-runs` | Recent script runs, call traces and source replies |
| `agent-history` | The session ledger's search, conversations and REVIEW thread join |
| `lead` | LEAD runs, steps, the reviews a run may use, and the decision inbox |
| `lessons` | What a reflection on one finished LEAD run, or on one reported problem, reads and answers, and the wire of `/lessons`: stored lessons and their states, the operator's actions, what a step was given, wrong reports, counts and pages. It also says when a lesson became code (`applied`), whether it came back, and whether it keeps recurring, which no bridge sends yet. The bridge serves the reads and the operator's actions; a kept lesson reaches a step in its worker's brief |
| `next-step` | The suggested next step on a finished turn |
| `resource-lease` | The lease on a machine's GPU memory, Claude login and CPU |
| `closed-sessions` | Recent closes the rack can reopen |
| `cloud-host` | Rented machines in DEVICES: what the operator's own list command prints, and what `/plugin/devices/state` carries as `cloud` |
| `missions` | Missions and their members |
| `rack-metrics` | Local interaction measurements |
| `session-lineage` | Spawn identity |
| `session-tells` | Messages between the rack's sessions (`/tells`): a send and its receipt, whom a session can reach, and the operator's log |
| `settings` | The rack's settings as a list, an agent's request to change some, and the operator's decision (`/settings`): what each setting takes, does and costs, a request and what became of each line, and a browser's report of its own settings |
| `shared-memory` | Scoped, revisioned values the rack's sessions share (`/memory`), and how the browser pages them |
| `code-map` | The Code page's repositories, files and file text (`/plugin/code-map`) |
| `stats` | What TLDRack itself uses (`/stats`): its model calls, Laya's calls, CPU and memory |
| `findings` | Bugs kept until the operator decides (`/findings`): submissions, promoted notes, problems (findings grouped under one head), fix claims, decisions, matches, history and counts |
| `finding-parts` | The parts of `findings` that the project map's wire shares: text, links, ids, revisions and paging. `findings` exports it too |
| `fixes` | One agent's job on one problem or lesson (`/fixes`), and whether a fix has landed: the job and its states, the operator's start, stop and limit, the verbs of a job's session with its brief, the suggested repository, pages and counts. No route serves it yet |
| `reviews` | Reviews of a finished turn (`/reviews`): the pinned target and packet with what its list of changed files is worth, the reviewer's strict answer, the report, its status, freshness and saves. And the automatic ones: whether they run, what holds them, what each day used, and the daily limit |
| `review-summary` | The part of `reviews` a LEAD run's wire shares: ids, limits, counts and reasons. `reviews` exports it too |
| `task-groups` | Worktree task groups |
| `topic-labels` | The NAME card's verdicts on a session's auto name |

## Surfaces belong to the host

A decision surface is the feature that asks. The package names the rack's own surfaces (`agent_open_work`,
`coordinator`). The wire, the ledger and the review deck accept any surface whose name matches
`DECIDE_SURFACE_NAME`. A host that adds surfaces keeps its own registry of them: their labels, where each
one runs and which provider answers it. That registry imports these types.

## The fixtures

`bench/results/fixture.json` holds invented numbers for building the EVALS page before a real bench has run.
`scripts/bench-fixture.ts` writes it from a seeded generator, and a test checks that the committed file
matches the generator's output. To change the fixture, edit the generator, never the JSON.

`bench/studies/fixture.json` is the same for study charts. The lab's own exporter writes it from two invented runs
(`lab/tests/study_fixture.py`), so reading it here checks the Python writer against `studyResultsSchema`.

```bash
npm test                        # node --test tests/*.test.ts
npm run typecheck               # tsc, no emit
node scripts/bench-fixture.ts   # rewrite bench/results/fixture.json
(cd ../lab && uv run python tests/study_fixture.py)   # rewrite bench/studies/fixture.json
```
