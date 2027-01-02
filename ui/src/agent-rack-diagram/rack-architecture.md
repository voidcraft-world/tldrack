# How the agent rack works

<!-- The page behind the rack's ⌗ HOW button (AgentRackDiagram.vue) renders one tab per `## `
     section. This file is the diagram's ONE owner: add a plugin, a route or a hook to the rack
     and it goes here too. tests/unit/agent-rack-diagram.test.ts fails while a directory of
     plugins/ is missing from the Topology tab. -->

## Topology

Who starts what. Everything runs on your machine except the phone; nothing here is a cloud service.

```mermaid
flowchart LR
    subgraph machine["Your machine"]
        up["tldrack up<br/>starts what is down, never stops a bridge"]
        bridge["tldrack bridge :7682<br/>HTTP API + the built pages<br/>(voidcraft-world-bridge core)"]
        ttyd["ttyd :7681<br/>patched index page"]
        tmux["tmux server<br/>one session per agent"]
        claude["Claude Code panes<br/>per account CLAUDE_CONFIG_DIR"]
        codex["Codex panes<br/>--no-daemon"]
        agy["Antigravity panes (agy)"]
        subgraph plugins["plugins/"]
            rp["worktree · laya · agent-canvas<br/>coordinator · claude-skills · devices · code-map"]
            pl["phone-link :7683<br/>signed nonces · allow-listed routes"]
        end
    end
    subgraph pages["Pages (ui/dist, served at /)"]
        rack["index.html<br/>the rack: list + live terminal"]
        review["review.html<br/>Laya review"]
        more["diagram.html · office.html · playbooks.html"]
    end
    host["A host application (optional)<br/>imports @tldrack/ui: a framed rack<br/>or a satellite window"]
    phone["Phone<br/>tailnet: 443 to ttyd, 8443 to bridge"]

    up -->|"starts in tmux, or asks a supervisor"| bridge
    bridge -->|"child process"| ttyd
    bridge -->|"/spawn via spawn_argv"| tmux
    ttyd -->|"tmux attach"| tmux
    ttyd -->|"pane tools: /images · /lead/state<br/>/pane-buttons, then the plugin's own route"| bridge
    rp -->|"canvas page: /session-images<br/>the pictures in a session's prompts"| bridge
    tmux --> claude
    tmux --> codex
    tmux --> agy
    bridge --- plugins
    bridge -->|"GET /"| pages
    claude -->|"http hooks: POST /hook + pane header"| bridge
    codex -->|"hooks.json: POST /hook"| bridge
    agy -->|"hooks.json: POST /hook&agent=antigravity"| bridge
    rack -->|"/snapshot + SSE /events"| bridge
    rack -->|"iframe /ws"| ttyd
    review -->|"/plugin/laya/review/*"| bridge
    host -->|"its own poll, or the window bus"| bridge
    phone -->|"tailscale serve"| rack
    phone -->|"adb reverse tcp:7683 only, never a bridge port"| pl
    pl -->|"no Origin, no phone headers"| bridge
```

## Status pipeline

How one row decides busy / attention / free. Hooks are fast but miss things (Esc fires no hook);
the arbiter and the public CLI catch what they miss.

```mermaid
flowchart TD
    hooks["Claude hooks<br/>UserPromptSubmit · PreToolUse · PermissionRequest<br/>Notification · Stop · StopFailure<br/>SessionStart · SessionEnd · TaskCreated · TaskCompleted<br/>InstructionsLoaded (counts in live inspection only)"]
    chooks["Codex hooks<br/>UserPromptSubmit · PreToolUse · PostToolUse · PermissionRequest<br/>Stop · Interrupt · SessionStart · SessionEnd"]
    ahooks["Antigravity hooks (agy)<br/>SessionStart · PreInvocation · PostToolUse · Stop<br/>never PreToolUse: empty stdout denies"]
    relay["Claude: http hook, X-VC-Pane = TMUX_PANE<br/>Codex + agy: curl relay<br/>2 s timeout · no decision"]
    panes["pane to session<br/>PaneSessionCache, 1 s"]
    ledger["permission ledger<br/>PermissionRequest rows<br/>outcome from the transcript"]
    store["StatusStore<br/>state · activity · model · task progress"]
    tasks["tasks.py fold<br/>TaskCreated / TaskCompleted ids<br/>TodoWrite fallback"]
    arbiter["StateArbiter tick 2 s<br/>private index sessions/PID.json<br/>+ ps work children"]
    public["public reconciler 15 s<br/>claude agents --json<br/>once per CLAUDE_CONFIG_DIR"]
    drift{"private index<br/>drifted?"}
    fallback["public mode for that account<br/>5 s · pid to tmux pane via ps ancestry"]
    judge["turn end: refine_turn_end<br/>+ open-work judge (laya plugin)"]
    next["next step (next_step.py)<br/>rules first, else a local model when one is configured<br/>a SUGGESTION: rows carry it in live mode only"]
    attention["attention policy<br/>attention.py: ⚠️ new · repeat · parked · ⏳ while children run<br/>stuck.py: same command failed 4× · 20 min silent"]
    asks["open question<br/>asks.py: asked with a tool · or by the last message<br/>shown as attention until answered"]
    out["/snapshot + SSE /events"]
    consumers["rack rows · the office"]
    presses["rack reports fired presses<br/>POST /next-step/event<br/>scored in next-step-log.jsonl"]
    phone["phone push (notify.py, when a topic is set)<br/>once per wait · never on done<br/>optional reviews as a digest"]
    signals["rack-metrics signals<br/>ASKED · HELD"]

    hooks --> relay
    chooks --> relay
    ahooks --> relay
    relay --> panes --> store
    relay --> tasks --> store
    relay -->|"Stop · final FOR YOU list"| operator["Operator tasks · rack.sqlite"]
    operator -->|"for_you_rev"| out
    operator -->|"GET /inbox/tasks"| checklist["Canvas · FOR YOU"]
    checklist -->|"POST /inbox/tasks · decision secret"| operator
    relay --> ledger
    arbiter -->|"compare-and-set correction"| store
    public --> drift
    drift -->|no| arbiter
    drift -->|"yes: 2 ticks running"| fallback --> store
    store --> judge --> store
    store --> attention --> out
    relay --> asks --> store
    out -->|"observe, O(1)"| next -->|"live: row next_step"| out
    store --> out --> consumers
    consumers --> presses --> next
    attention --> phone
    attention --> signals
    phone --> signals
```

## Launch

What happens between pressing a LAUNCH chip and a live row. Settings reads and writes
`/launch-directories`; a regular `/spawn` carries the selected saved `cwd`.
The directory contract: `bridge/tldrack/launch_directories.py`.

```mermaid
sequenceDiagram
    participant U as You
    participant R as Rack (Vue)
    participant B as tldrack
    participant T as tmux
    participant C as Claude or Codex
    U->>R: press a LAUNCH chip (+ NEW)
    R->>B: POST /spawn with profile id
    B->>B: resolve profile, build_inner (CLAUDE_CONFIG_DIR, SHED_ENV, --no-daemon)
    B->>T: new-session, stamp @vc_profile and @vc_lineage
    T->>C: zsh -l -i -c agent CLI
    C->>B: SessionStart hook (POST /hook)
    B-->>R: SSE snapshot with the new row
    R->>U: row appears, pane attaches over ttyd /ws
    C->>B: UserPromptSubmit, PreToolUse ... Stop
    B-->>R: busy, attention, free
```

## Close and reopen

A ✕ is one click, so it has an undo. The record a close drops lands on the bridge's closed list, and ↺ CLOSED brings one back where it was, conversation and all.

```mermaid
sequenceDiagram
    participant U as You
    participant R as Rack (Vue)
    participant B as tldrack
    participant T as tmux
    U->>R: ✕ on a row
    R->>B: POST /kill-session
    B->>T: kill-session
    B->>B: session record + label → closed-sessions.json
    B-->>R: snapshot carries closed: N
    R->>U: ↺ CLOSED N in the head
    U->>R: open it, press a row
    R->>B: GET /closed, then POST /reopen with the close id
    B->>T: new-session in the old cwd, claude --resume
    B-->>R: 200 with the session name
    R->>U: the pane focuses the reopened session
```

## Parent task groups

The parent keeps the task context. The worktree plugin counts reported milestones and publishes PRs without an LLM monitor.
The percentage measures milestones, not time. PRs have a separate opened/total count. Merging requires a later request.

```mermaid
flowchart TD
    parent["Parent session<br/>stable lineage UUID"]
    launch["A launcher script<br/>register fixed workers, then launch and seal"]
    workers["Worker sessions<br/>research → implement → validate"]
    report["task-group report<br/>ready = tested SHA + PR title/body<br/>or explicit blocker"]
    store["Worktree plugin<br/>SQLite task-group record"]
    github["The plugin's GitHub index<br/>manual PRs + merges<br/>exact branch / worker namespace"]
    meter["Parent strip in LIST + GRAPH<br/>milestone % · blockers · PRs opened/total<br/>pause / resume / retry"]
    gate{"Sealed + all ready<br/>auto PR on + no blockers?"}
    check["Check every managed worktree<br/>clean tree, tested head, published base<br/>reject local snapshot ancestry"]
    publish["Script: push exact tested commit<br/>find or create PR<br/>persist URL; recover after restart"]
    context["Parent context: worker results + PR URLs<br/>rack readouts; no terminal input"]
    merge["Operator later requests merge<br/>parent reads the saved group PR list"]
    parent --> launch --> workers --> report --> store
    store --> meter
    github -->|"reconcile; merged = delivered 100%"| store
    store --> gate
    gate -->|yes| check --> publish --> store
    gate -->|blocked or incomplete| meter
    store --> context --> parent
    context --> merge
```

## Missions

A mission is agents assigned to one task. The bridge tells each member who else is on it and where they are
working, through its hooks. Nothing is typed into a pane, and no LLM runs. Apart from missions, one session can send another a
message, off until the operator switches it on: the rack types it once the other is free, as information and never as approval.

```mermaid
flowchart TD
    rack["Rack MISSIONS section<br/>start, add, role, note, close"]
    cli["tldrack mission<br/>an agent in its own pane"]
    store["MissionStore (bridge core)<br/>missions.json: members, roles, notes"]
    lineage["/snapshot rows<br/>a child inherits its parent's mission, once"]
    edits["PreToolUse Edit / Write<br/>touching areas, overlap warning<br/>in memory"]
    prompt["UserPromptSubmit answer<br/>the whole briefing"]
    tool["PreToolUse answer<br/>only what changed"]
    agent["Claude member"]
    rack -->|"POST /missions"| store
    cli -->|"POST /missions"| store
    lineage --> store
    edits --> store
    store --> prompt --> agent
    store --> tool --> agent
    store -->|"GET /missions poll"| rack
    tell["tldrack tell<br/>an agent in its own pane"]
    tells["/tells (bridge)<br/>off by default: 503<br/>X-VC-Pane says who sends · who may · limits"]
    queue["The one typist's queue (rack.sqlite)<br/>waits until the pane is free<br/>never ahead of a coordinator's line"]
    other["Another session<br/>reads whose message it is"]
    messages["Findings page › MESSAGES<br/>the newest 100"]
    tell -->|"POST /tells"| tells --> queue -->|"one typed line"| other
    messages -->|"GET /tells, no pane"| tells
```

## Shared memory

Small JSON records the sessions share, off until the operator switches it on. A writer is its pane, never a
name in the request, and every write names the revision it read, so a stale one is refused, not merged. Beside
it, each session's own checklist: synced from its Markdown, ticked by it or a verified child, drawn as its row's
progress. And findings, behind the same switch: a session reports a bug, or claims that a pull request fixes one, from its
pane. The rack only counts what waits. On the findings page the operator groups reports of one
problem and decides about them. A fix job is one agent on one problem, or on one kept lesson: only the operator starts it, and it
ends in a pull request that waits, or in why there is none. One on a problem that was only seen in open pull requests starts once one of
them lands, or when the operator presses START NOW. LATER and NOT A BUG end one that has not started. It settles nothing: the operator resolves the problem, or marks the
lesson fixed, once GitHub says that the change has landed. When a
problem's START asked for it, the bridge does both: it merges, proves it, resolves and closes.

```mermaid
flowchart TD
    switch["Settings: Shared memory<br/>features.json, off by default<br/>asked on every request"]
    cli["tldrack memory<br/>observe · get · list · set · rm · finding · fixed<br/>an agent in its own pane"]
    route["/memory (bridge)<br/>X-VC-Pane → session → lineage, coordinator run<br/>scope: rack · run · session"]
    store["MemoryStore (rack.sqlite)<br/>if_rev checked in one write transaction<br/>revs never go back"]
    stale["409 stale<br/>the current record, nothing written<br/>exit 3: reread, then decide"]
    bar["Findings page › MEMORY<br/>observations first, or every key"]
    switch -->|"off: 503"| route
    cli -->|"POST /memory set · rm, with if_rev"| route
    cli -->|"GET /memory"| route
    route --> store
    store -->|"if_rev is not the current rev"| stale --> cli
    bar -->|"GET /memory?scope=rack, no pane<br/>only while its tab is on screen, every 5 s"| route
    plancli["tldrack plan sync · tick · checklist<br/>the file is read in the CLI, never by the bridge"]
    checklists["ChecklistStore (rack.sqlite)<br/>owned by a lineage<br/>owner syncs, owner or verified child ticks"]
    row["Rack row progress<br/>/snapshot plan: done of total"]
    plancli -->|"POST /checklist/sync"| checklists
    plancli -->|"POST /checklist/tick"| checklists
    plancli -->|"POST /checklist/mine"| checklists
    checklists -->|"summaries in memory"| row
    pane["An agent in its own pane<br/>what it saw, its impact, evidence, the next check"]
    waits["Rack › TO REVIEW<br/>numbers only, every 15 s<br/>each opens its tab of the findings page"]
    page["Findings page › FINDINGS<br/>group · link · ungroup · defer · resolve · dismiss · reopen<br/>RESOLVE ALL FIXED: two presses, one decision each<br/>FIX shows what it would start, START starts it<br/>START · THEN MERGE: no press after it"]
    findingroute["/findings (bridge)<br/>author, source and run from the pane"]
    findings["FindingStore (rack.sqlite)<br/>append-only: reports, fix claims, groups, decisions<br/>no memory key reaches it"]
    switch -->|"off: 503"| findingroute
    pane -->|"tldrack memory finding, a JSON report on stdin"| cli
    cli -->|"POST /findings/match first: is it known?"| findingroute
    cli -->|"POST /findings, safe to send again"| findingroute
    pane -->|"tldrack memory fixed, a pull request's link"| cli
    cli -->|"POST /findings/fix"| findingroute
    page -->|"POST /findings/action, with the decision secret"| findingroute
    page -->|"GET /findings · counts · POST /findings/match"| findingroute
    waits -->|"GET /findings/counts"| findingroute
    landed["POST /fixes/landed (bridge)<br/>is the fix on its default branch?<br/>landed is kept, the rest is asked again after a pause"]
    github["GitHub<br/>the operator's own gh, reads only, but for a merge"]
    switch -->|"off: 503"| landed
    page -->|"POST /fixes/landed, for the fixes it draws"| landed
    landed -->|"only while a page asks, bounded"| github
    findingroute --> findings
    fixroute["/fixes · /fixes/counts · /fixes/action · /fixes/session (bridge)<br/>which job is its agent's pane's to tell"]
    fixjobs["FixStore and FixEngine (rack.sqlite)<br/>at most the limit at once, one worktree and session each<br/>a bug of an open pull request waits until it lands, or for START NOW"]
    fixer["A fix job's agent<br/>tldrack fix brief · ready · cannot"]
    switch -->|"off: 503"| fixroute
    page -->|"POST /fixes/action: start · start_now · stop · limit · close · finish, with the decision secret"| fixroute
    page -->|"GET /fixes · counts, every 5 s on screen<br/>checks, before START · THEN MERGE"| fixroute
    fixer -->|"POST /fixes/session"| fixroute
    fixroute --> fixjobs
    findingroute -->|"defer · dismiss, once stored: ends a queued job"| fixjobs
    fixjobs -->|"starts it, through the worktree plugin"| fixer
    fixjobs -->|"ready: the fix claim, in the same transaction"| findings
    finisher["FixFinisher (bridge)<br/>only a job whose START asked for it"]
    fixjobs -->|"ready"| finisher
    finisher -->|"gh pr merge"| github
    finisher -->|"landed: resolved"| findings
    finisher -->|"repair · close"| fixer
    lessonstore["LessonStore (rack.sqlite)<br/>FIX: a kept lesson that becomes code"]
    fixjobs -->|"ready: the lesson's claim, the same way"| lessonstore
    checklists -->|"the source session's progress, by lineage"| findingroute
```

## Reviews

The operator has a session's pull request, its branch or its last finished turn challenged by a model that can only return a
report. A pull request is its commits in the local git, with what GitHub says of it and its checks. The branch is what a pull request of it would show, read from the local git alone, against everything the session was asked.
Two things start one without a press: a LEAD run, for the steps and the end the operator chose at its launch (`lead/reviews.py`), and, with
`auto_reviews` on, each new pull request of the rack's sessions (`auto_reviews.py`). The report is stored before its defects are tried as findings, so with Shared memory off it is still whole, and the unsaved
ones can be saved later without running the reviewer again. Reviews start off: until the operator switches them on and adds a login, every start is refused.
A restart of the bridge waits for one that was sent, and no automatic one starts meanwhile.

```mermaid
flowchart TD
    page["Findings page › FINDINGS<br/>REVIEW on a row opens it, and starts nothing<br/>offer · start · cancel · rerun · retry save<br/>the strip: what the automatic ones did, their daily limit"]
    route["/reviews (bridge)<br/>loopback, no-store, no session's door"]
    auto["AutoReviews<br/>one per new pull request, a limit a day<br/>off by default"]
    lead["A LEAD run<br/>the steps and the end chosen at its launch"]
    service["ReviewService<br/>reserve → pin → send → report → findings"]
    evidence["Pinned evidence<br/>transcript, commits, files, checklist<br/>whether its list of changed files is complete<br/>read twice, digests checked again"]
    github["GitHub, by gh<br/>a pull request's head, words and checks"]
    reviewer["The reviewer<br/>a sandboxed Claude client: no tools, no tmux<br/>its hooks are ignored"]
    store["ReviewStore (rack.sqlite)<br/>one attempt, one report or a reason"]
    findings["FindingStore (rack.sqlite)<br/>stable audit and concern ids"]
    page -->|"POST /reviews/action, with the decision secret"| route
    page -->|"GET /reviews · capability · offer · status · auto"| route
    route --> service
    auto -->|"the same start"| service
    lead -->|"the same start"| service
    service --> evidence -->|"the packet, on stdin"| reviewer
    github -->|"gh pr view, on an offer, a start and an end"| evidence
    reviewer -->|"a strict answer, on stdout"| service
    service -->|"first: the whole report"| store
    service -->|"then: each confirmed defect"| findings
    findings -->|"a receipt, or why it is unsaved"| store
```

## Lessons

The operator has a rack session read one finished LEAD run, or one problem that keeps being reported, and draft at most one lesson, then keeps or drops it. Nothing else
starts one: the end of a run knows nothing of this, and the runs that wait are read from the store. A kept lesson reaches
a worker only in its own brief, and its lead is not told. Off until the operator switches it on.

```mermaid
flowchart TD
    waits["Rack › TO REVIEW<br/>runs and drafts that wait"]
    page["Findings page › LESSONS<br/>one card at a time: reflect · keep · drop · renew · retire<br/>FIX starts a fix job · MARK FIXED: two presses<br/>MARK ALL FIXED: a list, then one press"]
    route["/lessons (bridge)<br/>loopback, no-store"]
    problem["Findings page › FINDINGS<br/>MAKE A LESSON in a problem with 3 reports or more"]
    service["LessonService<br/>one thread, one reading at a time"]
    evidence["The packet<br/>of a run: steps, questions, corrections, failing checks<br/>of a problem: reports, fix, decisions<br/>and the lessons the repository has"]
    reflector["A rack session, started for one of them<br/>tldrack lesson brief · answer<br/>the operator can watch it and close it<br/>closed by the rack once it has answered<br/>or an open session that asked for a run: tldrack lesson reflect"]
    store["LessonStore (rack.sqlite)<br/>attempts, lessons and their history"]
    runs["LEAD runs (rack.sqlite)<br/>and each run's folder"]
    page -->|"POST /lessons/action, with the decision secret"| route
    page -->|"GET /lessons · counts · comparison"| route
    problem -->|"GET /lessons?problem= · POST /lessons/action"| route
    waits -->|"GET /lessons/counts"| route
    route --> service
    worker["A worker that was given a lesson<br/>tldrack lead lesson L-… --wrong"]
    worker -->|"POST /lead/lesson, known by its pane: pauses it"| service
    runs -->|"read only"| evidence
    reports["FindingStore (rack.sqlite)"] -->|"read only"| evidence
    service --> evidence -->|"the packet, as a private file"| reflector
    reflector -->|"POST /lessons/session, known by its pane: an answer that is checked"| service
    service -->|"a draft, none, or why it failed"| store
    runs -->|"a step's first spawn"| assign["StepLessons<br/>which kept lessons fit; one step of three goes without"]
    assign <--> store
    service --> compare["Do lessons help?"]
    runs --> compare
    compare <-->|"the result, stored once"| store
    assign -->|"at most two, one line each"| brief["The worker's own tldrack lead brief"]
```

## Playbooks

Switch on Playbooks in Settings → Features. DESCRIBE IT starts an agent to propose a draft. ASK starts one about
the playbook on the board, with its terminal below it, and what it proposes is drawn there as ghosts. Only ACCEPT
makes a draft a playbook, only JOIN adds its new steps to an open run, and only the operator's RUN starts a run.
The engine starts each agent step once its predecessors are done or skipped. YOU steps wait for the operator. STOP leaves active sessions running and starts no more steps.
The engine closes the idle session of a step that is done, unless somebody still wants it, and the rack draws every session
of a playbook under one head.
ASK FIRST and the brief's rules instruct the agent. The rack does not enforce them.

```mermaid
flowchart LR
    rack["Rack · /snapshot<br/>playbook ids and titles · step_open · step_done<br/>playbook_group: one head per playbook"]
    terminal["Terminal · PLAYBOOKS"]
    page["playbooks.html<br/>Vue Flow board"]
    terminal -->|"mark Your pane"| page
    rack <-->|"step mark to board<br/>POST /focus to answer"| page

    reads["GET /playbooks<br/>drafts · versions<br/>runs · questions"]
    action["POST /playbooks/action<br/>decision secret"]
    skills["GET /playbooks/skills<br/>?directory="]
    page -->|"poll and reread on /events<br/>no run text in events"| reads
    page -->|"save · ACCEPT · JOIN · RUN · STOP"| action
    page -->|"saved directory"| skills

    author["Drafting agent"]
    action -->|"DESCRIBE IT · ASK"| author
    page <-->|"its terminal, attach only"| author
    author -->|"tldrack playbook propose"| draft["POST /playbook/draft<br/>any rack session"]
    store["PlaybookStore<br/>rack.sqlite"]
    draft -->|"draft for review"| store
    action -->|"operator decisions"| store
    reads --- store

    engine["PlaybookEngine<br/>up to 3 per run<br/>one per directory"]
    action -->|"wake on run changes"| engine
    engine <-->|"claim on disk before launch"| store
    engine -->|"AUTO · closes it once done and idle"| session["One tmux session<br/>per agent step"]
    session -->|"tldrack playbook brief<br/>sub · caveat · ask · done"| step["POST /playbook/step<br/>X-VC-Pane → session<br/>lineage → own step"]
    step -->|"progress and result"| store
    step -->|"step settled"| engine
    session -->|"/hook"| questions["StepQuestions<br/>in memory"]
    step -->|"ask"| questions
    reads --- questions
```

## Project map

What a project's LEAD runs led to, who decided what, and what is open. Off until the operator switches on Project map, and then only for the
repositories they enroll. Nothing reads a run for it but a request that opens that run.

```mermaid
flowchart LR
    page["The rack's page"] -->|"reads: its origin<br/>settings of a project: decision secret"| map["GET · POST /map<br/>parse → switch → caller → project"]
    session["A rack session"] -->|"X-VC-Pane: the project<br/>it works in, and no other"| map
    map --> table["One table of ops<br/>enrollment · reads · card<br/>a line for each part to come"]
    session -->|"tldrack turn result"| card["POST /turn/result<br/>what a turn says came of its work"]
    hook["/hook: the call before the command"] -->|"which turn runs it"| card
    card -->|"one provisional card of one turn"| store
    table -->|"open a run"| runs[("LEAD runs · decisions<br/>reports · plan mirror")]
    table <-->|"keep what is new of it<br/>one page at one revision"| store[("MapStore<br/>rack.sqlite")]
    worktree["worktree plugin<br/>/repos"] -->|"which repository a project is"| map
```

## Script runner

An experimental way for an agent to make several rack calls in one Node script and keep only what they add up
to. Off until the operator switches it on, and then only for a coordinator: both are
asked at every prompt and every run, so switching the rack off refuses it at once.

```mermaid
flowchart TD
    switch["Settings: Script runner<br/>features.json, off by default"]
    lead["a coordinator's session<br/>launched, resumed or adopting<br/>never its workers, never a plain session"]
    access["RunnerSwitch (bridge)<br/>switch, then: does this pane lead?"]
    prompt["UserPromptSubmit answer<br/>names tldrack run, to that session only"]
    cli["tldrack run · --api<br/>Node in the agent's own shell"]
    runs["/script-runs (bridge)<br/>metadata only: who, outcome, bytes"]
    trace["/script-runs/trace · /script-runs/source (bridge)<br/>each call's group, verb, names, time, bytes; never a value<br/>the source only from the run's own copy, hash checked"]
    recent["Findings page › SCRIPT RUNS<br/>live rows, a run's timeline, its source on demand<br/>no request at all while off"]
    switch --> access
    lead --> access
    access -->|"yes"| prompt
    cli -->|"GET /script-runs/access, then POST start · end"| runs
    cli -->|"POST /script-runs/trace while it runs"| trace
    runs --> access
    trace --> access
    recent -->|"GET /features, then GET /script-runs while on"| runs
    recent -->|"GET /script-runs/trace?run= while its row is open · GET /script-runs/source?run= on SOURCE"| trace
```

## Coordinator

A coordinator runs a planned feature through worker sessions and never does the work itself. The
bridge watches the workers at zero tokens and wakes the coordinator once per event. Only the operator answers a
decision, from the rack's DECISIONS card.

```mermaid
flowchart TD
    fork["LAUNCH fork › COORDINATOR<br/>AUTO, Claude or Codex"]
    launch["POST /lead/launch<br/>profile, resume?<br/>decision secret"]
    lead["Coordinator session<br/>main checkout, edits and forks refused"]
    store["rack.sqlite (bridge core)<br/>runs · steps · decisions"]
    worker["Worker sessions<br/>one worktree per step, on the worker model"]
    group["worktree task group<br/>open membership, a PR per step"]
    watcher["watcher<br/>zero tokens"]
    card["Rack DECISIONS card<br/>KEEP · options or ANSWER · DEFER"]
    secret["GET /decision-secret<br/>browser fetch only"]
    fork --> launch --> lead
    lead -->|"tldrack lead …"| store
    lead -->|"POST /lead/shadow · optional aggregate counts"| store
    lead -->|"lead spawn"| worker --> group
    worker -->|"lead ask"| store
    group --> watcher
    store --> watcher
    watcher -->|"one wake per event, typed when the pane is safe"| lead
    store -->|"GET /lead/state poll"| card
    secret --> card
    card -->|"POST /inbox/answer · defer"| store
    card -->|"POST /inbox/reveal · path from a waiting decision"| finder["Select in Finder on the bridge Mac"]
```

## Plans

A plan is one HTML file whose JSON block is the plan. `tldrack plan` is its only writer and pushes
every change to the bridge, which never opens the file. The rack draws the plan the opened row follows,
and the PLANS page lists them all.

```mermaid
flowchart TD
    file["plan.html in the main checkout<br/>a JSON block: phases, steps, after, a model per step"]
    cli["tldrack plan<br/>claim · done · draw · import"]
    lock["flock per plan<br/>one writer at a time"]
    mirror["plans.py mirror (bridge state)<br/>the last push · followers by lineage"]
    page["GET /plan/page<br/>sandboxed, no network"]
    card["Rack PLAN card<br/>count · chart · who holds what"]
    plans["PLANS page<br/>every plan, by directory · START COORDINATOR · NEW · IMPORT · MARK COMPLETE"]
    draft["a session's input<br/>the request, no Enter"]
    fresh["a new vc-N session<br/>AUTO, a saved directory, the request as its first prompt"]
    lead["lead status · spawn · close<br/>reconcile: a verified close is the tick"]
    runs["rack.sqlite<br/>run steps, plan_step"]
    cli --> lock --> file
    cli -->|"POST /plan after every write"| mirror
    mirror -->|"GET /plans?list=1 on a `plans` hint, else a poll: a light row per plan<br/>?key=: whole, each plan a live row follows, 8 at most"| card
    mirror -->|"GET /plans?list=1 on a `plans` hint, else a poll: a light row per plan<br/>?key=: a plan whole, while its steps or reviews are open"| plans
    plans -->|"POST /plan/ask: a kind and one field"| draft
    plans -->|"POST /plan/ask new_session: armed, two presses"| fresh
    plans -->|"POST /lead/launch: a plan's key, a model pair?, reviews?<br/>with the decision secret"| lead
    mirror --> page --> card
    runs -->|"GET /lead/state: plan_key, plan_step"| card
    runs --> lead -->|"claims and ticks through the same lock"| file
    lead -->|"POST /plan"| mirror
```

## Session ledger

Every conversation kept past the agent CLI's own cleanup, and the human decisions in it as rows. It
reads the transcripts on this machine into the bridge's data directory. Nothing leaves the machine.

```mermaid
flowchart LR
    claude["Claude transcripts<br/>every account, subagents"]
    codex["Codex rollouts<br/>and auto-review threads"]
    side["side ledgers<br/>permissions · Laya · rack activity · pushes<br/>trial arms · session costs · rack stats"]
    timer["bridge timer, 15 min<br/>nice'd child process"]
    ingest["ledger ingest<br/>incremental, one at a time"]
    raw["raw archive<br/>zstd frames, never deleted"]
    db["ledger.sqlite<br/>turns · events · tool calls"]
    relay["relay pass<br/>agent-typed prompts → machine"]
    links["Laya link pass<br/>each verdict → its conversation + turn<br/>laya_links, every pass"]
    use["export pairs · decisions<br/>Laya, the judge"]
    history["Rack HISTORY<br/>guarded search + conversation reads<br/>local / tailnet, no-store"]
    review["Laya review page<br/>GET /ledger/threads, one join a page<br/>thread bands"]
    find["Rack FIND box<br/>GET /ledger/rack-search<br/>each live row's thread + unread tail"]
    timer --> ingest
    claude --> ingest
    codex --> ingest
    side --> ingest
    ingest --> raw
    ingest --> db --> relay --> db
    db --> links --> db
    db --> use
    db --> history
    db --> review
    db --> find
    claude -.->|"the tail the ingest has not read"| find
    codex -.-> find
    review -.->|"pending ids: POST /ledger/ingest, once a minute"| timer
```

## Safety

Rack interaction history: `AgentRackComponent` → `metric` transport action → guarded
`POST /rack-metrics/event` → local `rack-metrics.sqlite`. `GET /rack-metrics` reads it back; settings
and experiment markers use `/rack-metrics/settings`.

Suggested next step: `AgentRackComponent` → `next_step` transport action (a REPORT, never an act) →
guarded `POST /next-step/event` → `next-step-log.jsonl`. [DO IT] presses the row's own control, so its
arm and refusals still run. `GET /next-step` reads the state and `POST /next-step/settings` switches
the mode.

Settings: `settings.html` reads `GET /doctor` (the checks `tldrack doctor` prints, as JSON) and
`GET /features`, and writes `POST /features` → `features.json` with the decision secret. A switch can only turn a part of
this bridge off or back on, never name a path or load code: `bridge/tldrack/features.py`. Its PLUGINS tab
is the same read and the same write for the plugin switches (every plugin of the checkout's `plugins/` has
one, named in the operator's list or not), with how each plugin fared at this start
(`bridge/tldrack/plugin_states.py`) and RESTART BRIDGE, which is `POST /update` below; a SETUP check
whose fix ends in a restart has the same press on its own row. What one browser
draws (the 3D office, motion) stays in that browser: `ui/src/config/rack-prefs.ts`.

Launch defaults: `GET/POST /profile-launch-settings`, owned by `bridge/tldrack/profile_launch_settings.py` — see the note there.

Asked settings: `tldrack settings request` in a session's pane → `POST /settings/request` → `rack.sqlite`, and
`/snapshot` carries `settings_requests` until the operator decides. `POST /settings/decide`, with the decision secret, runs
each accepted line's own save. The list behind `GET /settings` is drawn from the owners of the settings, and laya and
worktree offer theirs through the plugin context: `bridge/tldrack/settings_catalogue.py`, `settings_requests.py`.
The card is on the rack and on the Settings page: `ui/src/agent-rack/settings-requests-client.ts`. A page posts its browser's
own settings to `/settings/browser`, applies the accepted ones itself and posts how each went: `ui/src/settings/browser-settings.ts`.

Update: the rack's ⚙ dot and the Settings UPDATE card read `GET /update` (the checkout against its
remote, the page against the checkout, the running code against the disk). With the
decision secret, `POST /update {"action"}` fetches, or fast-forwards the checkout, rebuilds `ui/dist` and restarts the
bridge in place, or (`restart`, the PLUGINS tab's button, or a local shell without the secret) only installs packages that are behind and restarts it in place. The request names
an action and nothing else: `bridge/tldrack/update.py`.

What is guarded, and where. Hooks only report; deciding stays with you or a deterministic rule.

```mermaid
flowchart LR
    subgraph agent["Inside an agent session"]
        tool["a tool call"]
        perm["permission dialog<br/>PermissionRequest relays, never decides"]
    end
    subgraph br["tldrack bridge"]
        hostg["Host + Origin guards<br/>every route, plugins cannot widen"]
        loop["loopback bind<br/>127.0.0.1 only"]
        ttydO["ttyd -O<br/>origin-checked WebSocket"]
    end
    subgraph remote["Remote"]
        tail["tailnet only<br/>tailscale serve 443 / 8443"]
        pin["?remote= names a pinned host only<br/>(VITE_ALLOWED_REMOTE_HOSTS)"]
        push["phone push<br/>pointer only, no content"]
    end

    tool --> perm
    perm -->|"POST /hook: a report"| hostg
    pin --> tail
    tail --> hostg
    hostg --> loop
    loop --> ttydO
    push -.->|"you open the rack"| tail
```
