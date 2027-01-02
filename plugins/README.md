# plugins/

Capabilities the rack mounts on the bridge's status port, kept out of the bridge itself. Each directory
is a self-contained package with its own `pyproject.toml` and tests (`uv run pytest` inside it). The
bridge loads the directories listed in `~/.config/tldrack/plugins.json`
(`{"version": 1, "plugins": ["/abs/dir", …]}`) and advertises each mounted plugin on `GET /snapshot`
under `plugins`.

| Plugin | Does | Default |
|---|---|---|
| [`worktree/`](worktree/) | Worktree-backed agent sessions, the PR button, the branch harbor, the `wt` command | on |
| [`agent-canvas/`](agent-canvas/) | A small pane per agent: typed docs, diagrams, one-click answers typed back | on |
| [`claude-skills/`](claude-skills/) | Every Claude Code skill on this machine; `/run` starts an allow-listed one | on, `/run` empty |
| [`code-map/`](code-map/) | Every tracked file of your saved repositories by size in lines, and its text, for the Code page | on |
| [`coordinator/`](coordinator/) | Audits local Claude Code sessions for unfinished work | off |
| [`devices/`](devices/) | CPU and memory of this machine and each compute host | off |
| [`laya/`](laya/) | Laya, the local model that decides when a finished turn needs the operator | on |
| [`phone-link/`](phone-link/) | A token-gated listener the Android review app reaches over `adb reverse` | on |

**Every plugin the bridge knows has a switch on the rack's Settings page, PLUGINS tab.** A row per
plugin: whether it loaded (`✓`), is idle (`!`), is off (`·`) or failed (`✗`, with the error's class),
and its switch. A plugin is mounted when the bridge starts, so a switch waits for the next start, and
the tab's RESTART BRIDGE (pressed twice) makes it. Sessions keep running: they live in tmux, not in
the bridge.

- A plugin with default **on** mounts on a fresh clone with no config file, and can be switched off.
- A plugin with default **off** (coordinator, devices) is not mounted until its switch is on: no
  plugin list to edit. Both also keep a yes of their own, `plugins.<name>.enabled`, because they
  reach other machines or spend a model call. The switch mounts the plugin and says nothing more:
  once it is on, the row has ENABLE (pressed twice, with what it costs on screen), which says that
  yes. So it is the switch, ENABLE and one restart, and no file. `settings.json` is yours and no page
  writes it: the page's yes is kept in `features.json`, and it counts only while your file says
  nothing about `enabled` for that plugin. If the file says anything, it wins, and the row then
  names the key to set there. The bridge's output says which plugins a page switched on or told to
  run.
- With a `plugins.json` of your own, what it names is what mounts, and every plugin of this
  directory that it leaves out still has a row, off, with the same switch: a plugin is turned on for
  the first time from the page. Your file is not rewritten. A plugin kept in any other directory
  joins the way it always did, by one more directory in the list: this directory is the only one
  the bridge walks.
- An exact list has no such rows: `TLDRACK_PLUGINS`, or a `plugins.json` with `"exact": true` beside
  its `"plugins"`. What it names is what has a switch, and nothing can be added from the page.

A switch names a plugin by its directory name and nothing else: no path, no package, and nothing is
installed. The rules, and where the answer is stored (`features.json`): owned by
`bridge/tldrack/features.py` and `bridge/tldrack/plugin_sources.py` — see the notes there.

## The contract

A plugin is a directory holding `bridge_plugin.py`:

```python
PLUGIN_NAME = "my-plugin"  # lowercase kebab token, ≤ 32 characters


def create_plugin(context):  # the host's PluginContext
    return MyPlugin(context)
```

The returned object is duck-typed; the core's `voidcraft_world_bridge/plugins.py` owns the host side.

| Member | Contract |
|---|---|
| `name` | equals `PLUGIN_NAME` |
| `routes()` | route strings, advertised on `/snapshot` |
| `handle_get(subpath, query)` | `subpath` like `"/state"`, `query` from `parse_qs` |
| `handle_post(subpath, query, body)` | `body` is a parsed JSON object or `None` |
| `busy_reasons()` | optional: short strings for in-process jobs a restart would kill; lock-and-read only, no I/O |
| `handle_request(method, subpath, query, body, headers)` | optional: called INSTEAD of the pair, header names lowercased, for a plugin that must read a header |
| `pane_buttons()` | optional: `[{"label", "title", "route"}]`, buttons drawn in every terminal pane after + IMAGE. A press POSTs `{"session"}` to `route` (one of the plugin's own) and the answer's `paste` lands in the draft, never sent. Owned by `bridge/tldrack/pane_buttons.py` — see the note there |

A handler returns `(status, dict)` for JSON or `(status, bytes, content_type)` for a page or an asset.
Routes mount at `http://127.0.0.1:<status_port>/plugin/<name>/…`.

The host enforces, and a plugin cannot weaken: the Host and Origin guards on every request (a plugin may
narrow them through `handle_request`), failure isolation (an import error skips the plugin, a handler
exception is a 500), and first-configured-wins on a duplicate name.

A plugin follows: **stdlib plus the public core** (`voidcraft-world-bridge>=0.1.4,<0.2`, declared in its
`pyproject.toml` when it imports it); **never block long** (every subprocess carries a timeout); **additive
JSON** (a response only gains keys).

## What the context carries

The core guarantees `status_port` and `log`. The rest reads empty on a host that lacks it, so a plugin
reads each with `getattr(context, "<name>", None)` and keeps a default; the tests' fake contexts carry
none of them.

| Attribute | What | Absent means |
|---|---|---|
| `port`, `default_session`, `start_dir` | the terminal server's port, its default session, the bridge's start directory | no terminals; the working directory |
| `profiles` | the launch-profile registry. A plugin that starts an agent spawns through `spawn_argv`; one that asks a model headless builds the call with `headless_call` | bare `claude` |
| `plugin_settings(name)` | the `plugins.<name>` object of the operator's `settings.json`, a mapping; `{}` when unset. For coordinator and devices it may carry `enabled: true` from the Settings page instead, while the file says nothing about `enabled`: owned by `bridge/tldrack/features.py` — see the note there | every setting at its default |
| `allowed_origins` | the browser origins the operator configured for the bridge: a hosted page, or a page on another local port. The bridge's own pages are not in it | the bridge's own pages only |
| `feature_on(key)` | whether a switch of the Settings page is on, read as it is now | off |
| `tree_use(repo_key, trees)` | who uses each worktree: its sessions and their states, when an agent last worked there, and an unfinished LEAD run that needs its branch (`bridge/tldrack/tree_use.py`). None while the bridge cannot say | nobody can say: nothing is cleaned up automatically |
| `tree_use.seen_live(paths)` | when a live session was last seen in each worktree, epoch seconds, from the snapshots already built; a tree none was seen in is absent. None while the bridge cannot say | nobody can say: `git status` runs in every worktree in turn |
| `operator_refusal(headers)` | why a request is not the operator's own press, or None when it is: it carries the page's decision secret (`bridge/tldrack/decision_secret.py`). Ask it in `handle_request`, before an action that is the operator's alone | nobody is the operator: refuse the action |
| `subscription_calls` | one question to Claude in the background, on the operator's subscription or not at all: `missing()`, `room(stops)`, `ask(…)` and `scrub(text)`, which goes over any text that leaves (`bridge/tldrack/subscription_calls.py`) | no such call can be made |
| `offer_settings(name, read)` | adds the plugin's own settings to the list that agents read and may ask the operator to change (`tldrack settings`). `read()` answers them as they are now, each with an `apply` that runs what the plugin's own route runs. What an entry holds: `bridge/tldrack/settings_catalogue.py` | the plugin's settings are on its own page only |
| `code_lookup(root, query, definitions)` | ranked file and line matches from the saved checkout the Code plugin selected | code search unavailable |
| `saved_directories()` | the folders saved on Settings, Directories, each `{"label", "path"}`, read as they are now; `[]` while the list cannot be read | no saved folders: use `start_dir` |
| `changed(domain)` | the plugin's answers say something new, so the open pages read them again now: called after the commit, and only for a real change. `domain` is one of the bridge's (`bridge/tldrack/events.py` `ChangeHints`) | the pages find it at their next poll |
| `turn_addressees()` | who each Laya verdict's turn was for, the operator or another agent (a LEAD's worker answering its lead), read from the session ledger: an object with `stamp` and `of(decision_id, subject)`, or None while the ledger cannot say. The rule: owned by `bridge/tldrack/ledger/addressee.py` — see the note there | every turn counts as the operator's |

**Settings are the operator's, and every default is the safe one.** A plugin reads its own object once, at
`create_plugin`, validates each key it knows, ignores the rest, and says nothing when the object is
missing. A key is documented in the plugin's own README, in its § Settings, and nowhere else.

```json
{
  "plugins": {
    "worktree": {"repos": ["~/code/my-app", "~/code/tldrack"]},
    "claude-skills": {"run": {}},
    "coordinator": {"enabled": true},
    "devices": {"enabled": true}
  }
}
```

Origin lists stay per plugin. A plugin that checks a caller or a framing page builds its set from
`allowed_origins` plus the bridge's own pages, through the core's `CallerPolicy`, and never names a hosted
site of its own. The tldrack host refuses every other page before a plugin runs
(`bridge/tldrack/page_origins.py`); a plugin's own check is what holds on a host that does not.
