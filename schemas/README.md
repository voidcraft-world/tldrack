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
and on-disk rows are strict.

| Module | Holds |
|---|---|
| `decide` | Typed decisions: questions, answers, the `/v1/systemone` reader, surface names, the rack's surfaces, the Laya ledger and landing rows |
| `laya-review` | The Laya REVIEW deck, its RECENT list, OPS state and the operator's answer log |
| `bench-results` | One eval results file, `bench/results/<date>.json`. Aggregates only |
| `agent-canvas` | Typed canvas documents, blocks and questions |
| `launch-directories` | Saved project shortcuts and the default launch directory |
| `plan` | Plans, progress, plan requests and session checklists |
| `script-runs` | Recent script runs, call traces and source replies |
| `agent-history` | The session ledger's search, conversations and REVIEW thread join |
| `lead` | LEAD runs, steps, the reviews a run may use, and the decision inbox |
| `lessons` | What a reflection on one finished LEAD run reads and answers: the packet, the verdicts and the drafted lesson. No route serves it yet |
| `next-step` | The suggested next step on a finished turn |
| `resource-lease` | The lease on a machine's GPU memory, Claude login and CPU |
| `closed-sessions` | Recent closes the rack can reopen |
| `missions` | Missions and their members |
| `rack-metrics` | Local interaction measurements |
| `session-lineage` | Spawn identity |
| `shared-memory` | Scoped, revisioned values the rack's sessions share (`/memory`), and how the browser pages them |
| `findings` | Bugs kept until the operator decides (`/findings`): submissions, promoted notes, decisions, history and counts |
| `reviews` | Reviews of a finished turn (`/reviews`): the pinned target and packet, the reviewer's strict answer, the report, its status, freshness and saves |
| `review-summary` | The part of `reviews` a LEAD run's wire shares: ids, limits, counts and reasons. `reviews` exports it too |
| `task-groups` | Worktree task groups |
| `topic-labels` | The NAME card's verdicts on a session's auto name |

## Surfaces belong to the host

A decision surface is the feature that asks. The package names the rack's own surfaces (`agent_open_work`,
`coordinator`). The wire, the ledger and the review deck accept any surface whose name matches
`DECIDE_SURFACE_NAME`. A host that adds surfaces keeps its own registry of them: their labels, where each
one runs and which provider answers it. That registry imports these types.

## The fixture

`bench/results/fixture.json` holds invented numbers for building the EVALS page before a real bench has run.
`scripts/bench-fixture.ts` writes it from a seeded generator, and a test checks that the committed file
matches the generator's output. To change the fixture, edit the generator, never the JSON.

```bash
npm test                        # node --test tests/*.test.ts
npm run typecheck               # tsc, no emit
node scripts/bench-fixture.ts   # rewrite the fixture
```
