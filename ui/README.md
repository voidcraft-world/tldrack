# @tldrack/ui

tldrack's pages, as one Vite + Vue app. The bridge serves the build at `/`; a host application
can import the same modules as a package.

| Page | What it is |
|---|---|
| `index.html` | The rack: every agent session as a row, beside one live terminal |
| `review.html` | Laya review: grade Laya's verdicts, one card or one conversation at a time |
| `diagram.html` | How the rack works, one diagram per tab (the rack's ⌗ HOW button) |
| `office.html` | Floating agents in 3D (the rack's office button) |
| `evals.html` | The eval results: one results file from `bench/results/`, eight panels |
| `settings.html` | The rack's settings: setup, features, plugins, the terminal's appearance, launch directories (the rack's ALL SETTINGS button) |
| `training.html` | Compare local Laya snapshots and benchmark models, and review retraining results |
| `plans.html` | Find active and completed plans, create a plan or import one |
| `playbooks.html` | [PLAYBOOKS](../README.md#playbooks) · build a procedure, ask an agent for a change, review drafts and follow a run on the same board |
| `findings.html` | What the rack's agents reported and learned: a tab each for findings with the reviews, ideas, lessons, memory, script runs and the messages between sessions. TO REVIEW in the rack counts what waits there |
| `decisions.html` | Every decision a lead has waiting on you, whole and at reading size (POP OUT on a lead's DECISIONS card) |
| `code-map.html` | A repository drawn by its lines of code; press a file to read it |
| `stats.html` | What TLDRack itself uses: its own model calls, Laya calls, CPU and memory |

## Build and run

```bash
npm ci
npm run build              # writes dist/
npm test                   # Node unit tests
npm run test:components    # Vue component tests and line coverage
npm run test:accessibility # axe on the sealed rack, also included in npm run test:e2e
npm run typecheck          # vue-tsc
```

For the browser prerequisites and CI policy, see [Testing](../docs/TESTING.md).
The component suite uses jsdom 29 and Vue Test Utils 2.4 to support Node 22.18.
The glob override covers only the formatter pulled in by Vue Test Utils. Its default
glob release is deprecated and its deprecation notice fails the purity check.

`tldrack up` runs the build when `dist/` is missing, and the bridge then serves it:
`http://127.0.0.1:7682/`. A page talks to the origin that served it, so there is nothing to
configure. Rebuild and reload the browser to see a change.

For hot reload, run `npm run dev` and point the page at a bridge. The dev server is not the
bridge, so the page has to be told where one is:

```
http://localhost:5173/?remote=http://127.0.0.1:7681&bridge=http://127.0.0.1:7682
```

The bridge answers its own pages and no other page on this machine, so list the dev server once
in `~/.config/tldrack/settings.json` and restart the bridge:

```json
{ "allowed_origins": ["http://localhost:5173"] }
```

Vite moves to 5174 and up when 5173 is taken: list the address it printed. A page the bridge
refuses is named in the bridge's log, with this line to add.

`remote` is the ttyd origin and `bridge` the bridge's. The page remembers them, and the pages
it opens by name (settings, Laya review) talk to the same bridge; the rack's
⇄ SWITCH MACHINE forgets them. For a dev bridge use its ports (`7781` and `7791`).

## Terminal FX

Settings → Terminal FX previews and saves a look for this browser. Native is the default.
Choose Precision for recent output and a pointer lens, Mission Control for agent state and
command results, or Phosphor, Retro or Cyberdeck for screen treatments. Moving an individual
slider starts a custom mix. Native leaves that mix saved. Reset clears it.

Settings → Features → Shader effects gates the live terminal and the office. The preview
still works with the switch off. Reduced motion keeps the border static and skips flashes.
The patched ttyd page supplies cursor and pointer positions and OSC 133 command results
when the shell reports them. The rack can also show turn failures and completions.
Older or stock ttyd pages still get the rack-driven effects.

## The office

The Canvas strip and `office.html` share one renderer. FIT floats over the scene.
Each team or project occupies a labeled group of hexagonal tiles. Low Tide opens on a grassy
shoreline. White Tiles puts the same islands in a bright tiled room with cutaway walls.
Each screen shows the session's rack emoji. A raised, full-size screen means work is running,
including background jobs. An amber flag means the operator is needed. An idle screen is small and parked
low. These cues remain visible when motion is off.

An island under an agent means it works in a worktree; one in the main checkout stands on the bare tile. The ground
shows how far the branch got: bare sand with no open pull request, grass once one is open, and purple ground with
blossom trees once the work merged or landed. An idle island is low and greyed and keeps its ground. The rule is `island_ground` in `src/engine/terminal/island-status.ts`. Classic desks tint the hull and flag instead.

Use **Scene** to switch among **Low Tide**, **White Tiles** and **Classic desks**. The browser remembers this choice.
**Quiet** slows work outside the selected or hovered sessions. **Lively** speeds up the activity
animations. **Still**, rack quiet mode and reduced motion hold the poses. The wall monitor is optional.

The view draws only when a frame would show something new. A drag, a flight or a hover change has the display's full rate,
hovering figures and running water about 30 frames a second, and a view where nothing moves draws nothing.
What wakes it: owned by `src/agent-office/office-frames.ts`.

The wheel or a pinch travels toward the cursor, slows near a surface and crosses it if you keep going. A left drag
turns round what it took hold of. W flies toward the cursor and steers near the edges; a released key coasts.
F focuses an agent. Right-click an agent for actions or a screen or island for focus. The arrows beside FIT, and the mouse's side buttons, go back and
forward through the views a row, a focus or FIT left. Pressing a row moves the camera to that agent;
a focus the rack restores by itself does not.
Names are perspective-scaled 3D nameplates. They grow by at most 50% or shift a short distance only
when the projected desks, robots and nearer labels leave room. Farther overlapping names fade gently;
none are dropped. A short leader appears only when a label moves. The selected session keeps its bright
halo through furniture. Agent monitors are 50% larger in both dimensions.

The office keeps hardware antialiasing and supersamples the viewport, with an eight-million-pixel
budget for larger windows. Text uses double-resolution textures, mipmaps and anisotropic filtering;
floating names and floor inscriptions have a thin dark outline, and names have a dark translucent
backing. Rendering quality is owned by `src/agent-office/office-render-quality.ts`; texture painting
is owned by `src/engine/terminal/agent-office-scene.ts`.

In Classic desks each room is cut into up to three bands, left to right: NEEDS YOU, WORKING, IDLE. An agent sits in the
band its state names and moves when its state crosses one; an empty band takes no floor. A wall monitor
stands behind the back row with the whole rack on it: the three counts, each account's usage (or that it
is out), each machine's CPU and memory. The bands are owned by `src/engine/terminal/agent-office-logic.ts`
and the monitor's lines by `src/engine/terminal/office-board.ts`.

Floor readouts reuse the open DEVICES section's cached session sample: each desk or service, each room,
and all sections combined. They include only sessions represented in the office; partial totals show
sample coverage. Missing CPU is an em dash, never zero. Closing DEVICES freezes these readings as stale.
The number definitions and sampling cost belong to `../plugins/devices/devices_plugin/sessions.py`.

Label placement runs only after camera, viewport, or layout changes, at most 25 times a second, with
bounded local candidate searches and no minimum pixel size. Floor textures change only when the formatted numbers change. Neither
view starts an extra process sampler or network poller.

REPO, beside FIT, switches the office to the repository: one island per local branch, the base
branch at the front and four bands behind it (NEED YOU, IN USE, ABSORBED, CLEAN), with FETCH,
CLEANUP, DELETE ABSORBED and PRUNE at the bottom. It polls the worktree plugin only while it is
open. Rack quiet mode holds its water still. What it shows and what each press does: `../plugins/worktree/README.md` § The REPO view. The
layout is owned by `src/engine/terminal/repo-scene-logic.ts`, the buttons by
`src/agent-office/repo-verbs.ts`, and what a press does by `src/agent-rack/repo-owner.ts`.

### Shader effects

Settings → Features → Shader effects controls both views in this browser. LITE switches effects off.

- In OFFICE, **Team links** traces the family under the pointer or the selected session’s family.
  Mint flows toward workers and amber returns from workers marked done or waiting. Choose **Standard** to hide links.
- **Activity**, **Context** and **CPU** show heat from blue to yellow to white. Activity counts changed
  observations over the past minute. Context shows the percentage used. CPU uses the DEVICES sample.
  Hover for the value. Red stripes mark a session that needs you. Missing samples leave the usual colours in place.
- In REPO, **Merge Singularity** sends a copy of the branch island to the base when the same open PR
  changes to merged while you watch. The branch stays selectable. Reduced motion holds team links still and skips the merge animation.

## The activity board

The selected session's activity view uses TLDRack's own rectangular SVG board: grouped tool tiles,
one current-activity connection, a context-use meter and a short trail of observed category changes.
The neutral-gray board measures its pane and redistributes the tiles when either dimension changes;
wide panes use a circuit layout, while taller panes use a grid. `src/agent-rack/activity-map-renderer.ts` draws the board.
`src/agent-rack/activity-stations.ts` assigns stations from session state, activity zone and tool name; its
stations and tool table are adapted from lot-map (MIT), and that file's header carries the notice.
Each tab samples every live agent while connected. History shows the latest 200 observations per
session, newest first. Category counts cover all changes observed in that tab, even after a refresh.
The tab saves categories, times and a fingerprint for duplicate detection in session storage on
navigation. The input is sampled last activity, so brief calls can be missed and times are when
the tab saw a change. Retention is owned by `src/agent-rack/activity-history.ts`.

## The evals page

`evals.html` is static: it reads no bridge. The build bundles the results files in
`../bench/results/`, and the page shows the newest real run, or `fixture.json` (invented numbers,
marked on every panel) while there is none. `src/evals/evals-model.ts` owns the pick.

The public copy is `../docs/evals/index.html`, one self-contained file that opens from the file
system and from GitHub Pages, with the README's figures beside it:

```bash
npm run export:evals                 # docs/evals/index.html + docs/evals/figures/*.png (both themes)
npm run export:evals -- --no-figures # the page alone, on a machine with no Playwright browser
```

Run it after a change to the page or a new results file, and commit what it writes: the unit
tests fail on an export older than its sources. The figures need Playwright's browser once
(`npx playwright install chromium-headless-shell`). `?theme=light` or `?theme=dark` stamps a
theme over the OS setting.

## Another machine

A rack page can drive a bridge on another machine, typically a phone over a tailnet:
`…/index.html?remote=<host>`. The host must be named at build time, or the page refuses it:

```bash
VITE_ALLOWED_REMOTE_HOSTS=mymac.tail1234.ts.net npm run build
```

It is an exact-host list and it is empty by default. `src/agent-rack/rack-remote.ts` owns why
a suffix rule is not safe, and why a page its bridge serves on this machine takes no other
address of this machine: only the dev server above, and a page opened from an address that is
not loopback, do.

## As a package

A host application imports modules by path. `package.json` `exports` is the whole public
surface: one entry per module, each a TypeScript or Vue source file, so the host's bundler
compiles them (Vite with `@vitejs/plugin-vue` needs no extra setup).

```ts
import { mount_rack_window, mount_rack_frame } from '@tldrack/ui/agent-rack/mount.ts';

// The whole rack page, fed by the bridge that served it (what index.html does):
mount_rack_window('#app');

// The same page as a satellite of your application's main window, over the window bus:
mount_rack_window('#app', { feed: 'bus' });

// The list alone, inside a frame of your application, which owns the terminal:
mount_rack_frame('#app');
```

Both take `settings`, a render function for the rack's settings tray, where a host puts its
own controls.

What a host has to know:

- **Three transports.** `agent-rack/rack-http-transport.ts` (the page talks to a bridge),
  `agent-rack/rack-bus-transport.ts` (a satellite window: `companion/companion-bus.ts` lists
  the messages your main window must speak) and `agent-rack/rack-transport.ts`
  (`create_iframe_transport`: a framed rack posts to `window.parent`).
- **One network gate.** `engine/terminal/local-network-gate.ts` keeps its opt-in in module
  state. Import it from this package and nowhere else: a second copy is a second gate, and the
  rack's fetches consult this one.
- **Machinery sessions.** SERVICES includes jobs launched directly in tmux when the bridge
  finds no agent evidence. To reserve names for plugin services, add their prefixes to
  `config/service-session-flags.ts` before you mount.
- **Storage.** Every key is `tldrack:…` in `localStorage`. `storage/migrate-keys.ts` copies the
  older `voidcraft:…` names once per origin; the mounts import it first.
- **Styles.** A mount loads the rack's own stylesheets (`styles/boot.ts`). A component you
  mount yourself, such as `laya-review/LayaReviewDeck.vue`, expects them on the page too, plus
  `laya-review/laya-review.css`.
- **Wire strings do not change.** The window-bus channel and message names, the frame
  messages and the terminal messages (`events/messages.ts`) are contracts with a host and
  with the bridge.

## Layout

| Directory | Holds |
|---|---|
| `src/agent-rack/` | The rack: the list, the page, the transports, and one client per bridge route |
| `src/engine/terminal/` | Pure logic the rack draws from: rows, cohorts, status, render options |
| `src/laya-review/`, `src/decide/` | Laya review and the Laya plugin's clients |
| `src/playbooks/` | The Vue Flow board, step editor, draft comparisons, live runs and history. `proposals.ts` draws a draft as ghosts on the board, and `PlaybookChat.vue` is the terminal under it. `run-address.ts` handles links from the rack and terminal |
| `src/agent-rack-diagram/`, `src/agent-office/` | The two smaller pages |
| `src/config/` | Flags, as plain objects a page or a host may set before mount |
| `src/styles/` | The shared stylesheets and their one loader |
| `tests/unit/` | One file per module under test; `tests/register.mjs` is the loader hook |

Sources import each other by relative path with the extension written, so `node --test` loads
them with no bundler and no alias.
