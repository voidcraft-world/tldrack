/**
 * LESSONS on the findings page as one card at a time (`LessonsTab.vue`): what waits and in what order, the next card after a press, the keys,
 * every refusal, FIX and MARK FIXED, and a bridge that cannot. What a card says is in `lessons.spec.ts`; the order, the presses and
 * the keys of each state are in `unit/lesson-cards.test.ts`. Every text is invented.
 */
import { mount } from '@vue/test-utils';
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import { show_on_rack } from '../../src/agent-rack/rack-focus-ask.ts';
import { PAGE_TABS } from '../../src/findings-page/page-tabs.ts';
import SectionTab from '../../src/findings-page/SectionTab.vue';
import { COMPARED, report_of } from '../lesson-comparisons.ts';
import { at_work, make_job, over } from '../fixes-bridge.ts';
import { NO_ANSWER, back, claim, draft, fixed, id_of, kept, paused, pull, run_of, status } from '../lessons-bridge.ts';
import { focused, lessons_page, load_section, settle, type Page } from './lessons-page.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));
vi.mock('../../src/agent-rack/rack-focus-ask.ts', async (load) => ({ ...(await load<object>()), show_on_rack: vi.fn() }));

let p: Page;
beforeAll(load_section, 60_000);
beforeEach(() => {
    vi.mocked(show_on_rack).mockResolvedValue('shown');
    p = lessons_page();
});
afterEach(() => p.close());

const refused = (code: number, name: string, error: string) => (): Response => status(code, { ok: false, code: name, error });

const views = (): string[] => p.page().findAll('[data-view]').map((one) => one.text());
const view = async (id: string): Promise<void> => {
    await p.page().get(`[data-view="${id}"]`).trigger('click');
    await settle();
};

// ── what waits ───────────────────────────────────────────────────────────────

test('it opens on the first of what waits, and the items say the rest in order', async () => {
    p.bridge.store = [kept(1), draft(2), paused(3), back(4, 40), fixed(5, 50), kept(6, { claim: claim(6) })];
    p.bridge.landed = { [pull(6)]: 'landed' };
    p.bridge.runs = [run_of(1)];
    await p.open();
    expect(p.at()).toBe('1 of 5');
    expect(p.items()).toEqual([4, 6, 3, 2, 1].map(id_of));
    expect(views().slice(0, 2)).toEqual(['To fix · 5', 'To read · 1']);
    expect(p.shown()).toEqual(['came_back', 'Lesson 4']);
    expect(p.page().get('[aria-current="true"]').attributes('data-item')).toBe(id_of(4));
    expect(p.page().get(`[data-item="${id_of(6)}"]`).text()).toContain('When cue 6: Lesson 6');
    expect(focused()).toBe(document.body); // it opened by itself, so the focus is left alone
    await p.page().get(`[data-item="${id_of(3)}"]`).trigger('click');
    await settle();
    expect([p.at(), ...p.shown()]).toEqual(['3 of 5', 'paused', 'Lesson 3']);
    expect(focused().textContent).toBe('Lesson 3');
});

test('with no lesson to decide it opens on the runs, and a list that was chosen stays while it is empty', async () => {
    p.bridge.store = [fixed(1, 10)];
    p.bridge.runs = [run_of(1)];
    await p.open();
    expect(p.shown()).toEqual(['to_read', 'Run 1']);
    expect(p.page().get('[aria-pressed="true"]').attributes('data-view')).toBe('to_read');
    await view('to_fix');
    expect(p.page().find('.card').exists()).toBe(false);
    expect(p.text()).toContain('No lesson to decide or fix. Finished runs wait in To read.');
    await p.poll();
    expect(p.page().get('[aria-pressed="true"]').attributes('data-view')).toBe('to_fix');
    p.bridge.store.push(draft(2));
    await p.poll();
    expect(p.shown()).toEqual(['draft', 'Lesson 2']);
});

test('after the last lesson the runs come, and after the last run the lessons', async () => {
    p.bridge.store = [draft(1)];
    p.bridge.runs = [run_of(1)];
    await p.open();
    expect(p.shown()).toEqual(['draft', 'Lesson 1']);
    await p.press('drop');
    await p.press('DROP LESSON');
    expect(p.shown()).toEqual(['to_read', 'Run 1']);
    expect(focused().textContent).toBe('Run 1');
    p.bridge.store.push(draft(2));
    await p.poll();
    expect(p.shown()).toEqual(['to_read', 'Run 1']);
    await p.press('reflect');
    expect(p.shown()).toEqual(['draft', 'Lesson 2']);
});

test('the other list is not brought up while a search hides it', async () => {
    p.bridge.store = [draft(1)];
    p.bridge.runs = [run_of(1)];
    await p.open();
    await p.page().get('[type=search]').setValue('Lesson 1');
    await p.press('drop');
    await p.press('DROP LESSON');
    expect(p.text()).toContain('No matches in this view.');
    expect(p.page().find('.card').exists()).toBe(false);
});

test('CLOSE leads back to the list that was left', async () => {
    p.bridge.store = [kept(1), fixed(2, 20)];
    p.bridge.runs = [run_of(1), run_of(2)];
    await p.open();
    await view('to_read');
    await p.press('skip');
    expect(p.shown()).toEqual(['to_read', 'Run 1']);
    await view('history');
    expect(p.shown()).toEqual(['fixed', 'Lesson 2']);
    await p.press('skip');
    expect(p.shown()).toEqual(['to_read', 'Run 1']);
});

test('the items are one stop of the Tab key, and the arrows move among them', async () => {
    p.bridge.store = [kept(1), kept(2), kept(3)];
    await p.open();
    const items = p.page().findAll<HTMLElement>('[data-item]');
    expect(items.map((one) => one.attributes('tabindex'))).toEqual(['0', '-1', '-1']);
    items[0]!.element.focus();
    for (const [key, at] of [['ArrowDown', 1], ['ArrowUp', 0], ['ArrowRight', 1], ['End', 2], ['ArrowRight', 2], ['ArrowLeft', 1], ['Home', 0], ['ArrowLeft', 0]] as const) {
        await p.key(key);
        expect(focused(), key).toBe(items[at]!.element);
    }
    expect(p.page().find('[aria-label="Filter by state"]').exists()).toBe(false);
});

test('a state filter limits the list and the keyboard review to matching rows', async () => {
    p.bridge.store = [...Array.from({ length: 199 }, (_, i) => kept(i + 1)), draft(200)];
    await p.open();
    expect(p.at()).toBe('1 of 200');
    expect(p.items()).toHaveLength(100);
    await p.page().get('[aria-label="Filter by state"]').setValue('kept');
    await settle();
    expect([p.at(), ...p.shown()]).toEqual(['1 of 199', 'kept', 'Lesson 199']);
    await p.key('s');
    expect(p.shown()).toEqual(['kept', 'Lesson 198']);
    await p.page().get('[type=search]').setValue('Lesson 200');
    expect(p.items()).toEqual([]);
    await p.page().get('[type=search]').setValue('');
    expect(p.at()).toBe('1 of 199');
});

test('a list that was not read to its end says so', async () => {
    p.bridge.store = Array.from({ length: 120 }, (_, i) => kept(i + 1));
    const read = p.bridge.routes['/lessons']!;
    p.bridge.routes['/lessons'] = (query) => (query.has('before') ? status(500) : read(query));
    await p.open();
    expect(p.text()).toContain('This list is not whole.');
    expect(p.at()).toBe('1 of 100+');
    p.bridge.routes['/lessons'] = read;
    await p.poll();
    expect(p.text()).not.toContain('not whole');
    expect(p.at()).toBe('1 of 120');
    p.bridge.routes['/lessons'] = () => status(500);
    await p.poll();
    expect(p.text()).toContain('Could not read the lessons again');
    expect(p.at()).toBe('1 of 120');
});

test('nothing changes the open card but a press: not one that comes first, and not its own going', async () => {
    p.bridge.store = [kept(1), kept(2)];
    await p.open();
    expect(p.shown()[1]).toBe('Lesson 2');
    p.bridge.store.push(back(3, 30));
    await p.poll();
    expect([p.at(), p.shown()[1]]).toEqual(['2 of 3', 'Lesson 2']);
    p.bridge.change(2, { state: 'retired' });
    await p.poll();
    expect([p.at(), ...p.shown()]).toEqual(['2 listed', 'retired', 'Lesson 2']);
    expect(p.text()).toContain('changed while you were reading it');
    expect(p.acts()).toEqual(['skip']);
    expect(p.button('skip').text()).toContain('CLOSE');
    await p.press('skip');
    expect(p.shown()).toEqual(['came_back', 'Lesson 3']);
});

test('with nothing to decide it says so, and what comes later opens by itself without taking the focus', async () => {
    p.bridge.store = [fixed(1, 10)];
    await p.open();
    expect(p.text()).toContain('Nothing waits for you.');
    expect(p.page().find('.card').exists()).toBe(false);
    p.bridge.store.push(draft(2));
    await p.poll();
    expect(p.shown()).toEqual(['draft', 'Lesson 2']);
    expect(focused()).toBe(document.body);
});

// ── a press, and the next one ────────────────────────────────────────────────

test('KEEP by its key brings the next card, says what was done, and leads back', async () => {
    p.bridge.store = [draft(1), draft(2), draft(3)];
    await p.open();
    await p.key('k');
    expect(p.bridge.actions).toEqual([{ action: 'keep', id: id_of(3), if_rev: 1 }]);
    expect(p.shown()).toEqual(['draft', 'Lesson 2']);
    expect(focused().textContent).toBe('Lesson 2');
    expect(p.told()).toBe('Kept: When cue 3: Lesson 3');
    await p.press('back');
    expect(p.shown()).toEqual(['kept', 'Lesson 3']);
    expect(p.page().find('[data-act=back]').exists()).toBe(false);
    expect(p.text()).not.toContain('changed while you were reading it');
});

test('from a card out of order the next one is the one after it, and after the last it goes round', async () => {
    p.bridge.store = [draft(1), draft(2), draft(3)];
    await p.open();
    await p.page().get(`[data-item="${id_of(1)}"]`).trigger('click');
    await settle();
    await p.press('keep');
    expect(p.shown()).toEqual(['draft', 'Lesson 3']);
    expect(p.items()).toEqual([3, 2, 1].map(id_of)); // kept, it still waits: for FIX, behind the drafts
    for (let i = 0; i < 3; i++) await p.key('s');
    expect(p.shown()).toEqual(['draft', 'Lesson 3']);
    expect(p.bridge.actions).toHaveLength(1); // SKIP stores nothing
});

test('DROP asks why, Esc puts it away, and its second press goes on', async () => {
    p.bridge.store = [draft(1), draft(2)];
    await p.open();
    await p.key('d');
    expect([p.bridge.actions, p.acts()]).toEqual([[], ['cancel']]);
    expect(focused().dataset.field).toBe('reason');
    await p.key('k'); // a letter now
    expect(p.bridge.actions).toEqual([]);
    await p.key('Escape');
    expect(focused().dataset.act).toBe('drop');
    await p.press('drop');
    await p.write('reason', ' Too narrow. ');
    await p.page().get('form').trigger('submit');
    await settle();
    expect(p.bridge.actions).toEqual([{ action: 'drop', id: id_of(2), if_rev: 1, reason: 'Too narrow.' }]);
    expect(p.told()).toBe('Dropped: When cue 2: Lesson 2');
    expect(p.shown()[1]).toBe('Lesson 1');
});

test('RENEW is one press and RETIRE is two', async () => {
    p.bridge.store = [kept(1, { expires_at: 5 }), kept(2, { expires_at: 5 })];
    await p.open();
    expect(p.shown()).toEqual(['expired', 'Lesson 2']);
    await p.key('n');
    expect(p.told()).toBe('Renewed: When cue 2: Lesson 2');
    expect(p.shown()).toEqual(['expired', 'Lesson 1']);
    await p.key('t');
    expect(p.bridge.actions).toHaveLength(1);
    await p.press('RETIRE LESSON');
    expect(p.told()).toBe('Retired: When cue 1: Lesson 1');
    expect(p.shown()).toEqual(['kept', 'Lesson 2']);
});

test.each([
    ['refused', refused(507, 'full', 'the store is full'), 'Not recorded: the store is full'],
    ['no answer', NO_ANSWER, 'Not confirmed: '],
    ['switched off', refused(503, 'off', 'lessons are off'), 'Not recorded: lessons are off'],
])('%s: the card stays, and says why', async (_, answer, said) => {
    p.bridge.store = [draft(1), draft(2)];
    await p.open();
    p.bridge.instead = [answer];
    await p.key('k');
    expect(p.shown()).toEqual(['draft', 'Lesson 2']);
    expect(p.card().get('.card__said').text()).toContain(said);
    expect(p.told()).toBe('');
    expect(p.bridge.actions).toEqual([]);
});

test('one that moved first stays with how it stands now, and is decided again only once that was read', async () => {
    p.bridge.store = [draft(1), paused(2)];
    await p.open();
    p.bridge.change(2, { lesson: 'Lesson 2, and more' });
    await p.key('k');
    expect(p.shown()).toEqual(['paused', 'Lesson 2, and more']);
    expect(p.card().text()).toContain('changed while you were reading it');
    await p.key('k');
    expect(p.bridge.actions).toEqual([]);
    await p.press('accept');
    await p.key('k');
    expect(p.bridge.actions).toEqual([{ action: 'keep', id: id_of(2), if_rev: p.bridge.lesson(2).rev - 1 }]);
});

test('the operator who went on meanwhile stays where they are', async () => {
    p.bridge.store = [draft(1), draft(2), draft(3)];
    await p.open();
    let answer = (): void => {};
    const decide = p.bridge.routes['/lessons/action']!;
    p.bridge.routes['/lessons/action'] = (query, init) =>
        new Promise((resolve) => (answer = () => resolve(decide(query, init)))) as unknown;
    const { local_fetch } = await import('../../src/engine/terminal/local-network-gate.ts');
    const fetch = vi.mocked(local_fetch).getMockImplementation()!;
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        if (!String(input).endsWith('/lessons/action')) return fetch(input, init);
        return Response.json(await (p.bridge.routes['/lessons/action']!(new URLSearchParams(), init) as Promise<object>));
    });
    await p.key('k');
    expect(p.button('keep').attributes('disabled')).toBeDefined();
    await p.key('k');
    await p.page().get(`[data-item="${id_of(1)}"]`).trigger('click');
    answer();
    await settle();
    expect(p.bridge.actions).toHaveLength(1);
    expect(p.shown()).toEqual(['draft', 'Lesson 1']);
    expect(p.told()).toBe('Kept: When cue 3: Lesson 3');
});

test('no key works with a modifier, on repeat, in a field, in a form or in a box', async () => {
    p.bridge.store = [draft(1)];
    await p.open();
    for (const more of [{ metaKey: true }, { ctrlKey: true }, { altKey: true }, { shiftKey: true }, { repeat: true }]) await p.key('k', more);
    p.page().get<HTMLElement>('[type=search]').element.focus();
    await p.key('k');
    await p.key('e'); // still in the search
    expect(p.page().find('.lesson-card__form').exists()).toBe(false);
    focused().blur();
    await p.key('e');
    expect(focused().dataset.field).toBe('cue');
    focused().blur();
    await p.key('k'); // the form has the place of the buttons
    expect(p.bridge.actions).toEqual([]);
    expect(p.page().findAll('kbd')).toHaveLength(0);
    await p.press('cancel');
    expect(p.page().findAll('.card__foot button').map((one) => [one.attributes('aria-keyshortcuts'), one.find('kbd').text()])).toEqual([['k', 'k'], ['e', 'e'], ['d', 'd']]);
});

// ── FIX ──────────────────────────────────────────────────────────────────────

test('one lesson goes from FIX to its pull request to Fixed', async () => {
    p.bridge.store = [kept(1), kept(2, { runs: 4 })];
    await p.open();
    await p.key('s');
    await p.key('f');
    expect(p.bridge.fixes!.actions).toEqual([]);
    const box = p.page().get('.start');
    expect(box.text()).toContain('FIX 1 lesson');
    expect(box.text()).toContain('a script, a test, a hook or a skill');
    expect(focused().textContent).toContain('FIX 1 lesson');
    await p.key('t'); // the box has the keys
    expect(p.page().find('.lesson-card__form').exists()).toBe(false);
    await p.press('start-fixes');
    expect(p.bridge.fixes!.actions).toMatchObject([{ action: 'start', subjects: [{ id: id_of(1), if_rev: p.bridge.lesson(1).rev }] }]);
    expect(p.told()).toBe('1 fix job queued. When cue 1: Lesson 1');
    expect(p.shown()).toEqual(['kept', 'Lesson 2']);
    expect(focused().textContent).toBe('Lesson 2');

    p.bridge.fixes!.work(id_of(1));
    await p.poll();
    const work = p.page().get(`[data-work="${id_of(1)}"]`);
    expect(work.text()).toContain('Make a hook');
    await work.get('.fix__session').trigger('click');
    await settle();
    expect(show_on_rack).toHaveBeenCalledWith('s1', expect.anything());

    p.bridge.claims(1, 7);
    p.bridge.landed[pull(7)] = 'open';
    await p.poll();
    expect(p.page().find('[data-work]').exists()).toBe(false);
    expect(p.shown()[1]).toBe('Lesson 2'); // it waits first now, and nothing jumps
    await p.page().get(`[data-item="${id_of(1)}"]`).trigger('click');
    await settle();
    expect(p.shown()[0]).toBe('ready');
    expect(p.card().text()).toContain('Pull request example/shop#7 · pull request open');
    expect(p.card().get('a').attributes('href')).toBe(pull(7));

    p.bridge.landed[pull(7)] = 'landed';
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    document.dispatchEvent(new Event('visibilitychange'));
    await settle();
    expect(p.shown()[0]).toBe('landed');
    await p.key('m');
    expect(p.bridge.actions).toEqual([]);
    expect(p.button('mark').text()).toContain('PRESS AGAIN');
    const counted = () => p.state.asked.filter((path) => path === '/fixes/counts').length;
    const before = counted();
    await p.key('m');
    expect(p.bridge.actions).toMatchObject([{ action: 'applied', id: id_of(1), link: pull(7) }]);
    expect(counted()).toBe(before + 1); // "1 ready" is not true any more
    expect(p.told()).toBe('Fixed: When cue 1: Lesson 1');
    expect(p.shown()).toEqual(['kept', 'Lesson 2']);
    await p.press('back');
    expect(p.shown()[0]).toBe('fixed');
    expect(p.card().text()).toContain('Became code in example/shop#7');
});

test('the box put away without a start leads back to the card', async () => {
    p.bridge.store = [kept(1), kept(2)];
    await p.open();
    await p.key('f');
    await p.press('close-start');
    expect(p.shown()[1]).toBe('Lesson 2');
    expect(focused().textContent).toBe('Lesson 2');
    expect(p.told()).toBe('');
});

test('FIX ALL follows the visible list and goes on past the open lesson', async () => {
    p.bridge.store = [kept(1), paused(2), fixed(3, 30), draft(4)];
    p.bridge.fixes!.jobs = [make_job(1, 'f-000000000009', at_work(9))];
    await p.open();
    expect(p.page().get('.desk__line').text()).toBe('1 working · 0 queued · 0 ready · problems and lessons together');
    expect(p.button('fix-all').text()).toBe('FIX ALL · 2');
    expect(p.shown()[1]).toBe('Lesson 2');
    await p.press('fix-all');
    await p.press('start-fixes');
    expect(p.bridge.fixes!.jobs.map(({ subject }) => subject)).toEqual(['f-000000000009', id_of(2), id_of(1)]);
    expect(p.told()).toContain('2 fix jobs queued.');
    expect(p.shown()).toEqual(['draft', 'Lesson 4']);
    expect(p.page().findAll('[data-work]')).toHaveLength(2);
});

test('a filtered FIX ALL previews only the matching lesson and History offers no unrelated jobs', async () => {
    p.bridge.store = [kept(1, { cue: 'retrying the job' }), kept(2), fixed(3, 30)];
    await p.open();
    await p.page().get('[type=search]').setValue('retrying');
    await settle();
    expect(p.button('fix-all').text()).toBe('FIX ALL · 1');
    await p.press('fix-all');
    expect(p.page().get('.start').text()).toContain('retrying the job');
    await p.press('close-start');
    await p.page().get('[type=search]').setValue('');
    await p.page().get('[data-view="history"]').trigger('click');
    expect(p.page().find('[data-act="fix-all"]').exists()).toBe(false);
    await p.page().get('[data-view="working"]').trigger('click');
    expect(p.text()).toContain('No jobs or runs in progress.');
});

test('a start without an answer is sent again only by a press, and as the same one', async () => {
    p.bridge.store = [kept(1)];
    p.bridge.fixes!.instead = ['lost'];
    await p.open();
    await p.press('fix-all');
    await p.press('start-fixes');
    await p.poll();
    expect(p.bridge.fixes!.actions).toHaveLength(1);
    await p.press('send-again');
    const [first, second] = p.bridge.fixes!.actions as { press: string }[];
    expect(second!.press).toBe(first!.press);
    expect(p.bridge.fixes!.jobs).toHaveLength(1);
});

test('a job that ended short says why, and FIX AGAIN starts it again', async () => {
    p.bridge.store = [kept(1)];
    p.bridge.fixes!.jobs = [make_job(1, id_of(1), over(1, { state: 'cannot', reason: '<b>It is a matter of taste</b>' }))];
    await p.open();
    expect(p.shown()[0]).toBe('could_not');
    expect(p.card().text()).toContain('The agent could not fix it: <b>It is a matter of taste</b>');
    expect(p.button('fix').text()).toContain('FIX AGAIN');
    await p.press('fix');
    await p.press('start-fixes');
    expect(p.bridge.fixes!.jobs).toHaveLength(2);
    expect(p.text()).toContain('Nothing waits for you.');
    await p.press('back');
    expect(p.shown()).toEqual(['working', 'Lesson 1']);
});

test('ALREADY FIXED takes the link of a change that no job made, and nothing but a link', async () => {
    p.bridge.store = [kept(1), kept(2)];
    await p.open();
    expect(p.acts()).toEqual(['fix', 'applied', 'renew', 'retire', 'skip']);
    await p.key('a');
    expect(focused().dataset.field).toBe('link');
    await p.press('MARK FIXED');
    expect(p.text()).toContain('That is not a plain https link');
    await p.write('link', 'pull request 7');
    await p.press('MARK FIXED');
    expect(p.bridge.actions).toEqual([]);
    await p.write('link', ` ${pull(7)} `);
    p.bridge.instead = [refused(507, 'full', 'the store is full')];
    await p.press('MARK FIXED');
    expect(p.card().text()).toContain('Not recorded: the store is full');
    await p.press('cancel');
    expect(focused().dataset.act).toBe('applied');
    await p.press('applied');
    expect(p.page().get<HTMLInputElement>('[data-field="link"]').element.value).toBe(pull(7));
    await p.press('MARK FIXED');
    expect(p.bridge.actions.at(-1)).toEqual({ action: 'applied', id: id_of(2), if_rev: 2, link: pull(7) });
    expect(p.told()).toBe('Fixed: When cue 2: Lesson 2');
    expect(p.shown()).toEqual(['kept', 'Lesson 1']);
    await p.press('back');
    expect(p.shown()).toEqual(['fixed', 'Lesson 2']);
    expect(p.card().get('.lesson-card__now').text()).toContain('Became code in example/shop#7');
});

test('one that came back is fixed again: its card names the change that did not hold, then the new one, and MARK FIXED takes it', async () => {
    p.bridge.store = [back(1, 40)];
    p.bridge.landed = { [pull(40)]: 'landed' };
    await p.open();
    const now = () => p.card().get('.lesson-card__now').text();
    expect([...p.shown(), ...p.acts()]).toEqual(['came_back', 'Lesson 1', 'fix', 'applied']);
    expect(p.button('fix').text()).toContain('FIX AGAIN');
    expect(now()).toContain('example/shop#40 did not stop it.');
    await p.key('f');
    await p.press('start-fixes');
    p.bridge.claims(1, 41);
    p.bridge.landed[pull(41)] = 'landed';
    await p.poll();
    expect(p.shown()).toEqual(['landed', 'Lesson 1']);
    expect(now()).toContain('example/shop#40 did not stop it.');
    expect(now()).toContain('Pull request example/shop#41 · landed');
    await p.twice('mark');
    expect(p.bridge.actions).toMatchObject([{ action: 'applied', id: id_of(1), link: pull(41) }]);
    await p.press('back');
    expect(p.shown()).toEqual(['fixed', 'Lesson 1']);
    expect(now()).toBe('Became code in example/shop#41 · landed');
});

test('a card at work shows its session and stops its job, and one that is refused stays', async () => {
    p.bridge.store = [kept(1), kept(2)];
    p.bridge.fixes!.jobs = [make_job(1, id_of(1), at_work(1))];
    await p.open();
    await p.page().get(`[data-work="${id_of(1)}"] .work__open`).trigger('click');
    await settle();
    expect(p.shown()).toEqual(['working', 'Lesson 1']);
    expect(p.card().text()).toContain('A fix job has it in Make a hook');
    await p.press('session');
    expect(show_on_rack).toHaveBeenCalledWith('s1', expect.anything());
    p.bridge.fixes!.instead = ['dropped'];
    await p.twice('stop');
    expect(p.shown()).toEqual(['working', 'Lesson 1']);
    expect(p.card().get('.card__said').text()).not.toBe('');
    await p.twice('stop');
    expect(p.bridge.fixes!.jobs[0]!.state).toBe('stopped');
    expect(p.told()).toContain('When cue 1: Lesson 1');
    expect(p.shown()).toEqual(['kept', 'Lesson 2']);
});

test('a job is stopped from AT WORK, and the open card stays', async () => {
    p.bridge.store = [kept(1), kept(2)];
    p.bridge.fixes!.jobs = [make_job(1, id_of(1), at_work(1))];
    await p.open();
    const stop = () => p.page().get(`[data-work="${id_of(1)}"] [data-act="stop-fix"]`);
    await stop().trigger('click');
    expect(p.bridge.fixes!.jobs[0]!.state).toBe('working');
    await stop().trigger('click');
    await settle();
    expect(p.bridge.fixes!.jobs[0]!.state).toBe('stopped');
    expect(p.shown()).toEqual(['kept', 'Lesson 2']);
    expect(p.told()).toContain('When cue 1: Lesson 1');
});

test('a pull request that is set aside can be fixed again', async () => {
    p.bridge.store = [kept(1, { claim: claim(1) })];
    p.bridge.fixes!.jobs = [make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1) }))];
    await p.open();
    expect(p.shown()[0]).toBe('ready');
    await p.twice('aside');
    expect(p.shown()[0]).toBe('kept');
    expect(p.card().text()).toContain('set aside');
    expect(p.acts()).toContain('fix');
});

// ── MARK FIXED ───────────────────────────────────────────────────────────────

test('MARK ALL FIXED marks what has landed, leaves one that moved, and goes on past the open one', async () => {
    p.bridge.store = [...[1, 2, 3, 4].map((seq) => kept(seq, { claim: claim(seq) })), kept(5)];
    p.bridge.landed = { [pull(1)]: 'landed', [pull(2)]: 'landed', [pull(3)]: 'landed', [pull(4)]: 'open' };
    await p.open();
    expect(p.shown()).toEqual(['landed', 'Lesson 3']);
    await p.page().get(`[data-item="${id_of(1)}"]`).trigger('click');
    await settle();
    await p.press('MARK ALL FIXED · 3');
    const box = p.page().get('[aria-label="MARK ALL FIXED"]');
    expect(box.text()).toContain('3 of 4 lessons ticked.');
    p.bridge.instead = [() => status(409, { ok: false, code: 'stale_rev', error: 'it has changed', lesson: p.bridge.change(3) })];
    await p.press('MARK 3 FIXED');
    expect(p.bridge.actions.map((action) => 'id' in action && action.id)).toEqual([id_of(2), id_of(1)]);
    expect(box.text()).toContain('Marked 2 of 3 lessons fixed. Left 1 that changed meanwhile: “When cue 3: Lesson 3”.');
    await p.press('close-fixed');
    expect(p.told()).toBe('Marked 2 lessons fixed.');
    expect(p.shown()).toEqual(['ready', 'Lesson 4']);
});

test('one can be marked before GitHub says that it landed, and a refusal is said on it', async () => {
    p.bridge.store = [kept(1, { claim: claim(1) })];
    await p.open();
    p.bridge.instead = [refused(422, 'bad_transition', 'it is retired')];
    await p.twice('mark');
    expect(p.card().get('.card__said').text()).toBe('Not recorded: it is retired');
    expect(p.bridge.actions).toEqual([]);
    await p.twice('mark');
    expect(p.bridge.actions).toHaveLength(1);
    expect(p.text()).toContain('Nothing waits for you.');
});

test('the first press of MARK FIXED is forgotten when the card moves or another is opened', async () => {
    p.bridge.store = [kept(1, { claim: claim(1) }), kept(2, { claim: claim(2) })];
    await p.open();
    await p.press('mark');
    p.bridge.change(2);
    await p.poll();
    await p.press('accept');
    await p.press('mark');
    expect(p.bridge.actions).toEqual([]);
    await p.key('s');
    await p.key('m');
    expect(p.bridge.actions).toEqual([]);
});

// ── runs ─────────────────────────────────────────────────────────────────────

test('with no lesson stored the four steps say how one comes to be, and the runs are the cards', async () => {
    p.bridge.runs = [run_of(1), run_of(2)];
    await p.open();
    expect(p.page().findAll('.lessons__path > li').map((one) => one.findAll('b, b + span').map((part) => part.text()).join(' '))).toEqual([
        '1 REFLECT reads a finished run · 2 runs', '2 KEEP or drop its draft · 0', '3 FIX makes it code · 0', '4 HISTORY after a verified merge · 0',
    ]);
    expect(p.shown()).toEqual(['to_read', 'Run 2']);
    await p.key('r');
    expect(p.bridge.actions).toEqual([{ action: 'reflect', run: run_of(2).run, if_rev: 0 }]);
    expect(p.told()).toBe('Queued to be read: Run 2');
    expect(p.shown()).toEqual(['to_read', 'Run 1']);
    p.bridge.reads(2, 'vc-3');
    await p.poll();
    const work = p.page().get(`[data-work="${run_of(2).run}"]`);
    expect(work.text()).toContain('Being read in vc-3');
    await work.get('[data-act=session]').trigger('click');
    expect(vi.mocked(show_on_rack).mock.calls[0]![0]).toBe('vc-3');
    p.bridge.drafts(2, draft(1));
    await p.poll();
    expect(p.page().find('.lessons__path').exists()).toBe(false);
    expect(p.shown()).toEqual(['to_read', 'Run 1']);
    expect(p.items()).toEqual([run_of(1).run]);
    expect(views().slice(0, 2)).toEqual(['To fix · 1', 'To read · 1']);
});

test('a run that was open while it was read says what came of it, and leads to its lesson', async () => {
    p.bridge.runs = [run_of(1)];
    await p.open();
    await p.press('reflect');
    expect(p.text()).toContain('Nothing waits for you.');
    await p.press('back');
    p.bridge.reads(1, 'reader-1');
    await p.poll();
    expect(p.shown()).toEqual(['reading', 'Run 1']);
    await p.press('session');
    expect(show_on_rack).toHaveBeenCalledWith('reader-1', expect.anything());
    p.bridge.drafts(1, draft(1));
    await p.poll();
    await p.poll();
    expect(p.shown()).toEqual(['read', 'Run 1']);
    expect(p.card().text()).toContain(`Gave the lesson ${id_of(1)}`);
    await p.press('lesson');
    expect(p.shown()).toEqual(['draft', 'Lesson 1']);
});

test('REFLECT ALL says what it starts before its second press, and names what was not taken', async () => {
    p.bridge.runs = [run_of(1), run_of(2), run_of(3, { friction: false })];
    await p.open();
    await p.press('reflect_all');
    expect(p.bridge.actions).toEqual([]);
    expect(p.card().text()).toContain('Press again to read 3 runs: 2 sessions on your plan, one after another.');
    p.bridge.instead = [refused(422, 'bad_transition', 'it was read')];
    await p.press('reflect_all');
    expect(p.bridge.actions.map((action) => 'run' in action && action.run)).toEqual([run_of(2).run, run_of(1).run]);
    expect(p.page().get('.lessons__told').text()).toContain('Run 3: Not recorded: it was read');
    expect(p.shown()).toEqual(['to_read', 'Run 3']);
});

test('a run that is refused stays, and says why', async () => {
    p.bridge.runs = [run_of(1), run_of(2)];
    await p.open();
    p.bridge.instead = [refused(507, 'full', 'the store is full')];
    await p.key('r');
    expect(p.shown()).toEqual(['to_read', 'Run 2']);
    expect(p.card().text()).toContain('Not recorded: the store is full');
});

test('DO LESSONS HELP? is closed at the end, asks only on its press, and closes again', async () => {
    p.bridge.routes['/lessons/comparison'] = () => COMPARED.reached;
    p.bridge.store = [kept(1)];
    await p.open();
    await p.poll();
    expect(p.state.asked).not.toContain('/lessons/comparison');
    expect(p.page().get('.lessons__rest').element.lastElementChild!.textContent).toContain('DO LESSONS HELP?');
    await p.page().get('.compared__head').trigger('click');
    await settle();
    expect(p.text()).toContain(report_of('reached').words);
    expect(p.shown()[1]).toBe('Lesson 1');
    await p.page().get('.compared__head').trigger('click');
    expect(p.text()).not.toContain(report_of('reached').words);
});

test('nothing to reflect on is said, and so is a bridge with no lessons', async () => {
    await p.open();
    expect(p.text()).toContain('No finished run to reflect on.');
    expect(p.page().find('.queue').exists()).toBe(false);
    for (const route of ['/lessons', '/lessons/counts']) p.bridge.routes[route] = () => status(404);
    await p.poll();
    expect(p.text()).toBe('This bridge has no lessons route. Update it to read lessons here.');
});

// ── an old one ───────────────────────────────────────────────────────────────

test('search, filtered history and the way back to waiting use one named list', async () => {
    p.bridge.store = [kept(1), fixed(2, 20), kept(3, { state: 'retired', expires_at: 5 }), kept(4, { cue: 'a step renames a column' })];
    await p.open();
    expect(p.items()).toEqual([4, 1].map(id_of));
    await p.page().get('[data-view="all"]').trigger('click');
    expect(p.items()).toEqual([4, 1, 2, 3].map(id_of));
    await p.page().get('[type=search]').setValue('COLUMN renames');
    expect(p.items()).toEqual([id_of(4)]);
    await p.page().get('[type=search]').setValue('nowhere');
    expect(p.text()).toContain('No matches in this view.');
    expect(p.page().find('.card').exists()).toBe(false);
    await p.page().get('[type=search]').setValue('pull/20');
    await p.page().get('[data-view="history"]').trigger('click');
    expect(p.items()).toEqual([id_of(2)]);
    await p.page().get(`[data-item="${id_of(2)}"]`).trigger('click');
    await settle();
    expect(p.shown()).toEqual(['fixed', 'Lesson 2']);
    expect(focused().textContent).toBe('Lesson 2');
    await p.press('skip');
    expect(p.shown()[1]).toBe('Lesson 4');
});

test('a merge during review leaves a linked entry in History and no waiting row', async () => {
    p.bridge.store = [kept(1, { claim: claim(1) })];
    await p.open();
    p.bridge.store = [fixed(1, 1)];
    await p.poll();
    expect(p.items()).toEqual([]);
    await p.page().get('[data-view="history"]').trigger('click');
    await settle();
    expect(p.items()).toEqual([id_of(1)]);
    expect(p.shown()[0]).toBe('fixed');
    expect(p.card().get('a').attributes('href')).toBe(pull(1));
});

test('more than a hundred are drawn in parts', async () => {
    p.bridge.store = Array.from({ length: 130 }, (_, i) => fixed(i + 1, i + 1));
    await p.open();
    await p.page().get('[data-view="history"]').trigger('click');
    const rows = () => p.items().length;
    expect(rows()).toBe(100);
    expect(p.button('more-lessons').text()).toContain('30 NOT SHOWN');
    await p.press('more-lessons');
    expect(rows()).toBe(130);
});

test('all finished runs are read only once that part is opened, and one opens as the card', async () => {
    p.bridge.runs = [run_of(1)];
    await p.open();
    await p.press('reflect');
    p.bridge.reads(1);
    p.bridge.drafts(1, draft(1));
    await p.poll();
    expect(p.shown()).toEqual(['draft', 'Lesson 1']); // it came by itself
    expect(p.state.asked.filter((path) => path === '/lessons').length).toBeGreaterThan(0);
    await p.open_fold('runs');
    await p.page().get(`[data-run="${run_of(1).run}"]`).trigger('click');
    await settle();
    expect(p.shown()).toEqual(['read', 'Run 1']);
});

test('older runs are read on a press', async () => {
    p.bridge.runs = [1, 2, 3].map((n) => run_of(n));
    p.bridge.runs_page = 2;
    await p.open();
    await p.open_fold('runs');
    const rows = () => p.page().findAll('[data-run]').map((one) => one.attributes('data-run'));
    expect(rows()).toHaveLength(2);
    await p.press('more-runs');
    expect(rows()).toEqual([3, 2, 1].map((n) => run_of(n).run));
    expect(p.page().find('[data-act="more-runs"]').exists()).toBe(false);
});

// ── a bridge that cannot ─────────────────────────────────────────────────────

test('an older bridge shows its lessons with no FIX, no MARK FIXED and no error', async () => {
    p.bridge.store = [kept(1), fixed(2, 20)];
    p.bridge.older = true;
    p.bridge.fixes = null;
    await p.open();
    expect(p.acts()).toEqual(['renew', 'retire']);
    expect(p.page().find('.desk').exists()).toBe(false);
    expect(p.text()).not.toMatch(/could not|FIX is off|Fixed/);
});

test('a bridge with fix jobs that cannot turn a lesson into code offers none', async () => {
    p.bridge.store = [kept(1)];
    p.bridge.older = true;
    await p.open();
    expect(p.acts()).toEqual(['renew', 'retire']);
    expect(p.page().find('[data-act="fix-all"]').exists()).toBe(false);
});

test('with Shared memory off nothing asks for a job, why there is no FIX is said, and a claim can be marked', async () => {
    p.bridge.store = [kept(1), kept(2, { claim: claim(2) })];
    p.state.shared = false;
    await p.open();
    await p.poll();
    expect(p.state.asked.filter((path) => path.startsWith('/fixes'))).toEqual([]);
    expect(p.text()).toContain('FIX is off with Shared memory.');
    expect(p.acts()).toEqual(['mark', 'renew', 'retire', 'skip']);
    p.state.shared = true;
    await p.poll(60_000);
    expect(p.text()).not.toContain('FIX is off');
    expect(p.button('fix-all').text()).toBe('FIX ALL · 1');
    p.state.shared = false;
    await p.poll(60_000);
    expect(p.page().find('[data-act="fix-all"]').exists()).toBe(false);
    await p.twice('mark');
    expect(p.bridge.lesson(2).applied?.link).toBe(pull(2));
});

// ── a link to one lesson ─────────────────────────────────────────────────────

test('it opens on the lesson that was asked for, also one that waits for nothing, and leads to its problem', async () => {
    const problem = 'f-0123456789ab';
    p.bridge.store = [kept(1, { run: null, problem, state: 'retired', expires_at: 5 }), kept(2)];
    const props = { tab: PAGE_TABS.find(({ id }) => id === 'lessons')!, target: id_of(1), has_memory: true };
    const tab = mount(SectionTab, { attachTo: document.body, props });
    await vi.waitFor(() => tab.get('.card [data-act="show-problem"]'), { timeout: 2_000, interval: 10 });
    await settle();
    expect(tab.get('#lesson-card-title').text()).toBe('Lesson 1');
    await tab.get('[data-act="show-problem"]').trigger('click');
    expect(tab.emitted('go')).toEqual([['findings', problem]]);
    await tab.get('[data-act="skip"]').trigger('click');
    await settle();
    expect(tab.get('#lesson-card-title').text()).toBe('Lesson 2');
    await tab.setProps({ target: null });
    await tab.setProps({ target: id_of(1) });
    await settle();
    expect(tab.get('#lesson-card-title').text()).toBe('Lesson 1');
    await tab.setProps({ has_memory: false });
    expect(tab.findAll('[data-act="show-problem"]')).toHaveLength(0);
    tab.unmount();
});

test('a lesson that is not in the store says so, and leads back to what waits', async () => {
    p.bridge.store = [kept(1)];
    const props = { tab: PAGE_TABS.find(({ id }) => id === 'lessons')!, target: 'L-0000ffff', has_memory: true };
    const tab = mount(SectionTab, { attachTo: document.body, props });
    await vi.waitFor(() => tab.get('.lessons__absent'), { timeout: 2_000, interval: 10 });
    await settle();
    expect(tab.get('.lessons__absent').text()).toContain('This lesson is not in the store.');
    await tab.get('[data-act="close"]').trigger('click');
    await settle();
    expect(tab.get('#lesson-card-title').text()).toBe('Lesson 1');
    tab.unmount();
});
