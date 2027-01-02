# tldrack bridge — agent guide

The rack's server: a host built on the public bridge core (`voidcraft-world-bridge`, on PyPI), with the CLI `tldrack`. It runs agent sessions in tmux, serves each one to the browser through **ttyd**, serves the rack page itself, and tells that page what every agent is doing. Everything listens on loopback only. It is a uv package with its own venv (`pyproject.toml`, `uv.lock`); the code is `tldrack/`.

Rack diagram: owned by `ui/src/agent-rack-diagram/rack-architecture.md` — update it when you add a plugin, route or hook.

A module's own docstring owns its why. This file is the map, the route contract, and the rules an agent would otherwise get wrong. Tests are `tests/test_<module>.py` unless a section names another file.

## Read by topic

Before changing a subsystem, read its reference. Paths in these guides are relative to the bridge package unless qualified.

- [Configuration, terminal launch and identity](guides/terminal.md)
- [Hooks, session state and profiles](guides/sessions.md)
- [Missions, LEAD, plans, decisions, shared memory and review](guides/coordination.md)
- [Playbooks, project map and ledger](guides/history.md)

## Security posture

- **Origins: the bridge's own pages only by default** (`tldrack/page_origins.py` owns why). `StatusHandler.ALLOWED_ORIGINS` is `page_origins.served_origins`: `http://localhost` and `http://127.0.0.1` on the terminal port and the status port, plus settings `allowed_origins`. `StatusHandler._allows_origin` passes an absent Origin (curl, CLI, native clients) and an origin in that set, and nothing else: **a page on another local port is refused like any other site**, where the core's own rule passes every loopback origin. No hosted site is allowed unless the operator lists it, and a local page they do trust (the UI's dev server, the rack through a forwarded port) is listed the same way. A refused local page is named once in the log with the line to add. Responses echo the caller's exact origin with `Vary: Origin`, **never `*`**; a rejected preflight is a 403. Never widen this to a port pattern: `/ws` is a writable shell and `/spawn` starts an agent on the caller's prompt.
- **Every route is guarded**, in `do_GET` and `do_POST`, ahead of the route; a route that acts on the machine or writes to disk re-checks with `_origin_allowed`. Do not exempt a route because it is read-only or its payload looks like telemetry: what matters is what the handler does with it. `/hook` opens a `transcript_path`, and a cross-origin form POST is a navigation with no preflight.
- **DNS rebinding is the attack a loopback bind does not stop; the `Host` header is the only thing that does.** A page on an attacker's hostname re-resolved to `127.0.0.1` makes a genuine same-origin connection, so every Origin check passes by construction. `host_allowed()` runs first and 403s a request addressed to a name the bridge does not answer to. Default: loopback names only; an absent `Host` passes (a browser never omits it).
- **Never widen the host list to a `*.ts.net` suffix.** Tailscale funnel publishes such names to the public internet. The page pins named machines for the same reason (`ui/src/agent-rack/rack-remote.ts`, `VITE_ALLOWED_REMOTE_HOSTS`); the two must stay consistent.
- **An absent `Origin` is not proof of a native client.** A no-cors browser GET (`<img>`, `<script src>`, an iframe) sends none either. The discriminator is `Sec-Fetch-Site`, which browsers send and CLIs do not. `_expensive_route_guard` applies it where the risk is the work performed: `/wait` and `/wait-any` (a held thread), `/events` (an SSE slot), `/capture` (a tmux shell-out) and the ledger reads. It is left off the merely readable routes on purpose: a plugin page in an iframe and a hand-typed URL both arrive with no Origin.
- **The bridge's own page names no `Origin` on a read.** A same-origin GET carries only `Sec-Fetch-Site: same-origin`, so the handler states the origin before any guard or plugin policy reads the request: owned by `tldrack/own_page.py` — see the note there.
- **The terminal port is loopback and `-W` makes the terminal writable.** Any local process can reach a shell at the terminal port while the bridge runs. That is the accepted trade-off; `--read-only` gives a view-only terminal. The URL arg is passed as argv to the `sh` wrapper, never interpreted as script text, and only selects a session name.
- **`-O` (`--check-origin`) must stay.** Without it any page the operator has open can open the ttyd WebSocket and write to the tty: drive-by RCE. CORS does not prevent this, because the same-origin policy never covered the WebSocket handshake. `-O` accepts only `Origin == Host`, so the page ttyd itself serves passes, and every other origin, and an absent Origin, is refused.
- **`GET /ws?arg=<name>` fronts ttyd's WebSocket** (`ws_proxy.py`) for a page on an allowed origin that is not ttyd's own. Upgrade only: a plain GET is 400, an unreachable ttyd is 502. After the Host and Origin guards it dials the ttyd port, rewrites `Host` and `Origin` to the upstream's own so `-O` passes, and relays bytes blind. Capped at `MAX_PROXY_SOCKETS`, and advertised as `bridge.ws_proxy`, because a browser gets no status code from a refused WebSocket. It is the only door to a shell that checks WHICH origin is asking. A capability that fails only at the socket layer needs a test (`tests/test_ws_proxy.py`): a green status port says nothing about a dead terminal.
- **ttyd does not listen on the network.** It cannot be told which names it answers to, and under rebinding `Origin` and `Host` are both the attacker's hostname, so `-O` alone accepted that handshake. ttyd now serves a Unix socket in a directory only this account can enter, and the terminal port is `ttyd_front.TtydFront` in the bridge's own process: it reads the first request head of each connection, refuses a `Host` that `host_allowed()` does not answer to (and an absent one), then relays bytes to the socket. A WebSocket is relayed blind after that check; any other request is one request per connection (`Connection: close` both ways) whose response head gets the frame policy, so the Host check reads every plain request. The terminal address does not change. `--no-status` execs ttyd alone, so there it keeps the loopback port with no `Host` check. **Do not drop `-O`**: it still stops the cross-origin handshake, and it still sees the browser's real headers.
- **Remote access goes through `tailscale serve`**: the proxy runs on this machine and dials `127.0.0.1`, so the bind and `-O` stay as they are.

  ```bash
  tailscale serve --bg --https=443  http://127.0.0.1:7681   # ttyd
  tailscale serve --bg --https=8443 http://127.0.0.1:7682   # status listener
  export VOIDCRAFT_BRIDGE_ALLOWED_HOSTS=mymac.tailXXXX.ts.net
  ```

  The proxy forwards the original `Host`, so the machine must be named (comma-separated; a full URL is reduced to its hostname). A 403 `host not allowed` on the remote path means the variable is unset. The remote page's origin (the tailnet `https://…` origin) is not loopback, so it must be listed in settings `allowed_origins`. **Never `tailscale funnel`** and **never a `0.0.0.0` bind.** If `-O` refuses on a new tailnet, fix the proxy's Host forwarding; never drop `-O`.
- **No other site frames a bridge page** (`tldrack/framing.py` owns why). The status listener sends `Content-Security-Policy: frame-ancestors` on every response (`StatusHandler.end_headers`), plugin pages included; the terminal front stamps the same policy on every plain ttyd response, and a response it cannot stamp is a 502, never an unstamped page. The policy names the same set the Origin guard reads (`page_origins.served_origins`), with no wildcard port: a page may frame the bridge when it may call it.
- **The injected script takes posts only from the frame that holds it, on an origin of that same set** (`trusted_parents`, baked into the patched index, so a new origin rebuilds the cache). That covers what `frame-ancestors` cannot: a hostile frame beside the terminal on a page that frames it legitimately. The config message carries only a clamped font size, and a soft key is a token from a closed table that has no Enter and nothing printable, and a find's text is compared, never typed (`index_patch.py` owns why). Keystrokes never leave the page.

## Commands

```bash
cd bridge && uv run pytest                 # all tests; one file: uv run pytest tests/test_snapshot.py
tldrack up                                 # start the rack (or find it up); the only way an agent gets a bridge
tldrack doctor [--json]                    # what this machine has, what is missing, the fix for each; changes nothing
tldrack hooks [--install [--profile ID]]   # print the hooks JSON, or merge it into every launch profile that lacks it
tldrack status                             # the running bridge: pid, who started it, live sessions, the `code:` line
tldrack kill [--with-tmux]                 # stop the bridge; tmux sessions survive unless --with-tmux
tldrack profiles [--install-hooks ID]      # the launch profiles, and each one's CLI / hooks / auth
tldrack notify [--init] [--test]           # phone push: state, make a topic, send a test
tldrack permissions                        # summarize permission requests and outcomes
tldrack next-step                          # report suggestions. Use --mode to set off, shadow or live
tldrack decisions status                   # see tldrack decisions import --help for imports
tldrack inspect SESSION [--json]           # explain live state and list retained incidents
tldrack replay INCIDENT [--json]           # recheck an incident without running the work
tldrack memory --help                      # shared notes, off by default
tldrack tell --help                        # a message to another session, off by default
tldrack review --help                      # the login reviews run on: the operator's to add, never an agent's
tldrack settings --help                    # read the settings, and ask the operator to change some
tldrack repo --help                        # worktree plugin commands
tldrack mission --help                     # session groups and shared context
tldrack lead --help                        # steps, workers and decisions
tldrack ledger --help                      # ingest, search, export and reports
tldrack plan guide                         # plan format and workflow. See tldrack plan --help for commands
tldrack run --api                          # experimental script runner. See .claude/skills/rack-script/SKILL.md
tldrack laya --help                        # install and status commands from plugins/laya/cli.py
```

- **Tests never touch the real home.** An autouse fixture in `tests/conftest.py` gives every test its own empty config, state and data directories.
- **Never kill the live bridge** (7681 and 7682); an agent may restart it in place: owned by the root `CLAUDE.md` — see the note there. Use the [sealed dev rack](../docs/TESTING.md#the-sealed-rack) for development.
- The operator's restart by hand is `tldrack kill && tldrack up`. Every session reattaches. The bridge restarts itself in two cases, both `tldrack/update.py`'s: as the last step of an update the operator pressed or switched to automatic, and when the operator presses RESTART BRIDGE on the Settings page (the PLUGINS tab's head, or a SETUP check whose fix ends in a restart; twice: the first press arms it).
- **CLI dispatch.** Bare `tldrack` runs the foreground server. Check `tldrack <command> --help`
  for each command's port options. `main` resolves paths and settings before dispatch except
  for `doctor`, which must be able to report a broken `paths.json` or `settings.json`.

### `tldrack up` (`tldrack/ensure.py`)

1. `/snapshot` answers: the bridge is up and is left alone.
2. Something holds the status port but does not answer: wait (a bridge mid-start looks like this); past `--timeout` it names the pid and the fix.
3. Nothing listens: build `ui/dist` when it is missing and the checkout has a build script (`--no-build` skips; a failed build never stops the start), then start the bridge. With settings `supervisor_url` set, that app is asked first and gets a short grace period. Otherwise the bridge starts in tmux on its OWN socket, `tmux -L tldrack-bridge-<status port>`, session `bridge`, so it is never a row in the rack. Its output is copied to `<state>/bridge-<status port>.log`.
4. Wait until every `--wait-for <route>` answers 200 (default: none). A plugin the snapshot says is not mounted fails at once.

It prints which case it found (down, starting, wedged, slow) and exits 0 or 1. `--no-start` only checks. The browser opens only when this run started the bridge and a person is at the terminal (`--open` / `--no-open` override). The started bridge gets a cleaned environment (`clean_env`): `TLDRACK_*` and `VOIDCRAFT_BRIDGE_*` ride through; an agent's `TMUX`, credentials and virtualenv do not.

## The status listener

A stdlib `ThreadingHTTPServer` on a daemon thread, loopback only, that subclasses the core's handler. Its routes are the `GET_ROUTES` and `POST_ROUTES` tables of `StatusHandler` in `main.py`; a new route goes in those tables and inherits the Host and Origin guards. Access logs are silenced; only state transitions are echoed.

**On the wire**: every route path, the `/snapshot` shape, the `tldrack-terminal-*` message names, and ports 7681 and 7682. `/snapshot` is additive only: keys are added, never changed or made required. The [snapshot contract](../schemas/tests/fixtures/snapshot-keys.json) pins the keys and routes, including compatibility aliases.

## Plugins

The plugin host, the Host and Origin guards, CORS and `/snapshot`'s `bridge` + `plugins` keys are owned by the public core, **`voidcraft-world-bridge`** (<https://github.com/voidcraft-world/voidcraft-world-bridge>; its own `CLAUDE.md` is the guide). This bridge depends on `voidcraft-world-bridge>=0.1.4,<0.2` and subclasses its `BridgeHandler`. 0.1.4 is the floor because it lets a host pass its own origin set. On 0.x a minor bump may break this host: widen the range on purpose.

- **Plugins are capabilities.** `main.py` asks `capability("laya")` or `capability("worktree")` once per use; a bridge without the plugin has that feature off, and nothing assumes one is mounted. This repo's plugins are under `plugins/<name>/`.
- **Discovery** (`tldrack/plugin_sources.py`): `TLDRACK_PLUGINS` wins over `<config>/plugins.json` (`{"version": 1, "plugins": [dirs]}`); a `plugins.json` that exists wins outright, even an empty list. Neither present: the checkout's default-on plugins (`DEFAULT_PLUGINS`: worktree, agent-canvas, claude-skills, laya, phone-link); an installed wheel has no checkout, so only the core's built-ins (today `local-llm`) load. `tldrack doctor`'s plugins line names the source. A plugin of the checkout's own `plugins/` that the list does not name is an extra: not mounted, and offered a switch that starts off (§ Feature switches), so it is switched on for the first time from the Settings page with no file to edit. That holds with no list (coordinator, devices) and beside an operator's `plugins.json` (every checkout plugin it leaves out). An exact list takes no extras: the variable, a `plugins.json` with `"exact": true`, or one that cannot be read. The checkout's `plugins/` is the only directory the bridge walks: a plugin kept anywhere else mounts only by being named in the list. A new plugin under `plugins/` gets a default there or joins the off list in `tests/test_plugin_sources.py`. These are this bridge's own names (`PLUGINS_ENV`, `PLUGINS_FILE`), so the core's own plugin variable never reaches it. A configured dir with a built-in's name is skipped.
- **Entry contract**: `<dir>/bridge_plugin.py` defines `PLUGIN_NAME` (lowercase kebab token) and `create_plugin(context)`. The plugin is duck-typed: `name`, `routes()`, `handle_get(subpath, query)`, `handle_post(subpath, query, body)`. Handlers return `(status, dict)` for JSON or `(status, bytes, content_type)` for a raw page. Routes mount under `/plugin/<name>/…`.
- **Host guarantees a plugin cannot weaken**: the Origin guard runs on every plugin POST before dispatch; a plugin that fails to import is logged and skipped; a handler exception becomes a 500.
- **Plugins run inside the bridge venv**: stdlib plus the core. Heavy work shells out to the plugin's own tooling, and every subprocess call carries a timeout, because handlers run on request threads.
- **A plugin may put a button in every terminal pane** by defining `pane_buttons()`: owned by `tldrack/pane_buttons.py` — see the note there.
- **Two opt-in affordances**, both clamped by the host: `handle_request(method, subpath, query, body, headers)` also receives the request headers (a plugin without it never sees one, because headers carry credentials); `max_body_bytes` raises that plugin's POST cap, never past the core's ceiling.
- `close_plugins` runs at normal exit and at once when status-server startup fails; the freshness watcher stops first.
- **Changing the core**: change and test it in its own repository, on a spare port. To run this bridge against an unreleased change, add a `[tool.uv.sources]` path entry to `pyproject.toml` temporarily and never commit it; `uv pip install -e` does not stick, because `uv run` re-syncs to the lock on every start. Release through the core's `scripts/release.py`, never a hand-pushed tag; with `VOIDCRAFT_BRIDGE_CONSUMERS` naming this directory, the release moves this lock. Restart the bridge to run it.

## Page contract

- The rack page appends the **full render query** to the ttyd URL: `fontSize`, `fontFamily`, `fontWeight`, `rendererType` and a JSON `theme`, built by `render_query()` in `ui/src/engine/terminal/terminal-render-options.ts`. The `-t` flags here are the defaults for a **plain browser visit** only: ttyd merges query options last, so the URL always wins and none of this needs a bridge restart.
- ttyd coerces a query option by the default's type: numbers go through `parseInt`, so a fractional `lineHeight` cannot use this path, and an object option (`theme`) is **merged**, so a partial theme keeps the bridge's value for every key it omits.
- The parent posts `{type:'tldrack-terminal-config', font_size}` (device px) into the frame on every load and font change; the patched page resizes xterm in place with the socket intact. ⌘/Ctrl + = / − / 0 inside the terminal post `{type:'tldrack-terminal-font-step', step}` to the parent, which clamps, persists and pushes the new size back (`ui/src/composables/useTtydFontStep.ts`). The remote rack's key bar posts `{type:'tldrack-terminal-key', key: <token>}`, and a FOR YOU task `{type:'tldrack-terminal-find', session, text}`. A raw ttyd ignores all four.
- **A session switch keeps the page**: owned by `tldrack/index_patch.py` (`install_switch`) — see the note there.
- `DARK_THEME` in `main.py` is **not** the source of truth for terminal colours: `TERMINAL_THEME` in `terminal-render-options.ts` is, and it reaches ttyd on the URL. Keep the four keys here tracking its background, foreground, cursor and selection, and do not copy its ANSI colours.
