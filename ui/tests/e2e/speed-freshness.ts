/**
 * The browser half of the freshness case: what two pages of a running rack were sent, and what they painted, and when.
 * `scripts/speed_freshness.py` starts it, makes every change and judges every answer. It owns what the marks mean and how they
 * are put on one clock — see the note there.
 *
 *   node --import ./tests/register.mjs tests/e2e/speed-freshness.ts <the rack's origin> <the LEAD's session>
 *
 * It takes one JSON command a line on stdin and answers each with one line, `{id, ok, …}`. What a page sees it says at once,
 * also a line each: `{page, doc, kind, at, …}`, `at` in that document's own `performance.now()`.
 *
 *   sent       a body or a stream frame that holds a watched change reached the page's script, `began` when its read did
 *   paint      a watched change began (`ok`) or stopped to be what its own row shows, told after the frame that drew it
 *   elsewhere  another row shows the change's marker
 *   poll       the page began a read of one of the routes that carry changes, `during` as many of its own that were not over yet
 *   hint       a `changed` frame reached the page's script
 *   held       an answer that a test holds back is here, and is kept from the page
 *
 * A PAGE IS NEVER HELPED. The recorder reads the DOM and what the page's own `fetch` and `EventSource` gave it. It asks the
 * bridge for nothing and writes nothing on the page. The faults are the exception, each armed by name for one test: they hold,
 * drop or repeat an answer on its way to the page, and the page's own code does the rest. A hidden page is one of them: a
 * headless Chrome never hides a page, so the page is told that it is hidden, as a covered window tells it. What Chrome itself
 * does to a hidden page, slower timers and no frames, is not in it.
 */
import { createInterface } from 'node:readline';
import { chromium, type BrowserContext, type Page } from 'playwright';

/** One change to look for. `key` is the row it belongs to, and `marker` what no other change says. */
interface Watched {
    token: string;
    source: 'agent' | 'pr' | 'plan' | 'decision' | 'playbook';
    key: string;
    marker: string;
}

/** Runs in the page, before any script of its own. It is sent as text, so it uses nothing from this file. */
function record_page(): void {
    const say = (window as unknown as { freshness_say: (line: string) => void }).freshness_say;
    const now = (): number => performance.now();
    const tell = (kind: string, more: object): void => say(JSON.stringify({ doc: performance.timeOrigin, kind, ...more }));
    const watched = new Map<string, Watched & { sent: boolean; ok: boolean; elsewhere: boolean }>();
    const faults = { hold: '', drop: '', lost: false, repeat: '' };
    const kept = new Map<string, string>();
    let release: (() => void) | null = null;
    /** What this page was given so far: pushed rack frames, its reads of the routes that carry changes, and their characters. */
    const heard = { frames: 0, frame_chars: 0, reads: 0, read_chars: 0 };
    let spent = 0;
    const timed = <T>(work: () => T): T => {
        const began = now();
        try {
            return work();
        } finally {
            spent += now() - began;
        }
    };

    // ── what the page was sent ──────────────────────────────────────────────

    type Rows = Record<string, any>[]; // eslint-disable-line @typescript-eslint/no-explicit-any
    /** Does an answer of this source's route hold the change, on the row it belongs to? */
    function holds(item: Watched, body: Record<string, Rows>): object | null {
        const { source, key, marker } = item;
        if (source === 'agent') {
            return body.sessions?.some((row) => row.session === key && row.model === marker && row.state !== 'busy') ? {} : null;
        }
        if (source === 'pr') {
            return body.worktree_trees?.some((row) => row.branch === marker && row.pr?.state === 'merged') ? {} : null;
        }
        if (source === 'plan') {
            // Every plan whole, or the one that was asked for by its key (`bridge/tldrack/plans.py` § the smaller answers).
            const plans = [...(body.plans ?? []), ...(body.plan ? [body.plan as unknown as Rows[number]] : [])];
            const row = plans.find((one) => one.plan?.steps?.some((step: Rows[number]) => step.id === key && step.title === marker));
            return row ? { synced_at: row.synced_at } : null;
        }
        if (source === 'decision') {
            const run = body.runs?.find((one) => one.id === key);
            return run?.decisions?.some((one: Rows[number]) => one.title === marker) ? {} : null;
        }
        // The board draws a run from its own read. The list of runs says its states too, so either one brings the change.
        const runs = [...(body.runs ?? []), ...(body.run ? [body.run as unknown as Rows[number]] : [])];
        const done = (run: Rows[number]): boolean => run.steps?.some((one: Rows[number]) => one.step === marker && one.state === 'done');
        return runs.some((run) => run.id === key && done(run)) ? {} : null;
    }

    /** The route that carries each source. A body of another one is not even parsed. */
    const ROUTES: Record<Watched['source'], string> = {
        agent: '/snapshot',
        pr: '/plugin/worktree/state',
        plan: '/plans',
        decision: '/lead/state',
        playbook: '/playbooks',
    };

    function arrived(path: string, text: string, way: 'poll' | 'stream', began?: number): void {
        heard[way === 'stream' ? 'frame_chars' : 'read_chars'] += text.length;
        if (way === 'stream') heard.frames += 1;
        timed(() => {
            const waiting = [...watched.values()].filter((item) => !item.sent && ROUTES[item.source] === path);
            if (!waiting.length) return;
            const at = now();
            let body: Record<string, Rows>;
            try {
                body = JSON.parse(text) as Record<string, Rows>;
            } catch {
                return; // the page's own reader says so
            }
            for (const item of waiting) {
                const found = holds(item, body);
                if (!found) continue;
                item.sent = true;
                tell('sent', { token: item.token, at, way, began, ...found });
            }
        });
    }

    const POLLED = Object.values(ROUTES);
    const own_fetch = window.fetch.bind(window);
    /** How many reads of each route are not over. */
    const reading = new Map<string, number>();
    window.fetch = async (input, init) => {
        const url = new URL(input instanceof Request ? input.url : String(input), location.href);
        const path = url.pathname;
        // `/lead/state?session=` is one pane's limits and carries no decision.
        const carries = POLLED.includes(path) && (path !== '/lead/state' || !url.search) && (init?.method ?? 'GET') === 'GET';
        if (!carries) return own_fetch(input, init);
        const during = reading.get(path) ?? 0;
        const began = now();
        tell('poll', { path, at: began, during });
        heard.reads += 1;
        reading.set(path, during + 1);
        try {
            return await read_through(path, began, input, init);
        } finally {
            reading.set(path, reading.get(path)! - 1);
        }
    };

    /** The read of a route that carries changes: a fault holds or swaps its answer, and what it brings is told. */
    async function read_through(path: string, began: number, input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
        const answer = await own_fetch(input, init);
        if (!answer.ok) return answer;
        let text = await answer.text();
        if (faults.repeat === path && kept.has(path)) {
            faults.repeat = '';
            text = kept.get(path)!;
            tell('repeated', { path, at: now() });
        } else if (faults.hold === path) {
            faults.hold = '';
            tell('held', { path, at: now() });
            await new Promise<void>((done, fail) => {
                release = done;
                init?.signal?.addEventListener('abort', () => fail(init.signal!.reason), { once: true });
            });
            release = null;
            tell('released', { path, at: now() });
        }
        arrived(path, text, 'poll', began);
        return new Response(text, { status: answer.status, statusText: answer.statusText, headers: answer.headers });
    }

    const OwnEventSource = window.EventSource;
    const streams = new Set<EventSource>();
    window.EventSource = class extends OwnEventSource {
        constructor(url: string | URL, init?: EventSourceInit) {
            super(url, init);
            if (new URL(String(url), location.href).pathname !== '/events') return;
            streams.add(this);
            // First on this stream, so an event stopped here never reaches the page.
            for (const name of ['snapshot', 'activity', 'command', 'changed', 'open']) {
                super.addEventListener(name, (event) => {
                    const data = String((event as MessageEvent).data ?? '');
                    if (faults.lost || (name === 'snapshot' && faults.drop && data.includes(faults.drop))) {
                        event.stopImmediatePropagation();
                        if (!faults.lost) tell('dropped', { at: now() });
                    } else if (name === 'changed' && faults.drop) {
                        event.stopImmediatePropagation(); // it names no change, so while one is to be dropped each hint is
                    } else if (name === 'snapshot') arrived('/snapshot', data, 'stream');
                    else if (name === 'changed') tell('hint', { at: now(), ...(JSON.parse(data) as object) });
                });
            }
        }
    };

    // ── what the page shows ─────────────────────────────────────────────────

    /** On the screen: laid out, not hidden by a style, and inside the window. */
    function seen(element: Element | null | undefined): element is HTMLElement {
        if (!(element instanceof HTMLElement)) return false;
        const box = element.getBoundingClientRect();
        const inside = box.width > 0 && box.height > 0 && box.bottom > 0 && box.right > 0 && box.top < innerHeight && box.left < innerWidth;
        return inside && element.checkVisibility({ opacityProperty: true, visibilityProperty: true });
    }
    const all = (selector: string, root: ParentNode = document): HTMLElement[] => [...root.querySelectorAll<HTMLElement>(selector)];
    const said = (element: Element | null | undefined): string => element?.textContent?.trim() ?? '';

    /** The page as the changes read it, looked up once for each look. */
    function look(): (item: Watched) => { ok: boolean; elsewhere: boolean } {
        const rows = new Map(all('.rack__list li.row--session').map((row) => [said(row.querySelector('.row__name')), row]));
        const marks = new Map([...rows].map(([name, row]) => [name, row.querySelector('.mark [role="img"]')]));
        const cards = all('.lead.rack-card');
        const steps = all('.step');
        const chips = all('.plan.rack-card .plan__chip');
        return ({ source, key, marker }) => {
            if (source === 'agent') {
                const title = (name: string): string => marks.get(name)?.getAttribute('title') ?? '';
                const shows = (name: string): boolean => title(name).endsWith(` · ${marker}`);
                return {
                    ok: shows(key) && !title(key).startsWith('working') && seen(marks.get(key)),
                    elsewhere: [...marks.keys()].some((name) => name !== key && shows(name)),
                };
            }
            if (source === 'pr') {
                const island = rows.get(key)?.querySelector('.island__status');
                return { ok: /PR MERGED$|LANDED$/.test(said(island)) && seen(island), elsewhere: false };
            }
            if (source === 'plan') {
                const showing = chips.filter((chip) => chip.title.includes(marker));
                const own = (chip: HTMLElement): boolean => said(chip).replace(/^[^0-9]+/, '') === key;
                return { ok: showing.some((chip) => own(chip) && seen(chip)), elsewhere: showing.some((chip) => !own(chip)) };
            }
            if (source === 'decision') {
                const has = (card: HTMLElement): HTMLElement | undefined => all('.lead__title', card).find((one) => said(one).includes(marker));
                const own = (card: HTMLElement): boolean => (card.getAttribute('aria-label') ?? '').includes(`${key}:`);
                return {
                    ok: cards.some((card) => own(card) && seen(has(card))),
                    elsewhere: cards.some((card) => !own(card) && has(card) !== undefined),
                };
            }
            const step = steps.find((one) => said(one.querySelector('strong')) === `Step ${marker}`);
            const state = step?.querySelector('.state.done');
            return { ok: seen(state), elsewhere: false };
        };
    }

    /** One look, inside a frame. What it finds is told by a task after that frame: the first moment its pixels are out. */
    function scan(): void {
        const found: [string, string, object][] = [];
        timed(() => {
            if (!watched.size) return;
            const read = look();
            for (const item of watched.values()) {
                const { ok, elsewhere } = read(item);
                if (ok !== item.ok) found.push(['paint', item.token, { ok }]);
                if (elsewhere && !item.elsewhere) found.push(['elsewhere', item.token, {}]);
                Object.assign(item, { ok, elsewhere });
            }
        });
        if (!found.length) return;
        const channel = new MessageChannel();
        channel.port1.onmessage = () => {
            const at = now();
            for (const [kind, token, more] of found) tell(kind, { token, at, ...more });
        };
        channel.port2.postMessage(null);
    }
    let asked = false;
    const soon = (): void => {
        if (asked) return;
        asked = true;
        requestAnimationFrame(() => {
            asked = false;
            scan();
        });
    };
    const watch_dom = (): void => {
        const attributeFilter = ['title', 'class', 'style', 'aria-label', 'hidden'];
        new MutationObserver(soon).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter });
        addEventListener('scroll', soon, { capture: true, passive: true });
        addEventListener('resize', soon);
        document.addEventListener('visibilitychange', () => {
            tell('visibility', { at: now(), hidden: document.hidden });
            soon();
        });
    };
    watch_dom();

    Object.assign(window, {
        freshness: {
            clock: now,
            spent: () => spent,
            heard: () => heard,
            watch(items: Watched[]) {
                for (const item of items) watched.set(item.token, { ...item, sent: false, ok: false, elsewhere: false });
                soon();
            },
            /** Stop looking, and say how each one stands: read now, so a change that came with no mutation is not missed. */
            async forget(tokens: string[]) {
                scan();
                for (const token of tokens) watched.delete(token);
                await new Promise((done) => setTimeout(done, 30)); // what that look found is told by a task of its own
            },
            fault(next: Partial<typeof faults>) {
                const was_lost = faults.lost;
                Object.assign(faults, next);
                if (faults.lost !== was_lost) for (const stream of streams) stream.dispatchEvent(new Event(faults.lost ? 'error' : 'open'));
            },
            release: () => release?.(),
            /** What a covered window tells its page: the two properties, then the event. */
            hide(hidden: boolean) {
                Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
                Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (hidden ? 'hidden' : 'visible') });
                document.dispatchEvent(new Event('visibilitychange'));
            },
            /** Keep what `path` answers now, for `fault({repeat: path})` to give to the page once more later. */
            async keep(path: string) {
                kept.set(path, await (await own_fetch(path)).text());
            },
        },
    });
}

type Told = Record<string, unknown>;

const out = (line: Told): void => {
    process.stdout.write(`${JSON.stringify(line)}\n`);
};

async function open_page(context: BrowserContext, name: string): Promise<Page> {
    const page = await context.newPage();
    await page.exposeBinding('freshness_say', (source, line: string) => {
        if (source.frame === page.mainFrame()) out({ page: name, ...(JSON.parse(line) as Told) });
    });
    // The terminal and the canvas are frames of the page. They show none of the changes, so they are not recorded.
    await page.addInitScript(`if (window === window.top) (${record_page.toString()})();`);
    page.on('pageerror', (error) => out({ page: name, kind: 'pageerror', text: String(error).slice(0, 300) }));
    return page;
}

/** `method` of the recorder in the page. */
const ask = (page: Page, method: string, ...given: unknown[]): Promise<unknown> =>
    page.evaluate(
        ([name, args]) =>
            (window as unknown as { freshness: Record<string, (...all: unknown[]) => unknown> }).freshness[name as string]!(
                ...(args as unknown[])
            ),
        [method, given] as const
    );

async function main(origin: string, lead: string): Promise<void> {
    const browser = await chromium.launch({
        ...(process.env.TLDRACK_E2E_BROWSER === 'bundled' ? {} : { channel: 'chrome' }),
        timeout: 600_000, // this Mac may run one test browser at a time, and then a launch waits for its turn
    });
    process.stdin.on('close', () => void browser.close().finally(() => process.exit(0)));
    // As tall as every row and card together: a row below the fold is painted by nothing.
    const viewport = { width: 1600, height: 2600 };
    const pages: Record<string, Page> = {};
    for (const name of ['rack', 'board']) pages[name] = await open_page(await browser.newContext({ viewport }), name);
    out({ kind: 'browser', version: browser.version() });

    const verbs: Record<string, (said: Told) => Promise<Told>> = {
        async open({ run }) {
            const { rack, board } = pages as { rack: Page; board: Page };
            await Promise.all([rack.goto(`${origin}/`), board.goto(`${origin}/playbooks.html#run=${String(run)}`)]);
            const row = rack.locator('.rack__list li.row--session', {
                has: rack.locator('.row__name').and(rack.getByText(lead, { exact: true })),
            });
            await row.locator('.mark [role="img"]').first().click();
            await rack.locator('.plan.rack-card .plan__title').waitFor();
            await board.locator('.step .state').first().waitFor();
            return {};
        },
        /** One round trip to a page's clock. The caller times it: owned by scripts/speed_freshness.py — see the note there. */
        async clock({ page }) {
            const [at, doc] = await pages[String(page)]!.evaluate(() => [performance.now(), performance.timeOrigin]);
            return { at, doc };
        },
        async tell({ page, method, given }) {
            return { said: (await ask(pages[String(page)]!, String(method), ...((given as unknown[]) ?? []))) ?? null };
        },
        async close() {
            await browser.close();
            return {};
        },
    };
    out({ kind: 'ready' });
    for await (const line of createInterface({ input: process.stdin })) {
        const said = JSON.parse(line) as Told;
        // Never awaited here: a held answer must not hold the command that lets it go.
        void verbs[String(said.verb)]!(said)
            .then((answer) => out({ id: said.id, ok: true, ...answer }))
            .catch((error: unknown) => out({ id: said.id, ok: false, error: String(error).slice(0, 600) }))
            .then(() => (said.verb === 'close' ? process.exit(0) : undefined));
    }
}

await main(process.argv[2]!, process.argv[3]!);
