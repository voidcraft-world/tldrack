<h1 align="center">Run&nbsp;more&nbsp;agents. Read&nbsp;fewer&nbsp;answers.</h1>

<p align="center">TLDRack brings Claude Code and Codex into one browser tab. Laya flags replies that need you.</p>

<p align="center">
  <a href="docs/architecture.svg"><img src="docs/architecture.svg" width="900" alt="Three self-improving loops. A model suggests a session name you can grade. Laya classifies replies and trains locally on your optional grades. Agents collect findings and lessons. After your review, agents can improve the harness and project."></a>
</p>

Give a coordinator a plan, run a playbook across projects, or jump into any agent’s terminal.
[Keep a lesson](bridge/README.md#lead-lessons) for future workers or turn it into a test or hook.

[Quickstart](#quickstart) · [Rack guide](#reading-the-rack) · [Playbooks](#playbooks) · [Laya](#local-review)

<table>
  <tr><th colspan="2">The rack</th></tr>
  <tr>
    <td colspan="2" align="center"><a href="docs/img/readme/rack-edited.webp"><img src="docs/img/readme/rack-edited.webp" width="850" alt="The rack shows sessions grouped by project on the left, the selected agent’s terminal in the center, and the 3D office, activity breakdown and plan progress on the right."></a></td>
  </tr>
  <tr><th>Playbooks</th><th>Plans</th></tr>
  <tr>
    <td align="center" width="50%"><a href="docs/img/readme/playbook-edited.webp"><img src="docs/img/readme/playbook-edited.webp" width="410" alt="A playbook with 13 connected steps. An agent prepares a before-and-after report for the next step, a human review. The sidebar shows how long each step took."></a></td>
    <td align="center" width="50%"><a href="docs/img/readme/plans-edited.webp"><img src="docs/img/readme/plans-edited.webp" width="410" alt="Plans grouped by project, with progress bars and two expanded plans showing individual steps and linked pull requests."></a></td>
  </tr>
  <tr><th>Laya review</th><th>ROC · 183 turns</th></tr>
  <tr>
    <td align="center"><a href="docs/img/readme/laya.webp"><img src="docs/img/readme/laya.webp" width="410" alt="The desktop review deck shows the prompt, the agent’s closing reply and Laya’s score. Grade the turn as Done, Read, Running or Needs you, or skip it."></a></td>
    <td align="center"><a href="docs/img/roc-four-models.light.png"><picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/roc-four-models.dark.png">
      <img src="docs/img/roc-four-models.light.png" width="410" alt="ROC curves on 183 held-out turns. AUC was 0.658 for Laya base, 0.822 for fine-tuned Laya, 0.893 for Claude Opus 5.5 and 0.895 for Claude Fable 5.2.">
    </picture></a></td>
  </tr>
</table>

Click an image to open it at full size. These sessions use optional features and configured devices.
The screenshots shorten one playbook title and two local paths.

[ROC methods and caveats](docs/VERIFIER.md) · [Image workflow](.claude/skills/readme-images/SKILL.md)

## Quickstart

You need git, tmux, ttyd, Node 22.18+, uv, zsh (macOS has it), and a logged-in Claude Code or Codex CLI.
macOS and Linux (Ubuntu 26.04) are tested: this section runs as written (`scripts/first_run.py`), on Linux
for every pull request and on both for every push to `main`. Laya needs about 2 GB of disk and is optional.

```bash
brew install tmux ttyd node uv                   # macOS
sudo apt-get update && sudo apt-get install -y tmux ttyd nodejs npm zsh \
  && curl -LsSf https://astral.sh/uv/install.sh | sh   # Linux (Ubuntu 26.04), instead of the line above
curl -fsSL https://claude.ai/install.sh | bash   # skip if you already have Claude Code or Codex
claude                                           # log in once, then /exit
```

```bash
git clone https://github.com/voidcraft-world/tldrack
uv tool install --editable ./tldrack/bridge   # puts `tldrack` on your PATH, running from this checkout
cd /path/to/your/project                      # new agents start in the directory you run `tldrack up` from
tldrack up                                    # builds the page the first time, then opens http://127.0.0.1:7682/
```

Open **Settings → SETUP** to install agent hooks and, optionally, Laya. Choose a project, then
click a profile or **Auto** to start a session there. The arrow beside a profile opens its
worktree, coordinator and usage options. Add projects under **Settings → Directories**.
Edit a directory there to choose an image in place of its name on the launch button, sidebar heading
and 3D office sign. Try the [TLDRack icon](docs/images/tldrack-icon.png) or use your own image.
The bridge saves a thumbnail. **Remove image** restores the name.

<details>
<summary><b>Setup, updates and troubleshooting</b></summary>

No Homebrew of your own (or one another account owns)? uv has its own installer:
`curl -LsSf https://astral.sh/uv/install.sh | sh`. tmux, ttyd and Node come from your package manager, and
another account's Homebrew reaches your PATH with `eval "$(/opt/homebrew/bin/brew shellenv)"`.

If `tldrack` is not found, run `uv tool update-shell` and open a new terminal. If startup fails, run
`tldrack doctor`. For occupied ports, use `export TLDRACK_PORT=7781 TLDRACK_STATUS_PORT=7791`.

Settings is also at `http://127.0.0.1:7682/settings.html`. **SETUP** installs missing hooks and Laya;
**FEATURES → LITE** reduces resource use. **PLUGINS** shows each plugin's load state and switch.
**Directories** stores project paths and the default across devices. Worktree and coordinator launches use the
bridge’s startup repository; their buttons explain limits.
An agent can ask for a change with [`tldrack settings`](bridge/README.md#settings-an-agent-asks-for). It shows as a card, and only
your press applies it.

**SETUP → UPDATE** pulls `main`, rebuilds the page and restarts the bridge; agent sessions keep running.
Optional **Auto-update** checks every five minutes. **Update check** only adds a notification dot.
Updates require a clean checkout on `main` and only fast-forward.

`tldrack up` leaves a running rack alone. `tldrack kill` stops the rack and keeps tmux sessions alive.
The rack is for one operator on one machine and has no login; see [SECURITY.md](SECURITY.md).

</details>

## Reading the rack

Hover a row’s mark for its meaning.

When a coordinator starts a plan, its dedicated planner appears above it in the rack. **Close?** beside
an idle planner means you can use its ✕ to close just that session. The coordinator and workers keep running.

| Mark | The row | Set by |
|:---:|---|---|
| 🙋 | **Needs you.** The agent asked a question, or wants a permission or a plan approved. A question stays marked until you answer, also while the agent waits in a loop, after its turn ended on it and once you opened the row | the agent's hooks, and the end of its last message |
| 📖 | **Answer to read.** You asked a question and the turn looks done. Open the row to read it | Laya, and your prompt ending in `?` |
| ☑️📖 &nbsp; ✅📖 | **Answer read.** The same answer once you opened the row: the 📖 stays beside the check | Laya, once you open it |
| ✅ | **Work looks done**, reply not opened yet | Laya |
| ☑️ | **Work looks done**, reply seen. The row moves to COMPLETE, unless it still works in a worktree. A playbook step that is done moves there too, unless that worktree has an open pull request | Laya, once you open it |
| 💬 | **Reply ready**, not opened yet. Laya is not sure the work is done, or no review model runs | the agent's hooks |
| ○ | **Idle.** You have seen the reply | the agent's hooks |
| 🆕 | **New session**, no prompt yet | the agent's hooks |
| ⏳ | **Background jobs still run** after the turn ended. Closing the session stops them | the bridge |
| 👂 | **Listening for worker updates**. Only `tldrack lead wait` is running. Safe to close. The lead catches up when you resume it | the bridge |
| 💤 | **Run paused**. Only the listener remains. Safe to close. The pause is saved | the bridge |
| 🤔 | **Working** | the agent's hooks |
| ◌ | **No status**: a plain shell, or an agent without hooks | — |
| 🖥️ | **Service**: a server you started from the rack, or a job that has ended | the rack |
| 🪫 | **Cut off by a usage limit** that still holds | the agent's hooks |
| 🔋 | **Cut off by a usage limit** that has reset: resume it | the agent's hooks |
| 🛑 | **Cut off by another API error** | the agent's hooks |
| 💀 | **Session gone**: tmux no longer has it | the bridge |

A row can carry one badge beside its mark:

| Marks | The row |
|:---:|---|
| 💬⚠️ &nbsp; ○⚠️ | **Work may remain.** Laya read the closing message as unfinished. Press ⚠️ to grade it: ⏸ not now, ✗ not open, ✓ still open |
| 💬⏳ &nbsp; ○⏳ | **Work is open, and it waits on this row's own child sessions**, not on you |
| 🤔🧱 &nbsp; ◌🧱 | **Stuck?** The same command failed 4 times this turn, or 20 minutes passed with no progress |

✅, ☑️ and 📖 never carry ⚠️: one closing message is either done or open. 🙋 and 💀 never carry a badge. A ⚠️ you
parked with ⏸ draws nothing until you next prompt that session.

### From branch to main

Under FIND, a chip counts the sessions at each step of their branch. Press one to list only those.

| Chip | The session's worktree | Its row's button |
|:---:|---|:---:|
| `NEEDS PR` | holds commits or uncommitted changes, with no open pull request | `PR` |
| `FIX PR` | has an open pull request that cannot merge: a conflict, a failed check, requested changes or a draft | `PR ✗` |
| `MERGE` | has any other open pull request. `✓` is ready now | `PR ✓` `PR ↗` |
| `CLEAN` | has landed: the worktree and its branch can go | `CLEAN` |

This needs `gh`, and a repository the worktree plugin serves. Sessions on the main checkout have no step, and a LEAD's
workers never count under `NEEDS PR`: their run opens theirs.

### Inspect a session

Select an agent and press **Inspect** below the session search, or right-click a robot in **3D View**
and choose **Inspect**. The robot's stack opens in the rack without switching the live terminal.
From the CLI, run `tldrack inspect SESSION`.

The execution stack follows the session's parents, worker step, latest tool and known work processes.
**Observations**
shows which report set the state and how it compares with the latest checks. Press **Refresh** for a
new reading. Process details need a verified Claude session and a recognized shell job. An unavailable
process count means the rack could not check.

**Settings → Features** has two independent switches.

- **Session inspector** starts on. Open it to read live details.
- **Incident capture** starts off. When enabled, ordinary rack snapshots record stuck sessions,
  stalled coordinator wakes and disagreements between a hook and the session index lasting at least 30 seconds.
  The bridge holds the latest 16 incidents across the rack in memory. Switching capture off or
  restarting the bridge clears them. The records exclude prompts, command lines and terminal text.

**Shared memory**, also off by default, lets agents record a bug they notice outside their task. **TO REVIEW** in the rack counts
what waits for you, and opens the findings page: there you group reports of one bug, confirm a fix and see when a solved
problem comes back. **FIX** there has an agent open a pull request for a problem. It is a session on your own plan, it starts
only when you press, and it merges and resolves nothing. [How findings work](bridge/README.md#findings) ·
[What FIX does](bridge/README.md#what-fix-does).

**Adversarial review**, also off by default, has a second model challenge what a session did: a pull request it
opened or merged, its whole branch, or its last finished turn. A review is one call on your own login, at
most 2.00 USD at list price, and nothing is sent until you switch it on, add a login and press REVIEW. Or switch on
**Automatic reviews** too, and each pull request the rack's sessions open gets one review, at most 40 a day
([how they work](bridge/README.md#automatic-reviews)). A call past the plan's limit would be billed if extra usage is on in your Claude account: the rack refuses near the limit, and
switching extra usage off there is the sure way. **LEAD lessons**, off by default too, starts a session that reads a finished
LEAD run and drafts at most one lesson from it, which you keep or drop. It is a session like any other, on your own plan, and
only your press on REFLECT, or on MAKE A LESSON in a problem that keeps being reported, starts one. **FIX** has an agent turn a
kept lesson into code. [How reviews are set up](bridge/README.md#adversarial-review-and-your-claude-plan) ·
[How lessons work](bridge/README.md#lead-lessons).

Choose **Replay** on an incident, or run `tldrack replay ID` using an ID from `tldrack inspect SESSION`.
Replay checks the recorded decision using its saved inputs. It never contacts the agent or reruns work.
Both commands accept `--json`.

## Playbooks

Use a **playbook** for a procedure you repeat across one or more projects. For example, update a client
and server in parallel, then test them together. The arrows on the board show which steps must finish first.
A **skill** tells one agent how to do a job and can be part of a step. Use a **plan** for a one-off project
that a LEAD and its workers will build.

Each playbook agent step starts in the CLI's automatic approval mode, as do the coordinator you
start from **PLANS** and its workers. A playbook step waits if no available account supports that mode.
If the coordinator can't start in that mode, the rack tells you why.

### Run your first playbook

1. Save a project under **Settings → Directories**. Turn on **Playbooks** under **Settings → Features**
   (experimental, off by default). Open **PLAYBOOKS** on the rack.
2. On the empty board, choose **Update dependencies**. If another playbook is open, press **+ New** first.
   Select your directory and press **Make the playbook**. Each directory gets its own agent step.
3. Select the step and read its **Instruction**. This starter asks the agent to propose updates, wait for
   your approval, then apply them and run tests. Edit the instructions as needed. The board saves automatically.
4. Press **RUN**, check the directories and add an optional note such as “Leave major upgrades for next week.”
   Press **START THE RUN**.
5. When a step asks a question, click it to open its session and answer there.
   For a **YOU** step, do the work yourself and press **DONE** on the board.

Playbooks default to **One at a time**. Choose **Parallel** in the editor for work that can safely
share directories. While a run is open, **Run another** starts a separate copy of the latest saved
version. Give each run a note to identify it. Select a run on the playbook card before pressing **STOP**.
Steps within one run still take turns in each directory.

**Tidy** groups steps by dependency and wraps long chains to fit the board. **Undo** restores the previous layout.

On a run’s board, press **Wrap** beside the zoom controls to fit long chains into rows. Follow the arrows across
each row and back along the next. Press **Wrap** again to restore the original view. The saved layout stays the same.

For a file you want to open from the board and run history, give the agent step an **Artifact** title
such as “Before and after” (`"artifact": "Before and after"` in JSON). The step stays open until the agent
delivers a workspace file through Agent Canvas, for example with
`tldrack playbook done --artifact report.html "Compared both versions."`, or you press **SKIP**.
The link opens the delivered version even after the session closes.

To repeat steps until a check passes, select the step that checks. Under **Repeat from**, choose that step or
an earlier one, and set the most rounds. If the result is not good yet, its agent asks for another round with
`tldrack playbook done "Two tests still fail." --again`. New sessions then run the steps again and read what the
last round came to. The arrow and the card show the round, and a step's panel lists its earlier ones. If the last
round still is not green, the loop ends, and the next step starts and is told so. **RUN** says how many rounds it approves.

On a running step, **tasks** counts the live agent’s own checklist when available. The count can change
or disappear as the agent works. Even a full checklist leaves the step open until someone settles it.
Sub-steps recorded with `tldrack playbook sub` stay in the run history.

**RUN approves only what the steps say.** **ASK FIRST** tells the agent to show its plan and wait for a yes.
ASK FIRST and the other rules in the brief are instructions to the agent. The rack does not enforce them.
The agent's actual permissions depend on its CLI, permission mode and account. **STOP** prevents further
steps from starting. Sessions already at work continue.

Click a playbook title in the rack to open its board and step details beside the session list. The chevron folds or
expands its sessions. **Run timing** shows when steps ran side by side. Each bar covers the latest attempt at a step, or one round of it.
Select a row to see its result, or open its session to return to the terminal. When the run ends,
press **Close sessions** twice to close only that run’s idle sessions. Busy sessions and those waiting for you stay open.

A minute after a step is checked off, its idle session closes. The result stays on the board, and **↺** reopens the
session. One that you have open, starred, paused or wrote to again stays. So does one that asks you something,
holds a line you did not send, or has an open pull request from its worktree. To keep them all, turn off
**Close finished playbook steps** under **Settings → Features**.

To test the client and server together, drag a saved directory onto the board while editing. Under
**Runs after**, select both update steps. The new agent gets their one-line results in its brief.

For a custom procedure, choose **DESCRIBE IT**, describe the work, pick a directory and confirm **START A SESSION**.
**Being written** keeps that session on the page, says when it waits for your answers and opens it.
An agent asks questions in that session and proposes a draft. Review it under **Drafts**. Only **ACCEPT** makes
it a playbook. You still choose when to run it.

To change a playbook, or ask about it, open it and press **ASK FOR A CHANGE**. An agent's terminal opens under
the board, and you keep talking to it there. A line over it says what waits for you, and **HIDE TERMINAL** puts it
away. A step it proposes shows on the board as a gray, dashed **ghost**
where it would go: **APPROVE** adds it, **DISMISS** drops it. This also works while the playbook runs. Then you choose
**THIS RUN ONLY**, for a one-time step, **LATER RUNS ONLY** or **BOTH**. A step that has begun waits for nothing new.
You can drag cards while a proposal waits. Its preview stays visible and approval keeps the cards you moved.
If you change the instructions, connections or other playbook content, ask for a fresh proposal.

**Archive**, on the selected playbook card, takes a playbook you no longer need off the page. Its versions and runs are kept:
open **Archived** and press **BRING BACK** to return it. **Delete playbook** removes one for good, with its
versions, runs and drafts. It waits until no run is open and no session of it is at work.

The terminal's **PLAYBOOKS** menu replaces **SYNC** and **DEPS**. A green dot marks a running playbook.
Choosing one opens its board with the matching directory marked **Your pane**. It starts nothing.
[How to request the skills by name](plugins/claude-skills/README.md#tiers).

## Local review

Laya reviews finished turns locally. Your grades tune it on your machine; 40 labels, with at least
10 of each kind, are enough for a first fine-tune. `tldrack laya status` shows your progress.

Your notes tune it too: a short markdown file where you say what you care about, which the teacher reads
when it labels (`lab/README.md` § Operator notes).

### How much work did a ✅ hide?

On 189 real turns written for the operator, drawn at random and graded blind, Laya put a ✅ on
**8 of the 66 turns that were still running or needed the operator** (12 per 100, 95% interval
5 to 22) and on 37 of the 123 that were finished (30%, 22 to 39). All 8 of those misses were
turns that needed the operator. None was a turn with an agent still running (0 of 41).

One of seven systems, a Kev-0.8B fine-tuned on a Mac, stayed inside our limit of 5 misses per
100 open turns. It missed 3 of 66 (4.5 per 100, 95% interval 0.9 to 12.7) and checked off
35 of 123 finished turns (28%, 21 to 37). **That does not prove it safe.** On turns from
conversations no model had trained near, it was over the limit, missing 3 of 41.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/evals/figures/missed-work.dark.png">
    <img src="docs/evals/figures/missed-work.light.png" width="832" alt="Misses on open turns against checks on finished turns. Only tuned Kev-0.8B met the measured limit. No system proved it could stay inside.">
  </picture>
</p>

*[Blind final test](bench/studies/2026-12-29.json) · 189 turns graded by one operator.
Questions and thresholds were fixed before grading. Exact 95% intervals treat turns as
independent, though some share a conversation.*

### Do invented turns predict real ones?

Kev-4B scores an AUC of **0.97 on our 200 invented turns** and **0.69** (0.61 to 0.77)
on 189 real turns drawn at random and graded blind. AUC measures how well the model ranks
open turns above finished ones across thresholds.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/evals/figures/gap.dark.png">
    <img src="docs/evals/figures/gap.light.png" width="832" alt="Kev-4B with the usual open-work question. AUC fell from 0.966 on invented turns to 0.694 on blind operator grades.">
  </picture>
</p>

*[Same open-work question](bench/studies/2026-12-29.json) · 200 invented turns and 189
turns graded blind by one operator. The 95% intervals resample whole conversations.
The Kev-4B “offer” variant in the first chart used a different question.*

Fine-tuned Laya scored **0.74 AUC** (95% interval 0.66 to 0.82) on the blind sample.
Its **0.822** in the [November 26, 2026 comparison](bench/results/2026-11-26.json) above comes
from 183 held-out turns with mostly model-made labels. Claude Opus 5.5 and Claude Fable 5.2
answered those same turns. The [December 6 ROC](docs/evals/figures/roc.light.png) covers
207 turns and focuses on Laya variants. Most labels in that comparison also came from models.
The real turns stay private. The [public suite](lab/golden/agent-open-work.jsonl) contains only invented cases.

[Results and caveats](docs/VERIFIER.md) · [Reproduce](docs/REPRODUCE.md) ·
[Model card](docs/MODEL_CARD.md) · [All evals](docs/evals/)

## What is optional

Everything below is off until you turn it on. **Settings → FEATURES** has the switch for each, and
`tldrack doctor` lists them in the terminal.

| | Adds | Turn on |
|---|---|---|
| [Playbooks](#playbooks) | run a saved procedure across projects | Settings → Features → Playbooks |
| [Project map](docs/PROJECT_MAP.md) | trace a finished result to its sources and compare what to check next | Settings → Features → Project map, then enroll a repository |
| **Ollama** | a local model suggests the next step for a finished session | Settings → FEATURES → Next step |
| **Agents open their pull requests** | an agent whose turn ends with work and no pull request is asked once to open it, or to say why not | Settings → FEATURES |
| **ntfy** | a push to your phone when an agent has waited on you a while | `tldrack notify --init` once, then its switch in Settings |
| **An Android phone** | grade Laya's verdicts from the phone, over USB | [`android/README.md`](android/README.md) |

## Where to read next

[Search the rack](docs/RETRIEVAL.md) for cited project decisions, tracked code, memory and local conversation history.
[Local semantic search](docs/RETRIEVAL.md#local-semantic-search) can also find paraphrases.

- [`bridge/README.md`](bridge/README.md): ports, where files go, optional parts, plugins.
- [`plugins/README.md`](plugins/README.md): what each plugin adds and which are on by default.
- [`plugins/laya/README.md`](plugins/laya/README.md): what Laya is, and how it learns from your grades.
- [`lab/README.md`](lab/README.md): the fine-tune, the golden suite, the bench.

## Credits

tldrack stands on excellent open-source work. [`docs/INSPIRATIONS.md`](docs/INSPIRATIONS.md) names the
projects it learned from, and [`NOTICE`](NOTICE) the ones it contains.

The logo was rendered with [Afterglyph](https://github.com/winchxyz/afterglyph) by winchxyz
([MIT license](docs/images/LICENSE.afterglyph)).

## License

MIT. See [`LICENSE`](LICENSE).
