/**
 * START NOW on a fix job that waits for a pull request (`FixState.vue`), and the desk that sends it (`FixDesk.vue`). What else a row
 * says of its jobs is in `problems-tab.spec.ts` and `unit/fix-jobs.test.ts`. The bridge is `tests/fixes-bridge.ts`, and every text is invented.
 */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { FixHeld, FixJob } from '@tldrack/schemas/fixes.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import { starting_now } from '../../src/findings-page/fix-jobs.ts';
import type { FixesView, SubjectFix } from '../../src/findings-page/fix-rows.ts';
import { PROBLEM_WORDS } from '../../src/findings-page/fix-words.ts';
import FixDesk from '../../src/findings-page/FixDesk.vue';
import FixState from '../../src/findings-page/FixState.vue';
import { at_work, fixes_bridge, make_job, type FixesBridge } from '../fixes-bridge.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));

const SUBJECT = 'f-000000000001';
const fix_of = (job: FixJob): SubjectFix => ({
    stage: 'working', word: 'Working', jobs: [job], short: null, can_fix: false, is_aside: false, by_itself: false, proof: null,
});
let page: VueWrapper | undefined;
let bridge: FixesBridge;
const state = (job: FixJob, more: object = {}) =>
    (page = mount(FixState, { props: { words: PROBLEM_WORDS, fix: fix_of(job), line: 'Bug 1', acting: null, live: null, landed: new Map(), ...more } }));
const start_now = '[data-act="start-now"]';

beforeEach(() => {
    bridge = fixes_bridge(() => ({ rev: 1, standing: 'open' }));
    vi.mocked(local_fetch).mockImplementation(async (url, init) => {
        const { pathname, searchParams } = new URL(String(url), 'http://127.0.0.1');
        if (pathname === '/decision-secret') return Response.json({ secret: 'c'.repeat(64) });
        const reply = pathname === '/fixes/action' ? bridge.act(JSON.parse(String(init!.body))) : bridge.get(pathname, searchParams);
        return reply instanceof Response ? reply : Response.json(reply);
    });
});
afterEach(() => page?.unmount());

test.each<[FixHeld | null, boolean]>([
    ['pull_open', true], ['pull_closed', true], ['pull_elsewhere', true], ['pull_unknown', true], ['no_account', false], ['failed', false], [null, false],
])('a job held by %s offers START NOW: %s, in a row and where it is open', async (held, offers) => {
    for (const place of [{ row: true }, { full: true }]) {
        const wrapper = state(make_job(1, SUBJECT, { held }), place);
        expect(wrapper.find(start_now).exists()).toBe(offers);
        if (offers) {
            await wrapper.get(start_now).trigger('click');
            expect(wrapper.emitted('start_now')).toEqual([[expect.objectContaining({ subject: SUBJECT, held })]]);
        }
        wrapper.unmount();
    }
});

test('a job that has started offers none, and one press is out at a time', () => {
    expect(state(make_job(1, SUBJECT, at_work(1))).find(start_now).exists()).toBe(false);
    const job = make_job(1, SUBJECT, { held: 'pull_open' });
    const button = state(job, { acting: starting_now(job.id) }).get(start_now);
    expect([button.text(), button.attributes('disabled')]).toEqual(['STARTING…', '']);
});

test('the desk sends it, says what came of it, and takes the focus of the button that went away', async () => {
    bridge.jobs = [make_job(1, SUBJECT, { held: 'pull_elsewhere' })];
    page = mount(FixDesk, {
        attachTo: document.body,
        props: { words: PROBLEM_WORDS, subjects: [], listed: [], whole: true, landed: new Map(), asked: null, tells: true },
    });
    await flushPromises();
    const fixes = page.emitted<[FixesView]>('fixes')!.at(-1)![0];
    await fixes.start_now(bridge.jobs[0]!);
    await flushPromises();
    expect(bridge.actions).toEqual([{ action: 'start_now', job: bridge.jobs[0]!.id }]);
    expect(page.get('.desk__said').text()).toBe('It waits for no pull request any more, and starts when its turn comes.');
    expect(document.activeElement).toBe(page.get('.desk__said').element);
});
