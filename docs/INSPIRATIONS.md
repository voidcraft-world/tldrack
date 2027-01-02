# Inspirations

tldrack learned from the work below. Each row names what it took from that work.

No code below was copied into tldrack, except where a row says so. Works that tldrack does contain,
and their licences, are in [`NOTICE`](../NOTICE); what it downloads or calls at run time is in
[`lab/NOTICE`](../lab/NOTICE).

## Agent orchestrators

| Work | What tldrack took from it |
|---|---|
| [firstmate](https://github.com/kunchenguid/firstmate) by kunchenguid (MIT) | The biggest one. **Supervision costs no tokens**: a plain watcher sleeps on the fleet and wakes a model only for an event that needs action. The bridge works this way: hooks feed its state, and the LEAD is woken by one `<rack-wake …>` line, never by polling. Also: the coordinator never edits code; "ship" and "scout" crews; "evidence is never authorization"; a decision queue that comes back until someone closes it. Its words are its own: tldrack says worker, rack, change and report<!-- vocabulary: crew crews fleet fleets captain captains mate mates scout scouts --> (`tests/test_vocabulary.py`). |
| [herdr](https://github.com/herdrdev/herdr) ([herdr.dev](https://herdr.dev), Apache-2.0) | **Hooks alone leak status.** A turn interrupted with Esc stays busy, and an answered prompt stays "needs you", so the rack reads the agent's own session index as well as its hooks. Also: a terminal workspace that restores itself after a restart and gets you back to work fast. |
| [GhosttyEXTREME](https://github.com/steventsvik/GhosttyEXTREME) by steventsvik (AGPL-3.0; ideas only) | **One overview of every agent**, and acting from it only when the agent's own prompt is on screen. A per-launch secret on status, so text an agent prints cannot fake a state. |
| [OpenBot](https://github.com/openbot-hub/openbot) by Synthetify Labs (PolyForm Noncommercial; ideas only) | **"Nothing to report" is a call, not a phrase.** Its scheduled runs end without news through a tool the agent calls, because a model writes a sentence where an exact marker is asked for. `tldrack turn quiet` is that call for a turn the operator did not start (`bridge/tldrack/quiet_turns.py`); unlike there, Laya still judges the turn. |
| [harness2](https://github.com/google-research/harness2) by Google Research (Apache-2.0; ideas only) | **A finished run is read once for what it teaches.** Its experience reflector is where LEAD lessons come from: a lesson has a cue, its evidence and a confidence, a run gives at most one and often none, every claim cites the record, and `confounded` is a better verdict than an invented cause. Unlike there, a reflection starts only when the operator presses, and a lesson counts only once they keep it (`bridge/tldrack/lessons/`). |

## Project map

[page1](https://github.com/page1) proposed two views in [issue #451](https://github.com/voidcraft-world/tldrack/issues/451).
Trace the route to a result alongside the branches set aside and the ideas left open.
Give finished work that could change a decision a place in the day's reading.
Both ideas shaped the [project map](PROJECT_MAP.md).

## Playbooks

| Work | What tldrack took from it |
|---|---|
| [React Flow](https://reactflow.dev/) and [LiteGraph](https://github.com/jagenjo/litegraph.js) (ideas only, no code copied) | **Draw the order of work.** Connect two steps to make one wait for the other. Follow the same lines during a run to see which steps a question holds up. |
| [Vue Flow](https://vueflow.dev/) (MIT) | The rack already uses this library for its session graph. It supplies dragging, connecting, panning and zooming on the playbook board. |

## Search

[Xerj](https://github.com/xerj-org/xerj) inspired bounded, cited search results and worktree-aware code lookup.
[Search the rack](RETRIEVAL.md) describes the optional local path hints. No Xerj code is included.

## Rack scripts

| Work | What tldrack took from it |
|---|---|
| [Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp) by Anthropic (an article; ideas only) | **Intermediate results stay out of the model's context.** An agent writes code that calls its tools and returns only what it needs, so the outputs between calls are never read into the conversation. The script runner (`tldrack run`, experimental and off by default) does this for rack calls; its run directory keeps what the script read on this machine. |
| [Code Mode](https://blog.cloudflare.com/code-mode/) by Cloudflare (an article; ideas only) | **Hand the model a typed API, not a list of tools.** A script holds `rack`, whose one documented surface is a TypeScript declaration (`tldrack run --api` prints `rack.d.ts`), and every call goes through one function held to a closed table of routes. |

## The agent canvas

| Work | What tldrack took from it |
|---|---|
| [OpenUI](https://github.com/thesysdev/openui) by thesysdev (MIT) | The generative-UI move behind the canvas: register typed components, tell the model exactly those, and check every document it writes. An invalid action is skipped and the rest still run. |
| [Lavish](https://github.com/kunchenguid/lavish-axi) by kunchenguid (MIT) | **Agent-written HTML, reviewed and answered in a browser.** An agent draws a page beside its terminal, and the operator answers its questions on that page. |
| [PeerSpec](https://github.com/stefan-foo/peer-spec) by stefan-foo (source available; ideas only) | **A comment is pinned to a place in the page.** The operator points at the part they mean, collects several notes and sends them as one review, and the agent is told where each belongs. |

## Evaluation

| Work | What tldrack took from it |
|---|---|
| [Langfuse](https://github.com/langfuse/langfuse) (MIT core; ideas from the core only) | **A dataset is named by when it took its content**, so every Laya report says which version it scored, and promoting labels adds a version. Also: every model decision is a record that later reactions attach to, each naming its source (the decision ledger); training labels are checked by hand in a review queue (Laya review). |
| [lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness) by EleutherAI (MIT) | **A cached score is keyed by everything that produced it.** A probability from the CPU is not the one from MPS, so each Laya report is keyed by checkpoint digest, device and case id, and the nightly run does not score a checkpoint again when its last report has the same key. |

## The model

| Work | Role |
|---|---|
| [Laya](https://huggingface.co/convaiinnovations/laya) by Convai Innovations (Apache-2.0) | The base decision model tldrack fine-tunes to judge whether a finished turn needs the operator. |
| [ModernBERT-large](https://huggingface.co/answerdotai/ModernBERT-large) by Answer.AI (Apache-2.0) | The encoder inside Laya. |

## Diagnostics

| Work | What tldrack took from it |
|---|---|
| [OpenBot](https://github.com/openbot-hub/openbot) by Synthetify Labs (PolyForm Noncommercial; ideas only) | **The text a product adds to an agent's context has a budget.** It holds its own instructions and tool descriptions to byte counts a reviewer sees rise. `scripts/context_budget.py` does the same for the rack's guides, skills, hook answers and first prompts. |
| [pstack](https://github.com/peadar/pstack) by peadar (BSD-2-Clause) | Show how a stack was reconstructed and inspect saved evidence with the same rules used live. The optional Linux soak check can also run an installed pstack on its own sealed bridge. |

## The terminal

| Work | Role |
|---|---|
| [tmux](https://github.com/tmux/tmux) (ISC) | Every agent session is a tmux session; the rack attaches, never owns. |
| [ttyd](https://github.com/tsl0922/ttyd) by tsl0922 (MIT) | Serves each terminal to the browser; the bridge patches its page for the rack's controls. |
| [xterm.js](https://github.com/xtermjs/xterm.js) (MIT) | The terminal inside that page, and inside the rack. |

## The layout

| Work | What tldrack took from it |
|---|---|
| [lot-map](https://github.com/alexeyw/lot-map) by Aleksei Volodin (MIT) | The activity board's ten stations and which tool belongs to which. Earlier versions vendored its classifier whole; `ui/src/agent-rack/activity-map.ts` still adapts its tool table and carries its licence (see `NOTICE`). TLDRack draws its own board in `ui/src/agent-rack/activity-map-renderer.ts`. |
