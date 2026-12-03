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
 * - the page is built fresh from this checkout's sources into `<root>/page` (about three seconds),
 *   never into `ui/dist`, which the live rack may be serving;
 * - the bridge runs from this checkout's `bridge/` through `uv run`, the way the CLI line
 *   `--tldrack` of dev_rack.py takes it, with `TLDRACK_UI_DIST` naming that page. The seal sheds
 *   the caller's `TLDRACK_*` variables, so the variable rides INSIDE the CLI line, after the seal:
 *   the one thing it carries in is the address of a directory this harness just built.
 *
 * Either one coming from elsewhere would let a journey pass against a page or a bridge that is not
 * the one under test. `stop_rack` stops only that rack, through dev_rack.py, and keeps its root
 * (the bridge's log is in it) when a journey failed.
 *
 * THE BROWSER (`open_rack`, `open_blank`). Playwright's Chromium, or the executable
 * `TLDRACK_E2E_BROWSER` names (a host with its own browser, or a Playwright cache older than the
 * library). With no browser a journey FAILS with the install line: a journey that skips is a
 * journey nobody notices is not running.
 *
 * EVIDENCE. A test that fails leaves a screenshot of every open page under `ui/output/e2e/`, and the
 * browser's trace beside it when the rack stops. Git ignores `output/`: a screenshot shows local
 * paths.
 */
import { spawnSync, type SpawnSyncReturns } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { basename, join, resolve } from 'node:path';
import { after, afterEach } from 'node:test';
import { fileURLToPath } from 'node:url';
import { chromium, type Browser, type BrowserContext, type ConsoleMessage, type Page } from 'playwright';

const UI_DIR = fileURLToPath(new URL('../../', import.meta.url));
const REPO_DIR = resolve(UI_DIR, '..');
const DEV_RACK = join(REPO_DIR, 'scripts', 'dev_rack.py');
const VITE = join(UI_DIR, 'node_modules', 'vite', 'bin', 'vite.js');
/** Where a failure's screenshots and trace go: `output/` is git-ignored (the root's .gitignore). */
export const OUTPUT_DIR = join(UI_DIR, 'output', 'e2e');

/** The variable that names a browser executable to use instead of Playwright's own. */
export const BROWSER_ENV = 'TLDRACK_E2E_BROWSER';
const INSTALL_LINE = `cd ui && npx playwright install chromium   (or set ${BROWSER_ENV} to a Chromium executable)`;
/** The sealed rack's one launch profile: dev_rack.py `SHELL_PROFILE` owns it. */
export const SHELL_PROFILE_ID = 'shell';
/** How long a journey waits for the page to show something before it calls it missing. */
export const UI_TIMEOUT_MS = 15_000;

/** A rack `start_rack` started, as dev_rack.py recorded it in `<root>/rack.json`. */
export interface Rack {
    root: string;
    port: number;
    status_port: number;
    /** The page and the HTTP API, one origin: `http://127.0.0.1:<status_port>/`. */
    url: string;
}

interface Run {
    rack: Rack | null;
    browser: Browser | null;
    context: BrowserContext | null;
    failed: boolean;
    /** `open_rack` ran: this file's run must account for every known finding. */
    opened_rack: boolean;
    known_seen: Set<string>;
}

/** One journey file is one process (`node --test`), so one run of module state is the whole file. */
const run: Run = { rack: null, browser: null, context: null, failed: false, opened_rack: false, known_seen: new Set() };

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

/** The CLI line dev_rack.py runs (module docstring § THE RACK owns why it carries the page). */
function cli_line(page_dir: string): string {
    const argv = ['env', `TLDRACK_UI_DIST=${page_dir}`, 'uv', 'run', '--frozen', '--quiet', '--project', join(REPO_DIR, 'bridge'), 'tldrack'];
    return argv.map(quote).join(' ');
}

/** Start a sealed rack serving this checkout. One per journey file; `stop_rack` (or the file's end)
 *  stops it. Refuses, as dev_rack.py does, while anything holds a dev port. */
export async function start_rack(): Promise<Rack> {
    if (run.rack) throw new Error(`a rack is already up at ${run.rack.url}: one per journey file`);
    const root = fresh_root();
    try {
        const page_dir = join(root, 'page');
        build_page(page_dir);
        ran_ok(
            'scripts/dev_rack.py start',
            spawnSync('python3', [DEV_RACK, 'start', '--root', root, '--tldrack', cli_line(page_dir)], {
                cwd: REPO_DIR,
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
    return run.rack;
}

/** The rack `start_rack` started; a journey that asks before it is a journey bug. */
export function current_rack(): Rack {
    if (!run.rack) throw new Error('no rack: call start_rack() first');
    return run.rack;
}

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

async function bridge_json<T>(path: string, init?: RequestInit, ok: readonly number[] = [200]): Promise<T> {
    const response = await bridge(path, init);
    const text = await response.text();
    if (!ok.includes(response.status)) throw new Error(`${init?.method ?? 'GET'} ${path}: ${response.status} ${text.slice(0, 300)}`);
    return JSON.parse(text) as T;
}

function post_json(body: unknown): RequestInit {
    return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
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

/** `POST /spawn` of a session of the sealed rack's shell profile; throws unless it answers 201. */
export async function spawn_shell(name: string): Promise<Record<string, unknown>> {
    return bridge_json('/spawn', post_json({ name, profile: SHELL_PROFILE_ID }), [201]);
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

async function context(): Promise<BrowserContext> {
    if (run.context) return run.context;
    run.context = await (await browser()).newContext({ viewport: { width: 1400, height: 900 } });
    await run.context.tracing.start({ screenshots: true, snapshots: true });
    return run.context;
}

async function close_browser(): Promise<void> {
    const { context: ctx, browser: open } = run;
    run.context = null;
    run.browser = null;
    if (ctx) {
        if (run.failed) {
            mkdirSync(OUTPUT_DIR, { recursive: true });
            const path = join(OUTPUT_DIR, `${evidence_stem('trace')}.zip`);
            await ctx.tracing.stop({ path }).catch(() => undefined);
            process.stderr.write(`journey: trace at ${path} (npx playwright show-trace)\n`);
        } else {
            await ctx.tracing.stop().catch(() => undefined);
        }
    }
    await open?.close().catch(() => undefined);
}

/** A page at the rack's address, watched (`watch`) from before its first request. */
export async function open_rack(): Promise<Page> {
    const rack = current_rack();
    const page = await (await context()).newPage();
    watch(page);
    run.opened_rack = true;
    const response = await page.goto(rack.url, { waitUntil: 'load' });
    if (!response?.ok()) throw new Error(`GET ${rack.url} in the browser: ${response?.status() ?? 'no response'}`);
    return page;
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

const KNOWN_FINDINGS: readonly KnownFinding[] = [
    // The poller is `create_devices_poller` in ui/src/agent-rack/devices-client.ts, wired in
    // `create_http_transport` (rack-http-transport.ts): it polls while the DEVICES section is open,
    // whether or not /snapshot's `plugins` lists `devices`. Step S12 fixes it and deletes this entry.
    {
        id: 'devices-poll-404',
        why: 'the page polls /plugin/devices/state every 3 s while the devices plugin, off by default, is not mounted',
        removed_by: 'removed by the step that fixes the devices poll',
        method: 'GET',
        status: 404,
        path: '/plugin/devices/state',
    },
];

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
    const pages = run.context?.pages() ?? [];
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
