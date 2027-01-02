# tldrack bridge

The rack's server. It runs your coding agents in tmux, serves each session to the browser through
[ttyd](https://github.com/tsl0922/ttyd), and tells the rack page what every agent is doing: working,
waiting on you, or done. Everything listens on loopback only.

It is a host built on the public bridge core, [`voidcraft-world-bridge`](https://pypi.org/project/voidcraft-world-bridge/)
(the guards, the plugin host, `/snapshot`), and adds the terminal, agent and status routes.

## Start

```bash
brew install tmux ttyd          # or your package manager's
cd my-project
tldrack up                      # from a checkout: uv run --project /path/to/tldrack/bridge tldrack up
```

`tldrack up` starts tmux, ttyd and the bridge, builds the page (`ui/dist`) when it is missing, and
opens `http://127.0.0.1:7682/`. Run it again any time: a bridge that is up is left alone. New
sessions start in the directory you ran it from.

```bash
tldrack doctor                  # what this machine has, what is missing, and the fix for each
tldrack hooks --install         # let your agent CLIs report their state to the rack
tldrack status                  # is a bridge running, its pid, who started it
tldrack kill                    # stop the bridge; tmux sessions survive
```

A restart is `tldrack kill && tldrack up`. Every session reattaches.

## Updating

tldrack runs from its checkout, so an update is three steps: the checkout moves, the page is rebuilt
from it, and the bridge restarts into the new Python. Doing only the first by hand shows the old rack.

Open **Settings → Setup & updates**. Press **CHECK NOW** to fetch the latest state of
`origin`. When an update is available, press **UPDATE** and then **UPDATE?** to confirm.
When the remote's main branch has moved, the bridge takes these actions.

1. fast-forwards the checkout (`git merge --ff-only`);
2. rebuilds `ui/dist` beside the old one and swaps it in only if the build finished;
3. installs the Python packages `bridge/uv.lock` pins, by hash, into the environment the bridge runs
   in, when one is missing or older or the pull changed the lock (`uv` must be on the bridge's PATH;
   without it, or if the install fails, the bridge is not restarted and the card says why);
4. imports the new code in a child process, and only if that works, restarts the bridge in place: the
   same process becomes the new code, so whatever started it (your terminal, tmux, a supervisor app)
   never sees it exit. tmux sessions and their agents are untouched.

It pulls only when the checkout is on the remote's main branch, with no uncommitted change to a tracked
file and no commit the remote lacks. Otherwise the card says what is in the way and changes nothing.

Nothing asks the remote on a timer until you switch it on, so a rack you just installed makes no
network request you did not press a button for. Two switches, both off to start:

- **Update check** (FEATURES): one `git fetch` every five minutes. When main has moved, the rack's ⚙
  shows a dot and you press UPDATE.
- **Auto-update** (Setup & updates, or Features): the same check, then the update itself with no click. It
  never acts on a checkout with an uncommitted change, and does not retry a failed run until the
  checkout or the remote moves.

`GET /update` is what the card reads; `POST /update {"action": "check" | "apply"}` is its two buttons,
and takes a press from the rack's own page only (`tldrack/decision_secret.py`).
`"restart"` is the same route's third action, which a shell on this machine may send too: the
PLUGINS tab's RESTART BRIDGE, the end of an update alone (step 3 when packages are behind, then the restart). The view's `last_run` says which kind of run wrote its `error` and `waiting`.
A restart waits while a plugin is busy, and while an [adversarial review](#adversarial-review-and-your-claude-plan) that was sent is
running: stopping it would waste what it used. `waiting` names what it waits for. Meanwhile the
[automatic reviews](#automatic-reviews) make room for it, for 15 minutes at most.

The page does the rest. **Settings** (the ⚙ in the rack, or `/settings.html`) shows the same checks
as `tldrack doctor` with a button beside each one a request can fix, installs the hooks and Laya,
and holds every switch below.

## Which account gets the next session?

`tldrack profiles --routing` shows the same account order a coordinator sees in
`tldrack lead status`. Read each percentage as **remaining**. A question mark means
the rack has no current reading. The launch chips show **used** percentages.
Hover over a chip for the plan and limits.

The rack reads Claude's plan from `claude auth status` at startup for active profiles
and again during billing checks. Codex supplies its plan with its last live quota
reading. The bridge exposes recognized plan names only. The plan name alone cannot
establish whether a five-hour cap applies.

If you know an account has no five-hour cap, add `"five_hour_limit": false` to
that profile in [profiles.json](#individual-path-overrides) and restart the bridge.
Remove the field to return to the default. A live five-hour meter always takes
precedence. Weekly limits, actual cutoffs and work already running still count.
A manual reset counts once the provider reports the new usage.

Claude can report the legacy `max_20x` identifier for
[Ultra](https://support.claude.com/en/articles/17728952-what-is-the-ultra-plan).
Ultra provides 10× Pro weekly usage. Only verified Ultra accounts lose the
five-hour cap. [Max](https://support.claude.com/en/articles/11049741-what-is-the-max-plan)
provides 5× Pro weekly usage, so AUTO weights Max 5x at 0.5 alongside an enabled
Ultra account. Other profiles default to 1. Set `"capacity": 1`, for example,
to give a profile the standard weight.
An explicit weight wins. A coordinator's configured `routing.json` order and
quota floors still take precedence over AUTO.

## Running lighter

**Settings → Features** lists what each part costs and what changes when you turn it off.
**LITE** turns off a selection of features. Switch plugins on the **PLUGINS** tab.

| Switch | Off means | Applies |
|---|---|---|
| Code watch | the bridge stops hashing its own source every 5 s | at once |
| Agent CLI cross-check | no `claude agents --json` run every 15 s | at once |
| Session ledger ingest | no timed ingest; INGEST NOW still works | at once |
| Session inspector | live explanations and execution chains are hidden | at once |
| Incident capture | collection stops and retained incidents are cleared | at once |
| Shared memory | no MEMORY on the findings page, and FINDINGS only for the reports of reviews while Adversarial review is on. Agents can record nothing, and no fix job starts or answers. What is stored stays | at once |
| Session messages | no session can send another a message, and no MESSAGES on the findings page. What still waits is taken back. Stored messages stay | at once |
| Adversarial review | no REVIEW, and no review can start, automatic or pressed; one that is running is cancelled. Stored reports stay | at once |
| Automatic reviews | paused: no pull request is reviewed by itself, and a review that was sent finishes. REVIEW works as before, and a LEAD run still gets the reviews you chose for it | at once |
| LEAD lessons | no LESSONS on the findings page, no lesson in a worker's brief, and no reflection can start; one that is running is cancelled, and its session stays open. Stored lessons stay | at once |
| [Playbooks](../README.md#playbooks) | hides the board and refuses playbook requests. Open runs wait, existing sessions continue | at once |
| Close finished playbook steps | the session of a finished step stays until you close it | at once |
| [Project map](../docs/PROJECT_MAP.md) | `/map` refuses requests from the page and every session. [Saved work](#project-map-storage-and-recovery) stays on disk | at once |
| A plugin, by name | it is not mounted: its routes and its part of the page are gone | at the next start |
| 3D office, office quality, motion | this browser stops drawing them | at once, per browser |

The bridge stores changes to built-in and plugin switches in `features.json` in the config directory. They
apply across devices. Update check, Auto-update, Shared memory, Session messages, Incident capture, Script runner,
Adversarial review, Automatic reviews, LEAD lessons, Playbooks and Project map start off. The [plugin list](../plugins/README.md) shows which plugins mount on a fresh checkout.
Each browser keeps its own display preferences. Rack metrics start on and store their recording
preference in the [metrics database](#individual-path-overrides).

### Settings an agent asks for

A session can read the rack's settings and ask you to change some. It can't change one.

```bash
tldrack settings                      # every setting by tab. * marks what differs from its default
tldrack settings push                 # the ones that mention a word
tldrack settings get next_step        # what one takes, does and costs
tldrack settings request next_step=shadow auto_cleanup=on --why "compare suggestions this week"
tldrack settings wait S-1a2b3c4d5e    # returns once you decided. status and withdraw take the id too
```

The list covers the feature and plugin switches, the next step mode, phone pushes, rack metrics, the wait of the automatic
cleanup, each profile's pause, launch model and effort, and the votes beside Laya. Launch folders are read-only. A browser's
own settings are listed once its page has reported them. Secrets are never listed: phone pushes say only that no topic is set.

- **A request changes nothing.** It keeps the session, its reason and, for each line, the value now and the value asked. A
  session has one open request, of at most 40 lines. A new one replaces it, and it expires after 24 hours. A LEAD's worker is
  told to ask its lead.
- **You decide per line**, from the rack's page only: `POST /settings/decide` needs the page's decision secret. An accepted
  line is saved the way its own switch saves it. A line whose value moved since it was asked is not applied, and one that fails
  doesn't stop the others.
- **Nothing restarts by itself.** The answer says when a change waits for the next start of the bridge.

The request is a card on the rack, beside what else waits for you, and at the top of the Settings page, and the session is
marked as waiting for you. The card shows each setting's old and new value and marks what needs a restart, spends, sends text
out or acts alone. One change has a button that names it. Several have a tick each, and those that spend, send out or act
alone start unticked. After your press each line says how it went.

A setting that one browser keeps for itself, such as the density or the terminal's look, says `THIS BROWSER` and is applied in
the browser where you press. In another browser the line says where to accept it.

### Messages between sessions

Switch on **Session messages** in Settings → Features. A Claude or Codex session can then tell another session of the rack
something:

```bash
tldrack tell --list                                     # the sessions this one can message
tldrack tell atlas 'The dev server moved to port 5180.' # to a tmux name, an auto_name or a title, whole. - reads stdin
tldrack tell --receipt M-41                             # what became of a message this session sent
```

The rack types the message into the other session once that one is free. It says which session it is from, and that it is
information and not your approval. An answer comes back the same way, as a message. A session that may send is told of the
command once per conversation.

- **Who may.** Most sessions send and receive, a LEAD too. A LEAD's worker and the sessions of a fix job, a lesson or a
  playbook step do neither, nor does anything they started. The session that writes a playbook can once its draft is in. A
  session you paused and a LEAD whose run is on hold can send, and receive nothing until you end that.
- **Limits.** 12 messages an hour between two sessions, both ways counted together. 30 an hour from one session, and 200 a day on
  the whole rack. One message from each sender, and three in all, can wait for a session. A refused message counts toward none.
- **Waiting.** A message that could not be typed within 2 hours is dropped. Its receipt says why it waits or was dropped.
- **Sent once.** The same words to the same session within 10 minutes are one message, so a command that said NOT CONFIRMED
  is safe to run again.

The **MESSAGES** tab of the findings page shows the newest 100. The [rack's database](#individual-path-overrides) keeps the newest
1,000 whole, in the table `session_tells`. A message can have 20,000 characters. One that is too long to type, or has line breaks,
is kept as a [file](#where-files-go), and the session is given its path. Switching Session messages off takes back what
waits, except a message that is in a session's input already.

### Playbooks

The [Playbooks diagram](../ui/src/agent-rack-diagram/rack-architecture.md#playbooks) traces the routes
from the board to the engine. Each run keeps the version it started with in `rack.sqlite`. After a restart,
the engine matches each claimed step to its tmux session by lineage, even if the session was renamed. It closes
the idle session of a step that was done since the bridge started. Close older ones with **CLOSE SESSIONS** on the board.

In a rack session, `tldrack playbook guide` explains how to propose a draft. Only the operator can start
a run from the board. A step that names skills requires a Claude account. AUTO can choose an account
that lacks the skill. The board lists skills it couldn't find when the run started, which can include
Claude Code built-ins. That warning disappears on reload.

### Findings

Switch on **Shared memory** in Settings → Features. An agent that notices a bug outside its own task then records it from its
pane with `tldrack memory finding`, and goes on with its work. You decide about it later, also when that session is closed.

The switch covers the whole rack. A finding is kept in the [rack's database](#individual-path-overrides) on this machine, and
every session of the rack can read it, whatever repository it works in. Nothing edits or deletes one, and switching Shared
memory off keeps them stored. Agents are told to leave private details out, which nothing checks. The switch doesn't approve
commands: when an agent's client denies one, the finding is not saved, and the agent is told to say so.

**TO REVIEW** in the rack counts what waits for you: problems that came back, fixes to confirm, problems to review and, with
LEAD lessons on, runs and lesson drafts. Each count opens its tab of the findings page (`/findings.html`), and **OPEN** opens
the page. Its tabs are FINDINGS, IDEAS, LESSONS, MEMORY, SCRIPT RUNS and MESSAGES; a part that is switched off has none.
FINDINGS is there with Shared memory or with Adversarial review on. Above the problems, one line has the switch and the numbers of
the [automatic reviews](#automatic-reviews), and opens to every recent review.

Each row is one problem: who found it, its first sentence, how often it was reported and its pull request. **WAITING** has what
needs you, a fix that is ready first. **FIXING** has what an agent works on, and **SOLVED** what is done. The **…** menu has the
rest: **Later**, **Not a bug**, **All**, the order, **Select**, **Group from a file** and the presses on the whole queue of fixes.
**LATER** and **NOT A BUG** take one press, or two on a problem whose fix is ready. Either one also ends a fix of that problem that has
not started yet; an agent that is at work goes on. **UNDO** is offered where it brings back exactly what was there, so not after a fix
was ended: **REOPEN** the problem and press **FIX** again. Press a row to read the report, and **REPORT** there for the review that
found it.

1. **A report is compared with what the rack knows.** When it looks like a known problem, nothing is stored: the command shows
   that problem and exits 4. The agent runs it again, with `"repeats"` and the problem's id for the same bug, or with `--new`
   for another one. If the comparison cannot be made, the report is stored as new, so none is lost.
2. **Only close wording stops a report.** The same bug told in other words may still be stored as new. Open a report to see
   what looks alike, or pick the rows yourself with **Select**, and press **GROUP**: they are one problem from then on. Nothing is
   grouped unless you do it, and **UNGROUP** takes a report out again.
3. **A session claims a fix** with `tldrack memory fixed <id> --pr <url>`. The problem then says **Ready for you**, and is not
   resolved until you press **RESOLVE**, which gives that pull request as the reason when you write none.
   You can also tell a session to resolve it. With `--proof "<what shows it>"` (and `--commit <url>` for a fix with no pull
   request) the rack resolves it at once, if GitHub shows the fix on the default branch of a repository it serves. GitHub cannot
   tell whether the fix is of this bug, so SOLVED says **by an agent**, and its history has the proof. **REOPEN** takes
   it back, and no session can resolve it this way again.
4. **SOLVED** keeps each resolved problem with its fix. A repeat after that shows it as **Came back**. It still counts as
   resolved until you press **REOPEN**.

Every decision is stored with a reason in the problem's history: what you wrote, else a fixed one such as "Later". Only a RESOLVE
with no fix that waits has to be given one.

**Group from a file** groups many reports at once from a JSON file that you or an agent prepared. The page shows each group
before anything is stored, and **APPLY** stores them. A group that is refused says why and blocks no other, and you can press
APPLY again: what is grouped already is left as it is. The format: [`grouping-file.ts`](../ui/src/findings-page/grouping-file.ts).

#### What FIX does

**FIX** has an agent fix one problem and open a pull request. You read that and merge it, and then you resolve the problem.
Nothing starts, lands or is resolved by itself, unless [the START asked for it](#a-fix-that-finishes-by-itself).

| Button | A press starts | What it costs | What it never does |
|---|---|---|---|
| **FIX**, **FIX n**, **FIX ALL** | Nothing yet. A box shows how many agents, in which repositories and how many at once. Its **START** starts one session for each ticked problem | Each session counts against your plan like any other, on the account AUTO picks. It has no cap of its own | Merge, deploy or resolve |
| **Then merge and resolve**, a switch in that box | The same agents, and then [the rest by itself](#a-fix-that-finishes-by-itself). The button reads **START n · THEN MERGE** | The same, and up to two repairs for each job | Merge past a ⚠️, or past a check that fails |
| **RESOLVE ALL FIXED** | No agent. It lists every problem that waits with a fix, and asks GitHub through your `gh` which have landed. **RESOLVE n** resolves the ticked ones | Nothing of your plan | Tick a fix that is not known to have landed. You can |
| **MAKE A LESSON** | One session that reads the reports of a problem and drafts one lesson ([LEAD lessons](#lead-lessons)) | One session on your plan | Keep the lesson |
| **FIX**, **FIX ALL** on a lesson | The same: the box, then one session for each lesson | The same | Merge, or mark the lesson fixed |
| **MARK FIXED**, **MARK ALL FIXED** | No agent. It takes the lesson out of every brief, because code took its place. One that comes back can be [fixed again](#lead-lessons) | Nothing of your plan | Tick a pull request that is not known to have landed. You can |

FIX is on every row in **WAITING** that no fix waits for, and in that problem when it is open. A problem in Later, Not a bug or SOLVED
has it again after **REOPEN**. **FIX n** is for the rows you selected, and **FIX ALL** for every such row in the view. At most three agents work at once, for problems and lessons together. You can set 1 to 6, and the others
wait for their turn. Each works in a new worktree of the repository you confirm. The rack suggests one only when every report
points at the same repository, and leaves it empty otherwise.

**A bug in an open pull request.** A review can find a bug in a pull request that has not landed, so the default branch does not
have it yet. FIX on such a problem is accepted, and its agent starts once the pull request is merged. The job goes on waiting, and the
row says why, when the pull request is closed instead, or is merged into another branch and is not in the default branch yet, or
while GitHub does not answer. When the bridge cannot ask GitHub at all (`gh` is missing, is logged out or cannot read that
repository) and never had an answer before, the agent starts at once, and its brief names the pull request.
**START NOW** has the agent start without that pull request, as soon as there is room for it, and a restart of the bridge does not
undo that. **LATER** and **NOT A BUG** end the job. A problem that was also reported from anywhere else waits for nothing. A report
that was resolved does not count once the problem is reported again, unless you pressed **REOPEN** first because the fix was wrong.

| The row says | What it means | What you can press |
|---|---|---|
| **Working** | An agent has it, or it waits for its turn or for a pull request. The row says when the agent asks you something: answer in its session | **STOP** ends the job. Its session stays open. **START NOW** ends the wait for a pull request |
| **Ready for you** | A pull request waits, with what GitHub says of it | Merge it, then **RESOLVE** or **RESOLVE ALL FIXED**. Closed it without merging? **SET ASIDE**, and FIX is back |
| Why there is no fix | The agent could not fix it, or its session ended | **FIX AGAIN** |
| **Checks run**, **Repairs it (1 of 2)**, **Merging** | The job finishes by itself, and this is how far it is | **DON'T MERGE** takes that back, until the merge is sent |
| **Done** | You resolved it, or its job did | |

In FIXING, the line above the list counts the jobs. In the **…** menu, **STOP QUEUED** stops those that wait for their turn, and
**CLOSE n FINISHED** closes the idle sessions whose pull request has landed. Their worktrees stay for the rack's CLEANUP. When the bridge restarts, the agents
at work go on, the others keep their place, and none is started twice.

The agent reads the reports with `tldrack fix brief`. They reach it as quoted data, with the rules after them. It ends with one of
these commands:

- `tldrack fix ready --pr <url>` names its pull request. That can be one that somebody else opened and that fixes it already.
- `tldrack fix ready --commit <url> --proof "<what shows it>"` names a commit that had fixed the problem with no pull request.
- `tldrack fix cannot "<why>"` leaves the problem as it was, with the reason.

**Already fixed.** If GitHub shows the pull request was merged when the agent first says `ready`, the bridge verifies the
commit on the repository’s default branch, resolves the finding and closes the idle session. This works with **Then merge
and resolve** off, even for a different branch of the same repository. The turn and finding checks below still apply.
An open pull request remains subject to your merge choice.

The same goes for a fix that was pushed straight to the default branch. The bridge takes the commit only when GitHub shows it on
that branch of the job’s own repository. It cannot tell whether the commit fixes this problem, so the row keeps the agent’s
proof. If the proof is wrong, reopen the finding.

The agent works with your own `git` and `gh`. The brief tells it never to merge or deploy, and to keep the words of a report out
of a public repository. That is an instruction, not a lock, so read the pull request before you merge it.

##### A fix that finishes by itself

Switch on **Then merge and resolve** in the box that FIX opens, and press **START**. Then the bridge merges the pull request,
resolves the problem and closes the session, and you press nothing more. The switch is off the first time. After that it is as
your last START had it, in this browser. It is for problems and not for lessons.

Before you press START, the box names repositories whose pull requests get no checks. The other merge rules still apply.
For example, changes under `scripts/`, `ci/` or `tools/` at the root or one directory below it require a manual merge
even when the repository runs no checks.

You can change your mind until the merge is sent:

- **DON'T MERGE** on a row takes it back from that job, and **DON'T MERGE ANY** in the **…** menu from all of them. The
  agents go on, and their pull requests are yours to merge.
- **MERGE WHEN GREEN** on a job that works or is ready asks for it later. It takes two presses.

An agent can do neither, and is still told never to merge.

The bridge merges only when all of this holds at that moment:

- the job is ready, and its problem still waits with this pull request;
- the pull request comes from the job's own branch, into the default branch, and has had no push since the agent said it was ready;
- the session's latest turn was judged, by the `laya` plugin or by your own label, and has no ⚠️. It needs no ✅;
- its checks pass if the repository runs checks on pull requests;
- it changes nothing that its checks take their verdict from: a workflow, a script that one runs, a linter's or a test runner's
  settings, a recorded baseline, or a test that it removes;
- it is open, is no draft and merges cleanly, and its session is idle or closed.

When checks fail or there is a conflict, the bridge types one line to the agent that asks it to repair that, at most twice for
one job. When something else is missing, the row reads **Ready for you** and says why, with the link and **SET ASIDE**. You can then
merge it yourself, and the bridge does the rest: within a quarter of an hour it sees that, resolves the problem and closes the
session. That holds for the commit that was ready, and for a day. If you resolve the problem first and the fix has landed by then, the
bridge still closes the session. If what was missing comes later, the job still merges by itself.

After the merge the bridge asks GitHub whether it is on the default branch, and only then resolves the problem. If the problem
was reported again since the agent was first ready, or was grouped or decided, it stays open for you. The line above the list
counts what was merged and resolved since you last looked, and **SOLVED** and the history say that it was by itself. The worktree
and the branch stay for the rack's CLEANUP. Switching **Shared memory** off stops all of it.

### Adversarial review and your Claude plan

Off by default. Each review is one call to Anthropic on your own Claude login: it counts against your plan, at most 2.00 USD at list price. Nothing is sent until you have done all three:

1. Switch on **Adversarial review** in Settings → Features.
2. Run `claude setup-token`, then `tldrack review login`, and paste the token when asked. `tldrack review status`
   shows what is stored, never the token. `tldrack review logout` removes it.
   It also names your Claude Code release and whether it is proven.
3. Press **REVIEW** on a session and then **START REVIEW**, which shows the most it can use. Or switch on **Automatic reviews**,
   which starts one for each new pull request with no press.

REVIEW picks the session's own pull request, open or merged, when it has one. The reviewer gets its diff, its description, the
results of its checks and every message you typed in that conversation, and looks for bugs in every change. It does not get
the rest of the conversation: that is the agent's own account of the work, which is what a review is there to test. So a session that
merged its work and went back to `main` can still be reviewed, and so can one that is at work. Up to eight pull requests are
listed. One that the session closed unmerged, or only linked, is there to pick and is never picked for you. The bridge asks GitHub
about them with your `gh` login, and reads the commits from the local git: nothing is fetched, and one whose commits are
not here is named with that reason.

A branch with work that is in no pull request comes first. REVIEW then covers the session's whole branch: every file as a pull request would show it, committed or not, checked against
everything you asked for in that conversation. It names the branch, its commits and files, and what is left out, before you
start. Pick **Only the last turn** to review that alone. A session on `main` or another base branch, with no work of its own on
its branch, or in a checkout it shares with another live session has its pull requests and its last turn to review. Files that keep secrets are never sent, and text that looks like a secret is removed.
Claude Code and Codex sessions can be reviewed, and Claude is the reviewer of both. The rack does not read the conversation of an
Antigravity session as evidence. Codex records what its patches changed and not what a shell command wrote, so an uncommitted
file that a command wrote is named in the review and not shown.

#### Automatic reviews

They need **Adversarial review** and **Shared memory**, and their switch turns on whichever of the two is off. From the moment you
switch them on, each pull request that a session, a worker or the PR button opens gets one review, one at a time, with the same model and limits as a press. Pull requests
opened before that, those of SHIP, and those with changes to documents and pictures alone get none, and a new push buys no second one.
A draft waits until it is ready. They send at most **40** a day, from midnight on this machine (Settings → Features changes the number),
and wait while the plan is more than 70% used in the five-hour window or 80% in the weekly one. One that could not start within two
hours, or was over the limit of its day, is skipped and never made up for; you can still press REVIEW. So is one whose review you
cancelled. Switching them off, **PAUSED**, lets a review that was already sent finish.

The switch reads **RUNNING** only while nothing is in the way, and else **WAITING** with the reason beside it, and how to
get past it. Four reasons in more words:

- **The last reviews failed**: three in a row were sent and brought no report. Switch them off and on again to try once more. A review
  that a restart cut off does not count.
- **The last review may have been billed**: it may have been charged outside your plan. Check the login, and whether extra usage is on
  in your Claude account, before you switch them off and on again.
- **No room for more reports**: the rack keeps every review and removes none. Automatic ones stop at three quarters of the 10,000
  reviews, or of the 512 MiB, that it can keep, whoever asked for them. REVIEW still works until it is full.
- **Making room for a restart**: a restart or an update of the bridge was refused, because a plugin is busy or a review that was sent is
  not over yet. No automatic review starts while that lasts and for five minutes after, so that you can press again, or auto-update
  can. After 15 minutes at most they go on by themselves, unless you pressed again.

A pull request that was waiting, drafts included, keeps its place across a restart.

The switch, the limit and what today used are in Settings → Features and on FINDINGS alike. What each of the last seven days used is on
FINDINGS: open the line. A review that stopped before it said what it used counts with the time it ran. Its tokens and price are not
known, so the sums say **at least**, or **unknown**, and never zero. The price is what the tokens cost at list price. It counts against
your plan, and is billed only [past the plan's limit with extra usage on](#the-plans-limit-the-release-and-the-login). A review never
blocks a merge and writes nothing to the pull request. A confirmed bug is a problem on FINDINGS.

#### The plan's limit, the release and the login

A review past the plan's limit would be billed if extra usage is on in your Claude account: the rack refuses near the
limit, and switching extra usage off there is the sure way. The rack refuses a press at 98% of either window, and also when it
does not know: it needs a reading of both windows from the last hour, or of the weekly one alone when the profile says
its plan has no five-hour window ([`"five_hour_limit": false`](#which-account-gets-the-next-session) in `profiles.json`).
A reading comes from the profile's sessions in the rack. Each new response there starts its hour again, and an idle session
does not. Right after the five-hour window resets there is no reading until the next response. If a review says the plan's use
is not known, send a message in a rack session on the profile reviews are logged in with (`tldrack review status` names it),
then try again. For a plan with no five-hour window, add that setting first.

Reviews start only a Claude Code release that is proven to stay inside the sandbox. Claude Code updates itself, so after an
update `tldrack review status` may say **not proven**. Then run `tldrack review prove`. It names the release and asks first,
checks the sandbox, and makes one real call with invented text: at most 0.40 USD at list price, on the review login. When
every check holds, it records the release and a digest of its file in `review-clients.json` in the config directory. A
changed file with the same version number is refused until you prove it again. The command is yours to run, not an agent's.

An API key is refused, and no key or token in your environment is ever used: `ANTHROPIC_API_KEY` in your shell cannot be
charged by a review. The token is kept in `review-login.json` in the config directory, in a file only your user can read.
Any program you run as that user can read it too.

### Rehearse parallel changes

Run `tldrack lead rehearse` to check the current workers together before landing their changes.
[Integration rehearsals](guides/rehearsal.md) covers the clean order, conflict notices and optional tests.

### Automatic steps for one LEAD run

In the lead's shell, `tldrack lead advance` previews the routine part of NEXT without taking news or starting a
worker. Add `--json` for the run id, current candidates and a reason when there are none. The preview is a snapshot.
Replace `RUN` below with that exact id.

```sh
tldrack lead advance --apply RUN --limit 2
tldrack lead wait --advance RUN
```

The first command takes up to two actions (default four, maximum eight). It can start a registered, pending step or
close a published change once the bridge verifies that its PR merged at the claimed commit. Each action goes through
the lead's key and the usual spawn or close checks. The CLI pushes a linked plan before each action and reconciles
it afterwards. The bridge checks NEXT again before accepting each choice. A preview of a close can therefore fail
on fresh evidence, and a verified close can unlock a new start in the same batch.

Use the second command as the lead's **one background wait**. On a merge event it can take up to four actions total
across that wait, then keep waiting if work is still in flight and budget remains. Other events wake the lead as
usual. Omit `--advance` on the next wait to go back to ordinary wakes. Neither mode enables future runs.

A hold, question, decision, review, failed attempt or other work requiring judgment returns control to the lead.
Read `tldrack lead status` at a stop or after a lost response. Successful steps stay recorded. No batch retries
an action, takes an operator decision, publishes, merges, closes a report, cleans up a worktree or ends a run.

### LEAD lessons

Experimental, and off by default. A session reads the record of one finished LEAD run (its steps, questions, corrections and
failing checks) and drafts at most one lesson. You keep it or drop it.

A change step that starts later in the same repository is given the kept lessons that fit it, at most two. Its worker reads
them in `tldrack lead brief`, as hypotheses to check: the brief, your decisions and the repository's rules come first. One of
every three steps that a lesson fits goes without, so that the two groups can be compared. The lead is told nothing of either.
A lesson you retire leaves every brief at once. One that is paused or expired stays only with the steps that already have it.
**GIVEN TO** on its card names the steps that got it and those that went without, what matched, whether the brief was read, and who
reported it wrong.

**LESSONS** has two lists of what waits for you. **To fix** holds the lessons: drafts to decide about, and kept advice that is not
code yet. **To read** holds the finished runs that no session has read. When one list is done, the next item comes from the other. Search by words, repository or pull request and filter by state.
Choose a row to read the evidence beside the list, or below it on a phone. The arrow keys move through rows and Enter
opens one. After a decision the next matching item opens. **BACK TO IT** returns to the item you just handled.
A kept draft stays available for FIX. Keeping advice starts no job.

| Key | Press | What it does |
|---|---|---|
| K · E · D | **KEEP** · **EDIT** · **DROP** | Decide about a draft, or a paused lesson. DROP asks for a reason you may leave out |
| N · T | **RENEW** · **RETIRE** | Keep it for longer, or take it out of every later brief |
| F | **FIX** | Opens the box that shows what would start. No key starts an agent |
| M | **MARK FIXED** | Press it twice: code took its place |
| A | **ALREADY FIXED** | A change that no fix job made took its place: asks for the link of its pull request |
| R | **REFLECT** | Has a session read the finished run on the card |
| S | **SKIP** | The next card. Nothing is stored |

**In progress** shows active jobs and runs. **History** lists fixed, retired and dropped lessons, newest first.
Choose a fixed lesson to see the PR and open its history for each decision. **All** includes every lesson and current run.
**ALL FINISHED RUNS** loads older runs on demand.

**DO LESSONS HELP?**, last on the page, puts the two groups side by side: how many steps finished with no correction, how many
were corrected, and how many are unknown or were abandoned. It says how many steps are still needed and about when, or the one
result with its interval, or that the number is out of reach. Until the number is reached it claims nothing.

A lesson that keeps recurring comes before the others in its state and says in how many runs. **FIX**, on a kept or a paused lesson, has an agent
turn it into a script, a test, a hook or a skill. **FIX ALL** does so for each eligible lesson in the filtered list. Both are
fix jobs, so they need **Shared memory** on as well, and work as [FIX](#what-fix-does) does: the box that shows what would start, the
states, STOP and SET ASIDE are the same. The line above the card counts every fix job, and says so when some are about problems.

Merge the fix job's pull request as usual. With both switches on, the bridge checks GitHub through your `gh`, even
when the page is closed. Once the merge reaches the job repository's default branch, the rack marks the lesson
**Fixed**, records the link and reason in **History**, and removes the advice from worker briefs. The bridge checks
again after a restart. Checks back off to every 15 minutes for an outstanding PR.

A job you set aside stays aside. If the lesson changed after the claim or GitHub cannot verify the merge, review
the change yourself. **MARK FIXED** and **MARK ALL FIXED** remain available for manual decisions.
If a later run or report brings the lesson back, **FIX AGAIN** starts a new job. The lesson stays out of briefs
and its history keeps both changes.

Switch on **LEAD lessons** in Settings → Features. It needs no login of its own. No session starts until you press **REFLECT**
on a run:

- One press starts one session in the rack, on the account AUTO picks and in the run's repository. It has no cap of its own:
  it counts against that account's plan like any session.
- Runs are read one at a time. AT WORK says which are queued and which session reads one, and **SHOW SESSION** opens it.
- The session answers with `tldrack lesson answer`. The bridge checks the answer, and one that breaks a rule is sent back to it.
- It is a normal session with normal tools, told to change nothing. Closing it ends the reflection. A minute after
  it has answered, the rack closes it, and ↺ reopens it. One that you have open, starred, paused or wrote to again stays, and so
  does one that asks you something or holds a line you did not send. One that failed or was cancelled stays open too.
- A run with no question, correction or failing check starts no session: it says there is nothing to learn from.
- A reflection that fails says why on its card, and you can press again. A restart ends one that was running or queued and starts nothing.
- Runs that ended before you first switched this on are not offered.

**Or ask a session that is open to do it**: "reflect on 5 of the finished runs". It lists them with `tldrack lesson runs` and takes
one at a time: `reflect R…`, `brief`, `answer`. It waits its turn in the same queue, its answers pass the same check, and what it
drafts waits for your **KEEP** like any draft. It cannot read a run that it led or worked in. It has 30 minutes for each run, and
`tldrack lesson leave` gives one back unread. The rack does not close this session when it has answered.

**A session can retire a lesson that became code**, a draft too: `tldrack lesson retire L… --pr URL --proof "…"`. The rack asks GitHub
first and refuses while the change is not on the default branch. HISTORY names the session and shows its proof. Only you keep, drop or
renew a lesson, or retire one with no change behind it. If a later run teaches it again, it comes back as one that did not hold.

**MAKE A LESSON** does the same with a problem under FINDINGS that has three reports or more, also once it is resolved. It needs
**Shared memory** too. The session gets the reports, the fix, your decisions and the lessons of the repository that you choose
beside the button, and answers why so many sessions met the problem and what would have stopped it. A problem is read once. If it
is reported again after its lesson became code, the lesson says that the change did not stop it.

A reflection never holds up or changes how a run ends.

## What runs where

| Port | What | Reached by |
|---|---|---|
| 7681 | the terminals: one per tmux session, chosen by `?arg=<name>`. The bridge listens here, checks `Host`, and relays to ttyd on a Unix socket | the rack page's live pane |
| 7682 | the bridge's HTTP API, and the rack page at `/` | the page, the agent hooks, the CLI |

The bridge itself runs in a tmux session on its own socket, so it is never a row in the rack:
`tmux -L tldrack-bridge-7682 attach` shows its output, and `bridge-7682.log` in the state
directory keeps it.

```text
http://localhost:7681/?arg=research          attach to "research", or create it
http://localhost:7681/?arg=attach:research   attach only: never creates a session
```

Anything that saves or replays a terminal URL must use the `attach:` form, or it brings back a
session you closed. `CLAUDE.md` owns why.

## Agent state

Each agent CLI reports its own state through hooks. `tldrack hooks --install` merges the relay
into every launch profile that lacks it and backs each file up first; `tldrack hooks` prints the
JSON to merge by hand. A hook is a silent no-op outside tmux and always exits 0.

```bash
curl http://127.0.0.1:7682/snapshot
# {"sessions": [{"session": "research", "live": true, "state": "busy", "title": "⠹ refactoring", …}],
#  "bridge": {"name": "voidcraft-world-bridge", "version": "…", "pid": 41320, "mode": "full", …}}
```

`/snapshot` is every session in one answer: the status store joined with a live read of tmux. It is
additive-only: keys are added, never changed. `GET /events` streams the same body over SSE, and beside it
a `changed` event names an answer worth reading again, without its content (`tldrack/events.py` `ChangeHints`).
`/plans` is one, so a page that hears it asks for the list once a minute while nothing changes.

## Where files go

| Role | Default | Holds |
|---|---|---|
| config | `~/.config/tldrack` | what you write: `profiles.json`, `plugins.json`, `settings.json`, `notify.json`; `review-login.json`, which only `tldrack review login` writes; and `review-clients.json`, which only `tldrack review prove` writes |
| state | `~/.local/state/tldrack` | what the bridge writes and could lose: session stores, logs |
| data | `~/.local/share/tldrack` | what is kept: the session ledger, decisions, the rack database and Laya data |

To change a whole directory, set `TLDRACK_CONFIG_DIR`, `TLDRACK_STATE_DIR` or `TLDRACK_DATA_DIR`
to an absolute path. Each takes precedence over the corresponding entry in `paths.json`.
The bridge looks for that file in `TLDRACK_CONFIG_DIR` or, by default, `~/.config/tldrack`.
The CLI sets `TLDRACK_PATHS_FILE` so child processes keep reading the same mapping even when
it redirects `config`.

For example, to keep the ledger on a separate disk, use this `paths.json`.

```json
{"data": "/Volumes/big/tldrack", "stores": {"ledger": "/Volumes/archive/agent-ledger"}}
```

Directories named in the file must already exist. Changing a path leaves existing files in place.
Run `tldrack doctor` to see the resolved directories and where each setting came from.

### Project map storage and recovery

Keep the rack database (`TLDRACK_RACK_DB` [below](#individual-path-overrides)) with your private data.
Use a consistent SQLite backup of the whole database. Keep the original reports, plans and other sources too.
The map cannot restore them. Restoring the database affects the rest of the rack as well.

| What survives a restart | What the bridge can compute again |
|---|---|
| Repository bindings and switches, feature rules, the history of records and links, retained quotations, ideas, goals, case readings and approved texts | The [event index](tldrack/project_map/store.py), feature membership, timelines and suggested checks |
| Last inspection and review points, daily limit and receipts, any [pilot data](../docs/PROJECT_MAP_TRIAL.md#what-is-collected) still held | A recap from visible records and a trail from an approval, its destination and later results |

On reopening an older database the bridge applies migrations. It rebuilds an outdated event index from the
project history on access. Neither operation restores permanently removed quotes, withdrawn pilot data or missing annotations.
An unsaved edit or preview can disappear when you leave the page.

The [event store](tldrack/project_map/store.py) allows up to 50,000 events and 64 MiB per project,
256 MiB across projects. It reserves room for the operator. At capacity it refuses new writes and keeps
old records. Rebuilding the index frees no event space.

After an interruption, reconnect and check the destination first.

- **Turn card.** Check **TURN CARDS**. If the reply was lost, submit the same card in the same turn.
  Changing the words there revises that card. A later turn would create a different one.
- **Map edit.** Check the saved version or history. If the form offers **Retry**, repeat the same submission.
  If another tab changed the record, reload and compare before editing again. A refused batch leaves no partial
  write. If the disk filled, free space elsewhere. A map limit can still prevent a new entry. Keep the database intact.
- **Plan note.** Use **Check again**. If the file was written but the bridge missed the update, rerun the same
  `tldrack plan note --handoff` command. It recognizes the note and refreshes the bridge copy without appending twice.
- **Playbook draft.** Use **Check receipt**. Retry the same command in the same pane while valid. A restart
  forgets the command. Check **PLAYBOOKS** for the draft before preparing another.
- **Repository unavailable.** Check the [served repositories](../plugins/worktree/README.md#settings).
  A move or restore can change the identity. In **Manage projects**, select the verified repository and use
  **Reconnect to selected repository** on the existing project. If its identity is uncertain, leave it off.

For an approval that no longer holds, [review the check again](../docs/PROJECT_MAP.md#approve-and-hand-on-a-check).

#### What you can remove from the map

The first read that confirms a saved report was deleted immediately hides every quote drawn from it,
including quotes in cards, drafts and approved texts. An open page updates on its next request.
If the map sees the report return before permanent removal, the quotes reappear and the wait resets.
The first read that still finds it deleted **at least 24 hours after the map recorded its absence**
removes those quotes permanently. There is no timer. A full map can hide the quotes without recording
their removal. SQLite may retain bytes in free pages until the next erase, which rewrites the file.

If the file is unreadable or the runs folder is missing, the map leaves quote visibility unchanged.
Neither counts as deletion.
Editing a report keeps its quotes. Text already copied to a plan note or playbook draft stays there.

Editing leaves earlier versions in the history, and sessions in the project can read an idea's history.
Quotes from a step removed from its plan, a forgotten plan or an expired transcript also remain.

Only the operator can **erase** a title, a reason, an answer or what somebody wrote in a pin, draft, card,
goal, case, feature or approved text. The bridge answers `preview_erase` and `erase_text` on `/map`; no page
has a button for them yet. **There is no undo.**

- **The preview comes first.** It lists every version and every other thing in the project with the same words.
  The chosen thing goes with its copies. You can leave out any other thing, and it keeps every byte. If
  the list changes before the erase, nothing is erased and you preview again.
- **A marker with the time takes the place of the words**, such as `[erased 2027-01-02 14:05 UTC #3]`.
  Where a field has no room for it, a single `␡` stands there, so no other word of the field is lost. Dates,
  order, links, decisions, corrections, dismissals and approvals stay. A suggested link that rested only on
  the erased words is no longer found, and a hand-on command copied before the erase no longer works.
- **Copies that were cut go too**, such as a title made from a detail's first line, or a line that ends in an
  ellipsis. Their marker also says how many words and marks they had, like `#3.17`. Other marks at the start or
  end, such as a full stop or quotes, make no other text. A copy cut within its first six words, one with other
  capitals, or a part quoted on its own, can stay. A line that only begins the same and ends in an
  ellipsis is listed as another thing, so check the list.
- **The map does not take the words back.** Reading the source again gives the marker. A new pin, edit, draft or
  card with the words in it is refused, with the time and number of the erase. If the text is short (under three
  words and 12 characters, without the marks at its ends) or you left out something that has all of it, this holds
  only for the things it was erased from. Leaving out something that only begins the same keeps just that
  beginning allowed. A first line or sentence with fewer than six words, such as "All tests pass.", is erased where
  it is listed and may be written again. The rack's own title of a run or step that says only that can show again.
- **The file is rewritten** so the old bytes are gone. Saving anything in the rack waits meanwhile: about a third of
  a second for one full project, a little over a second when the whole map is full. The press itself can take
  several seconds on a very large project with approved texts, and the rack keeps working.
- **The reply says whether the file is clean.** Rewriting needs free disk space of about the file's size. With too
  little, or while another program reads the file, `file` is `owed` and not `clean`: no answer has the words,
  but the file still may. The same press, the next erase or the next start finishes it.

An erase changes the map only. The same words stay in:

- the rack's own list of runs, steps and decisions, saved reports, plans and playbooks
- sessions, their transcripts and everything already handed to one or open on a page
- git and the repository's host
- file paths, path patterns and the project's name
- backups and other copies of the disk

To recognize an erased text, the map keeps salted digests of it and of how it begins: its first 6, 12, 24 and so on
words and marks, its first line and sentence when they have at least six words, the text without the marks at its
ends, and 12 bits for its first two words. Each event also keeps plain
digests of what was said and asked when it was written. Somebody who has the file can test a guess against all of
these but cannot read the words, and a refused write tells its writer that the words match an erased text.

### Individual path overrides

For a test that isolates one store, set its variable to an absolute path before starting the
bridge. A nonempty value takes precedence over the directory settings above. Leave it unset or
empty to use the default. The prefixes `config`, `state` and `data` stand for the resolved directories.
The data paths below assume no individual `stores` mappings in `paths.json`. Those mappings use
the names `ledger`, `decisions`, `rack` and `laya`.

| Variable | Default | Contents |
|---|---|---|
| `TLDRACK_NOTIFY_PATH` | `config/notify.json` | Push settings. Keep the notification topic private. |
| `TLDRACK_PROFILES_PATH` | `config/profiles.json` | Launch profiles |
| `TLDRACK_ROUTING_PATH` | `config/routing.json` | Profile preferences and quota thresholds for assigning work |
| `TLDRACK_ACTIVITY_LOG_PATH` | `state/rack-activity.jsonl` | Rack activity events |
| `TLDRACK_ATTENTION_PATH` | `state/session-attention.json` | Session alerts and their review state |
| `TLDRACK_CLOSED_PATH` | `state/closed-sessions.json` | Closed session history |
| `TLDRACK_COSTS_PATH` | `state/session-costs.json` | Daily costs by session |
| `TLDRACK_ERROR_BRIEFS_DIR` | `state/error-briefs/` | Briefs for agents investigating errors |
| `TLDRACK_ICONS_PATH` | `state/session-icons.json` | Session icons |
| `TLDRACK_LEAD_MODELS_PATH` | `state/lead-models.json` | Model choices for a LEAD and its workers |
| `TLDRACK_METRICS_PATH` | `state/rack-metrics.sqlite` | Local rack interaction history |
| `TLDRACK_MISSIONS_PATH` | `state/missions.json` | Missions and their shared session state |
| `TLDRACK_MODELS_PATH` | `state/session-models.json` | Last model and token counts per session |
| `TLDRACK_NEXT_STEP_LOG_PATH` | `state/next-step-log.jsonl` | Suggestion history and outcomes |
| `TLDRACK_NEXT_STEP_PATH` | `state/next-steps.json` | Suggestion mode and per-session state |
| `TLDRACK_PAUSES_PATH` | `state/session-pauses.json` | Paused sessions |
| `TLDRACK_PERMISSIONS_PATH` | `state/permission-ledger.jsonl` | Permission requests and outcomes |
| `TLDRACK_PLANS_DIR` | `state/plans/` | Bridge copies of plans pushed by the CLI. Original files stay in place. |
| `TLDRACK_RECORDS_PATH` | `state/session-records.json` | Session records for recovery after a reboot |
| `TLDRACK_SCHEDULED_PROMPTS_PATH` | `state/session-scheduled-prompts.json` | Digests of the prompts each session has scheduled for itself |
| `TLDRACK_STANDING_PATH` | `state/account-standing.json` | Account failures by launch profile |
| `TLDRACK_STARS_PATH` | `state/session-stars.json` | Starred conversations |
| `TLDRACK_STATS_PATH` | `state/rack-stats.sqlite` | What TLDRack itself uses: its model calls, CPU and memory, kept 90 days |
| `TLDRACK_TRIAL_ARMS_PATH` | `state/trial-arms.jsonl` | What the ended script runner trial recorded. Read only. |
| `TLDRACK_USAGE_PATH` | `state/usage-limits.json` | Account rate limits and reset times |
| `TLDRACK_VERDICTS_PATH` | `state/session-verdicts.json` | Laya's turn-end verdicts |
| `TLDRACK_WORK_TREES_PATH` | `state/session-work-trees.json` | Evidence of the worktree each session is using |
| `TLDRACK_DECISIONS_DIR` | `data/decisions/` | Decision records |
| `TLDRACK_LEDGER_DIR` | `data/agent-ledger/` | Session ledger and ingest progress |
| `TLDRACK_RACK_DB` | `data/agent-rack/rack.sqlite` | Rack database. The folder `session-tells/` beside it has the [messages](#messages-between-sessions) too long to type, each until its message is no longer kept |
| `TLDRACK_TOPIC_LABELS_PATH` | `data/agent-rack/topic-labels.jsonl` | Feedback on automatic session names |

The [worktree plugin](../plugins/worktree/README.md#environment) keeps its own per-repository
files for pull requests, briefs and adopted work.

## Optional parts

All off until you turn them on. `tldrack doctor` lists each one.

| Part | Turn on |
|---|---|
| A hosted page may call the bridge | `settings.json`: `"allowed_origins": ["https://rack.example"]` |
| A model names each session from its first prompt, never after its directory | `settings.json`: `"session_namer": true` for Haiku, or a family: `"opus"`, `"sonnet"`, `"fable"`. Calls run on your Claude subscription only |
| A local model suggests the next step for a finished session | Settings → Features or `tldrack next-step --mode live`. Use `shadow` to log suggestions without showing them. |
| Phone pushes when an agent has waited a while, or the disk has less than 50 GB free (`low_disk_gb` in `notify.json`) | `tldrack notify --init` once, then the switch in Settings → Features |
| An app of yours owns and restarts the bridge | `settings.json`: `"supervisor_url": "myapp://bridge/start"` |
| Standing missions, decision import, a resource lease | `settings.json`: see `tldrack/settings.py` |

By default only pages served from this machine reach the bridge: no hosted site is allowed. A page
reached through a tunnel or a tailnet name has its own origin, so it needs both that host allowed
(`VOIDCRAFT_BRIDGE_ALLOWED_HOSTS`, the core's variable) and its origin under `allowed_origins`.

## Plugins

A plugin mounts routes under `/plugin/<name>/…` on the API port, behind the same guards.

```bash
TLDRACK_PLUGINS="/path/to/tldrack/plugins/worktree" tldrack up
# or in ~/.config/tldrack/plugins.json:
#   { "version": 1, "plugins": ["/path/to/tldrack/plugins/worktree"] }
```

Mounted plugins are listed at startup and on `/snapshot` under `plugins`. The rack treats each as a
capability: with no `worktree` plugin there are no worktree controls, and with no `laya` plugin no
turn-end verdicts. Nothing else changes.

Use **Settings → PLUGINS** to change what mounts at the next bridge start. An exact list
(`TLDRACK_PLUGINS` or `"exact": true` in `plugins.json`) limits the choices to that list.
See [plugin defaults and switches](../plugins/README.md).

## Running the server in the foreground

`tldrack up` is the door for daily use. `tldrack` with no subcommand runs the same server in the
foreground (Ctrl-C stops it), which is what `up` starts inside tmux:

| Flag | Env var | Default | Purpose |
|---|---|---|---|
| `--port` | `TLDRACK_PORT` | `7681` | Terminal port served by the bridge |
| `--status-port` | `TLDRACK_STATUS_PORT` | `--port + 1` | Port of the API and the page |
| `--start-dir` | `TLDRACK_START_DIR` | the working directory | Where new sessions start |
| `--session` | `TLDRACK_SESSION` | `tldrack` | The tmux session a bare terminal URL opens |
| `--pinned` | — | off | Serve only the default session; ignore `?arg=` |
| `--read-only` | — | off | View-only terminals |
| `--no-index-patch` | — | off | Serve ttyd's stock page (no live font size, no Shift+Enter newline) |
| `--cmd` | — | unset | Run a custom command and disable tmux session selection |
| `--font-size` | — | `18` | Default terminal font size for a direct visit |
| `--no-status` | — | off | Run ttyd alone for debugging. See [known limitations](../SECURITY.md#known-limitations). |
| `--print-statusline` | — | — | Print the Claude Code usage forwarding configuration and exit |
| `--print-hooks` | — | — | Print the hooks JSON and exit |

For a second rack, run `python3 scripts/dev_rack.py start` from the checkout root. It isolates
the tmux server and clears inherited path overrides. Keep the root it prints for
`python3 scripts/dev_rack.py status --root DIR` and `python3 scripts/dev_rack.py stop --root DIR`.
See [The sealed rack](../docs/TESTING.md#the-sealed-rack).

## Tests

```bash
cd bridge && uv run pytest
```

Every test gets its own empty config, state and data directories (`tests/conftest.py`).
`CLAUDE.md` has the design and security notes.

## Inspect instruction context

Run `tldrack context` at the project root. It estimates project instructions at launch and on demand, then lists project
skills by description length and invocation mode. Use `--json` for automation and `--check` to fail on warnings.
The default assumes a 200K window. Choose `--window 1m` for newer models or `1m-4.6` for Opus and Sonnet 4.6.
[Claude’s on-demand limits](https://code.claude.com/docs/en/memory#claude-ignores-the-end-of-my-subdirectory-claude-md)
apply to individual files, including scoped rules. Move long reference sections behind ordinary links.

The estimate assumes the [default AGENTS.md fallback](https://code.claude.com/docs/en/memory#agentsmd).
It excludes ancestor directories, personal configuration, imports, plugins and nested skills. It counts project skill names and
descriptions available before path matches. It uses the project's fixed character budget or listing fraction (default 1%)
and applies the [skill visibility and description settings](https://code.claude.com/docs/en/skills).
Use `--budget N` to match another configuration. Claude's `/context` and `/doctor` show its actual listing.

After upgrading the bridge, install the current hooks from Profiles. Open a live session's **Inspect** dialog or run
`tldrack inspect SESSION`. Instruction context counts Claude's observed loads by reason. Counts include reloads,
can miss earlier activity and reset at bridge restart or when the session inspector is switched off.
