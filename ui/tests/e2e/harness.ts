/**
 * The journey harness: everything a browser journey (`tests/e2e/*.e2e.ts`) needs, and the one
 * place each of those things is decided. A journey imports from here and adds no helper.
 *
 * WHY `*.e2e.ts`. `npm test` and `scripts/projects.py` match `*.test.*`, so the edit hook never
 * opens a browser. `npm run test:e2e` runs these, one file at a time (`--test-concurrency=1`):
 * every journey starts its own rack on the same two dev ports, so two at once would collide.
 *
 * THE RACK (`start_rack`, `stop_rack`). A sealed dev rack from `scripts/dev_rack.py`, which owns
 * the seal, on a fresh root under /tmp (a tmux socket path must stay short). The rack serves THIS
 * checkout, never an installed copy:
 *
 * - the page is built fresh from this checkout's sources into `<root>/page`, never into `ui/dist`, which the live rack
 *   may be serving. A caller that runs several journeys names one new directory for them all in `TLDRACK_E2E_PAGE`
 *   (`scripts/ci_journeys.py run`): the first builds into it and the rest serve that build. It must be the caller's own and
 *   gone when it ends, or a journey would pass against an older page;
 * - the bridge runs from this checkout's `bridge/` through `uv run`, the way the CLI line
 *   `--tldrack` of dev_rack.py takes it, with `TLDRACK_UI_DIST` naming that page. The seal sheds
 *   the caller's `TLDRACK_*` variables, so the variable rides INSIDE the CLI line, after the seal:
 *   the one thing it carries in is the address of a directory this harness just built.
 *
 * Either one coming from elsewhere would let a journey pass against a page or a bridge that is not
 * the one under test. `stop_rack` stops only that rack, through dev_rack.py, and keeps its root
 * (the bridge's log is in it) when a journey failed.
 *
 * A FINISHED CHANGE, WITH NO MODEL (`agent_session`, `review_double`). `start_rack({ reviewer: 'double' })` starts the
 * bridge through `scripts/review_double.py`, which owns what that is, and gives the rack a second launch profile: a Claude
 * account whose directory is `<root>/claude`. The bridge reads transcripts from an account's directory alone, and the
 * sealed rack's one profile has none. Nothing is logged in there: a journey writes the transcript a Claude session would
 * have written, and posts its hooks, for a session that is a shell.
 *
 * WORKERS THE BRIDGE SPAWNS (`start_rack({ lesson_draw })`, `origin_repository`, `worker_brief`). That adds a Codex account,
 * and says which matching step goes without its lessons. The `claude` and `codex` of such a rack are the double's own, so
 * `POST /lead/spawn` starts one of those in a worktree and the bridge types its brief: owned by `scripts/review_double.py`.
 * The steps of a playbook run (`build_playbook`) are the same doubles, started by the bridge's own engine.
 *
 * A TREE THE PAGE MAKES (`start_rack({ bootstrap })`). The worktree plugin serves the repository its bridge starts in, which is this
 * checkout: a press on the island of + NEW would make a worktree of it. With a `bootstrap` the bridge starts in a repository of the
 * rack's own, whose bootstrap hook has that text and is pinned, so such a press stays under the rack's root.
 *
 * THE BROWSER (`open_rack`, `open_phone`, `open_page`, `open_blank`). Playwright's Chromium, or the executable
 * `TLDRACK_E2E_BROWSER` names (a host with its own browser, or a Playwright cache older than the
 * library). With no browser a journey FAILS with the install line: a journey that skips is a
 * journey nobody notices is not running.
 *
 * THE 3D VIEW (`start_rack({ scene: true })`). A runner has no GPU, so Chromium draws the rack's 3D view on the CPU, on every
 * animation frame for as long as it is on screen, and everything else on the page waits for it: measured on 2026-12-29, 5
 * frames a second and 3.6 s until a selected terminal was ready, against 60 and 0.08 s without it. As the scene grew, every
 * journey with a rack page open took two to three times as long. So a journey's pages open with the operator's own `3D view`
 * switch off, saved as the Settings page saves it (`src/config/rack-prefs.ts`). Four keep the scene:
 * `office.e2e.ts`, which is about it, `page-loads.e2e.ts` and `new-session.e2e.ts`, the page as a new operator gets it without and
 * with a session, and `accessibility.e2e.ts`, whose scan reads the canvas. `artifact-preview.e2e.ts` turns it on and off by its button.
 *
 * EVIDENCE. A test that fails leaves a screenshot of every open page under `ui/output/e2e/`, and the
 * browser's trace beside it when the rack stops. Git ignores `output/`: a screenshot shows local
 * paths.
 */
import { spawnSync, type SpawnSyncReturns } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import {
    appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, statSync, writeFileSync,
} from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { after, afterEach } from 'node:test';
import { fileURLToPath } from 'node:url';
import { chromium, type Browser, type BrowserContext, type BrowserContextOptions, type ConsoleMessage, type Frame, type Locator, type Page } from 'playwright';
import { FIXES_ROUTE, fixes_query, type FixSuggestReply } from '@tldrack/schemas/fixes.ts';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/lead.ts';
import { lesson_answer_schema, lesson_problem_packet_schema, type LessonDetailReply, type LessonProblemReply } from '@tldrack/schemas/lessons.ts';

import { REVIEW_COUNTS_POLL_MS } from '../../src/agent-rack/review-counts.ts';
import { RACK_PREFS_KEY } from '../../src/config/rack-prefs.ts';
import { terminal_arg_of } from '../../src/engine/terminal/multi-terminal-layout.ts';

const UI_DIR = fileURLToPath(new URL('../../', import.meta.url));
const REPO_DIR = resolve(UI_DIR, '..');
const DEV_RACK = join(REPO_DIR, 'scripts', 'dev_rack.py');
const REVIEW_DOUBLE = join(REPO_DIR, 'scripts', 'review_double.py');
const LEAD_DOUBLE = join(UI_DIR, 'tests', 'e2e', 'lead_double.py');
const VITE = join(UI_DIR, 'node_modules', 'vite', 'bin', 'vite.js');
/** Where a failure's screenshots and trace go: `output/` is git-ignored (the root's .gitignore). */
const OUTPUT_DIR = join(UI_DIR, 'output', 'e2e');

/** The variable that names a browser executable to use instead of Playwright's own. */
const BROWSER_ENV = 'TLDRACK_E2E_BROWSER';
/** The variable that names the directory a run of several journeys shares its page in (module docstring § THE RACK). */
const PAGE_ENV = 'TLDRACK_E2E_PAGE';
const INSTALL_LINE = `cd ui && npx playwright install chromium   (or set ${BROWSER_ENV} to a Chromium executable)`;
/** The sealed rack's one launch profile: dev_rack.py `SHELL_PROFILE` owns it. */
const SHELL_PROFILE_ID = 'shell';
/** The profile of the double's Claude account (`write_profiles`). */
const ACCOUNT_PROFILE_ID = 'invented';
/** How long a journey waits for the page to show something before it calls it missing. */
export const UI_TIMEOUT_MS = 15_000;
/** What the start of a playbook step's session and its first turn may take on a busy runner. */
const STEP_START_MS = 45_000;

/** How long a line typed in a pane may take to start before it is typed again. */
const RETYPE_MS = 2_000;

/** A rack `start_rack` started, as dev_rack.py recorded it in `<root>/rack.json`. */
export interface Rack {
    root: string;
    port: number;
    status_port: number;
    /** The page and the HTTP API, one origin: `http://127.0.0.1:<status_port>/`. */
    url: string;
}

type Screen = 'desk' | 'phone';

interface Run {
    rack: Rack | null;
    browser: Browser | null;
    /** The desk's window, and the phone's once `open_phone` ran. */
    contexts: Map<Screen, BrowserContext>;
    failed: boolean;
    /** `open_rack` ran: this file's run must account for every known finding. */
    opened_rack: boolean;
    known_seen: Set<string>;
    /** The rack pages draw the 3D view. */
    scene: boolean;
}

/** One journey file is one process (`node --test`), so one run of module state is the whole file. */
const run: Run = { rack: null, browser: null, contexts: new Map(), failed: false, opened_rack: false, known_seen: new Set(), scene: false };

// -- the rack -----------------------------------------------------------------------------------

function quote(arg: string): string {
    return /^[\w@%+=:,./-]+$/.test(arg) ? arg : `'${arg.replaceAll("'", `'"'"'`)}'`;
}

function ran_ok(what: string, result: SpawnSyncReturns<string>): string {
    if (result.error) throw new Error(`${what}: ${result.error.message}`);
    if (result.status !== 0) {
        const tail = `${result.stderr ?? ''}\n${result.stdout ?? ''}`.trim().split('\n').slice(-12).join('\n');
        throw new Error(`${what} exited ${result.status}:\n${tail}`);
    }
    return result.stdout;
}

/** A fresh root short enough for a tmux socket: under /tmp where there is one (macOS's own temp
 *  directory is too deep; dev_rack.py `SOCKET_PATH_MAX`). */
function fresh_root(): string {
    const parent = existsSync('/tmp') ? '/tmp' : tmpdir();
    return realpathSync(mkdtempSync(join(parent, 'tldrack-e2e-')));
}

/** Build this checkout's page into `out` (module docstring § THE RACK). */
function build_page(out: string): void {
    ran_ok(
        'building the page',
        spawnSync(process.execPath, [VITE, 'build', '--outDir', out, '--emptyOutDir', '--logLevel', 'error'], {
            cwd: UI_DIR,
            encoding: 'utf8',
            timeout: 180_000,
        }),
    );
    if (!existsSync(join(out, 'index.html'))) throw new Error(`the page build wrote no index.html into ${out}`);
}

/** The directory the rack at `root` serves its page from, built unless an earlier journey of this run did. */
function page_for(root: string): string {
    const shared = process.env[PAGE_ENV];
    if (!shared) {
        const own = join(root, 'page');
        build_page(own);
        return own;
    }
    if (!existsSync(shared)) {
        const part = `${shared}.part`; // moved into place whole: a build that died is never served
        build_page(part);
        renameSync(part, shared);
    }
    return shared;
}

/** This checkout's CLI as a shell line, with `env` set for it. */
function cli_line(env: Record<string, string | number>, cli: readonly string[] = ['tldrack']): string {
    const vars = Object.entries(env).map(([name, value]) => `${name}=${value}`);
    return ['env', ...vars, 'uv', 'run', '--frozen', '--quiet', '--project', join(REPO_DIR, 'bridge'), ...cli].map(quote).join(' ');
}

/** The Claude account of the rack at `root` (module docstring § A FINISHED CHANGE). */
const account_dir = (root: string): string => join(root, 'claude');

/** The sealed profile and that account, and a Codex one for a rack with workers, in a file of their own: dev_rack.py writes
 *  its `profiles.json` during the start. */
function write_profiles(root: string, workers: boolean): string {
    const path = join(root, 'profiles.json');
    const shell = { id: SHELL_PROFILE_ID, label: 'SHELL', kind: 'shell' };
    const account = { id: ACCOUNT_PROFILE_ID, label: 'INVENTED', kind: 'claude', config_dir: account_dir(root) };
    const codex = { id: 'invented-codex', label: 'INVENTED CODEX', kind: 'codex', config_dir: join(root, 'codex') };
    const profiles = workers ? [shell, account, codex] : [shell, account];
    for (const { config_dir } of [account, ...(workers ? [codex] : [])]) mkdirSync(config_dir);
    writeFileSync(path, JSON.stringify({ version: 1, default: shell.id, profiles }));
    return path;
}

/** `lesson_draw`: the rack's workers are doubles too, and this is what each draw of a held-out step gives (module docstring
 *  § WORKERS THE BRIDGE SPAWNS). */
type RackDoubles = { reviewer?: undefined; lesson_draw?: undefined } | { reviewer: 'double'; lesson_draw?: number };

/** `scene`: this journey's rack pages draw the 3D view, as a new operator's do (module docstring § THE 3D VIEW). */
type RackOptions = RackDoubles & { scene?: boolean; bootstrap?: string };

/** Start a sealed rack serving this checkout. One per journey file; `stop_rack` (or the file's end)
 *  stops it. Refuses, as dev_rack.py does, while anything holds a dev port. */
export async function start_rack({ reviewer, lesson_draw, scene = false, bootstrap }: RackOptions = {}): Promise<Rack> {
    if (run.rack) throw new Error(`a rack is already up at ${run.rack.url}: one per journey file`);
    run.scene = scene;
    const root = fresh_root();
    try {
        const page_dir = page_for(root);
        if (bootstrap !== undefined) {
            repository_at(root);
            mkdirSync(join(root, '.tldrack'));
            writeFileSync(join(root, '.tldrack', 'bootstrap.sh'), bootstrap);
        }
        const workers = lesson_draw !== undefined;
        const double = ['python', REVIEW_DOUBLE, ...(workers ? ['--lesson-draw', String(lesson_draw)] : [])];
        const line = reviewer
            ? cli_line({ TLDRACK_UI_DIST: page_dir, TLDRACK_PROFILES_PATH: write_profiles(root, workers) }, double)
            : cli_line({ TLDRACK_UI_DIST: page_dir });
        ran_ok(
            'scripts/dev_rack.py start',
            // The line carries the page: module docstring § THE RACK owns why.
            spawnSync('python3', [DEV_RACK, 'start', '--root', root, '--tldrack', line], {
                cwd: bootstrap === undefined ? REPO_DIR : root,
                // A personal zsh update prompt can swallow the first command typed into a new pane.
                env: { ...process.env, ZDOTDIR: root },
                encoding: 'utf8',
                timeout: 180_000,
            }),
        );
    } catch (error) {
        // A refusal before the start leaves no root behind; a start that died half-way stopped itself.
        if (!existsSync(join(root, 'rack.json'))) rmSync(root, { recursive: true, force: true });
        throw error;
    }
    const record = JSON.parse(readFileSync(join(root, 'rack.json'), 'utf8')) as { root: string; port: number; status_port: number };
    run.rack = { root: record.root, port: record.port, status_port: record.status_port, url: `http://127.0.0.1:${record.status_port}/` };
    if (bootstrap !== undefined) {
        const { root: trees } = await bridge_json<{ root: string }>('/plugin/worktree/state');
        if (!resolve(trees).startsWith(`${root}/`)) throw new Error(`a new tree would be made at ${trees}, outside the rack`);
        await bridge_json('/plugin/worktree/trust-hook', post_json({ sha256: createHash('sha256').update(bootstrap).digest('hex') }));
    }
    return run.rack;
}

/** The rack `start_rack` started; a journey that asks before it is a journey bug. */
export function current_rack(): Rack {
    if (!run.rack) throw new Error('no rack: call start_rack() first');
    return run.rack;
}

/** Restart the bridge the way Settings › RESTART BRIDGE does, and wait for the new process: the same rack directories and
 *  tmux sessions, and nothing the old one held in memory. The pid stays (`bridge/tldrack/update.py` owns why), so the
 *  start time is what tells the two apart. */
export async function restart_bridge(): Promise<void> {
    const started_at = async (): Promise<unknown> => ((await snapshot()).bridge as { started_at: unknown }).started_at;
    const before = await started_at();
    await bridge_json('/update', await operator_json({ action: 'restart' }), [202]);
    let seen = '';
    await eventually(
        'the bridge back after its restart',
        async () => {
            try {
                return (await started_at()) !== before;
            } catch (error) {
                seen = String(error); // between the two processes nothing listens
                return false;
            }
        },
        { timeout_ms: 60_000, last: () => seen },
    );
}

/** The same press while something is busy: the bridge goes on, and this is its sentence. */
export async function held_restart(): Promise<string> {
    await bridge_json('/update', await operator_json({ action: 'restart' }), [202]);
    let waiting: string | null = null;
    await eventually('the restart is held', async () => {
        ({ waiting } = await bridge_json<{ waiting: string | null }>('/update'));
        return Boolean(waiting);
    });
    return waiting ?? '';
}

/** Stop the bridge and start it, whatever it is busy with, as `tldrack kill` and `tldrack up` do. The sessions stay. */
export function stop_and_start_bridge(): void {
    ran_ok(
        'scripts/dev_rack.py again',
        spawnSync('python3', [DEV_RACK, 'again', '--root', current_rack().root], { cwd: REPO_DIR, encoding: 'utf8', timeout: 180_000 }),
    );
}

/** What a page that stays open meets while the bridge restarts: a read while nothing listens. */
export const NOBODY_THERE = /net::ERR_(CONNECTION|EMPTY_RESPONSE|INCOMPLETE_CHUNKED|SOCKET)|\[ttyd\] fetch \S+\/token:/;

/** And its one press of `route` with the secret of the bridge before, which the page sends again (`src/agent-rack/section-reads.ts`). */
export const stale_secret = (route: string): RegExp => new RegExp(`status of 403 .*${route}\\)$|POST \\S*${route}: 403$`);

/** Close the browser, stop the rack, and remove its root unless a test failed. Safe to call twice. */
export async function stop_rack(): Promise<void> {
    await close_browser();
    const rack = run.rack;
    if (!rack) return;
    run.rack = null;
    const stopped = spawnSync('python3', [DEV_RACK, 'stop', '--root', rack.root], { cwd: REPO_DIR, encoding: 'utf8', timeout: 120_000 });
    const clean = !stopped.error && stopped.status === 0;
    if (clean && !run.failed) {
        rmSync(rack.root, { recursive: true, force: true });
    } else {
        process.stderr.write(`journey: the rack's root is kept at ${rack.root} (the bridge's log is under state/)\n`);
    }
    ran_ok('scripts/dev_rack.py stop', stopped);
}

// -- the bridge's routes --------------------------------------------------------------------------

async function bridge(path: string, init?: RequestInit): Promise<Response> {
    return fetch(new URL(path, current_rack().url), { ...init, signal: AbortSignal.timeout(30_000) });
}

export async function bridge_json<T>(path: string, init?: RequestInit, ok: readonly number[] = [200]): Promise<T> {
    const response = await bridge(path, init);
    const text = await response.text();
    if (!ok.includes(response.status)) throw new Error(`${init?.method ?? 'GET'} ${path}: ${response.status} ${text.slice(0, 300)}`);
    return JSON.parse(text) as T;
}

function post_json(body: unknown): RequestInit {
    return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

/** `post_json` as the operator's page sends it: with the decision secret, asked for as a page does (`bridge/tldrack/decision_secret.py`).
 *  Asked for each time, because a restarted bridge has another. */
async function operator_json(body: unknown): Promise<RequestInit> {
    const page = { Origin: new URL(current_rack().url).origin, 'Sec-Fetch-Site': 'same-origin' };
    const { secret } = await bridge_json<{ secret: string }>('/decision-secret', { headers: page });
    const post = post_json(body);
    return { ...post, headers: { ...(post.headers as Record<string, string>), ...page, [DECISION_SECRET_HEADER]: secret } };
}

/** A `/snapshot` row, as much of it as a journey reads. */
export interface SnapshotRow {
    session: string;
    [key: string]: unknown;
}

/** `GET /snapshot`. */
export async function snapshot(): Promise<{ sessions: SnapshotRow[]; [key: string]: unknown }> {
    return bridge_json('/snapshot');
}

/** `POST /spawn` of a session of the sealed rack's shell profile; throws unless it answers 201. `parent_session`: the
 *  session it is a child of, as a coordinator's worker is. */
export async function spawn_shell(name: string, parent_session?: string): Promise<Record<string, unknown>> {
    return bridge_json('/spawn', post_json({ name, profile: SHELL_PROFILE_ID, parent_session }), [201]);
}

/** The same of the double's Claude account (`start_rack({ lesson_draw })`): an agent's row, whose input the bridge types into. */
export async function spawn_double(name: string): Promise<Record<string, unknown>> {
    return bridge_json('/spawn', post_json({ name, profile: ACCOUNT_PROFILE_ID }), [201]);
}

/** `POST /kill-session`: close `session`, as its row's ✕ does. */
export async function close_session(session: string): Promise<void> {
    const { killed } = await bridge_json<{ killed: boolean }>(`/kill-session?${new URLSearchParams({ session })}`, { method: 'POST' });
    if (!killed) throw new Error(`no live session ${session} to close`);
}

/** The lineage id of the live `session`: what tells it from an earlier session of the same name. */
export async function session_lineage(session: string): Promise<string> {
    const row = (await snapshot()).sessions.find((candidate) => candidate.session === session && candidate.live !== false);
    const id = (row?.lineage as { id?: unknown } | undefined)?.id;
    if (typeof id !== 'string') throw new Error(`/snapshot gives ${session} no lineage`);
    return id;
}

/** `GET /findings`, or `/findings/counts`: what the bridge holds, read past the page. */
export async function read_findings<T>(query: Record<string, string>, route: '/findings' | '/findings/counts' = '/findings'): Promise<T> {
    return bridge_json<T>(`${route}?${new URLSearchParams(query)}`);
}

/** `GET /reviews`: a page of statuses, or one review and its report (`{ id }`), read past the page. */
export async function read_reviews<T>(query: Record<string, string> = {}): Promise<T> {
    return bridge_json<T>(`/reviews?${new URLSearchParams(query)}`);
}

/** `GET /lessons`: a page of lessons or of runs, or one lesson with its source and history (`{ id }`), read past the page. */
export async function read_lessons<T>(query: Record<string, string> = {}): Promise<T> {
    return bridge_json<T>(`/lessons?${new URLSearchParams(query)}`);
}

/** A coordinator or its worker, on a shell: what it says to the bridge, from its own pane and with its own key. */
export interface RunSession {
    session: string;
    /** `POST /lead/<verb>`, and its answer; throws on a refusal. */
    lead: <T = Record<string, unknown>>(verb: string, body?: object) => Promise<T>;
}

export function lead_double(...args: string[]): string {
    const argv = ['run', '--frozen', '--quiet', '--project', join(REPO_DIR, 'bridge'), 'python', LEAD_DOUBLE, current_rack().root, ...args];
    return ran_ok(`lead_double.py ${args[0]}`, spawnSync('uv', argv, { encoding: 'utf8', timeout: 60_000 })).trim();
}

/** The header that says which pane asks, as every `tldrack` command run in it sends. */
function pane_headers(session: string): Record<string, string> {
    const { TMUX: _live, ...env } = process.env;
    const asked = ['list-panes', '-t', `=${session}:`, '-F', '#{pane_id}'];
    const pane = ran_ok(`the pane of ${session}`, spawnSync('tmux', asked, { encoding: 'utf8', timeout: 10_000, env: { ...env, TMUX_TMPDIR: join(current_rack().root, 'tmux') } })).trim();
    return { 'Content-Type': 'application/json', 'X-VC-Pane': pane };
}

/** POST each of `bodies` to `path` as `session` does from its pane, one after another, without a shell for each. */
export async function post_from_pane<T>(session: string, path: string, bodies: readonly object[]): Promise<T[]> {
    const headers = pane_headers(session);
    const answers: T[] = [];
    for (const body of bodies) answers.push(await bridge_json<T>(path, { method: 'POST', headers, body: JSON.stringify(body) }));
    return answers;
}

function run_session(session: string, key = ''): RunSession {
    const headers = { ...pane_headers(session), ...(key ? { 'X-VC-Lead-Key': key } : {}) };
    return { session, lead: (verb, body = {}) => bridge_json(`/lead/${verb}`, { method: 'POST', headers, body: JSON.stringify(body) }, [200, 201, 202]) };
}

/** A shell as a coordinator just launched, with the reviews its launch chose (`lead/review_choice.py`), if any. What is not
 *  real of it: owned by `lead_double.py` — see the note there. */
export async function launched_lead(session: string, reviews?: { plan_key: string; choice: object }): Promise<RunSession> {
    await spawn_shell(session);
    const given = reviews ? [JSON.stringify(reviews)] : [];
    return run_session(session, lead_double('launched', session, await session_lineage(session), ...given));
}

/** The repository of the rack's worktree plugin, made the first time it is asked for. */
function rack_repository(): string {
    return repository_at(current_rack().root);
}

function repository_at(root: string): string {
    if (!existsSync(join(root, '.git'))) {
        git_in(root, 'init', '-q', '-b', 'main');
        git_in(root, 'commit', '-q', '--allow-empty', '-m', 'Start');
    }
    return root;
}

/** Give that repository an `origin`, a directory beside it: `POST /lead/spawn` cuts a worker's branch from there. `slug`: it reads as
 *  that repository on the double's GitHub, and is fetched from the same directory (`scripts/review_double.py` `SSH`). */
export function origin_repository(slug?: string): void {
    const root = rack_repository();
    const origin = join(root, 'origin.git');
    git_in(root, 'clone', '-q', '--bare', root, origin);
    git_in(root, 'remote', 'add', 'origin', slug === undefined ? origin : `git@github.com:${slug}.git`);
    if (slug !== undefined) git_in(root, 'config', 'core.sshCommand', double_file(join('bin', 'ssh')));
}

/** Serve a second repository beside the rack's own, from the next `restart_bridge` on: a project can be enrolled from each. */
export function second_repository(name: string): void {
    const root = rack_repository();
    const path = join(root, name);
    mkdirSync(path);
    repository_at(path);
    writeFileSync(join(root, 'config', 'settings.json'), JSON.stringify({ plugins: { worktree: { repos: [root, path] } } }));
}

/** What one worker of `POST /lead/spawn`, or the agent of a playbook step, did with the first words it was given. */
export interface WorkerBrief {
    /** The program that ran in its pane. */
    cli: 'claude' | 'codex';
    /** The command that line named, its exit, and what it printed: the brief. */
    command: string;
    status: number;
    said: string;
}

const brief_path = (session: string): string => double_file(join('workers', `${session}.json`));

/** Whether `session`'s worker has read its brief. */
export const has_brief = (session: string): boolean => existsSync(brief_path(session));

/** Every session whose agent has read its brief, those that are closed too: until a name is used again, one more of them is one more
 *  agent that was started. */
export const briefed_sessions = (): string[] =>
    readdirSync(double_file('workers')).filter((name) => name.endsWith('.json')).map((name) => basename(name, '.json')).sort();

/** The brief `session`'s worker read, once the bridge typed its first line: its watcher looks every five seconds. */
export async function worker_brief(session: string): Promise<WorkerBrief> {
    await eventually(`${session} read its brief`, async () => has_brief(session), { timeout_ms: 45_000 });
    return JSON.parse(readFileSync(brief_path(session), 'utf8')) as WorkerBrief;
}

/** A shell as the worker `lead` spawned for a step of its run, at work: a worktree of its own, which a close reads, and a
 *  conversation, which its evidence names. The rack's root is what a sealed rack's worktree plugin serves, so that is where the
 *  first worker makes a repository. */
export async function spawned_worker(session: string, lead: RunSession, run_id: string, step: string): Promise<RunSession & { agent: AgentSession }> {
    const root = rack_repository();
    const tree = join(root, 'trees', basename(root), session); // `scripts/review_double.py` names the first, `worktree/repo.py` the rest
    git_in(root, 'worktree', 'add', '-q', '-b', session, tree);
    await spawn_shell(session, lead.session);
    lead_double('spawned', run_id, step, session, await session_lineage(session));
    const agent = agent_session(session, tree);
    await agent.ask('Take the step.');
    // A named hook can arrive before the bridge recognises the pane. Reading the brief checks the same live
    // worker as asking a question, without risking a second question.
    const worker = run_session(session);
    const pending = /no tmux pane was named|is not a live rack session with a lineage stamp/;
    let refusal = '';
    await eventually(`${session} can read its brief`, () => worker.lead('brief').catch((error: Error) => {
        if (!error.message.startsWith('POST /lead/brief: 403 ') || !pending.test(error.message)) throw error;
        refusal = error.message;
    }), { last: () => refusal });
    return { ...worker, agent };
}

/** `worker`'s turn is over, and `lead` closes its step. */
export async function close_step(lead: RunSession, worker: { agent: AgentSession }, step: string): Promise<void> {
    await worker.agent.say('The report is saved.');
    // The worktree plugin lists its trees again on its own time: a close cannot read one it does not list yet.
    const close = (): Promise<unknown> => lead.lead('close', { step });
    await eventually(`${lead.session}'s step is closed`, () => close().catch((error: Error) => {
        if (!error.message.includes('git_error')) throw error;
    }));
}

/** An invented run of one report step, from its launch to its end: its id, and what its lead was told at the end. The worker's
 *  `question` is what makes it worth a session: a run with no question, correction or failing check ends as `none` without one. */
export async function ended_run(name: string, question: string): Promise<{ run: string; told: object }> {
    const lead = await launched_lead(name);
    const { run } = await lead.lead<{ run: string }>('start', { title: `The ${name} run`, plan_text: `# ${name}\n\nRename the column.` });
    await lead.lead('step', { steps: [{ id: 'S1', title: 'Who reads the column', brief: 'List what reads it.', kind: 'report' }] });
    const worker = await spawned_worker(`${name}-s1`, lead, run, 'S1');
    const asked = await worker.lead<{ question: string }>('ask', { text: question, blocking: false, assume: 'I list it' });
    const answer = 'Yes, in the same commit.';
    await lead.lead('tell', { step: 'S1', question: asked.question, text: answer });
    const report = { text: '# Found\n\nThe weekly menu reads it.\n' };
    // A pending tell reaches this worker in the first report refusal (lead/service.py).
    const { error } = await bridge_json<{ error: string }>('/lead/report', {
        ...post_json(report), headers: pane_headers(worker.session),
    }, [409]);
    const tell = `<lead-message from="${lead.session}" run="${run}" step="S1"/> ${answer}`;
    const [reason, message, extra] = error.split('\n\n');
    if (!reason?.startsWith('not reported: your lead wrote') || message !== tell || extra !== undefined)
        throw new Error(`Unexpected report refusal: ${error}`);
    await worker.lead('report', report);
    await close_step(lead, worker, 'S1');
    const { run: ended, ...told } = await lead.lead<{ run: string }>('end');
    if (ended !== run) throw new Error(`the lead of ${run} ended ${ended}`);
    return { run, told };
}

/** What one `tldrack` command in a pane did. */
export interface PaneCommand {
    status: number;
    stdout: string;
    stderr: string;
}

/**
 * Run this checkout's `tldrack <args>` in `session`'s own pane, with `stdin` if it takes any, and return what it did.
 * The bridge knows an agent by its pane, so a command run anywhere else is nobody's. It is typed through tmux and not
 * through the page: nobody has to open a session for its agent to work. `status_port` points it at another port
 * (`lose_answers`).
 *
 * A shell that is still starting drops what is typed at it, so the line is typed again until its script says that it began.
 * Only the first of them runs: `mkdir` lets one in.
 */
export async function run_in_pane(session: string, args: string[], { stdin = '', status_port = current_rack().status_port } = {}): Promise<PaneCommand> {
    const { root } = current_rack();
    const at = mkdtempSync(join(root, 'pane-'));
    writeFileSync(join(at, 'in'), stdin);
    // The exit is written last and moved into place, so whoever sees it can read the rest.
    const line = `${cli_line({ TLDRACK_STATUS_PORT: status_port })} ${args.map(quote).join(' ')} < in > out 2> err`;
    writeFileSync(join(at, 'run.sh'), `cd ${quote(at)} && mkdir began || exit 1\n${line}\necho $? > exit.part\nmv exit.part exit\n`);
    // The rack's own tmux server: scripts/dev_rack.py `SEALED_DIRS` owns the directory.
    const { TMUX: _live, ...env } = process.env;
    const tmux_env = { ...env, TMUX_TMPDIR: join(root, 'tmux') };
    let typed_at = 0;
    const type_line = (): void => {
        // C-u before a second try alone: what is left of a line that was dropped in part. An agent's double is no shell, and reads it as text.
        const keys = ['send-keys', '-t', `=${session}:`, ...(typed_at ? ['C-u'] : []), `sh ${quote(join(at, 'run.sh'))}`, 'Enter'];
        ran_ok(`tmux send-keys to ${session}`, spawnSync('tmux', keys, { encoding: 'utf8', timeout: 10_000, env: tmux_env }));
    };
    await eventually(`tldrack ${args.join(' ')} started in ${session}`, async () => {
        if (existsSync(join(at, 'began'))) return true;
        if (Date.now() - typed_at > RETYPE_MS) {
            type_line();
            typed_at = Date.now();
        }
        return false;
    }, { timeout_ms: 30_000 });
    const read = (name: string): string => readFileSync(join(at, name), 'utf8');
    await eventually(`tldrack ${args.join(' ')} done in ${session}`, async () => existsSync(join(at, 'exit')), { timeout_ms: 60_000 });
    return { status: Number(read('exit')), stdout: read('out'), stderr: read('err') };
}

/** A port that hands each `method` `path` request to the bridge, waits for its answer and hangs up instead of passing it
 *  on: the bridge stored what it was sent, and the caller never hears so. `lost` holds the status of each answer dropped.
 *  Where it forwards to is the journey's to name, never the request's: any other request is answered 501 and not sent. */
export async function lose_answers(method: 'POST', path: string): Promise<{ port: number; lost: number[]; close: () => void }> {
    const lost: number[] = [];
    const server = createServer((request, response) => {
        if (request.method !== method || request.url !== path) {
            response.writeHead(501, { 'Content-Type': 'application/json' });
            response.end(JSON.stringify({ ok: false, error: `this port takes ${method} ${path} alone` }));
            return;
        }
        void (async () => {
            const body: Buffer[] = [];
            for await (const chunk of request) body.push(chunk as Buffer);
            const headers = { 'Content-Type': 'application/json', 'X-VC-Pane': String(request.headers['x-vc-pane'] ?? '') };
            const answer = await bridge(path, { method, headers, body: Buffer.concat(body) });
            await answer.arrayBuffer();
            lost.push(answer.status);
        })().catch(() => undefined).finally(() => response.destroy());
    });
    await new Promise<void>((up) => server.listen(0, '127.0.0.1', up));
    return { port: (server.address() as AddressInfo).port, lost, close: () => server.close() };
}

/** A finished turn on a sealed shell, without starting a model. */
export async function finish_turn(session: string, text: string): Promise<void> {
    const query = new URLSearchParams({ session, event: 'Stop' });
    await bridge_json(`/hook?${query}`, post_json({ session_id: session, last_assistant_message: text }));
}

/** `git` in `cwd`, as nobody and with none of this machine's settings. */
export function git_in(cwd: string, ...args: string[]): string {
    const nobody = ['user.name=t', 'user.email=t@example.com', 'commit.gpgsign=false', 'maintenance.auto=false', 'gc.auto=0'];
    const env = { ...process.env, GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_SYSTEM: '/dev/null' };
    const argv = [...nobody.flatMap((one) => ['-c', one]), '-C', cwd, ...args];
    return ran_ok(`git ${args[0]}`, spawnSync('git', argv, { encoding: 'utf8', timeout: 30_000, env })).trim();
}

/** The digest of every file under each of `paths`, by its path: git's own files too. */
export function digests_of(...paths: string[]): Record<string, string> {
    const files = paths.flatMap((path) =>
        statSync(path).isDirectory()
            ? readdirSync(path, { recursive: true, withFileTypes: true }).filter((one) => one.isFile()).map((one) => join(one.parentPath, one.name))
            : [path],
    );
    return Object.fromEntries(files.sort().map((file) => [file, createHash('sha256').update(readFileSync(file)).digest('hex')]));
}

/** What a Claude session in `session`'s place does, a step at a time: each edits the disk where Claude would, and writes the
 *  transcript entry Claude writes. What the bridge reads of an entry: `bridge/tldrack/review_evidence.py`. */
export interface AgentSession {
    transcript: string;
    ask: (text: string) => Promise<void>;
    /** Replace `before`, which is in the file once and is whole lines, by `now`. */
    edit: (path: string, before: string, now: string) => void;
    write: (path: string, content: string) => void;
    /** The hook before a command runs: what the bridge knows of it while nothing has been printed. */
    runs: (command: string) => Promise<void>;
    /** A command that ran and what it printed. */
    ran: (command: string, printed: string, began?: number) => void;
    /** Commit these paths, and answer the commit's id. */
    commit: (message: string, ...paths: string[]) => string;
    /** The closing message: the turn is over. */
    say: (text: string) => Promise<void>;
}

/** `session`, a shell of a rack with a reviewer, as an agent working in `cwd`. */
export function agent_session(session: string, cwd: string): AgentSession {
    const conversation = randomUUID();
    const transcript = join(account_dir(current_rack().root), 'projects', 'p', `${conversation}.jsonl`);
    mkdirSync(dirname(transcript), { recursive: true });
    const entry = (type: 'user' | 'assistant', message: Record<string, unknown>, at = Date.now(), more = {}): void => {
        const said = { type, uuid: randomUUID(), sessionId: conversation, timestamp: new Date(at).toISOString(), cwd, message, ...more };
        appendFileSync(transcript, `${JSON.stringify(said)}\n`);
    };
    const hook = (event: string, more: object): Promise<unknown> =>
        bridge_json(`/hook?${new URLSearchParams({ session, event })}`, post_json({ session_id: conversation, transcript_path: transcript, cwd, ...more }));
    const call = (name: string, input: object, content: string, toolUseResult: object, began = Date.now()): void => {
        const id = randomUUID();
        entry('assistant', { id: `m-${id}`, content: [{ type: 'tool_use', id, name, input }] }, began);
        entry('user', { content: [{ type: 'tool_result', tool_use_id: id, content }] }, Date.now(), { toolUseResult });
    };
    const lines = (text: string): string[] => text.replace(/\n$/, '').split('\n');
    const ran: AgentSession['ran'] = (command, printed, began) => call('Bash', { command }, printed, { stdout: printed }, began);
    return {
        transcript,
        ran,
        async runs(command) {
            await hook('PreToolUse', { tool_name: 'Bash', tool_input: { command } });
        },
        async ask(text) {
            entry('user', { content: text });
            await hook('UserPromptSubmit', { prompt: text });
            await new Promise((later) => setTimeout(later, 20)); // a file's clock is coarse: a write must not read as older than its prompt
        },
        edit(path, before, now) {
            const file = join(cwd, path);
            const was = readFileSync(file, 'utf8');
            const [head, ...rest] = was.split(before);
            if (rest.length !== 1) throw new Error(`${path} holds the text to replace ${rest.length} times`);
            writeFileSync(file, was.replace(before, () => now));
            const start = head!.split('\n').length;
            const hunk = { oldStart: start, oldLines: lines(before).length, newStart: start, newLines: lines(now).length };
            const changed = [...lines(before).map((line) => `-${line}`), ...lines(now).map((line) => `+${line}`)];
            const said = { filePath: file, originalFile: was, structuredPatch: [{ ...hunk, lines: changed }] };
            call('Edit', { file_path: file, old_string: before, new_string: now }, 'ok', said);
        },
        write(path, content) {
            const file = join(cwd, path);
            mkdirSync(dirname(file), { recursive: true });
            writeFileSync(file, content);
            call('Write', { file_path: file, content }, 'ok', { type: 'create', filePath: file, content, structuredPatch: [], originalFile: null });
        },
        commit(message, ...paths) {
            const began = Date.now();
            git_in(cwd, 'add', '--', ...paths);
            git_in(cwd, 'commit', '-q', '-m', message);
            ran(`git commit -m '${message}'`, `[${git_in(cwd, 'branch', '--show-current')} ${git_in(cwd, 'rev-parse', '--short', 'HEAD')}] ${message}`, began);
            return git_in(cwd, 'rev-parse', 'HEAD');
        },
        async say(text) {
            entry('assistant', { id: `m-${randomUUID()}`, stop_reason: 'end_turn', content: [{ type: 'text', text }] });
            await hook('Stop', { last_assistant_message: text });
        },
    };
}

/** A pull request that the double's GitHub may merge: green and clean unless it is said otherwise. */
export interface MergeablePull {
    state: 'landed' | 'open';
    /** The job that opened it, and its commit. */
    branch: string;
    head: string;
    checks?: 'green' | 'red' | 'running' | 'none';
    /** What a review of it reads. */
    title?: string;
    body?: string;
    files?: string[];
    /** When it was opened, as GitHub says it. */
    opened?: string;
}

/** The reviewer of a rack started with one, which also reads finished runs for their lessons. What each file does: owned by `scripts/review_double.py`. */
export const review_double = {
    /** Keep the next client waiting once it has its packet, or let it and the ones after it answer. */
    hold: (on: boolean): void => double_flag('hold', on),
    /** Take the login away, or give it back. The bridge shows a reading of it for a minute. */
    unavailable: (on: boolean): void => double_flag('unavailable', on),
    /** What it answers from now on; null: that every claim holds, or that a run teaches nothing. */
    answers(answer: object | null): void {
        if (answer === null) rmSync(double_file('answer.json'), { force: true });
        else put_double_file('answer.json', answer);
    },
    /** What GitHub says of each pull request from now on, by its link. The bridge keeps an answer that is not `landed` for a minute. */
    github(pulls: Record<string, 'landed' | 'open' | 'closed' | MergeablePull>): void {
        put_double_file('pulls.json', pulls);
    },
    /** Every turn that ends from now on draws the ✅ on its row, or none is judged. */
    checkmark: (on: boolean): void => double_flag('checkmark', on),
    /** What each launch was sent, oldest first. */
    packets(): unknown[] {
        const folder = double_file('packets');
        const files = readdirSync(folder).filter((name) => name.endsWith('.json')).map((name) => join(folder, name));
        return files.sort((a, b) => statSync(a).mtimeMs - statSync(b).mtimeMs).map((file) => JSON.parse(readFileSync(file, 'utf8')));
    },
};

function double_file(name: string): string {
    const folder = join(current_rack().root, 'review-double');
    mkdirSync(join(folder, 'packets'), { recursive: true });
    return join(folder, name);
}

/** `value` as that file, whole at every moment. */
function put_double_file(name: string, value: object): void {
    const path = double_file(name);
    writeFileSync(`${path}.part`, JSON.stringify(value));
    renameSync(`${path}.part`, path);
}

function double_flag(name: string, on: boolean): void {
    if (on) writeFileSync(double_file(name), '');
    else rmSync(double_file(name), { force: true });
}

/** `GET /capture`: the visible rows of the session's pane. `live` is false once it is gone. */
export async function capture_pane(name: string, lines?: number): Promise<{ session: string; lines: string[]; live: boolean }> {
    const query = new URLSearchParams({ session: name });
    if (lines !== undefined) query.set('lines', String(lines));
    return bridge_json(`/capture?${query}`);
}

/** Register `path` on `session`'s artifact shelf: the route
 *  `plugins/agent-canvas/scripts/register-artifact.py` calls, with the same body. */
export async function register_artifact(session: string, path: string): Promise<{ artifact: { name: string; [key: string]: unknown } }> {
    return bridge_json('/plugin/agent-canvas/artifacts/register', post_json({ session, path: resolve(path) }));
}

/** `POST /plan`: mirror `plan` as the plan file at `path`, the push `tldrack plan` makes after every write, and
 *  answer its key. The bridge never opens a plan file, so `path` names one without there being one. `page`: the plan's own
 *  page, as HTML; without it the plan has none to open. */
export async function push_plan(path: string, plan: unknown, page?: string): Promise<string> {
    return (await bridge_json<{ key: string }>('/plan', post_json({ path, plan, page }))).key;
}

/** `POST /features`: switch one of the rack's features, as the Settings page does. */
export async function set_feature(key: string, on: boolean): Promise<void> {
    await bridge_json('/features', await operator_json({ set: { [key]: on } }));
}

/** A press of the operator's about a lesson, for one that the journey is not about. */
export async function decide_lesson<T>(action: object): Promise<T> {
    return bridge_json<T>('/lessons/action', await operator_json(action));
}

/** A kept lesson that says `words`, for a journey that is not about how one is made: `problem`, of three reports or more, is read
 *  by a session as MAKE A LESSON has it read, and the draft is kept. Its id. */
export async function taught_lesson(problem: string, words: { cue: string; lesson: string }): Promise<string> {
    const reading = async () => (await read_lessons<LessonProblemReply>({ problem })).problem!;
    const { repositories } = await bridge_json<FixSuggestReply>(`${FIXES_ROUTE}?${fixes_query({ suggest: [problem] })}`);
    const known = review_double.packets().length;
    review_double.hold(true); // the answer cites the record, so it is written once the session was given that
    await decide_lesson({ action: 'reflect_problem', problem, repository: repositories[0], if_rev: (await reading()).rev });
    await eventually('its session has the record', async () => review_double.packets().length > known, { timeout_ms: STEP_START_MS });
    const evidence = [lesson_problem_packet_schema.parse(review_double.packets().at(-1)).evidence[0]!.id];
    const tried = [{ what: 'Started it by hand.', verdict: 'no_effect', why: 'The next session met it again.', evidence }];
    const lesson = { ...words, evidence, confidence: 'high', why: 'Three sessions met it.', scope: { paths: ['store/**'], terms: ['tests'] } };
    review_double.answers(lesson_answer_schema.parse({ tried, lesson }));
    review_double.hold(false);
    const id = await eventually('it gave a lesson', async () => (await reading()).reflection?.lesson, { timeout_ms: STEP_START_MS });
    review_double.answers(null);
    await decide_lesson({ action: 'keep', id, if_rev: (await read_lessons<LessonDetailReply>({ id })).lesson!.rev });
    return id;
}

/** Make these directories in the rack's root, and save them as the launch directories, as the Settings page does: their paths. */
export async function save_directories(...names: string[]): Promise<string[]> {
    const paths = names.map((name) => join(current_rack().root, name));
    for (const path of paths) mkdirSync(path);
    const directories = paths.map((path, at) => ({ label: names[at], path }));
    await bridge_json('/launch-directories', post_json({ directories, default_path: paths[0] }));
    return paths;
}

// -- the browser ----------------------------------------------------------------------------------

async function browser(): Promise<Browser> {
    if (run.browser) return run.browser;
    const executablePath = process.env[BROWSER_ENV] || undefined;
    try {
        run.browser = await chromium.launch({ executablePath });
    } catch (error) {
        const first = (error instanceof Error ? error.message : String(error)).split('\n').find((line) => line.trim()) ?? '';
        const which = executablePath ? `${BROWSER_ENV}=${executablePath}` : "Playwright's Chromium";
        throw new Error(`no browser for the journeys (${which}): ${first.trim()}\n  install: ${INSTALL_LINE}`);
    }
    return run.browser;
}

/** A desk's window, and a phone held upright: touch, and narrower than the rack's two panes side by side. */
const SCREENS: Record<Screen, BrowserContextOptions> = {
    desk: { viewport: { width: 1400, height: 900 } },
    phone: { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true },
};

/** In every page before its own code: the operator's `3D view` switch off, unless this browser already holds a choice. A press on
 *  the switch is a choice, so a reload keeps it. */
function hide_scene([key, prefs]: readonly [string, string]): void {
    try {
        if (localStorage.getItem(key) === null) localStorage.setItem(key, prefs);
    } catch {
        // A sandboxed frame has no storage, and no scene.
    }
}

async function context(screen: Screen = 'desk'): Promise<BrowserContext> {
    const open = run.contexts.get(screen);
    if (open) return open;
    const made = await (await browser()).newContext(SCREENS[screen]);
    run.contexts.set(screen, made);
    if (!run.scene) await made.addInitScript(hide_scene, [RACK_PREFS_KEY, JSON.stringify({ office: false })] as const);
    await made.tracing.start({ screenshots: true, snapshots: true });
    return made;
}

async function close_browser(): Promise<void> {
    const { browser: open } = run;
    const contexts = [...run.contexts];
    run.contexts.clear();
    run.browser = null;
    for (const [screen, ctx] of contexts) {
        if (run.failed) {
            mkdirSync(OUTPUT_DIR, { recursive: true });
            const path = join(OUTPUT_DIR, `${evidence_stem(screen === 'desk' ? 'trace' : `trace-${screen}`)}.zip`);
            await ctx.tracing.stop({ path }).catch(() => undefined);
            process.stderr.write(`journey: trace at ${path} (npx playwright show-trace)\n`);
        } else {
            await ctx.tracing.stop().catch(() => undefined);
        }
    }
    await open?.close().catch(() => undefined);
}

/** A page at `url`, watched (`watch`) from before its first request. */
async function open_watched(url: string, screen: Screen = 'desk'): Promise<Page> {
    const page = await (await context(screen)).newPage();
    watch(page);
    const response = await page.goto(url, { waitUntil: 'load' });
    if (!response?.ok()) throw new Error(`GET ${url} in the browser: ${response?.status() ?? 'no response'}`);
    return page;
}

/** A page at the rack's address, watched (`watch`) from before its first request. */
export async function open_rack(): Promise<Page> {
    run.opened_rack = true;
    return open_watched(current_rack().url);
}

/** The rack on a phone, beside whatever the desk has open. */
export async function open_phone(): Promise<Page> {
    run.opened_rack = true;
    return open_watched(current_rack().url, 'phone');
}

/** One count of the rack's TO REVIEW panel, by its `data-count`, once it says `text`. One read that a busy machine let time
 *  out is made up for by the next. */
export async function waiting_count(rack: Page, id: string, text: string | RegExp): Promise<Locator> {
    const count = rack.locator(`.review-counts [data-count="${id}"]`, { hasText: text });
    await count.waitFor({ timeout: 3 * REVIEW_COUNTS_POLL_MS });
    return count;
}

/** The findings page that a press on `count` opens, watched. The rack keeps one: with it open already, a press opens none. */
export async function open_from_count(count: Locator): Promise<Page> {
    const [opened] = await Promise.all([count.page().waitForEvent('popup', { timeout: UI_TIMEOUT_MS }), count.click({ timeout: UI_TIMEOUT_MS })]);
    watch(opened);
    return opened;
}

/** Another of the app's pages, by its file name (`src/config/pages.ts` owns them), beside the rack and watched the
 *  same way, on the desk or on the phone. */
export async function open_page(name: string, screen: Screen = 'desk'): Promise<Page> {
    return open_watched(new URL(name, current_rack().url).href, screen);
}

/** The operator comes back to `page` from another tab: what rested meanwhile is read at once, and not at its next poll
 *  (`src/agent-rack/page-return.ts`). */
export async function come_back(page: Page): Promise<void> {
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
}

/** Leave every read `page` makes of `path` unanswered until the returned function is called: the page keeps what it last
 *  read, as a tab whose connection stalls does. What it sends still goes through. */
export async function stall_reads(page: Page, path: string): Promise<() => Promise<void>> {
    const matches = (url: URL): boolean => url.pathname === path || url.pathname.startsWith(`${path}/`);
    let stalled = true;
    const waiting: (() => void)[] = [];
    await page.route(matches, async (route) => {
        if (stalled && route.request().method() === 'GET') await new Promise<void>((go) => waiting.push(go));
        await route.continue().catch(() => undefined); // the page gave up on it long ago
    });
    return async () => {
        stalled = false;
        for (const go of waiting) go();
        await page.unroute(matches);
    };
}

/** An empty page that holds the app's own DOMPurify build as `window.DOMPurify`, for a test that
 *  needs a real DOM and no rack (`tests/unit/markdown-sanitize.test.ts` loads it the same way). */
export async function open_blank(): Promise<Page> {
    const page = await (await context()).newPage();
    watch(page);
    await page.setContent('<!doctype html><html><body></body></html>');
    const purify = createRequire(import.meta.url).resolve('dompurify').replace(/purify\.cjs\.js$/, 'purify.js');
    await page.addScriptTag({ path: purify });
    return page;
}

// -- the PLAYBOOKS board --------------------------------------------------------------------------

/** One agent step for `build_playbook`. `after`: titles of steps before it in the list. */
export interface BoardStep {
    directory: string;
    title: string;
    instruction: string;
    after?: readonly string[];
}

/** Build a playbook on the PLAYBOOKS page `board` as the operator does, and wait until it has saved itself. */
export async function build_playbook(board: Page, title: string, steps: readonly BoardStep[]): Promise<void> {
    const press = (name: string): Promise<void> => board.getByRole('button', { name, exact: true }).click({ timeout: UI_TIMEOUT_MS });
    await press('+ New');
    await board.getByLabel('Playbook title').fill(title);
    const details = board.getByLabel('Step details');
    for (const step of steps) {
        await press(step.directory);
        await details.getByLabel('Title').fill(step.title);
        await details.getByLabel('Instruction').fill(step.instruction);
        for (const other of step.after ?? []) await details.getByRole('checkbox', { name: other }).check();
    }
    await board.locator('.saved', { hasText: 'Saved' }).waitFor({ timeout: UI_TIMEOUT_MS });
}

/** What a journey does with the PLAYBOOKS page `board`, and what it waits for there. */
export interface BoardHands {
    /** The card of the step with this title. */
    step: (title: string) => Locator;
    /** Press the one button of exactly this name. */
    press: (name: string) => Promise<void>;
    /** Its card says `text`. A session's start and first turn may take a busy runner a while. */
    shows: (title: string, text: string) => Promise<void>;
    /** Its state, not its text: a step that stopped `did not say that it is done`. */
    is_done: (title: string) => Promise<void>;
    /** The run on the board says `text` of itself. */
    run_is: (text: string) => Promise<void>;
}

export function board_hands(board: Page): BoardHands {
    const step = (title: string): Locator => board.locator('.step', { hasText: title });
    return {
        step,
        press: (name) => board.getByRole('button', { name, exact: true }).click({ timeout: UI_TIMEOUT_MS }),
        shows: (title, text) => step(title).filter({ hasText: text }).waitFor({ timeout: STEP_START_MS }),
        is_done: (title) => step(title).locator('.state.done').waitFor({ timeout: STEP_START_MS }),
        run_is: (text) => board.locator('.run', { hasText: text }).waitFor({ timeout: UI_TIMEOUT_MS }),
    };
}

/** The sessions of playbook steps that are there, by name. */
export async function step_sessions(): Promise<{ session: string; cwd: unknown }[]> {
    return (await snapshot()).sessions
        .filter(({ live, lineage }) => live !== false && (lineage as { purpose?: unknown } | null)?.purpose === 'playbook')
        .map(({ session, cwd }) => ({ session, cwd }));
}

/** The session that the engine started in `directory`, once it did; `known` are the ones from before. */
export async function step_session_in(directory: string, known: readonly string[] = []): Promise<string> {
    const found = async (): Promise<string | undefined> =>
        (await step_sessions()).find(({ session, cwd }) => cwd === directory && !known.includes(session))?.session;
    return eventually(`a session is in ${directory}`, found, { timeout_ms: STEP_START_MS });
}

/** `tldrack playbook <args>` from a step's own pane, which must be taken. */
export async function step_says(session: string, ...args: string[]): Promise<void> {
    const said = await run_in_pane(session, ['playbook', ...args]);
    if (said.status !== 0) throw new Error(`tldrack playbook ${args[0]} in ${session} exited ${said.status}: ${said.stderr}`);
}

// -- polling --------------------------------------------------------------------------------------

/** Poll `probe` until it returns something other than undefined, null or false, and return that.
 *  Past `timeout_ms` it throws "timed out: <what>" with the last thing it saw, so a failed wait says
 *  what the page held instead of only that time ran out. */
export async function eventually<T>(
    what: string,
    probe: () => Promise<T | undefined | null | false>,
    { timeout_ms = UI_TIMEOUT_MS, every_ms = 200, last = (): string => '' }: { timeout_ms?: number; every_ms?: number; last?: () => string } = {},
): Promise<T> {
    const deadline = Date.now() + timeout_ms;
    for (;;) {
        const value = await probe();
        if (value !== undefined && value !== null && value !== false) return value;
        if (Date.now() >= deadline) {
            const seen = last();
            throw new Error(`timed out after ${timeout_ms} ms: ${what}${seen ? `\n  last seen: ${seen}` : ''}`);
        }
        await new Promise((done) => setTimeout(done, every_ms));
    }
}

// -- the rack's rows ------------------------------------------------------------------------------

/** The session rows of the rack's list, by the name they show. */
export async function row_names(page: Page): Promise<string[]> {
    return page.locator('.rack__list li.row--session .row__name').allInnerTexts();
}

/** The row of `session` in the rack's list. */
export function session_row(page: Page, session: string): Locator {
    return page.locator('.rack__list li.row--session').filter({ has: page.locator('.row__name', { hasText: new RegExp(`^${escape_re(session)}$`) }) });
}

function escape_re(text: string): string {
    return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/** Select `session`'s row, the way the operator does: a press on the row. It lands on the row's
 *  status mark, never on its name: a press on the FOCUSED row's name renames it
 *  (`AgentRackComponent.vue` `on_name_click`), and the row's own press selects either way. */
export async function select_row(page: Page, session: string): Promise<void> {
    await session_row(page, session).locator('.mark [role="img"]').first().click({ timeout: UI_TIMEOUT_MS });
}

/** The directory `session` started in, as `/snapshot` reports it. */
export async function session_dir(session: string): Promise<string> {
    const row = (await snapshot()).sessions.find((candidate) => candidate.session === session);
    if (!row) throw new Error(`/snapshot has no session ${session}`);
    if (typeof row.cwd !== 'string' || !row.cwd.startsWith('/')) throw new Error(`/snapshot gives ${session} no start directory: ${String(row.cwd)}`);
    return row.cwd;
}

// -- the terminal ---------------------------------------------------------------------------------
//
// The rack's terminal is ttyd's own page in a frame (`AgentRackWindow.vue`), on the ttyd port, a
// different origin from the rack's: the rack only ever sets that frame's address. So a journey
// reads two things. The ADDRESS is what the rack decided (`?arg=`). The SCREEN is what ttyd's page
// shows, read from its xterm buffer (`window.term`, which ttyd's page sets): the terminal renders
// to a canvas, so its text is never in the DOM.

/** The rack's terminal frame. */
const TERMINAL_FRAME = 'iframe.rack-window__term';

/** The `?arg=` the rack's terminal frame is on, raw (an attach-only one keeps its `attach:`), or
 *  null while the frame is blank. */
export async function terminal_arg(page: Page): Promise<string | null> {
    const src = await page.locator(TERMINAL_FRAME).getAttribute('src', { timeout: UI_TIMEOUT_MS });
    if (!src || src === 'about:blank') return null;
    return terminal_arg_of(src);
}

/** The session a `?arg=` names, with an attach-only prefix taken off: `session-name.ts` owns the form. */
export function arg_session(arg: string | null): string | null {
    return arg === null ? null : arg.replace(/^attach:/, '');
}

/** Every ROW of the terminal in `frame`, scrollback included, right-trimmed; [] before ttyd's page
 *  has made its terminal. A row is cut at the terminal's width, as `capture_pane`'s rows are. */
async function terminal_rows(frame: Frame): Promise<string[]> {
    return frame.evaluate(() => {
        const term = (window as unknown as { term?: { buffer: { active: { length: number; getLine(i: number): { translateToString(trim: boolean): string } | undefined } } } }).term;
        if (!term) return [];
        const buffer = term.buffer.active;
        const rows: string[] = [];
        for (let index = 0; index < buffer.length; index += 1) rows.push(buffer.getLine(index)?.translateToString(true) ?? '');
        return rows;
    }).catch(() => []);
}

/**
 * `rows` as one string that no wrap can split: joined, with every space taken out. Compare what was
 * typed or printed against this, never row by row.
 *
 * WHY. A long prompt (a Linux runner's `user@host:/tmp/…$ `) or a narrow pane wraps a command over
 * two rows, and both readings a journey has come back as ROWS: `capture_pane` is the pane's visible
 * rows (no `-J`), and the browser's terminal never learns a row was wrapped, because tmux redraws
 * through cursor moves (`isWrapped` stayed false on every row, measured with a 1000 px window). tmux
 * also trims a row's trailing spaces, so a wrap right after `echo ` comes back as `echo` + `nonce`:
 * joining keeps the text, dropping spaces keeps it comparable. Read row by row, a check that a line
 * is shown misses one that is, and a check that it is NOT shown misses half of one that is.
 */
function unwrapped(rows: readonly string[]): string {
    return rows.join('').replace(/\s+/g, '');
}

/** How often `text` occurs in `rows`, read through `unwrapped`. */
export function occurrences(rows: readonly string[], text: string): number {
    const needle = unwrapped([text]);
    return needle ? unwrapped(rows).split(needle).length - 1 : 0;
}

/**
 * The terminal frame once it is READY for `session`: the rack has pointed it at that session, ttyd's
 * page in it has loaded, and its terminal shows a non-blank line that tmux's pane for that session
 * holds too (`capture_pane`). That last one is the proof the page's socket is open and attached to
 * THIS session, and the only one that holds: the frame loads, and xterm exists, well before the
 * socket has a byte. Wait for this before the first key, or the key goes nowhere.
 */
export async function terminal_ready(page: Page, session: string): Promise<Frame> {
    let seen = '';
    return eventually(
        `the terminal frame ready for ${session}`,
        async () => {
            const arg = await terminal_arg(page);
            if (arg_session(arg) !== session) {
                seen = `the frame is on ?arg=${arg}`;
                return null;
            }
            const frame = await (await page.locator(TERMINAL_FRAME).elementHandle())?.contentFrame();
            if (!frame || terminal_arg_of(frame.url()) !== arg) {
                seen = `the frame has not navigated to ?arg=${arg} (it is at ${frame?.url()})`;
                return null;
            }
            // Rows against rows: `capture_pane` cuts the pane's rows at the same width.
            const shown = new Set((await terminal_rows(frame)).map((row) => row.trim()).filter(Boolean));
            const pane = (await capture_pane(session)).lines.map((line) => line.trim()).filter(Boolean);
            seen = `the terminal shows ${JSON.stringify([...shown].slice(-4))}; the pane holds ${JSON.stringify(pane.slice(-4))}`;
            return pane.some((line) => shown.has(line)) ? frame : null;
        },
        { last: () => seen },
    );
}

/** Wait until the terminal in `frame` shows a ROW `match` accepts, and return that row. For a row
 *  that cannot wrap (a prompt); text that was typed or printed is `terminal_holds`'s. */
export async function terminal_shows(frame: Frame, what: string, match: (row: string) => boolean): Promise<string> {
    let seen: string[] = [];
    return eventually(
        `the terminal shows ${what}`,
        async () => {
            seen = (await terminal_rows(frame)).filter((row) => row.trim());
            return seen.find(match) ?? null;
        },
        { last: () => JSON.stringify(seen.slice(-6)) },
    );
}

/** Wait until the terminal in `frame` holds `text` at least `times` times, read through `unwrapped`
 *  so a wrap cannot hide it, and return its rows. */
export async function terminal_holds(frame: Frame, text: string, times = 1): Promise<string[]> {
    let seen: string[] = [];
    return eventually(
        `the terminal holds ${JSON.stringify(text)}${times > 1 ? ` ${times} times` : ''}`,
        async () => {
            seen = await terminal_rows(frame);
            return occurrences(seen, text) >= times ? seen : null;
        },
        { last: () => JSON.stringify(seen.filter((row) => row.trim()).slice(-6)) },
    );
}

/** The rows a find marked in the terminal in `frame` (`bridge/tldrack/index_patch.py` owns the mark):
 *  each mark's row on the screen and that row's text, top first. */
export async function marked_rows(frame: Frame): Promise<{ index: number; text: string }[]> {
    return frame.evaluate(() => {
        const term = (window as unknown as { term: { rows: number; buffer: { active: { viewportY: number; getLine(y: number): { translateToString(trim: boolean): string } | undefined } } } }).term;
        const row_height = document.querySelector('.xterm-screen')!.clientHeight / term.rows;
        return [...document.querySelectorAll<HTMLElement>('.rack-find-box')].map((box) => {
            const index = Math.round(parseFloat(box.style.top) / row_height);
            return { index, text: term.buffer.active.getLine(term.buffer.active.viewportY + index)?.translateToString(true) ?? '' };
        });
    });
}

/** Type `text` and Enter into the terminal in `frame` with real key events, the way the operator
 *  does: a press on the terminal gives it focus, then the keyboard. */
export async function type_in_terminal(page: Page, frame: Frame, text: string): Promise<void> {
    await frame.locator('.xterm').click({ timeout: UI_TIMEOUT_MS });
    await eventually('the terminal has the keyboard focus', () =>
        frame.evaluate(() => document.hasFocus() && document.activeElement?.classList.contains('xterm-helper-textarea') === true),
    );
    await page.keyboard.type(text, { delay: 15 });
    await page.keyboard.press('Enter');
}

// -- what a page did ------------------------------------------------------------------------------

/**
 * A defect a journey found that another step fixes: the one exception to "a clean page".
 *
 * An entry is held narrow on purpose. It matches one method, one status and one exact path on the
 * rack's own origin, and the console error that answer raises: no prefix, no pattern. Every run
 * that opens the rack prints each entry, and an entry that did NOT occur in that run FAILS it
 * (the file's `after` below). So the fix cannot land without deleting the entry, and an entry can
 * never outlive its bug.
 */
interface KnownFinding {
    id: string;
    why: string;
    removed_by: string;
    method: string;
    status: number;
    path: string;
}

const KNOWN_FINDINGS: readonly KnownFinding[] = [];

/** The console error a browser raises for an answer of 400 or more; its location is the resource. */
const LOAD_ERROR_RE = /^Failed to load resource: the server responded with a status of (\d{3}) /;

function on_rack(url: string): URL | null {
    try {
        const parsed = new URL(url);
        return run.rack && parsed.origin === new URL(run.rack.url).origin ? parsed : null;
    } catch {
        return null;
    }
}

/** The one URL an entry names: the rack's origin and its path, with no query and no fragment. */
function is_known_url(known: KnownFinding, at: URL): boolean {
    return at.pathname === known.path && at.search === '' && at.hash === '';
}

/** The entry an answer is, or undefined: method, status and URL all exact. */
function known_answer(method: string, status: number, url: string): KnownFinding | undefined {
    const at = on_rack(url);
    return at ? KNOWN_FINDINGS.find((known) => known.method === method && known.status === status && is_known_url(known, at)) : undefined;
}

/** The entry a console error is, or undefined: the load error that answer raises, at its one URL. */
function known_console_error(text: string, url: string): KnownFinding | undefined {
    const status = LOAD_ERROR_RE.exec(text)?.[1];
    const at = on_rack(url);
    return status && at ? KNOWN_FINDINGS.find((known) => known.status === Number(status) && is_known_url(known, at)) : undefined;
}

/** What a page did that a journey asserts on. Every list holds one line per event. */
export interface Watch {
    /** `console.error` and uncaught exceptions, from the page and every frame in it. */
    console_errors: string[];
    /** Requests that failed at the network, and answers of 400 or more. */
    failed_requests: string[];
    /** Requests the browser itself cancelled (`net::ERR_ABORTED`): a frame navigated away. */
    aborted_requests: string[];
    /** Every `alert`, `confirm`, `prompt` or "Leave site?" the page raised. Each is dismissed. */
    dialogs: string[];
    /** Known findings (`KNOWN_FINDINGS`) this page raised, by id: reported, never failed on. */
    known_seen: Set<string>;
    /** Everything a clean page must not have done: console errors, failed requests and dialogs. */
    problems(): string[];
}

const watches = new WeakMap<Page, Watch>();

/** The record of `page`, attached on the first call; `open_rack` and `open_blank` attach it before
 *  the first request, so a journey calls this only to read. */
export function watch(page: Page): Watch {
    const seen = watches.get(page);
    if (seen) return seen;
    const record: Watch = {
        console_errors: [],
        failed_requests: [],
        aborted_requests: [],
        dialogs: [],
        known_seen: new Set(),
        problems: () => [...record.console_errors, ...record.failed_requests, ...record.dialogs],
    };
    const saw = (known: KnownFinding): void => {
        record.known_seen.add(known.id);
        run.known_seen.add(known.id);
    };
    /** A 4xx/5xx answer is reported twice by the browser: as a response, and as a console error
     *  whose location is the resource. A known one is dropped from both. */
    const console_line = (message: ConsoleMessage): void => {
        if (message.type() !== 'error') return;
        const at = message.location().url;
        const known = known_console_error(message.text(), at);
        if (known) {
            saw(known);
            return;
        }
        record.console_errors.push(`console.error: ${message.text()}${at ? ` (${at})` : ''}`);
    };
    page.on('console', console_line);
    page.on('pageerror', (error) => record.console_errors.push(`uncaught: ${error.message}`));
    page.on('requestfailed', (request) => {
        const reason = request.failure()?.errorText ?? 'failed';
        const line = `${request.method()} ${request.url()}: ${reason}`;
        (reason === 'net::ERR_ABORTED' ? record.aborted_requests : record.failed_requests).push(line);
    });
    page.on('response', (response) => {
        if (response.status() < 400) return;
        const known = known_answer(response.request().method(), response.status(), response.url());
        if (known) saw(known);
        else record.failed_requests.push(`${response.request().method()} ${response.url()}: ${response.status()}`);
    });
    page.on('dialog', (dialog) => {
        record.dialogs.push(`${dialog.type()}: ${dialog.message()}`);
        void dialog.dismiss().catch(() => undefined);
    });
    watches.set(page, record);
    return record;
}

// -- evidence on failure --------------------------------------------------------------------------

function evidence_stem(label: string): string {
    const file = basename(process.argv[1] ?? 'journey').replace(/\.e2e\.ts$/, '');
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    return `${file}--${label.replace(/[^\w-]+/g, '-').replace(/^-|-$/g, '').slice(0, 80)}--${stamp}`;
}

// Registered when a journey imports this file, so no journey can forget them: a failed test leaves
// a screenshot of every open page, and the file's end stops whatever is still up.
afterEach(async (t) => {
    if (t.passed) return;
    run.failed = true;
    const pages = [...run.contexts.values()].flatMap((open) => open.pages());
    if (!pages.length) return;
    mkdirSync(OUTPUT_DIR, { recursive: true });
    for (const [index, page] of pages.entries()) {
        const path = join(OUTPUT_DIR, `${evidence_stem(`${t.name}-${index}`)}.png`);
        await page.screenshot({ path, fullPage: true }).catch(() => undefined);
        process.stderr.write(`journey: screenshot at ${path}\n`);
    }
});

after(async () => {
    await stop_rack();
    if (!run.opened_rack) return;
    // Every run that opened the rack accounts for every known finding (`KnownFinding` owns why).
    const missing: string[] = [];
    for (const known of KNOWN_FINDINGS) {
        const line = `known finding ${known.id}: ${known.method} ${known.path} answers ${known.status}: ${known.why}; ${known.removed_by}`;
        if (run.known_seen.has(known.id)) process.stderr.write(`journey: ${line}\n`);
        else missing.push(`${line}. It did NOT occur in this run: delete its entry from KNOWN_FINDINGS in tests/e2e/harness.ts`);
    }
    if (missing.length) throw new Error(missing.join('\n'));
});
