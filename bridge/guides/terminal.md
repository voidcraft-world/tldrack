# Configuration, terminal launch and identity

## Configuration and paths

**Paths.** See [Where files go](../README.md#where-files-go) for role defaults, `paths.json` and
[per-store overrides](../README.md#individual-path-overrides). `tldrack/paths.py` resolves directories
and exports them to child processes. An unknown mapping key or missing mapped directory stops startup.
Use the three role directories for tests unless a test needs to redirect just one store.

**Settings** (`tldrack/settings.py`): `<config>/settings.json`. Every key is optional; an unknown key or a wrong type is a startup error.

| Key | Absent | Set |
|---|---|---|
| `allowed_origins` | only the bridge's own pages reach it | those browser origins do too: a hosted page, or a page on another local port such as the UI's dev server |
| `supervisor_url` | `tldrack up` starts the bridge in tmux | it asks that URL's app first |
| `supervisor_process` | no launcher reads as a supervisor | a bridge whose parent is one of those process names reports `launched_by.kind` `menubar` (a frozen wire name; `identity.py`) |
| `ui_dist` | the page is served from the checkout's `ui/dist` | from this directory |
| `session_namer` | a session keeps the name it was given | a model names it: `true` is Haiku, or a family (`"opus"`) |
| `lease_module` | live marks are not written (`live_marks.py`) | that file's lease functions are used |
| `decision_docs` | `tldrack decisions import` reads nothing | those globs, under `--root` (default `.`) |
| `standing_missions` | no standing mission is minted | each is minted once (`missions.py`) |
| `plugins` | every plugin keeps its safe defaults | `plugins.<name>` is that plugin's own object |

`plugins` is checked for shape only (an object of objects, keyed by a valid plugin name); each plugin validates its own keys and documents them in its README § Settings. A plugin reads its object through the context's `plugin_settings(name)` and the operator's origins through `allowed_origins` (`tldrack/plugin_context.py`; the contract is owned by `plugins/README.md` § What the context carries). An object naming a plugin that did not mount is a startup line and a `doctor` warning, never an error.

Also off by default, each with its own owner: phone pushes (`notify.json`, off until it names a topic) and the next-step suggester (default mode `off`; `tldrack next-step --mode shadow` turns it on). `tldrack doctor` lists every optional part, on or off.

**Environment**: `TLDRACK_PORT` (7681, ttyd), `TLDRACK_STATUS_PORT` (port + 1, so 7682), `TLDRACK_SESSION` (default `tldrack`), `TLDRACK_START_DIR`, `TLDRACK_PLUGINS` (colon-separated plugin dirs), `TLDRACK_UI_DIST`, `TLDRACK_NTFY_TOPIC` (a secret; under 24 characters is refused), `TLDRACK_LEAD_SKILL`, `TLDRACK_LEAD_STALL_MINUTES` (LEAD STALLED's threshold, default 5), `TLDRACK_FIX_CAP_USD`. The `Host` allowlist is the core's variable, `VOIDCRAFT_BRIDGE_ALLOWED_HOSTS` (see Security posture).

**Server flags**: `--port`, `--status-port`, `--session`, `--start-dir`, `--cmd` (full command override), `--pinned`, `--font-size`, `--read-only`, `--no-status`, `--no-index-patch`, `--print-hooks`, `--print-statusline`.

**Feature switches.** `tldrack/features.py` defines the defaults and records changes in
`<config>/features.json`. See [Running lighter](../README.md#running-lighter) and
[plugin switches](../../plugins/README.md) for operator controls. Experimental features and new
loops that make network requests without a click start off. Give a loop an `enabled` callable
it checks each tick and a `tick()` a test can call.

- `GET /features` lists switches. `POST /features` accepts `{"set": {key: bool}}`
  and returns 400 for unknown keys. A `now` switch takes effect immediately. A `restart` switch
  (`plugin:<directory name>`) is read by `load_rack_plugins` at startup.
- `tldrack/plugin_sources.py` resolves the available plugins. `tldrack/plugin_states.py` builds the
  rows for `ui/src/settings/PluginsTab.vue` after `switches.mounted` receives the registry.
  A gated plugin's `enable_key` is separate from its mount switch. An explicit
  `plugins.<name>.enabled` in `settings.json` wins. The page never writes that file or `plugins.json`.
- **An agent asks for a setting, the operator applies it.** `GET /settings` lists every one, `POST /settings/request` files what
  a session wants (its pane says who) and changes nothing. Only `POST /settings/decide` applies a line, behind the decision
  secret and through the setting's own save. A new setting needs an entry: `tldrack/settings_catalogue.py` says how, for a
  plugin's too. The request and its rules: `tldrack/settings_requests.py`. Never give an agent's door a way to decide.

**Start directory**: the startup directory (`DEFAULT_START_DIR`, or `TLDRACK_START_DIR`) seeds the saved launch default. `GET/POST /launch-directories` and `/spawn`’s optional `cwd`: owned by `tldrack/launch_directories.py`. Worktree and LEAD keep their own repository configuration.

## How ttyd is launched

`tldrack/main.py` runs:

```text
ttyd -p <port> -i 127.0.0.1 -O -t fontSize=<n> -t theme=<dark JSON> \
    -t titleFixed=tldrack -t disableLeaveAlert=true \
    -I ~/.cache/tldrack/index-<ver>-<hash>.html -a -W \
    sh -c '<ttyd_session_script>' ttyd-session
```

- **`-t disableLeaveAlert=true` must stay**, here and on the page's URL (`ui/src/engine/terminal/multi-terminal-layout.ts`): owned by the root `CLAUDE.md` — see the note there.
- **Multi-session by default**: ttyd's `-a` appends the URL's `?arg=` values to the command argv, so `$1` in the `sh -c` wrapper picks the tmux session and `--session` is only the fallback. `--pinned` drops `-a` and serves the one session; `--cmd` overrides the whole command. The default session name is validated to `[A-Za-z0-9_-]+` because it lands inside the shell snippet.
- **A bare ttyd URL is a constructor, not a view.** `tmux new -A` creates what it cannot find, so anything that saves or replays `?arg=<name>` brings back a session the operator killed, faster than a kill can land.

| URL | tmux | Who uses it |
|---|---|---|
| `?arg=<name>` | `new -A -s <name>`: attach or **create** | only the rack's live pane |
| `?arg=attach:<name>` | `attach -t =<name>`: attach **only** | everything persisted or replayed, and a worktree session's pane |

  Built by `ttyd_session_script()` (`tests/test_ttyd_script.py` executes it against a fake `tmux`). A failed attach prints why and blocks on `read`; exiting would let ttyd's client reconnect in a loop and spawn processes without end. `:` cannot occur in a session name, so the prefix is unambiguous.

- The bridge sheds an inherited `TMUX` / `TMUX_PANE` at startup (`PANE_IDENTITY_ENV`), or every attach reads as nesting.
- **Process model**: ttyd is a `subprocess.Popen` child so the status listener thread shares the process. The bridge mirrors ttyd's exit code, except that a `POST /shutdown` stop exits 0: a deliberate stop must never read as a crash. An update's restart takes the same exit and then re-executes instead of exiting (`restart_in_place`). `--no-status` execs ttyd directly.
- **Double-launch guard**: if the ttyd port has a listener and the status port too, exit 0 (idempotent). If only the ttyd port is taken, stay up in **status-only mode** beside it if every listener is a `ttyd`, else exit 1 (`terminal_port_refusal`). That ttyd serves its own page.
- Missing `ttyd` or `tmux` prints the install hint and exits 1. `tmux new -A` means a session survives browser reloads and can be attached from a terminal at the same time.

## The rack page is served by the bridge

`tldrack/ui_static.py`, `StatusHandler.do_GET` and `_serve_ui` in `main.py`. `GET /` and any path that is not an API route are answered from the built `ui/dist`, found per request: `TLDRACK_UI_DIST`, settings `ui_dist`, the checkout's `ui/dist`, then a packaged `_ui/`. API routes are asked first, so a build can never shadow one. Only regular files that resolve inside the build directory are served; `..`, an absolute segment or a symlink that leaves it names nothing. With no build, `/` answers 503 with a page that says to run `tldrack up`. Hashed files under `assets/` are immutable; HTML is `no-cache`. Because the page comes from the same loopback port as the API, no origin setup is needed.

## Index patching

ttyd's stock page knows nothing about the rack, so the bridge serves a **patched copy** through `ttyd -I` (`tldrack/index_patch.py`). ttyd has no index on disk, so once per (ttyd version, script revision, status port) the bridge starts a scratch ttyd on a random loopback port, fetches `/`, injects a `<script>` before the final `</body>` and caches the result under `~/.cache/tldrack/`. Any failure falls back to the stock page with a warning: the terminal always works. `--no-index-patch` opts out.

The injected script provides:

1. **Shift+Enter is a newline**: it sends backslash + CR, which agent CLIs and plain shells both read as a line continuation.
2. **No scrollbar**, and `color-scheme: dark`. Nothing is lost: tmux runs on the alternate screen, where xterm keeps no scrollback.
3. **Copy on select**: a tmux copy reaches the page only as an OSC 52 escape, which ttyd's xterm.js drops. Owned by `ui/src/engine/terminal/terminal-clipboard.ts` — see the note there; `tests/test_index_patch.py` runs the port against that file's vectors.
4. **Image paste, drop and + IMAGE**: `POST /images` saves PNG/JPEG/GIF/WebP bytes (signature checked, size capped) to a private temporary file and returns a quoted path, which `term.paste` puts in the draft without Enter. A file dropped on the pane takes the same road, and every file drop is claimed, because the browser's own answer is to open the file in place of the terminal. The upload names the pane's session, so the picture is that session's draft at once (§ Which picture is `[Image #N]`). Contract: `tldrack/images.py`; transport test: `tests/test_image_paste.py`. A remote viewer uploads to the viewed host's status port mapping (8443 by default, `imageBridgePort` on the URL to change it).
5. **◧ DRAW and ◇ SKILLS**: need the `agent-canvas` plugin. DRAW pastes a request from `GET /plugin/agent-canvas/draw` into the draft; SKILLS flips the pane's canvas view. Owners: `plugins/agent-canvas/agent_canvas/draw.py` and `desk.py`.
6. **✓ CHECKS** starts the `ci-sweep` skill in its OWN session (`POST /plugin/claude-skills/run`), and is drawn only when that key is in `runnable` on `GET /plugin/claude-skills/state`: the allow-list is the operator's and empty by default (`plugins/claude-skills/claude_skills/run.py`). **PLAYBOOKS**, while its switch is on, opens a playbook on its board with the pane's directory marked, and never starts a run. Owned by `tldrack/index_patch.py` (`install_playbooks`) — see the note there.
7. **A LEAD's limits** (top left, on a lead's pane only): the merge toggle, AUTO-MERGE or MANUAL-MERGE, and the MAX WORKERS − N + stepper, read from `GET /lead/state?session=` and set with `POST /lead/merge-mode` and `POST /lead/ceiling`. See § Missions, LEAD and the decision inbox.
8. **⤒ TOP** (top middle): jumps to the first prompt of the conversation, then reads ⤓ END to come back. It types the agent's own scroll keys (Ctrl+Home, Ctrl+End), because an alternate-screen agent leaves no tmux history. Owned by `tldrack/index_patch.py` (`SCROLL_JUMPS`) — see the note there.
9. **Font size and soft keys**: see Page contract.
10. **The mark on a FOR YOU task**: a press on a task has the script page back to its text with the agent's scroll keys and draw boxes over it. Owned by `tldrack/index_patch.py` (`FIND_KEYS`) — see the note there.
11. **Plugin buttons**: whatever mounted plugins declare with `pane_buttons()`, served by `GET /pane-buttons` and drawn after + IMAGE. A press POSTs to the plugin's own route and pastes its answer without Enter. Owned by `tldrack/pane_buttons.py` — see the note there.

Without the plugin a button shows the reason beside it and types nothing. The `postMessage` strings must match `ui/src/events/messages.ts`: owned by `tldrack/index_patch.py` — see the note there.

## Identity, status and kill

- `tldrack/identity.py` captures at startup who launched the bridge: pid, cwd, tty (through `ps`, since a supervised bridge has its stdio redirected), and a nearest-first walk of the parent chain that classifies the launcher (an agent, a supervisor, tmux, a terminal app, launchd, headless). macOS `ps -o comm=` prints a full path that may contain spaces: split once from the left and classify on basenames.
- The result is the `bridge` key of `GET /snapshot`. Native clients decode strictly: keep the key additive, and never add required keys to session rows.
- `POST /shutdown` → 200 `{"ok", "pid", "mode"}`, then `ShutdownControl.trigger()`. Full mode terminates the owned ttyd child. Status-only mode SIGTERMs the external ttyd **only if `ps` still says it is `ttyd`** (`terminate_if_ttyd`): never signal a port squatter the bridge cannot name.
- `POST /kill-session?session=<name>` kills one tmux session with `tmux kill-session -t =<name>`. The `=` forces an exact match; a bare `-t` would prefix-match another session. An already-gone session is `killed: false` at 200; only a real tmux failure is 500. It forgets the name in every per-session store a close owes, and keeps its last reported row as an ended one (see `/snapshot` below).
- `tldrack kill --with-tmux` kills only the sessions the pre-kill snapshot listed as live, never `tmux kill-server`.
- **`bridge.freshness`: is the running code still the code on disk?** Owned by `tldrack/freshness.py` — see the note there. `null` means the watcher never started: unknown, never stale. Staleness is a content hash, so a touch or a byte-for-byte revert is not stale. A preflight compiles and imports the changed tree in a CHILD process, because re-importing in-process would swap modules under live threads. `busy` lists each plugin's optional `busy_reasons()`. `tldrack status` prints it as the `code:` line.
- **A supervisor owns the bridge it started.** While its auto-start is on it restarts a killed bridge within seconds; `status` and `kill` both warn about this.
