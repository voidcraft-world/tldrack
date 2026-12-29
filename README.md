<h1><a href="docs/images/tldrack-lockup.webp"><img src="docs/images/tldrack-lockup.webp" width="200" alt="TLDRack"></a></h1>

**Run more agents. Read fewer answers.** Coordinator agents execute plan files and queue questions
while a local model flags what actually needs your attention.

<p align="center">
  <a href="docs/images/tldrack-infographic-v6.webp"><img src="docs/images/tldrack-infographic-v6.webp" width="832" alt="TLDRack: a coordinator and its workers run alongside independent Claude Code sessions. A local model reviews finished turns and flags what needs you. The overview also shows the rack's services and devices, and illustrates the experimental script runner."></a>
</p>

<table>
  <tr><th>TLDRack</th><th>TLDRack · annotated</th></tr>
  <tr>
    <td align="center"><a href="docs/img/readme/rack-live.webp"><img src="docs/img/readme/rack-live.webp" width="410" alt="A live TLDRack session with the selected coordinator and its workers on the left, the agent terminal in the center, and the 3D office and run progress on the right."></a></td>
    <td align="center"><a href="docs/img/readme/rack-live-annotated-edited.webp"><img src="docs/img/readme/rack-live-annotated-edited.webp" width="410" alt="Nine numbered callouts identify the launch controls, coordinator and workers, services, devices, terminal, 3D office, session details, the run progress and canvas area, and the adjacent shelf for generated files such as HTML reports."></a></td>
  </tr>
  <tr><th>THE LOOP</th><th>ROC · Laya, Opus and Fable · 2026-11-26</th></tr>
  <tr>
    <td align="center"><a href="docs/architecture.svg"><img src="docs/architecture.svg" width="410" alt="A local or subscription model suggests session names, which you grade as correct or incorrect. Agent hooks report finished turns to the bridge, and your turn grades tune the local review model."></a></td>
    <td align="center"><a href="docs/img/roc-four-models.light.png"><picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/roc-four-models.dark.png">
      <img src="docs/img/roc-four-models.light.png" width="410" alt="ROC curves on 183 held-out turns. AUC was 0.658 for Laya base, 0.822 for fine-tuned Laya, 0.893 for Claude Opus 5.5 and 0.895 for Claude Fable 5.2.">
    </picture></a></td>
  </tr>
</table>

The live screenshot includes configured host controls. The script runner shown in the infographic is experimental and off by default.
[Image workflow](.claude/skills/readme-images/SKILL.md) · [ROC methods and caveats](docs/VERIFIER.md).

<details>
<summary><b>Laya review · desktop and Android</b></summary>

<table>
  <tr><th>Desktop</th><th>Android</th></tr>
  <tr>
    <td align="center"><a href="docs/img/laya-review-desktop.webp"><img src="docs/img/thumbs/laya-review-desktop.webp" width="410" alt="Laya review on the desktop: a session's prompt, closing message, local-model score and tap-only grade buttons."></a></td>
    <td align="center"><a href="docs/img/laya-review-android.webp"><img src="docs/img/thumbs/laya-review-android.webp" width="124" alt="Laya review on Android: grade counts, a finished turn with its score, and tap-only grade buttons."></a></td>
  </tr>
</table>

</details>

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
**CLAUDE** or **CODEX → HERE** to start a session. Add projects under **Settings → Directories**.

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
most 2.00 USD at list price, and nothing is sent until you switch it on, add a login and press REVIEW. A
call past the plan's limit would be billed if extra usage is on in your Claude account: the rack refuses near the limit, and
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

**RUN approves only what the steps say.** **ASK FIRST** tells the agent to show its plan and wait for a yes.
ASK FIRST and the other rules in the brief are instructions to the agent. The rack does not enforce them.
The agent's actual permissions depend on its CLI, permission mode and account. **STOP** prevents further
steps from starting. Sessions already at work continue.

Click a playbook title in the rack to open its board and step details beside the session list. The chevron folds or
expands its sessions. **Run timing** shows when steps ran side by side. Each bar covers the latest attempt at a step.
Select a row to see its result, or open its session to return to the terminal. When the run ends,
press **Close sessions** twice to close only that run’s idle sessions. Busy sessions and those waiting for you stay open.

A minute after a step is checked off, its idle session closes. The result stays on the board, and **↺** reopens the
session. One that you have open, starred, paused or wrote to again stays. So does one that asks you something,
holds a line you did not send, or has an open pull request from its worktree. To keep them all, turn off
**Close finished playbook steps** under **Settings → Features**.

[![A running playbook. The client tests are running, the server agent has a question, and integration tests and a manual review are waiting.](docs/images/playbooks.webp)](docs/images/playbooks.webp)

*The real board with invented projects and run data. The integration test waits for both updates.*

To add a step like the integration test, drag a saved directory onto the board while editing. Under
**Runs after**, select both updates. The new agent gets their one-line results in its brief.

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

The [November 26 comparison](bench/results/2026-11-26.json) above scores Laya, Claude Opus 5.5
and Claude Fable 5.2 on the same 183 held-out turns. The [December 6 ROC](docs/evals/figures/roc.light.png)
covers 207 turns and focuses on Laya variants. Most labels came from models. The turns stay private.
The reproducible public suite contains 200 invented cases.

Your notes tune it too: a short markdown file where you say what you care about, which the teacher reads
when it labels (`lab/README.md` § Operator notes).

<details>
<summary><b>What your labels buy</b>: the base model against each fine-tune, metric by metric</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/evals/figures/labels-buy.dark.png">
    <img src="docs/evals/figures/labels-buy.light.png" width="832" alt="What your labels buy: AUC, cost and Brier score of the base model and of each fine-tune on the same held-out rows, each with its 95% interval">
  </picture>
</p>

</details>

[Results and caveats](docs/VERIFIER.md) · [Reproduce](docs/REPRODUCE.md) ·
[Model card](docs/MODEL_CARD.md) · [All evals](docs/evals/)

## What is optional

Everything below is off until you turn it on. **Settings → FEATURES** has the switch for each, and
`tldrack doctor` lists them in the terminal.

| | Adds | Turn on |
|---|---|---|
| [Playbooks](#playbooks) | run a saved procedure across projects | Settings → Features → Playbooks |
| **Ollama** | a local model suggests the next step for a finished session | Settings → FEATURES → Next step |
| **Agents open their pull requests** | an agent whose turn ends with work and no pull request is asked once to open it, or to say why not | Settings → FEATURES |
| **ntfy** | a push to your phone when an agent has waited on you a while | `tldrack notify --init` once, then its switch in Settings |
| **An Android phone** | grade Laya's verdicts from the phone, over USB | [`android/README.md`](android/README.md) |

## Where to read next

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
