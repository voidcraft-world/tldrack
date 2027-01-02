import erase_fixture from '../../../schemas/tests/fixtures/map-erase.json';
import { MAP_ERASED_RE, MAP_ERASED_SHORT, map_preview_erase_reply_schema, type MapEraseRequest } from '@tldrack/schemas/map-erase.ts';
import EraseText from '../../src/project-map/EraseText.vue';
import EraseButton from '../../src/project-map/EraseButton.vue';
import { is_marker } from '../../src/project-map/erase-fields.ts';
import { ERASE, shown, type Choice, type Subject } from '../../src/project-map/erase-page.ts';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi, type Mock } from 'vitest';
import { MAP_PAGE_MAX, map_projects_reply_schema, map_select_reply_schema, type MapRecord, type SourceRef } from '@tldrack/schemas/project-map.ts';
import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import { map_tried_reply_schema } from '@tldrack/schemas/map-tried.ts';
import catch_up from '../../../schemas/tests/fixtures/map-catch-up.json';
import trial_fixture from '../../../schemas/tests/fixtures/map-trial.json';
import { map_trial_reply_schema } from '@tldrack/schemas/map-trial.ts';
import questions from '../../../schemas/tests/fixtures/map-questions.json';
import { MAP_NEWER_MAX, map_questions_reply_schema } from '@tldrack/schemas/map-questions.ts';
import points from '../../../schemas/tests/fixtures/map-return.json';
import ProjectReturn from '../../src/project-map/ProjectReturn.vue';
import tried_fixture from '../../../schemas/tests/fixtures/map-tried.json';
import fixture from '../../../schemas/tests/fixtures/project-map.json';
import { decision_secret_cache } from '../../src/agent-rack/decision-secret.ts';
import { bridge_origin } from '../../src/config/bridge-origin.ts';
import { open_project_map } from '../../src/agent-rack/map-open.ts';
import * as gate from '../../src/engine/terminal/local-network-gate.ts';
import { map_hash, PICK_PROJECT, type MapAddress } from '../../src/project-map/address.ts';
import ResultCard from '../../src/project-map/ResultCard.vue';
import { read_width } from '../../src/project-map/split.ts';
import feature_fixture from '../../../schemas/tests/fixtures/map-features.json';
import { map_features_reply_schema, map_commit_features_reply_schema, type MapFeaturesReply } from '@tldrack/schemas/map-features.ts';
import FeatureEditor from '../../src/project-map/FeatureEditor.vue';
import ProjectMapPage from '../../src/project-map/ProjectMapPage.vue';

/** The replies the exchange has to an op, whatever steps stand before them. */
function replies(op: string): unknown[] {
    return fixture.exchange.filter(({ request, status }) => request.op === op && status === 200).map(({ reply }) => reply);
}

// Two projects to go between, and two records of the first one.
const { projects } = replies('projects').map((reply) => map_projects_reply_schema.parse(reply)).find((reply) => reply.projects.length > 1)!;
const project = projects[0].id;
const { records } = replies('select').map((reply) => map_select_reply_schema.parse(reply))
    .find((reply) => reply.project.id === project && reply.records.length > 1)!;
const first = { project, ref: records[0].id, known_at: 1001000 };
const second = { ...first, ref: records[1].id };

async function load(selection: MapAddress) {
    return {
        projects,
        selection,
        runs: selection.project === project ? records.map((record, i) => ({ run: 'Run ' + i, record })) : [],
        record: records.find(({ id }) => id === selection.ref) ?? null,
    };
}

function delay_read(read: Mock<typeof load>) {
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => {
        finish = resolve;
    });
    read.mockImplementationOnce(async (selection) => {
        await pending;
        return load(selection);
    });
    return finish;
}

function visit(address: MapAddress) {
    history.replaceState(null, '', '/map.html' + map_hash(address));
    window.dispatchEvent(new HashChangeEvent('hashchange'));
}

afterEach(() => {
    sessionStorage.clear();
    localStorage.clear();
    decision_secret_cache(path => bridge_origin() + path).invalidate();
    history.replaceState(null, '', '/');
    vi.restoreAllMocks();
});

test('the standalone page fails closed and invalid links never start a read', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(Response.json({ ok: false, code: 'off', error: 'Off' }, { status: 503 }));
    const page = mount(ProjectMapPage);
    await flushPromises();
    expect(page.text()).toContain('switched off');
    page.unmount();
    history.replaceState(null, '', '/map.html#record=bad');
    const read = vi.fn(load);
    const invalid = mount(ProjectMapPage, { props: { load: read } });
    await flushPromises();
    expect(invalid.text()).toContain('Invalid map link');
    expect(read).not.toHaveBeenCalled();
    await invalid.get('header button').trigger('click');
    await flushPromises();
    expect(read).toHaveBeenCalledWith(PICK_PROJECT, expect.any(AbortSignal));
    expect(invalid.text()).toContain('Choose a project');
});

test('one list tab stop, independent focus, direct selection and Back at the same time cursor', async () => {
    visit(first);
    const page = mount(ProjectMapPage, { attachTo: document.body, props: { load } });
    await flushPromises();
    const title = () => page.get('h2').text();
    expect(title()).toBe(records[0].title);
    expect(page.find('.map-scene').exists()).toBe(false);
    const fold = page.get('[aria-expanded]');
    await fold.trigger('keydown', { key: 'ArrowLeft' });
    expect(fold.attributes('aria-expanded')).toBe('false');
    await fold.trigger('keydown', { key: 'ArrowRight' });
    const rows = page.findAll('.map-run');
    expect(page.findAll('.map-run[tabindex="0"]')).toHaveLength(1);
    await rows[0].trigger('keydown', { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[1].element);
    expect(title()).toBe(records[0].title);
    await rows[1].trigger('click');
    await flushPromises();
    expect(location.hash).toBe(map_hash(second));
    expect(title()).toBe(records[1].title);
    expect(document.activeElement).toBe(page.get('[aria-current=true]').element);
    await page.get('[aria-current=true]').trigger('keydown', { key: 'Escape' });
    await vi.waitFor(() => expect(title()).toBe(records[0].title));
    expect(location.hash).toBe(map_hash(first));
    expect(document.activeElement).toBe(page.get('[aria-current=true]').element);
    await page.get('header button').trigger('click');
    expect(location.hash).toBe(map_hash({ ...first, known_at: null }));
});

test('tools start closed with or without runs and a dated link keeps the index available', async () => {
    visit({ project, ref: null, known_at: null });
    const page = mount(ProjectMapPage, { attachTo: document.body, props: { load } });
    const tools = () => page.get('header button[aria-expanded]');
    const index = () => page.get('[aria-label="Indexed runs"]');
    await flushPromises();
    expect(tools().attributes('aria-expanded')).toBe('false');
    expect(index().isVisible()).toBe(false);
    await tools().trigger('click');
    expect(page.get('.map-run').isVisible()).toBe(true);

    const empty = { project: projects[1].id, ref: null, known_at: null };
    visit(empty);
    await flushPromises();
    expect(index().isVisible()).toBe(false);
    await tools().trigger('click');
    expect(index().isVisible()).toBe(true);
    expect(index().text()).toContain('No runs indexed');
    await tools().trigger('click');
    visit({ ...empty, known_at: 1001000 });
    await flushPromises();
    expect(index().isVisible()).toBe(true);
    expect(page.find('header button[aria-expanded]').exists()).toBe(false);
});

test('a switch clears the old index immediately and an aborted read cannot restore it', async () => {
    visit(first);
    const read = vi.fn(load);
    const finish = delay_read(read);
    const page = mount(ProjectMapPage, { props: { load: read } });
    expect(page.text()).toContain('Loading');
    visit({ project: projects[1].id, ref: null, known_at: null });
    await flushPromises();
    expect(page.text()).toContain('No runs indexed');
    finish();
    await flushPromises();
    expect(page.text()).not.toContain(records[0].title);
    await page.get('select').setValue(project);
    await flushPromises();
    expect(page.text()).toContain(records[0].title);
    await page.get('select').setValue(projects[1].id);
    expect(page.text()).not.toContain(records[0].title);
});

test('a populated map without a split slot offers no toggle and never imports the split', async () => {
    visit(first);
    const load_split = vi.fn(() => ({ default: { template: '<aside />' } }));
    vi.doMock('../../src/project-map/MapSplit.vue', load_split);
    try {
        const page = mount(ProjectMapPage, { props: { load } });
        await flushPromises();
        await vi.dynamicImportSettled();
        expect(page.get('.map-run[aria-current=true]').text()).toContain(records[0].title);
        expect(page.find('[aria-label="3D view"], .map-scene, .map-grip').exists()).toBe(false);
        expect(load_split).not.toHaveBeenCalled();
    } finally {
        vi.doUnmock('../../src/project-map/MapSplit.vue');
    }
});

test('the optional 3D slot leaves the index in place, returns focus and closes across projects', async () => {
    visit(first);
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(1440);
    const split = vi.fn(() => 'Evidence');
    const page = mount(ProjectMapPage, { attachTo: document.body, props: { load }, slots: { split } });
    await flushPromises();
    const toggle = page.get<HTMLButtonElement>('[aria-label="3D view"]');
    const rows = page.get('#map-runs').element;
    rows.scrollTop = 120;
    expect(split).not.toHaveBeenCalled();
    toggle.element.focus();
    await toggle.trigger('click');
    await vi.dynamicImportSettled();
    const grip = page.get('[role=separator]');
    expect(document.activeElement).toBe(grip.element);
    expect(page.get('.map-scene').text()).toBe('Evidence');
    expect(split).toHaveBeenCalledWith(expect.objectContaining({ selection: first, select: expect.any(Function) }));
    for (const [key, value] of [['ArrowRight', 296], ['Home', 240], ['ArrowLeft', 256], ['End', 520], ['Enter', 312]] as const) {
        await grip.trigger('keydown', { key });
        expect(grip.attributes('aria-valuetext')).toBe(value + ' pixels');
    }
    await grip.trigger('keydown', { key: 'Escape' });
    expect(document.activeElement).toBe(toggle.element);
    expect(page.find('.map-scene').exists()).toBe(false);
    expect(page.get('#map-runs').element).toBe(rows);
    expect(rows.scrollTop).toBe(120);
    expect(location.hash).toBe(map_hash(first));
    await toggle.trigger('click');
    await flushPromises();
    await page.get('select').setValue(projects[1].id);
    await flushPromises();
    expect(page.find('.map-scene').exists()).toBe(false);
    expect(page.get('[aria-label="3D view"]').attributes('disabled')).toBeDefined();
    visit({ project, ref: 'result-000000000003', known_at: null, reading: true });
    await flushPromises();
    expect(page.text()).toContain('Comparison reading');
    expect(page.find('[aria-label="3D view"]').exists()).toBe(false);
});

test('the grip previews a single pointer, rolls back a canceled drag and keeps the requested size through stacking', async () => {
    visit(first);
    const page = mount(ProjectMapPage, { attachTo: document.body, props: { load }, slots: { split: 'Evidence' } });
    await flushPromises();
    const viewport = vi.spyOn(window, 'innerWidth', 'get');
    async function size(width: number) {
        viewport.mockReturnValue(width);
        window.dispatchEvent(new Event('resize'));
        await flushPromises();
    }
    await size(1440);
    await page.get('[aria-label="3D view"]').trigger('click');
    await vi.dynamicImportSettled();
    const grip = page.get<HTMLElement>('[role=separator]');
    grip.element.setPointerCapture = vi.fn();
    const pointer = (type: string, x: number, id = 1) =>
        grip.trigger('pointer' + type, { pointerId: id, clientX: x, button: 0, pointerType: 'touch' });
    const now = () => page.get('[role=separator]').attributes('aria-valuenow');
    await pointer('down', 1122);
    await pointer('move', 1000, 2);
    expect(now()).toBe('312');
    await pointer('move', 1022);
    expect(now()).toBe('412');
    await size(1400);
    expect(now()).toBe('372');
    await pointer('cancel', 1022);
    expect(read_width()).toBeNull();
    expect(now()).toBe('312');
    await pointer('down', 1082);
    await pointer('move', 982);
    await grip.trigger('lostpointercapture', { pointerId: 1 });
    expect(now()).toBe('312');
    await pointer('down', 1082);
    await pointer('move', 982);
    await pointer('up', 982);
    expect(read_width()).toBe(412);
    await size(1000);
    expect(now()).toBe('288');
    grip.element.focus();
    await pointer('down', 706);
    await size(390);
    expect(page.find('[role=separator]').exists()).toBe(false);
    expect(document.activeElement).toBe(page.get('.map-scene').element);
    await size(1440);
    expect(now()).toBe('412');
    await page.get('[role=separator]').trigger('dblclick');
    expect(read_width()).toBeNull();
    expect(now()).toBe('312');
});

test('denied storage still allows resizing and reopening the column at its chosen width', async () => {
    visit(first);
    const page = mount(ProjectMapPage, { props: { load }, slots: { split: 'Evidence' } });
    await flushPromises();
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Blocked'); });
    const toggle = page.get('[aria-label="3D view"]');
    await toggle.trigger('click');
    await vi.dynamicImportSettled();
    await page.get('[role=separator]').trigger('keydown', { key: 'Home' });
    expect(read_width()).toBeNull();
    await toggle.trigger('click');
    await toggle.trigger('click');
    await flushPromises();
    expect(page.get('[role=separator]').attributes('aria-valuenow')).toBe('240');
    await page.get('.map-scene').trigger('keydown', { key: 'Escape' });
    expect(toggle.attributes('aria-pressed')).toBe('false');
});

test('discard labels, records and slot content on offline, denied, removed or mismatched reads', async () => {
    visit(first);
    const read = vi.fn(load);
    const page = mount(ProjectMapPage, { props: { load: read }, slots: { split: 'Scene', main: 'Result', detail: 'Proof' } });
    await flushPromises();
    await page.get('[aria-label="3D view"]').trigger('click');
    await vi.dynamicImportSettled();
    expect(page.text()).toContain('Scene');
    expect(page.text()).toContain('Proof');
    window.dispatchEvent(new Event('offline'));
    await flushPromises();
    expect(page.text()).toContain('Bridge offline');
    for (const word of [projects[0].label, 'Scene', 'Proof', records[0].title]) expect(page.text()).not.toContain(word);
    read.mockRejectedValueOnce(new gate.LocalAccessBlocked('denied'));
    await page.get('.map-notice button').trigger('click');
    await flushPromises();
    expect(page.text()).toContain('Local access denied');
    read.mockResolvedValueOnce(await load(second));
    await page.get('.map-notice button').trigger('click');
    await flushPromises();
    expect(page.text()).toContain('Selection unavailable');
    expect(page.text()).not.toContain(projects[0].label);
    read.mockResolvedValueOnce({ ...(await load(first)), projects: [] });
    await page.get('.map-notice button').trigger('click');
    await flushPromises();
    expect(page.text()).not.toContain(records[0].title);
    expect(page.text()).toContain('Selection unavailable');
});

test('hiding the page clears the project and returning checks access again', async () => {
    visit(first);
    const read = vi.fn(load);
    const page = mount(ProjectMapPage, { props: { load: read } });
    await flushPromises();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.text()).not.toContain(projects[0].label);
    expect(read).toHaveBeenCalledTimes(1);
    hidden.mockReturnValue(false);
    read.mockResolvedValueOnce({ ...(await load(first)), record: null });
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.text()).toContain('Selection unavailable');
    expect(read).toHaveBeenCalledTimes(2);
});

test('a pending selection keeps the picker and index mounted, then drops both on a wrong reply', async () => {
    visit(first);
    const read = vi.fn(load);
    const page = mount(ProjectMapPage, { attachTo: document.body, props: { load: read } });
    await flushPromises();
    const picker = page.get('select').element;
    const list = page.get('#map-runs').element;
    const row = page.findAll('.map-run')[1];
    const finish = delay_read(read);
    (row.element as HTMLButtonElement).focus();
    list.scrollTop = 37;
    await row.trigger('click');
    expect(page.get('select').element).toBe(picker);
    expect(page.get('#map-runs').element).toBe(list);
    expect(page.get('[aria-label=Selection]').text()).toBe('Loading selection…');
    expect(page.get('[aria-label=Details]').text()).toBe('Loading details…');
    expect(document.activeElement).toBe(row.element);
    await row.trigger('keydown', { key: 'ArrowDown' });
    finish();
    await flushPromises();
    expect(page.get('h2').text()).toBe(records[1].title);
    expect(page.get('select').element).toBe(picker);
    expect(page.get('#map-runs').element).toBe(list);
    expect(list.scrollTop).toBe(37);
    expect(document.activeElement).toBe(page.findAll('.map-run')[2].element);
    read.mockResolvedValueOnce(await load(second));
    await page.findAll('.map-run')[2].trigger('click');
    await flushPromises();
    expect(page.text()).toContain('Selection unavailable');
    expect(page.find('select').exists()).toBe(false);
    expect(page.find('#map-runs').exists()).toBe(false);
    expect(page.text()).not.toContain(records[1].title);
});

test('return and Retry restore the same project’s scroll, independent row focus and fold without retaining content', async () => {
    visit(first);
    const read = vi.fn(load);
    const page = mount(ProjectMapPage, { attachTo: document.body, props: { load: read } });
    await flushPromises();
    const hidden = vi.spyOn(document, 'hidden', 'get');
    async function visibility(value: boolean) {
        hidden.mockReturnValue(value);
        document.dispatchEvent(new Event('visibilitychange'));
        await flushPromises();
    }
    await page.findAll('.map-run')[0].trigger('keydown', { key: 'End' });
    page.get('#map-runs').element.scrollTop = 91;
    await visibility(true);
    expect(page.text()).not.toContain(projects[0].label);
    expect(page.text()).not.toContain(records[0].title);
    await visibility(false);
    expect(page.get('#map-runs').element.scrollTop).toBe(91);
    expect(document.activeElement).toBe(page.findAll('.map-run').at(-1)!.element);
    expect(page.get('h2').text()).toBe(records[0].title);
    const fold = page.get('[aria-expanded]');
    (fold.element as HTMLButtonElement).focus();
    await fold.trigger('keydown', { key: 'ArrowLeft' });
    await visibility(true);
    read.mockRejectedValueOnce(new Error('offline'));
    await visibility(false);
    expect(page.text()).toContain('Bridge offline');
    expect(page.text()).not.toContain(projects[0].label);
    await page.get('.map-notice button').trigger('click');
    await flushPromises();
    expect(page.get('[aria-expanded]').attributes('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(page.get('[aria-expanded]').element);
    await page.get('[aria-expanded]').trigger('keydown', { key: 'ArrowRight' });
    await flushPromises();
    expect(page.get('#map-runs').element.scrollTop).toBe(91);
    expect(page.get('.map-run[tabindex="0"]').element).toBe(page.findAll('.map-run').at(-1)!.element);
    await page.get('select').setValue(projects[1].id);
    await flushPromises();
    expect(page.get('#map-runs').element.scrollTop).toBe(0);
});

const sample = replies('select')
    .map((reply) => map_select_reply_schema.parse(reply))
    .find(({ records }) => records.some((item) => item.kind === 'result' && item.proof.kind === 'report'))!;
const report = sample.records.find((item) => item.kind === 'result' && item.proof.kind === 'report')!;
const merge = sample.records.find((item) => item.kind === 'result' && item.proof.kind === 'merge')!;
const hostile = '<img src=x onerror=alert(1)> [open](javascript:alert(2))';

test('a complete report card keeps its words inert and distinguishes no next decision from an unknown one', async () => {
    if (report.kind !== 'result') throw new Error('Missing report');
    const next = { decision: 'Try a larger sail?', changes: 'Choose a hull', unless: 'The deck leaks' };
    const card = { standing: 'provisional' as const, how: hostile, next };
    const record = { ...report, card, limits: 'Only in calm water' };
    const view = mount(ResultCard, { props: { record, page: sample, checked: new Map() } });
    for (const text of [hostile, record.limits, ...Object.values(next), card.standing]) expect(view.text()).toContain(text);
    expect(view.find('img, a').exists()).toBe(false);
    expect(view.get('.citation button').text()).toBe('Open report');
    expect(view.text()).not.toMatch(/Not recorded on this card|Unknown ·|result is in the saved report/);
    await view.setProps({ record: { ...record, card: { ...card, standing: 'settled', next: null } } });
    expect(view.text()).toContain('Nothing left to decide');
    expect(view.text()).not.toContain(next.decision);
    await view.setProps({ record: { ...record, card: null } });
    expect(view.text()).toContain('Not recorded on this card · method, next question');
    expect(view.text()).not.toContain('Nothing left to decide');
});

const secret = 'x'.repeat(32);
const switches = ['project_map', 'shared_memory', 'adversarial_review', 'lead_lessons'];

async function open_card(
    record: typeof report,
    tried = () => Promise.resolve(new Response(null, { status: 501 })),
    enabled = switches,
    known_at: number | null = null,
    reading = false
) {
    HTMLDialogElement.prototype.showModal = vi.fn();
    const selection = { project, ref: record.id, known_at };
    visit({ ...selection, reading });
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
        if (String(url).endsWith('/features')) return Response.json({ features: enabled.map((key) => ({ key, on: true })) });
        if (String(url).endsWith('/decision-secret')) return Response.json({ secret });
        const body = JSON.parse(String(init?.body));
        if (body.op === 'tried') return tried();
        if (body.op === 'projects') return Response.json({ projects });
        if (body.op === 'runs') return Response.json({ project: projects.find((p) => p.id === body.project), runs: [], next_before: null });
        const page = { ...sample, selection: { ...selection, ref: body.ref }, next_before: null };
        if (body.op === 'select') return Response.json(page);
        if (body.op === 'tree') {
            const branches = sample.records.filter((r) => r.kind !== 'result').map((r) => {
                const settled = r.kind === 'decision' && r.state === 'answered';
                return { id: r.id, status: settled ? 'settled' : 'unknown', grounds: settled ? [r.id] : [] };
            });
            return Response.json({ page, branches });
        }
        const source = sample.sources.find((item) => item.id === body.source)!;
        const missing = source.locator.kind === 'plan_step';
        return Response.json({
            project: sample.project,
            source: missing ? { ...source, coverage: { state: 'missing', reason: 'removed' } } : source,
            excerpt: missing ? null : { text: hostile, cut: true },
        });
    });
    const page = mount(ProjectMapPage, { attachTo: document.body, slots: { 'source-actions': 'Source actions' } });
    await flushPromises();
    await vi.dynamicImportSettled();
    return page;
}

test.each([report, merge])('a comparison keeps only the assigned result $title and its own report', async (record) => {
    const page = await open_card(record, undefined, switches, null, true);
    expect(page.text()).toContain(record.title);
    expect(page.text()).not.toMatch(/Conflict|Related records|Trace result|Source actions|IDEAS|Indexed runs|Sources|Plan context/i);
    expect(page.find('a, .map-run, .related, .idea-actions').exists()).toBe(false);
    for (const other of sample.records) {
        if (other.id === record.id) continue;
        expect(page.text()).not.toContain(other.title);
        if (other.kind === 'result' && other.outcome) expect(page.text()).not.toContain(other.outcome);
        if (other.kind === 'decision' && other.answer) expect(page.text()).not.toContain(other.answer);
    }
    if (record === report) {
        await page.get('article button').trigger('click');
        await vi.dynamicImportSettled();
        await flushPromises();
        expect(page.get('dialog pre').text()).toBe(hostile);
        expect(page.find('.idea-actions').exists()).toBe(false);
        expect(page.text()).not.toContain('Source actions');
        await page.get('dialog button').trigger('click');
        await vi.waitFor(() => expect(page.find('dialog').exists()).toBe(false));
    }
    await page.get('aside button').trigger('click');
    await flushPromises();
    expect(location.hash).toBe(map_hash({ project, ref: record.id, known_at: null }));
    expect(page.text()).toContain('Related records');
    expect(page.text()).toContain('Trace result');
    page.unmount();
});

test('a report has limits, a conflicting claim and inert selectable proof, and Back restores the exact citation', async () => {
    const page = await open_card(report);
    const card = page.get('article');
    for (const text of ['Saved report', 'Outcome', 'Weakest point', 'Conflict', 'Stale', 'Not recorded on this card · method, next question'])
        expect(card.text()).toContain(text);
    expect(card.text()).not.toMatch(/Unknown ·|Next decision|How/);
    const opener = card.get('.citation button');
    expect(opener.text()).toBe('Open report');
    (opener.element as HTMLElement).focus();
    await opener.trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    const drawer = page.get('dialog');
    expect(drawer.get('pre').text()).toBe(hostile);
    expect(drawer.find('img, a').exists()).toBe(false);
    expect(drawer.text()).toContain('truncated');
    expect(drawer.text()).toContain('Source actions');
    await drawer.get('button').trigger('click');
    await vi.waitFor(() => expect(page.find('dialog').exists()).toBe(false));
    expect(document.activeElement).toBe(opener.element);
});

test('a verified change links to the matching head, a missing plan stays missing and project switch removes the drawer', async () => {
    const page = await open_card(merge);
    expect(page.text()).toContain('Verified merge');
    expect(page.text()).toContain('effect was not recorded');
    const citations = page.findAll('.citation button');
    await citations[0].trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('dialog a').attributes('rel')).toBe('noopener noreferrer');
    expect(page.get('dialog a').attributes('href')).toBe(merge.kind === 'result' && merge.proof.kind === 'merge' && merge.proof.pr);
    await page.get('dialog').trigger('cancel');
    await vi.waitFor(() => expect(page.find('dialog').exists()).toBe(false));
    await citations[1].trigger('click');
    await flushPromises();
    expect(page.get('dialog').text()).toContain('missing · removed');
    expect(page.find('dialog a').exists()).toBe(false);
    await page.get('select').setValue(projects[1].id);
    expect(page.find('dialog').exists()).toBe(false);
    await flushPromises();
    expect(page.text()).toContain('No runs indexed');
    expect(page.text()).not.toContain(merge.title);
    expect(page.text()).not.toContain(hostile);
});

test('the picker only asks for operator settings on demand, and a stale switch requires a new read', async () => {
    const repository = 'paper-01234567';
    const item = { ...projects[0], kind: 'project', enabled: true, rev: 7, repository, standing: null, enrolled_at: 1 };
    const served = { projects: [item], repositories: [{ key: repository, label: item.label }] };
    const fetches = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValueOnce(Response.json({ projects }))
        .mockResolvedValueOnce(Response.json({ secret: 'x'.repeat(32) }))
        .mockResolvedValueOnce(Response.json(served))
        .mockResolvedValueOnce(
            Response.json({ ok: false, code: 'stale_rev', current: { ...item, rev: 8 }, error: hostile }, { status: 409 })
        );
    const page = mount(ProjectMapPage);
    await flushPromises();
    expect(fetches).toHaveBeenCalledTimes(1);
    await page.get('.map-notice button').trigger('click');
    await flushPromises();
    await vi.dynamicImportSettled();
    expect(page.get('.setting').text()).toContain(repository);
    await page.get('.setting button').trigger('click');
    await flushPromises();
    expect(JSON.parse(String(fetches.mock.calls[3][1]?.body))).toEqual({
        op: 'configure',
        project,
        if_rev: 7,
        label: null,
        enabled: false,
    });
    expect(page.text()).toContain('Project settings changed');
    expect(page.text()).not.toContain(repository);
    expect(page.text()).not.toContain(hostile);
    expect(fetches).toHaveBeenCalledTimes(4);
});

test('source failures keep the same card and index in place and Retry only reads the citation', async () => {
    const page = await open_card(report);
    const card = page.get('article');
    const text = card.text();
    const index = page.get('#map-runs').element;
    index.scrollTop = 42;
    const opener = card.get('.citation button');
    const fetches = vi
        .mocked(globalThis.fetch)
        .mockClear()
        .mockResolvedValueOnce(Response.json({ ok: false, code: 'unknown_ref', error: hostile }, { status: 422 }))
        .mockResolvedValueOnce(Response.json({ error: hostile }, { status: 500 }))
        .mockRejectedValueOnce(new DOMException(hostile, 'TimeoutError'));
    await opener.trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    for (const message of ['could not be found', 'could not show this source', 'timed out']) {
        const drawer = page.get('dialog');
        expect(drawer.get('[role=alert]').text()).toContain(message);
        expect(drawer.text()).not.toContain(hostile);
        expect(page.get('article').element).toBe(card.element);
        expect(card.text()).toBe(text);
        expect(page.get('#map-runs').element).toBe(index);
        expect(index.scrollTop).toBe(42);
        await drawer.get('[role=alert] + button').trigger('click');
        await flushPromises();
    }
    expect(page.get('dialog pre').text()).toBe(hostile);
    expect(page.find('[role=alert]').exists()).toBe(false);
    const requests = fetches.mock.calls.map(([, init]) => JSON.parse(String(init?.body)));
    expect(requests).toEqual(Array(4).fill({ op: 'source', project, source: report.evidence[0] }));
    await page.get('dialog > button').trigger('click');
    await vi.waitFor(() => expect(document.activeElement).toBe(opener.element));
});

test.each([
    ['off', 503, 'Project map is unavailable'],
    ['unsupported', 501, 'Project map is unavailable'],
    ['unknown_project', 422, 'Selection unavailable'],
    ['unplaced', 409, 'Repository unavailable'],
    ['no_session', 403, 'Request refused'],
    ['denied', 0, 'Local access denied'],
] as const)('source access lost (%s) clears the entire project even on Retry', async (code, status, message) => {
    const page = await open_card(report);
    const fetches = vi.mocked(globalThis.fetch).mockRejectedValueOnce(new TypeError(hostile));
    if (code === 'denied') fetches.mockRejectedValueOnce(new gate.LocalAccessBlocked('denied'));
    else
        fetches.mockResolvedValueOnce(
            Response.json({ ok: false, code, error: hostile, ...(code === 'unplaced' && { reason: 'moved' }) }, { status })
        );
    await page.get('.citation button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('dialog [role=alert]').text()).toContain('Could not reach');
    await page.get('dialog [role=alert] + button').trigger('click');
    await flushPromises();
    expect(page.text()).toContain(message);
    expect(page.find('dialog, article, select, #map-runs').exists()).toBe(false);
    for (const word of [report.title, projects[0].label, hostile]) expect(page.text()).not.toContain(word);
});

function map_posts() {
    return vi.mocked(fetch).mock.calls.flatMap(([, init]) => init?.body ? [JSON.parse(String(init.body)) as { op: string }] : []);
}

test('the path keeps the card revision, distinguishes incomplete coverage and restores focus through both Back actions', async () => {
    const page = await open_card(report);
    const selection = { project, ref: report.id, known_at: null };
    const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(map_posts().slice(-2)).toEqual(['tree', 'tried'].map((op) => ({ op, ...selection, rev: sample.rev })));
    const path = page.get('.trace');
    const [own, beyond] = path.findAll('.coverage').map((strip) => strip.text());
    for (const words of ['report · 1 covered, 1 missing removed', 'merge · covered', 'file · revision changed']) expect(own).toContain(words);
    expect(beyond).toContain('not read in full');
    expect(beyond).toContain('decision · partial · older unread');
    expect(path.get('.selected').text()).toContain(report.title);
    expect(path.get('.lane-3').text()).toContain('Status unknown');
    const rows = path.findAll('.event');
    expect(document.activeElement).toBe(rows[0].element);
    await rows[0].trigger('keydown', { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[1].element);
    await rows[1].trigger('keydown', { key: 'ArrowRight' });
    expect(path.get('.details').text()).toContain('There is one machine.');
    await rows[1].trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('dialog pre').text()).toBe(hostile);
    await page.get('dialog').trigger('cancel');
    await vi.waitFor(() => expect(page.find('dialog').exists()).toBe(false));
    await vi.waitFor(() => expect(document.activeElement).toBe(rows[1].element));
    expect(path.find('.details').exists()).toBe(true);
    await rows[1].trigger('keydown', { key: 'Escape' });
    expect(path.find('.details').exists()).toBe(false);
    await rows[1].trigger('keydown', { key: 'Escape' });
    await vi.waitFor(() => expect(page.find('article').exists()).toBe(true));
    expect(scroll).toHaveBeenCalledWith(0, 0);
    expect(document.activeElement).toBe(page.get('[aria-label=Selection] > button').element);
    expect(location.hash).toBe(map_hash(selection));
});

/** The path of `anchor` alone, as the bridge answers a pinned read: it never says what a source is at now. */
async function open_path(anchor: typeof report, change: { sources: SourceRef[]; records?: MapRecord[]; known_at?: number; tried?: () => Promise<Response> }) {
    const { sources, records = [anchor], known_at = null } = change;
    const page = await open_card(anchor, change.tried);
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    const whole = { ...sample, records, sources, edges: [], absent: [], next_before: null };
    const cited = new Set(records.flatMap((r) => [...r.evidence, ...(r.kind === 'idea' && r.origin ? [r.origin] : [])]));
    const absent = [...cited].filter((id) => !sources.some((s) => s.id === id)).map((id) => ({ id, state: 'elsewhere', reason: null }));
    vi.mocked(globalThis.fetch).mockImplementation(async (url, init) => {
        if (!init?.body) return answer(url, init);
        const body = JSON.parse(String(init.body));
        const selection = { project, ref: body.ref, known_at: body.known_at };
        if (body.op === 'select') {
            const then = known_at === null ? sources : sources.map((s) => ({ ...s, latest: null }));
            return Response.json({ ...whole, selection, absent, sources: then });
        }
        if (body.op === 'source') return Response.json({ project: sample.project, source: sources.find((s) => s.id === body.source), excerpt: null });
        if (body.op !== 'tree') return answer(url, init);
        const branches = records.flatMap((r) => (r.kind === 'idea' ? [{ id: r.id, status: r.state === 'open' ? 'unknown' : r.state, grounds: [] }] : []));
        return Response.json({ page: { ...whole, selection, absent, sources: sources.map((s) => ({ ...s, latest: null })) }, branches });
    });
    visit({ project, ref: anchor.id, known_at });
    await flushPromises();
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    return page;
}

const of_kind = (kind: string, step = 'S1') => sample.sources.find(({ locator }) => locator.kind === kind && (!('step' in locator) || locator.step === step))!;
const proof = { ...of_kind('report'), latest: of_kind('report').revision };
const other_bytes = 'sha256:' + '9'.repeat(64);

test('a result with no recorded fields points straight to its own report and keeps other citations', async () => {
    if (report.kind !== 'result') throw new Error('Missing report');
    const record = { ...report, evidence: [...report.evidence].reverse(), outcome: null, limits: null };
    const view = mount(ResultCard, { props: { record, page: sample, checked: new Map() } });
    expect(view.text()).toContain('The result is in the saved report.');
    expect(view.text()).not.toMatch(/Unknown ·|Not recorded on this card/);
    const buttons = view.findAll('.citation button');
    expect(buttons.map((button) => button.text())).toEqual(['Open report', 'file · src/queue.ts']);
    await buttons[0].trigger('click');
    expect(view.emitted('inspect')![0][0]).toEqual(proof);
    await view.setProps({ record: { ...record, outcome: 'Faster.' } });
    expect(view.text()).toContain('Faster.');
    expect(view.text()).toContain('Not recorded on this card · method, limits, next question');
});

test('a missing or unreadable report has no opener, even when the drawer discovers the loss', async () => {
    if (report.kind !== 'result') throw new Error('Missing report');
    const record = { ...report, evidence: [proof.id], outcome: null, limits: null };
    const gone: SourceRef = { ...proof, latest: null, coverage: { state: 'missing', reason: 'removed' } };
    const page = { ...sample, edges: [], sources: [gone] };
    const view = mount(ResultCard, { props: { record, page, checked: new Map() } });
    function unavailable() {
        expect(view.text()).toContain('The saved report is unavailable.');
        expect(view.find('button').exists()).toBe(false);
        expect(view.text()).not.toMatch(/Unknown ·|result is in the saved report/);
    }
    unavailable();
    await view.setProps({ record: { ...record, proof: { kind: 'claim', pr: null }, limits: 'The saved report is no longer there.' } });
    unavailable();
    expect(view.text()).toContain('Unverified claim');
    await view.setProps({ record, page: { ...page, sources: [{ ...gone, revision: null }] } });
    unavailable();
    await view.setProps({ record, page: { ...page, sources: [] } });
    unavailable();
    await view.setProps({ page: { ...page, sources: [proof] } });
    expect(view.get('button').text()).toBe('Open report');
    const unreadable: SourceRef = { ...gone, coverage: { state: 'unavailable', reason: 'unreadable' } };
    await view.setProps({ checked: new Map([[proof.id, unreadable]]) });
    unavailable();
});

test('the path says of its own proof what the card says, whatever the rest of the run has', async () => {
    const head = sample.sources.find(({ locator }) => locator.kind === 'merge')!;
    for (const [anchor, source, strip, line] of [
        [report, proof, 'report · covered', 'Check source'],
        [report, { ...proof, latest: other_bytes }, 'report · revision changed', 'Stale · revision changed'],
        [report, { ...proof, latest: null, coverage: { state: 'missing', reason: 'removed' } }, 'report · missing removed', 'missing · removed'],
        [merge, { ...head, latest: '9'.repeat(40) }, 'merge · revision changed', 'Stale · revision changed'],
        [merge, { ...head, revision: null, latest: null, coverage: { state: 'missing', reason: 'none_recorded' } }, 'merge · missing none recorded', 'missing · none recorded'],
    ] as const) {
        const page = await open_path(anchor, { sources: [source as SourceRef] });
        expect(page.get('.trace .coverage').text()).toBe('Sources on this path' + strip);
        await page.get('.trace .fold').trigger('click');
        expect(page.get('.trace .details').text()).toContain(line);
        page.unmount();
    }
});

test('a check made now says nothing of a view of the past, on the path or on its card', async () => {
    const page = await open_path(report, { sources: [{ ...proof, latest: other_bytes }], known_at: 1001000 });
    const strip = () => page.get('.trace .coverage').text();
    expect(strip()).toContain('report · revision unconfirmed');
    await page.get('.trace .event').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('dialog').text()).toContain('Stale · revision changed');
    await page.get('dialog').trigger('cancel');
    await vi.waitFor(() => expect(page.find('dialog').exists()).toBe(false));
    expect(strip()).toContain('report · revision unconfirmed');
    await page.get('.trace .fold').trigger('click');
    expect(page.get('.trace .details').text()).not.toContain('Stale');
    await page.get('header button').trigger('click');
    await vi.waitFor(() => expect(page.get('article').text()).toContain('Revision unconfirmed'));
    expect(page.get('article').text()).not.toContain('Stale');
});

test('a draft and a step the lead gave up are not the operator’s question or decision', async () => {
    const step = { ...of_kind('step', 'S2'), title: 'Fold a year at once', abandoned: { at: 1000020, reason: hostile } };
    const idea = sample.records.find((r) => r.kind === 'idea')!;
    const origin = report.evidence[0];
    const mine = { ...idea, id: 'idea-0000000000a1', rev: 2, title: 'Fold at night?', state: 'open' as const, actor: { kind: 'operator' as const }, reason: null, evidence: [origin], origin };
    const draft = { ...mine, id: 'idea-0000000000a2', rev: 1, title: 'Fold by machine?', state: 'proposed' as const, actor: report.actor };
    const page = await open_path(report, { sources: [proof, step], records: [report, mine, draft] as MapRecord[] });
    const event = (title: string) => page.findAll('.event').find((item) => item.text().includes(title))!.get('strong').text();
    expect(event('Fold at night?')).toBe('idea · Status unknown');
    expect(event('Fold by machine?')).toBe('idea · Draft');
    expect(page.get('.trace .coverage').text()).not.toContain('step');
    const aside = page.get('[aria-label="Set aside by the lead"]');
    for (const words of [step.title, 'Reason · ' + hostile, 'no recorded link', "not recorded as the operator's decision"]) expect(aside.text()).toContain(words);
    expect(aside.find('img, a').exists()).toBe(false);
    await page.get('.jump').trigger('click');
    expect(document.activeElement).toBe(aside.element);
    await aside.get('button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('dialog').text()).toContain('Set aside by the lead');
    expect(page.get('dialog').text()).toContain(hostile);
    await page.get('dialog').trigger('cancel');
    await vi.waitFor(() => expect(page.find('dialog').exists()).toBe(false));
    await page.get('header button').trigger('click');
    await vi.waitFor(() => expect(page.findAll('.related')).toHaveLength(2));
    const related = page.findAll('.related').map((item) => item.text());
    expect(related).toEqual(expect.arrayContaining(['idea · open · Fold at night? · Run R0402-0a1b', 'idea · Draft · Fold by machine? · Run R0402-0a1b']));
});

test('a run has its own title, and says where it opens', async () => {
    visit(first);
    const named = async (selection: MapAddress) => {
        const view = await load(selection);
        return { ...view, runs: view.runs.map((row) => ({ ...row, title: 'The paper boat run' })) };
    };
    const page = mount(ProjectMapPage, { props: { load: named } });
    await flushPromises();
    const row = page.get('.map-run');
    expect(row.get('strong').text()).toMatch(/^The paper boat run/);
    expect(row.get('small').text()).toBe('Opens · ' + records[0].title);
});

test('a different time or revision cannot replace a card with an unrelated path', async () => {
    const page = await open_card(report);
    const fetches = vi.mocked(globalThis.fetch);
    const answer = fetches.getMockImplementation()!;
    fetches.mockImplementation((url, init) => init?.body ? Promise.resolve(Response.json(replies('tree')[0])) : answer(url, init));
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.text()).toContain('Cannot read the map');
    expect(map_posts().some(({ op }) => op === 'tried')).toBe(false);
    expect(page.find('.trace, article, #map-runs').exists()).toBe(false);
});

test('a window returning to another result shows its card and drops the previous path', async () => {
    const page = await open_card(report);
    const hidden = vi.spyOn(document, 'hidden', 'get');
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('.trace .selected').text()).toContain(report.title);
    hidden.mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    const fetches = vi.mocked(globalThis.fetch).mockClear();
    history.replaceState(history.state, '', map_hash({ project, ref: merge.id, known_at: null }));
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.get('article h2').text()).toBe(merge.title);
    expect(page.find('.trace').exists()).toBe(false);
    expect(history.state?.trace).toBeUndefined();
    expect(fetches.mock.calls.map(([, init]) => JSON.parse(String(init?.body)).op)).toEqual(['projects', 'runs', 'select']);
});

test('a run opened from the rack over an open path shows its own card, and each Back goes one step', async () => {
    const run = 'R0101-abcd';
    const old_page = await open_card(report);
    vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    await old_page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(old_page.get('.trace .selected').text()).toContain(report.title);
    // The launch loads the named window again at an address with no hash: a new entry, a new page and the one-use hint.
    vi.stubGlobal('open', vi.fn(() => ({ sessionStorage, location, focus: vi.fn() })));
    expect(open_project_map(new MouseEvent('click'), run)).toBe(true);
    old_page.unmount();
    history.pushState(null, '', '/map.html');
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    const record = { id: merge.id, project, title: merge.title };
    const row = { source: merge.evidence[0], run, title: merge.title, started_at: 1, ended_at: null, read: true, record };
    const fetches = vi.mocked(globalThis.fetch).mockClear().mockImplementation(async (url, init) => {
        if (!init?.body) return answer(url, init);
        const { op } = JSON.parse(String(init.body));
        if (op === 'projects') return Response.json({ projects: projects.slice(0, 1) });
        return op === 'runs' ? Response.json({ project: projects[0], runs: [row], next_before: null }) : answer(url, init);
    });
    const page = mount(ProjectMapPage, { attachTo: document.body });
    await flushPromises();
    await vi.dynamicImportSettled();
    expect(page.get('article h2').text()).toBe(merge.title);
    expect(page.find('.trace, header button').exists()).toBe(false);
    expect(location.hash).toBe(map_hash({ project, ref: merge.id, known_at: null }));
    expect(fetches.mock.calls.map(([, init]) => JSON.parse(String(init?.body)).op)).toEqual(['projects', 'runs', 'select']);
    await page.get('[aria-label=Selection] > button').trigger('click');
    await flushPromises();
    expect(page.get('.trace .selected').text()).toContain(merge.title);
    expect(page.get('header button').text()).toBe('← Back to result');
    await page.get('header button').trigger('click');
    await vi.waitFor(() => expect(page.get('article h2').text()).toBe(merge.title));
    expect(page.find('.trace').exists()).toBe(false);
    expect(document.activeElement).toBe(page.get('[aria-label=Selection] > button').element);
    // The path has its own entry. Recheck it before showing it, then Back once more for its card.
    history.back();
    await vi.waitFor(() => expect(page.get('.trace .selected').text()).toContain(report.title));
    history.back();
    await vi.waitFor(() => expect(page.get('article h2').text()).toBe(report.title));
    expect(page.find('.trace').exists()).toBe(false);
    page.unmount();
});

test.each([false, true])('return restores a checked path and one Back reaches the card (drawer open %s)', async (drawer) => {
    const page = await open_card(report);
    vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    const hidden = vi.spyOn(document, 'hidden', 'get');
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    const rows = page.findAll('.event');
    await rows[0].trigger('keydown', { key: 'ArrowRight' });
    await rows[0].trigger('keydown', { key: 'ArrowDown' });
    await rows[1].trigger('keydown', { key: 'ArrowDown' });
    expect(rows[2].text()).toContain(merge.title);
    if (drawer) {
        await rows[2].trigger('click');
        await vi.dynamicImportSettled();
        await flushPromises();
        expect(page.get('dialog a').text()).toContain('Open pull request');
    }
    const fetches = vi.mocked(globalThis.fetch).mockClear();
    hidden.mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(fetches).not.toHaveBeenCalled();
    expect(page.find('dialog, .trace, article, #map-runs').exists()).toBe(false);
    for (const word of [report.title, merge.title, hostile]) expect(page.text()).not.toContain(word);
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => {
        expect(page.get('.trace .details').text()).toContain(report.reason);
        expect(history.state).toMatchObject({ trace: true });
        expect(history.state.proof).toBeUndefined();
        expect(document.activeElement).toBe(page.findAll('.event')[2].element);
    });
    expect(map_posts().map(({ op }) => op)).toEqual(['projects', 'runs', 'select', 'tree', 'tried']);
    expect(page.find('dialog').exists()).toBe(false);
    await page.get('header button').trigger('click');
    await vi.waitFor(() => expect(page.get('article').text()).toContain(report.title));
    expect(document.activeElement).toBe(page.get('[aria-label=Selection] > button').element);
});

test('losing project access on return discards the trace and never reads it again on Retry', async () => {
    const page = await open_card(report);
    const hidden = vi.spyOn(document, 'hidden', 'get');
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('.trace').text()).toContain(merge.title);
    hidden.mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    const fetches = vi.mocked(globalThis.fetch).mockClear().mockResolvedValueOnce(Response.json({ projects: [] }));
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.text()).toContain('Selection unavailable');
    expect(page.text()).not.toContain(merge.title);
    expect(history.state?.trace).toBeUndefined();
    await page.get('.map-notice button').trigger('click');
    await flushPromises();
    expect(page.get('article').text()).toContain(report.title);
    expect(fetches.mock.calls.map(([, init]) => JSON.parse(String(init?.body)).op)).toEqual(['projects', 'projects', 'runs', 'select']);
});

const present = map_tried_reply_schema.parse(tried_fixture.exchange[0].reply);
const [lesson, review, finding] = present.rows;
const tried_reply = {
    ...present,
    cut: true,
    rows: [
        { ...lesson, about: of_kind('run').id },
        { ...review, about: of_kind('step', 'S2').id },
        { ...finding, reason: hostile },
    ],
};

async function trace_with(tried: () => Promise<Response>, enabled = switches, known_at: number | null = null) {
    const page = await open_card(report, tried, enabled, known_at);
    expect(map_posts().some(({ op }) => op === 'tried')).toBe(false);
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    const posts = vi.mocked(fetch).mock.calls.flatMap(([, init]) => init?.body ? [init] : []);
    const path = posts.find((init) => JSON.parse(String(init.body)).op === 'tree')!;
    const read = posts.at(-1)!;
    expect(JSON.parse(String(read.body))).toEqual({ op: 'tried', project, ref: report.id, known_at, rev: sample.rev });
    expect(new Headers(read.headers).get(DECISION_SECRET_HEADER)).toBe(secret);
    expect(new Headers(path.headers).has(DECISION_SECRET_HEADER)).toBe(false);
    return page;
}

test('late evidence belongs to its own source, leaving the tree, labels, counts and focus intact', async () => {
    let finish!: (reply: Response) => void;
    const page = await trace_with(() => new Promise((resolve) => { finish = resolve; }));
    const path = page.get('.trace');
    const labels = () => path.findAll('.guide, .lanes, .event, .coverage:not([aria-label])').map((item) => item.text());
    const before = labels();
    const [first, , changed] = path.findAll('.event');
    await first.trigger('keydown', { key: 'ArrowRight' });
    await changed.trigger('keydown', { key: 'ArrowRight' });
    const places = () => JSON.stringify([location.href, history.state, sessionStorage, localStorage]);
    const address = places();
    const requests = map_posts();
    expect(path.find('.tried-row').exists()).toBe(false);
    finish(Response.json(tried_reply));
    await flushPromises();
    expect(labels()).toEqual(before);
    expect(document.activeElement).toBe(first.element);
    expect(places()).toBe(address);
    expect(map_posts()).toEqual(requests);
    expect(path.get('[aria-label="What was tried"]').text()).toContain('Only the newest entries');
    const [one, two] = path.findAll('.details');
    const held = one.get('.tried-row');
    expect(held.element.previousElementSibling?.textContent).toContain(of_kind('step').title);
    for (const word of ['finding · dismissed', 'Delivered revision', finding.what, hostile, finding.citations[0].text, finding.citations[0].link])
        expect(held.text()).toContain(word);
    expect(held.find('img, a').exists()).toBe(false);
    const stale = two.get('.tried-row');
    expect(stale.element.previousElementSibling?.textContent).toContain(of_kind('step', 'S2').title);
    for (const word of ['review · refuted', 'Earlier revision only', review.revision, review.what, review.reason, review.citations[0].label, review.citations[0].text])
        expect(stale.text()).toContain(word);
    const run = path.get('.aside');
    for (const word of [of_kind('run').title, 'lesson · hurt', 'Revision match unknown', lesson.what, lesson.reason, of_kind('step').title, 'Excerpt shortened'])
        expect(run.text()).toContain(word);
    expect(path.findAll('.tried-row')).toHaveLength(3);
});

test('a past path asks at that time and distinguishes no entries, unchecked and switched off', async () => {
    const known_at = sample.read_at;
    const then = map_tried_reply_schema.parse(tried_fixture.exchange[1].reply);
    const page = await trace_with(async () => Response.json({ ...then, selection: { ...then.selection, known_at } }), switches, known_at);
    const line = page.get('[aria-label="What was tried"]').text();
    for (const words of ['findings · none recorded', 'reviews · not checked', 'lessons · off']) expect(line).toContain(words);
    expect(page.find('.tried-row').exists()).toBe(false);
});

test.each([
    ['refused', tried_fixture.exchange[2].reply, 403],
    ['older bridge', null, 501],
    ['other revision', { ...tried_reply, rev: sample.rev + 1 }, 200],
    ['other time', { ...tried_reply, selection: { ...present.selection, known_at: sample.read_at } }, 200],
    ['unrelated source', present, 200],
    ['invalid reply', { ...tried_reply, extra: hostile }, 200],
] as const)('the path still works without operator evidence (%s)', async (_, body, status) => {
    const page = await trace_with(async () => Response.json(body, { status }));
    await page.get('.trace .event').trigger('keydown', { key: 'ArrowRight' });
    expect(page.get('.details').text()).toContain(report.reason);
    expect(page.text()).not.toContain('What was tried');
    expect(page.text()).not.toContain(hostile);
});

test('a switch discards the entire answer and hiding aborts its replacement before rechecking access', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    try {
        const enabled = [...switches];
        let finish!: (reply: Response) => void;
        const tried = vi.fn<() => Promise<Response>>()
            .mockResolvedValueOnce(Response.json(tried_reply))
            .mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }))
            .mockResolvedValue(new Response(null, { status: 501 }));
        const page = await trace_with(tried, enabled);
        await page.get('.event').trigger('keydown', { key: 'ArrowRight' });
        expect(page.text()).toContain(hostile);
        enabled.pop();
        await vi.advanceTimersByTimeAsync(FEATURE_SWITCH_POLL_MS);
        await vi.dynamicImportSettled();
        expect(tried).toHaveBeenCalledTimes(2);
        expect(page.text()).not.toContain(hostile);
        expect(page.find('.tried-row').exists()).toBe(false);
        const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
        document.dispatchEvent(new Event('visibilitychange'));
        await flushPromises();
        expect(page.find('.trace').exists()).toBe(false);
        hidden.mockReturnValue(false);
        document.dispatchEvent(new Event('visibilitychange'));
        await vi.dynamicImportSettled();
        await flushPromises();
        finish(Response.json(tried_reply));
        await flushPromises();
        expect(tried).toHaveBeenCalledTimes(3);
        expect(page.get('.trace .details').text()).toContain(report.reason);
        expect(page.text()).not.toContain(hostile);
        expect(page.find('.tried-row').exists()).toBe(false);
    } finally {
        vi.useRealTimers();
    }
});

test('closing local access clears displayed evidence while the path stays usable', async () => {
    const access = vi.spyOn(gate, 'on_local_access_change');
    const page = await trace_with(async () => Response.json(tried_reply));
    await page.get('.event').trigger('keydown', { key: 'ArrowRight' });
    expect(page.text()).toContain(hostile);
    access.mock.calls[0][0]('denied');
    await flushPromises();
    expect(page.text()).not.toContain(hostile);
    expect(page.find('.tried-row').exists()).toBe(false);
    expect(page.get('.details').text()).toContain(report.reason);
});

test('evidence about a step set aside stays beside that step even when no event cites it', async () => {
    const step = { ...of_kind('step', 'S2'), abandoned: { at: 1000020, reason: 'Too slow' } };
    const page = await open_path(report, {
        sources: [proof, step],
        tried: async () => Response.json({
            ...present,
            coverage: [
                { kind: 'finding', state: 'partial', reason: 'limit' },
                { kind: 'review', state: 'unavailable', reason: 'off' },
                { kind: 'lesson', state: 'missing', reason: 'none_recorded' },
            ],
            rows: [{ ...finding, about: step.id, reason: null, citations: [] }],
        }),
    });
    expect(page.get('[aria-label="What was tried"]').text()).toContain('findings · partial · limit reached');
    const aside = page.get('[aria-label="Set aside by the lead"]');
    expect(aside.get('.tried-row').text()).toContain(finding.what);
    expect(aside.text()).toContain('No citations recorded');
    await page.get('.event').trigger('keydown', { key: 'ArrowRight' });
    expect(page.findAll('.tried-row')).toHaveLength(1);
    expect(page.get('.guide').text()).toContain('1 event');
});

const changed = points.exchange[8].reply;
const overnight = questions.exchange[1].reply;
/** The fixture's second question, which a result came after. */
const with_newer = map_questions_reply_schema.parse(overnight).questions[1];
const morning = { ...catch_up.reply, project: overnight.project, rev: 52, since: 29, reviewed_rev: 2,
    changes: [], total: 0, next_after: null };

function return_page(...replies: unknown[]) {
    const sent: Array<{ op: string; since?: number }> = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
        if (String(url).endsWith('/decision-secret')) return Response.json({ secret });
        expect(new Headers(init?.headers).get(DECISION_SECRET_HEADER)).toBe(secret);
        sent.push(JSON.parse(String(init?.body)));
        return Response.json(replies.shift());
    });
    return { sent, page: mount(ProjectReturn, { props: { project: overnight.project!.id } }) };
}

test('recap separates the old question from its answer, explains the ranking and checks for later answers', async () => {
    const { page, sent } = return_page(morning, changed, { ...overnight, rev: 53 }, morning, changed,
        { ...questions.exchange[2].reply, rev: 54 });
    await flushPromises();
    expect(sent.map(r => r.op)).toEqual(['changes_since', 'return_point', 'next_questions']);
    expect(sent.at(-1)?.since).toBe(52);
    expect(page.get('.facts').text()).toContain('Fold it once more.');
    expect(page.text()).toContain('No dated investigation recorded');
    expect(page.text()).toContain('Closer to your last inspection');
    expect(page.text()).toContain('Below zero');
    expect(page.text()).toContain('It folds in two.');
    expect(page.text()).toContain('It was dry');
    await page.get('.facts button').trigger('click');
    expect(page.emitted('select')?.[0]).toEqual([changed.focus!.point!.ref, expect.anything(), 9, 1000310]);
    await page.get('.compare').trigger('click');
    await page.get('.questions details button').trigger('click');
    await page.get('.bar button').trigger('click');
    await flushPromises();
    expect(sent.at(-1)?.since).toBe(53);
    expect(page.text()).toContain('Answered since the last read');
    expect(page.text()).toContain('1 parked');
});

test('a question names what came after it before any press, and only says that it is newer', async () => {
    const [first, , third] = overnight.questions!;
    const [late] = with_newer.newer!.results;
    const { page } = return_page(morning, changed, { ...overnight, rev: 53, questions: [
        { ...first, newer: with_newer.newer }, { ...with_newer, newer: { count: 1, results: [{ ...late, by: 'step' }] } }, third] });
    await flushPromises();
    const [nearest, other, last] = page.findAll('article');
    const block = nearest.get('.newer');
    expect(block.text()).toMatch(/^1 newer result · same session\s*Cut with a guide\s*Three of ten were straight\.$/);
    expect(nearest.html().indexOf('class="newer"')).toBeLessThan(nearest.html().indexOf('Repeat under these conditions'));
    await block.get('button').trigger('click');
    expect(page.emitted('select')?.[0]?.[0]).toBe(late.ref);
    expect(other.get('small').text()).toBe('Alternative 1 · Next decision · 1 newer result');
    await other.get('.compare').trigger('click');
    expect(other.get('small').text()).toBe('Alternative 1 · Next decision');
    expect(other.get('.newer').text()).toContain('same step');
    expect(last.text()).not.toMatch(/newer/i);
});

test('the recap opens on the first control of the question, so what is newer stays in sight', async () => {
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(390);
    const [first, ...others] = overnight.questions!;
    for (const [question, focused] of [[{ ...first, newer: with_newer.newer }, 'Cut with a guide'], [first, 'Inspect check']] as const) {
        const focus = vi.spyOn(HTMLElement.prototype, 'focus').mockClear();
        const { page } = return_page(morning, changed, { ...overnight, rev: 53, questions: [question, ...others] });
        await flushPromises();
        expect(focus).not.toHaveBeenCalled();
        await page.get('.review').trigger('click');
        expect((focus.mock.contexts.at(-1) as HTMLElement).textContent).toContain(focused);
        page.unmount();
    }
});

test.each([4, 5, 6, 20, 21])('of %i newer results the first four and the newest are in sight, and a press opens the rest in place', async (count) => {
    const late = overnight.records!.find((item) => item.id === with_newer.newer!.results[0].ref)!;
    const came = Array.from({ length: count }, (_, i) => ({ ...late, title: 'Turn ' + (i + 1), id: 'result-0000000001' + String(i).padStart(2, '0'),
        outcome: i ? null : 'It sank.', limits: i === 1 ? 'Dry cargo.' : null }));
    const told = count > MAP_NEWER_MAX ? [...came.slice(0, MAP_NEWER_MAX - 1), came.at(-1)!] : came;
    const newer = { count, results: told.map(({ id }) => ({ ref: id, by: 'session' as const })) };
    const only = { ...with_newer, newer, order: { ...with_newer.order, ahead_by: null } };
    const { page } = return_page(morning, changed, { ...overnight, rev: 53, records: [...overnight.records!, ...told], questions: [only] });
    await flushPromises();
    const block = page.get('.newer');
    const rows = () => block.findAll('button:not([aria-expanded])').map((row) => row.get('b').text());
    const titles = told.map(({ title }) => title);
    const in_sight = count > 5 ? [...titles.slice(0, 4), titles.at(-1)] : titles;
    expect(block.text()).toContain(count + ' newer results · ' + (count > MAP_NEWER_MAX ? 'same session or step' : 'same session') + ', oldest first');
    expect(block.findAll('button').slice(0, 3).map((row) => row.attributes('aria-label'))).toEqual(
        ['Inspect · Turn 1 · It sank.', 'Inspect · Turn 2 · Dry cargo.', 'Inspect · Turn 3 · No outcome recorded']);
    expect(rows()).toEqual(in_sight);
    const more = block.find('[aria-expanded]');
    expect(more.exists()).toBe(count > 5);
    if (count <= 5) return;
    const button = more.element;
    expect(more.attributes('aria-expanded')).toBe('false');
    expect(more.text()).toBe('+ ' + (count - 5) + ' more before the newest');
    expect(block.findAll('button').at(4)?.element).toBe(button);
    expect(block.text()).not.toContain('not listed');
    await more.trigger('click');
    expect(rows()).toEqual(titles);
    expect(block.get('[aria-expanded]').element).toBe(button);
    expect(more.attributes('aria-expanded')).toBe('true');
    expect(block.findAll('p').map((line) => line.text())).toEqual(
        count > MAP_NEWER_MAX ? ['1 more not listed here. Look under TURN CARDS or INDEXED RUNS below.'] : []);
    await block.findAll('button').at(5)!.trigger('click');
    expect(page.emitted('select')?.[0]?.[0]).toBe(told[4].id);
    await more.trigger('click');
    expect(rows()).toEqual(in_sight);
});

test('an incomplete read reports its gaps and a wrong-project reply clears the batch', async () => {
    const partial = { ...morning, gap: true, total: 1, changes: [{ ...catch_up.reply.changes[0], rev: 52,
        item: { ...catch_up.reply.changes[0].item, project: overnight.project!.id } }] };
    const { page, sent } = return_page(partial, changed, { ...questions.exchange[0].reply, rev: 52 }, catch_up.reply);
    await flushPromises();
    expect(page.text()).toContain('Unread runs · 1');
    expect(page.text()).not.toContain('No next question');
    expect(page.get('[aria-describedby="review-coverage"]').attributes('disabled')).toBeUndefined();
    await page.get('.facts details button').trigger('click');
    expect(page.get('.detail').text()).toContain('Which paper?');
    await page.get('.detail button').trigger('click');
    expect(page.emitted('inspect')?.[0][0]).toBe(partial.changes[0].item.id);
    await page.get('.bar button').trigger('click');
    await flushPromises();
    expect(page.text()).toContain('Could not finish reading');
    expect(page.text()).not.toContain('Which paper?');
    expect(sent.map(row => row.op)).not.toContain('acknowledge_through');
});

test('the first cutoff needs only the first page, even with thousands of changes still unloaded', async () => {
    const changes = Array.from({ length: MAP_PAGE_MAX }, (_, i) => ({
        ...catch_up.reply.changes[0], id: 'lead-' + (i + 1), rev: 20_000 - i,
        item: { ...catch_up.reply.changes[0].item, project: overnight.project!.id },
    }));
    const first = { ...morning, since: 0, rev: 20_000, reviewed_rev: 0, total: 20_000, changes, next_after: changes.at(-1)!.id };
    const start = { ...points.exchange[0].reply, rev: 20_001 };
    const receipt = { ok: true, point: 'reviewed', rev: 1, can_undo: true, replayed: false };
    const { page, sent } = return_page(first, start, { ...overnight, rev: start.rev }, receipt,
        { ...start, reviewed: { rev: 1, can_undo: true, point: { through: first.rev, at: 1001200 } } });
    await flushPromises();
    expect(sent[0]).toMatchObject({ op: 'changes_since', limit: MAP_PAGE_MAX });
    const button = page.get('[aria-describedby="review-coverage"]');
    expect(button.text()).toBe('Start from here · r20000');
    expect(page.get('#review-coverage').text()).toBe(MAP_PAGE_MAX + ' of ' + first.total.toLocaleString() + ' changes loaded.');
    await button.trigger('click');
    await flushPromises();
    expect(sent[3]).toEqual({ op: 'acknowledge_through', project: overnight.project!.id, through: 20_000, if_rev: 0 });
    expect(page.text()).toContain('Undo review');
});

test('a gap stays visible beside an actionable review cutoff', async () => {
    const receipt = { ok: true, point: 'reviewed', rev: 3, can_undo: true, replayed: false };
    const { page, sent } = return_page({ ...morning, gap: true }, changed, { ...overnight, rev: 52 }, receipt,
        { ...changed, reviewed: { rev: 3, can_undo: true, point: { through: 52, at: 1001200 } } });
    await flushPromises();
    const button = page.get('[aria-describedby="review-coverage"]');
    expect(button.text()).toBe('Mark reviewed through r52');
    expect(page.get('#review-coverage').text()).toContain('Some history is missing.');
    await button.trigger('click');
    await flushPromises();
    expect(sent[3]).toEqual({ op: 'acknowledge_through', project: overnight.project!.id, through: 52, if_rev: 2 });
    expect(page.text()).toContain('Reviewed through r52');
});

test('a review uses the original cutoff and undo uses its own receipt even with later work', async () => {
    const moved = { ok: true, point: 'reviewed', rev: 3, can_undo: true, replayed: false };
    const later = { ...changed, rev: 55, reviewed: { rev: 3, can_undo: true, point: { through: 52, at: 1001200 } } };
    const { page, sent } = return_page(morning, changed, { ...overnight, rev: 52 },
        moved, later, { ...moved, rev: 4 }, { ...changed, reviewed: { ...changed.reviewed, rev: 4 } });
    await flushPromises();
    const action = (word: string) => page.findAll('.bar button').find(b => b.text().startsWith(word))!;
    await action('Mark reviewed').trigger('click');
    await flushPromises();
    expect(sent[3]).toEqual({ op: 'acknowledge_through', project: overnight.project!.id, through: 52, if_rev: 2 });
    expect(page.text()).toContain('Later changes stay pending');
    await action('Undo review').trigger('click');
    await flushPromises();
    expect(sent[5]).toEqual({ op: 'undo_return', project: overnight.project!.id, point: 'reviewed', if_rev: 3 });
    expect(page.text()).toContain('Reviewed through r29');
    expect(action('Mark reviewed').attributes('disabled')).toBeDefined();
});

test('a repeated event on a later page cannot fill a batch or replace the first page', async () => {
    const first = { ...morning, total: 2, changes: [{ ...catch_up.reply.changes[0], rev: 52,
        item: { ...catch_up.reply.changes[0].item, project: overnight.project!.id } }], next_after: 'lead-99' };
    const { page, sent } = return_page(first, changed, { ...overnight, rev: 52 }, { ...first, next_after: null });
    await flushPromises();
    await page.get('.facts > button:last-child').trigger('click');
    await flushPromises();
    expect(sent.at(-1)).toMatchObject({ op: 'changes_since', since: 29, rev: 52, after: 'lead-99', limit: MAP_PAGE_MAX });
    expect(page.text()).toContain('Could not load more changes');
    expect(page.text()).toContain('1 of 2');
    expect(page.get('[aria-describedby="review-coverage"]').attributes('disabled')).toBeUndefined();
});

test('only a press reads the recap, including after a new link in the same window or a restored tab', async () => {
    const project = overnight.project!;
    const selection = { project: project.id, ref: null, known_at: null };
    const ops: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
        if (String(url).endsWith('/decision-secret')) return Response.json({ secret });
        const { op } = JSON.parse(String(init?.body));
        ops.push(op);
        if (op === 'changes_since') return Response.json(morning);
        if (op === 'return_point') return Response.json(changed);
        return Response.json({ ...overnight, rev: 52 });
    });
    visit(selection);
    const page = mount(ProjectMapPage, { props: { load: async (selection: MapAddress) =>
        ({ selection, projects: [project], runs: [], record: null }) } });
    await flushPromises();
    const press = async () => {
        const button = page.get('.map-flat > button');
        expect(button.text()).toBe('Open project recap');
        await button.trigger('click');
        await vi.dynamicImportSettled();
        await flushPromises();
        expect(page.find('.recap').exists()).toBe(true);
        expect(ops.splice(0)).toEqual(['changes_since', 'return_point', 'next_questions']);
    };
    expect(ops).toEqual([]);
    await press();
    visit({ ...selection, known_at: 1000510 });
    await flushPromises();
    expect(ops).toEqual([]);
    await press();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.find('.recap').exists()).toBe(false);
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(ops).toEqual([]);
    await press();
});

test('the pilot entrance bypasses the index and opens only the assigned recap, with Back to the same case', async () => {
    const trial = map_trial_reply_schema.parse(trial_fixture.exchange.find(item => item.note === 'What is kept so far')!.reply);
    const batch = trial.batch!;
    // A batch of the older rules, whose recap comes second. Nothing that it shows has an id of a later case.
    batch.reading.splice(1, 0, batch.reading.pop()!);
    const repository = 'paper-01234567';
    const item = { ...projects[0], kind: 'project', enabled: true, rev: 7, repository, standing: null, enrolled_at: 1 };
    const ops: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
        if (!init?.body) return Response.json({ secret });
        const { op, ref, known_at } = JSON.parse(String(init.body));
        ops.push(op);
        if (op === 'projects') return Response.json({ projects });
        if (op === 'enrolled') return Response.json({ projects: [item], repositories: [] });
        if (op === 'trial') return Response.json(trial);
        if (op === 'record_exposure')
            return Response.json({ ok: true, case: batch.reading[0].case, sampled: true, place: 1, replayed: false });
        if (op === 'changes_since') return Response.json(morning);
        if (op === 'return_point') return Response.json(changed);
        if (op === 'next_questions') return Response.json({ ...overnight, rev: 52 });
        if (op === 'select') return Response.json({ ...sample, selection: { project, ref, known_at }, next_before: null });
        throw new Error('Unexpected operation ' + op);
    });
    const page = mount(ProjectMapPage, { attachTo: document.body, slots: { split: 'Extra pane' } });
    await flushPromises();
    await page.get('.map-notice button').trigger('click');
    await flushPromises();
    const link = page.get('.setting a');
    expect(link.attributes('href')).toBe('#project=' + project + '&pilot=1');
    await link.trigger('click');
    await vi.waitFor(() => expect(page.find('.cases').exists()).toBe(true));
    const cases = page.get<HTMLSelectElement>('.cases');
    expect(ops).toEqual(['projects', 'enrolled', 'projects', 'trial']);
    expect(page.text()).not.toMatch(/Indexed runs|Extra pane|IDEAS|reading digest|turn cards|Fold it|Check the folds|Below zero|open project recap/i);
    const [seconds, sources] = page.get('.pilot form').findAll('input');
    await seconds!.setValue(20);
    await sources!.setValue(1);
    await page.get('.pilot form').trigger('submit');
    await vi.waitFor(() => expect(page.text()).toContain('Reading counted'));
    await cases.setValue('1');
    const open = page.findAll('button').find(node => node.text() === 'Open project recap')!;
    await open.trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('.recap').text()).toContain('Fold it once more.');
    expect(page.find('#map-runs, .idea-actions, .map-scene, #map-digest, [aria-label="3D view"]').exists()).toBe(false);
    expect(page.text()).not.toMatch(/Go to reading digest|Extra pane/);
    await page.get('.compare').trigger('click');
    await page.findAll('.check')[1].trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('.comparison').text()).toContain(records.find(record => record.id === 'result-000000000003')!.title);
    history.back();
    await vi.waitFor(() => expect(page.find('.comparison').exists()).toBe(false));
    await page.get('header button').trigger('click');
    await vi.waitFor(() => expect(page.find('.recap').exists()).toBe(false));
    expect(document.activeElement).toBe(open.element);
    expect(cases.element.value).toBe('1');
    expect(page.text()).not.toMatch(/already shown|Fold it|Below zero/);
    const flags = () => page.findAll('.cases option').map(option => option.text().startsWith('•'));
    expect(flags()).toEqual([false, false, true, true]);
    await cases.setValue('2');
    expect(page.findAll('.warning').at(-1)!.text()).toContain('Maybe already shown');
    expect(ops).not.toContain('runs');
});

test.each(['index', 'full map'])('once the %s was open, every case without a saved reading is marked, in every tab', async (opened) => {
    const trial = map_trial_reply_schema.parse(trial_fixture.exchange.find(item => item.note === 'What is kept so far')!.reply);
    // No id here is one of the batch: a turn card can repeat a report's finding under an id of its own.
    const read = async (selection: MapAddress) => ({
        projects, selection,
        runs: selection.pilot || opened !== 'index' ? [] : [{ run: 'R0101-ab12', source: 'src-000000000001', title: 'Blue won', record: null }],
        record: selection.ref ? merge : null,
    });
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
        if (!init?.body) return Response.json({ secret });
        const { op, case: id } = JSON.parse(String(init.body));
        return Response.json(op === 'trial' ? trial : { ok: true, case: id, sampled: true, place: 1, replayed: false });
    });
    const pilot = { project, ref: null, known_at: null, pilot: true };
    const elsewhere = { project, ref: opened === 'index' ? null : merge.id, known_at: null };
    const tab = (address: MapAddress) => {
        // No hashchange: a tab that is open already stays where it is.
        history.replaceState(null, '', '/map.html' + map_hash(address));
        return mount(ProjectMapPage, { props: { load: read }, attachTo: document.body });
    };
    const flags = (page: ReturnType<typeof tab>) => page.findAll('.cases option').map(option => option.text().startsWith('•'));
    const marked = [false, true, true, true];

    const page = tab(pilot);
    await vi.waitFor(() => expect(flags(page)).toEqual([false, false, false, false]));
    const [seconds, sources] = page.get('.pilot form').findAll('input');
    await seconds!.setValue(20);
    await sources!.setValue(1);
    await page.get('.pilot form').trigger('submit');
    await vi.waitFor(() => expect(page.text()).toContain('Reading counted'));

    const other = tab(elsewhere);
    await vi.waitFor(() => expect(other.text()).toContain(opened === 'index' ? 'Blue won' : merge.title));
    if (opened === 'index') {
        expect(other.get('.map-run').isVisible()).toBe(false);
        await other.get('header button[aria-expanded]').trigger('click');
        expect(other.get('.map-run').isVisible()).toBe(true);
    }
    other.unmount();
    expect(flags(page)).toEqual([false, false, false, false]);
    window.dispatchEvent(new StorageEvent('storage'));
    await flushPromises();
    expect(flags(page)).toEqual(marked);
    await page.get('.cases').setValue('1');
    expect(page.findAll('.warning').at(-1)!.text()).toContain('Maybe');
    page.unmount();

    for (const again of ['a reload', 'a second tab']) {
        const next = tab(pilot);
        await vi.waitFor(() => expect(flags(next), again).toEqual(marked));
        expect(JSON.stringify(localStorage)).not.toMatch(/Blue won/);
        next.unmount();
    }
    trial.begun++;
    const anew = tab(pilot);
    await vi.waitFor(() => expect(flags(anew)).toEqual([false, false, false, false]));
});

test('a map that was open before there was a batch marks nothing of it', async () => {
    const trial = map_trial_reply_schema.parse(trial_fixture.exchange.find(item => item.note === 'What is kept so far')!.reply);
    const { batch } = trial;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => Response.json(init?.body ? trial : { secret }));
    const read = async (selection: MapAddress) => ({
        projects, selection, runs: selection.pilot ? [] : [{ run: 'R0101-ab12', record: merge }], record: null,
    });
    trial.batch = null;
    visit({ project, ref: null, known_at: null });
    const page = mount(ProjectMapPage, { props: { load: read }, attachTo: document.body });
    await vi.waitFor(() => expect(page.text()).toContain(merge.title));
    await page.get('a[href*="pilot=1"]').trigger('click');
    await vi.waitFor(() => expect(page.text()).toContain('Check evidence'));
    page.unmount();
    trial.batch = batch;
    visit({ project, ref: null, known_at: null, pilot: true });
    const fixed = mount(ProjectMapPage, { props: { load: read }, attachTo: document.body });
    await vi.waitFor(() => expect(fixed.findAll('.cases option')).toHaveLength(4));
    expect(fixed.text()).not.toContain('•');
});

const steps = feature_fixture.exchange;
async function edit_features(list: MapFeaturesReply, ...replies: Response[]) {
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
    const requests: { op: string; features?: { id: string; name: string; parent: string | null; globs: string[] }[] }[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        requests.push(JSON.parse(String(init.body)));
        return requests.length === 1 ? Response.json(list) : replies.shift()!;
    });
    const view = mount(FeatureEditor, { props: { project: list.project.id, version: list.version } });
    await flushPromises();
    const button = (name: string) => view.findAll('button').find(b => b.text().replace(/^↳\s*/, '') === name)!;
    async function press(name: string) {
        await button(name).trigger('click');
        await flushPromises();
    }
    return { view, button, press, requests };
}

test.each([9, 12])('the starter keeps the busiest eight of %i suggestions even beyond the first path page', async (size) => {
    const list = map_features_reply_schema.parse(steps[0].reply);
    list.draft = Array.from({ length: size }, (_, i) => ({
        id: 'new-' + (i + 1), name: 'src/app/area-' + i, globs: ['src/app/area-' + i + '/**'], parent: null,
    }));
    const features = list.draft.map((item, i) => ({ ...item, slot: null, before: null, holds: { paths: 1, records: i } }));
    const { view, press } = await edit_features(list, Response.json({
        ...steps[1].reply, features, moved: 0, renamed: 0, affected: [], next_before: null,
    }));
    await press('Start from indexed paths');
    const outline = () => view.findAll('.outline button').map(b => b.text());
    expect(outline()).toEqual(Array.from({ length: 8 }, (_, i) => 'area ' + (size - i - 1)));
    const hint = size === 12 ? 'At least 4 omitted' : '1 omitted';
    expect(view.get('[role=status]').text()).toBe(hint + ' · Add from Suggestions below.');
    await press('Add src/app/area-0');
    expect(outline()).toHaveLength(9);
    if (size === 12) {
        expect(view.text()).toContain('At least 3 omitted');
        for (const i of [1, 2, 3]) await press('Add src/app/area-' + i);
        expect(view.text()).toContain('More folders may remain');
        for (let i = 0; i < 3; i++) await press('Undo');
    } else expect(view.text()).not.toContain('omitted');
    await press('Undo');
    expect(view.text()).toContain(hint);
    await press('Undo');
    expect(view.text()).not.toContain('omitted');
});

test('indexed paths make one editable starter tree and leaving the tab drops it without a write', async () => {
    const list = map_features_reply_schema.parse(steps[0].reply);
    const { view, press, requests } = await edit_features(list, Response.json(steps[10].reply, { status: 409 }));
    await press('Start from indexed paths');
    await press('Undo');
    expect(view.find('.feature-name').exists()).toBe(false);
    await press('Start from indexed paths');
    await press('folds');
    expect(view.findAll('option').map(o => o.text())).toEqual(['Top level', 'Top files', 'shop']);
    await view.get('.feature-name').setValue('Folding');
    await press('hull');
    expect(view.get('option:checked').text()).toBe('Folding');
    await press('Preview rules');
    const proposed = requests[1].features!;
    expect(proposed.map(row => row.parent)).toEqual([null, null, proposed[1].id, null]);
    expect(proposed.flatMap(row => row.globs)).toEqual(list.draft.flatMap(row => row.globs));
    expect(view.get('[role=alert]').text()).toContain('Another tab');
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    expect(view.emitted('close')).toHaveLength(1);
    expect(requests.map(row => row.op)).toEqual(['features', 'preview_features']);
    view.unmount();
});

function tree_list() {
    const flat = map_features_reply_schema.parse(steps[8].reply);
    const saved = map_commit_features_reply_schema.parse(steps[13].reply);
    const features = saved.features.map(row => ({
        ...row, holds: flat.features.find(f => f.id === row.id)?.holds ?? { paths: 0, records: 0 },
    }));
    return { ...flat, features, version: saved.version, latest: saved.version };
}

test('removing a parent names the destination, undo restores its branch and a stale acceptance cannot overwrite another tab', async () => {
    const { view, button, press, requests } = await edit_features(tree_list(),
        Response.json(steps[16].reply), Response.json(steps[17].reply), Response.json(steps[10].reply, { status: 409 }));
    await press('Folds');
    await press('Remove feature');
    expect(view.text()).toContain('Move Sails to');
    expect(view.get('option:checked').text()).toBe('Boats');
    expect(button('Preview rules').attributes('disabled')).toBeDefined();
    await press('Confirm removal');
    await press('Preview rules');
    expect(view.text()).toContain('Sails · Folds → Boats');
    expect(view.text()).toContain('The hull folds');
    await press('Keep editing');
    await press('Undo');
    await press('Remove feature');
    await view.get('select').setValue(tree_list().features[0].id);
    await press('Confirm removal');
    await press('Preview rules');
    expect(view.text()).toContain('Sails · Folds → Till');
    await press('Accept rules');
    expect(view.get('[role=alert]').text()).toContain('Another tab');
    expect(view.emitted('accepted')).toBeUndefined();
    expect(requests[3].features).toEqual(requests[2].features);
    expect(requests.map(row => row.op)).toEqual(['features', 'preview_features', 'preview_features', 'commit_features']);
    view.unmount();
});

test('a preview with a different parent cannot be accepted, and a second preview keeps the branch and overrides', async () => {
    const { view, press, requests } = await edit_features(tree_list(),
        Response.json(steps[17].reply), Response.json(steps[16].reply), Response.json(steps[20].reply));
    await press('Boats');
    await press('Move up');
    expect(view.get('.outline button').text()).toBe('Boats');
    await press('Undo');
    await press('Folds');
    await press('Remove feature');
    await press('Confirm removal');
    await press('Preview rules');
    expect(view.get('[role=alert]').text()).toContain('Cannot read');
    expect(view.text()).not.toContain('Accept rules');
    await press('Preview rules');
    await press('Accept rules');
    expect(requests.at(-1)).toMatchObject({ op: 'commit_features', if_version: 3, overrides: tree_list().overrides });
    expect(view.emitted('accepted')).toEqual([[4]]);
    view.unmount();
});

const exchange = erase_fixture.exchange;
const first_preview = map_preview_erase_reply_schema.parse(exchange[0].reply);

async function erase_dialog(...answers: (number | Response | Error)[]) {
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) { this.open = true; });
    HTMLDialogElement.prototype.close = vi.fn();
    const requests: MapEraseRequest[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret });
        expect(new Headers(init.headers).get(DECISION_SECRET_HEADER)).toBe(secret);
        requests.push(JSON.parse(String(init.body)));
        const step = answers.shift();
        if (typeof step === 'number') return Response.json(exchange[step].reply, { status: exchange[step].status });
        if (step instanceof Response) return step;
        throw step;
    });
    const choices = [{ label: 'Reason', words: first_preview.text, target: {
        project: first_preview.project.id, ref: first_preview.things[0].ref, part: null, rev: null, field: 'reason' as const,
    } }];
    const subject = { project: first_preview.project.id, refs: [first_preview.things[0].ref], choices };
    const dialog = mount(EraseText, { props: { subject }, attachTo: document.body });
    await flushPromises();
    async function click(selector: string) {
        await dialog.get(selector).trigger('click');
        await flushPromises();
    }
    return { dialog, requests, click };
}

test('a short text, a double tap and Cancel never opt another record in', async () => {
    const { dialog, requests, click } = await erase_dialog(Response.json({ ...first_preview, everywhere: false, text: 'Later', more: 1, unlisted: 4 }));
    expect(dialog.text()).toContain('4 unlisted items');
    expect(dialog.text()).toContain('1 more place is');
    expect(dialog.get<HTMLInputElement>('input').element.checked).toBe(false);
    expect(dialog.get('.confirm').text()).toBe('Erase here');
    await dialog.get('.confirm').trigger('click', { detail: 2 });
    await click('.bar button');
    expect(requests.map(r => r.op)).toEqual(['preview_erase']);
    expect(dialog.emitted('close')).toHaveLength(1);
    dialog.unmount();
});

test('a changed preview is read again and a lost receipt repeats the same wordless press', async () => {
    const { dialog, requests, click } = await erase_dialog(0, 1, 2, new Error('lost'), Response.json({ ...exchange[4].reply, file: 'owed' }));
    expect(dialog.text()).toContain('Plans and notes');
    expect(dialog.text()).toContain('Revision 1');
    expect(dialog.get('.confirm').text()).toBe('Erase here and in 1 other thing');
    await click('.confirm');
    expect(dialog.text()).toContain('Something changed');
    expect(dialog.get('.confirm').text()).toBe('Erase here and in 2 other things');
    expect(requests.map(r => r.op)).toEqual(['preview_erase', 'erase_text', 'preview_erase']);
    await dialog.findAll('input')[1].setValue(false);
    expect(dialog.text()).toContain('Hidden later only');
    await click('.confirm');
    expect(dialog.emitted('uncertain')).toEqual([[first_preview.project.id]]);
    await dialog.setProps({ subject: { refs: [], choices: [] } });
    expect(dialog.text()).not.toContain(first_preview.text);
    await click('dialog > button:not(.older)');
    expect(requests[3]).toMatchObject({ op: 'erase_text', others: [map_preview_erase_reply_schema.parse(exchange[2].reply).things[1].ref] });
    expect(requests[4]).toEqual(requests[3]);
    expect(JSON.stringify(requests)).not.toContain(first_preview.text);
    expect(dialog.emitted('erased')?.[0][1]).toContain('next bridge start');
    dialog.unmount();
});

test('an offline preview, a different project and a text erased in another tab offer no press', async () => {
    const { dialog, click } = await erase_dialog(new Error('away'), Response.json({ ...first_preview, project: { id: 'prj-bbbbbbbbbbbb', label: hostile } }), 0, 6, 5);
    expect(dialog.text()).toContain('Reconnect');
    await click('dialog > button:not(.older)');
    expect(dialog.find('.confirm').exists()).toBe(false);
    expect(dialog.text()).not.toContain(hostile);
    await click('dialog > button:not(.older)');
    await click('.confirm');
    expect(dialog.emitted('erased')).toEqual([[first_preview.project.id, 'Already erased in another tab.']]);
    expect(dialog.find('.confirm').exists()).toBe(false);
    dialog.unmount();
});

test('the chooser names each stored field, part and revision without offering a marker', async () => {
    const open = vi.fn();
    const view = mount(EraseButton, {
        global: { provide: { [ERASE]: open } },
        props: { project, item: {
            id: 'goal-000000000001', rev: 18, title: '[erased 2027-01-02 14:05 UTC #1.17]', intent: 'Keep dry',
            cases: [{ id: 'case-000000000001', title: 'Rain', conditions: 'Light wind' }], exclusions: [{ title: 'Storms' }],
        } },
    });
    async function targets() {
        await view.get('button').trigger('click');
        return open.mock.lastCall![0].choices.map(({ target }: Choice) => [target.ref, target.rev, target.part, target.field]);
    }
    const goal = 'goal-000000000001';
    expect(await targets()).toEqual([
        [goal, 18, null, 'intent'], [goal, 18, 'case-000000000001', 'title'],
        [goal, 18, 'case-000000000001', 'conditions'], [goal, 18, 'exclusion-0', 'title'],
    ]);
    const proposal = 'proposal-000000000001';
    await view.setProps({ item: { id: proposal, rev: 19, text: 'Time the first run', outcomes: [{ text: 'Go' }, { text: 'Wait' }] } });
    expect(await targets()).toEqual([[proposal, 19, null, 'text'], [proposal, 19, 'outcome-0', 'text'], [proposal, 19, 'outcome-1', 'text']]);
    await view.setProps({ item: { id: report.id, rev: 21, card: { how: 'Timer', next: { decision: 'Try again?' } }, scope: { conditions: 'Rain' } } });
    expect(await targets()).toEqual([[report.id, 21, null, 'how'], [report.id, 21, null, 'conditions'], [report.id, 21, null, 'decision']]);
    view.unmount();
});

const SOLD = 'Marta Quill sold the harbour shed';
const ERASED = '[erased 2027-01-02 14:05 UTC #1]';
const older_row = { ref: first_preview.things[0].ref, part: null, rev: 4, at: 1798898700, field: 'detail', text: SOLD };
const older_reply = (...texts: object[]) => Response.json({ project: first_preview.project, read_at: 1798898800, texts, more: 0 });

test('older texts are read on a press, chosen from the list and previewed before any erase', async () => {
    const mine = first_preview.text;
    const reply = older_reply(older_row, { ...older_row, text: mine }, { ...older_row, text: ERASED }, { ...older_row, ref: 'case-000000000001', field: 'reason', text: 'She signed' });
    const { dialog, requests, click } = await erase_dialog(0, reply, Response.json({ ...first_preview, text: SOLD }), new Error('lost'));
    expect(dialog.find('select').exists()).toBe(false);
    expect(requests).toHaveLength(1);
    await click('.older');
    expect(requests[1]).toEqual({ op: 'older_texts', project: first_preview.project.id, refs: [older_row.ref] });
    const options = dialog.findAll('optgroup option');
    expect(options.map((option) => option.text())).toEqual([
        expect.stringMatching(/^Details · .+ · Marta Quill sold the harbour shed$/), expect.stringMatching(/^Reading · Reason · .+ · She signed$/),
    ]);
    const select = dialog.get('select');
    expect(document.activeElement).toBe(select.element);
    expect(select.element.value).toBe('0');
    expect(dialog.find('.older').exists()).toBe(false);
    expect(requests).toHaveLength(2);
    await select.setValue(1);
    await flushPromises();
    expect(requests[2]).toMatchObject({ op: 'preview_erase', ref: older_row.ref, rev: 4, field: 'detail' });
    expect(dialog.get('blockquote').text()).toBe(SOLD);
    await click('.confirm');
    expect(requests[3]).toMatchObject({ op: 'erase_text', rev: 4, field: 'detail' });
    await dialog.setProps({ subject: { refs: [], choices: [] } });
    expect(dialog.html()).not.toContain(SOLD);
    expect(dialog.find('.older').exists()).toBe(false);
    expect(JSON.stringify(requests)).not.toContain('Marta');
    dialog.unmount();
});

test('a thing with no words now asks for its older ones, keeps the focus on the list, and says when there are none or it is cut', async () => {
    const { dialog, requests, click } = await erase_dialog(0, new Error('away'), older_reply(), Response.json({ project: first_preview.project, read_at: 1, texts: [older_row], more: 7 }), 0);
    await click('.older');
    expect(dialog.text()).toContain('Could not read older versions.');
    await click('.older');
    expect(dialog.text()).toContain('No older text.');
    expect(document.activeElement?.textContent).toBe('No older text.');
    dialog.unmount();
    const bare = mount(EraseText, {
        props: { subject: { project: first_preview.project.id, refs: [older_row.ref], choices: [] } }, attachTo: document.body,
    });
    await flushPromises();
    expect(requests).toHaveLength(3);
    expect(bare.find('select').exists() || bare.find('.confirm').exists()).toBe(false);
    await bare.get('.older').trigger('click');
    await flushPromises();
    expect(bare.text()).toContain('The newest 1 are listed.');
    expect(bare.get('select').element.value).toBe('-1');
    expect(requests).toHaveLength(4);
    // The only text there is to choose: the list stays once it is chosen, and so does the focus.
    await bare.get('select').setValue(0);
    await flushPromises();
    expect(requests[4]).toMatchObject({ op: 'preview_erase', ref: older_row.ref, rev: 4 });
    expect(bare.find('.confirm').exists()).toBe(true);
    expect(document.activeElement).toBe(bare.find('select').element);
    bare.unmount();
});

test('the button stays for a thing whose words are all erased, unless it cannot have had others', async () => {
    const open = vi.fn<(subject: Subject) => void>();
    const view = mount(EraseButton, { global: { provide: { [ERASE]: open } }, props: { project, item: { id: report.id, title: ERASED } } });
    const offered = async (props: object) => {
        await view.setProps({ item: { id: report.id, title: ERASED }, related: undefined, version: undefined, ...props });
        return view.find('button').exists();
    };
    expect(await offered({})).toBe(true);
    await view.get('button').trigger('click');
    expect(open.mock.lastCall![0]).toEqual({ project, refs: [report.id], choices: [] });
    expect(await offered({ version: 1 })).toBe(false);
    expect(await offered({ version: 2 })).toBe(true);
    expect(await offered({ item: { id: 'case-000000000001' }, related: [] })).toBe(false);
    expect(await offered({ item: { id: 'case-000000000001' }, related: [{ id: 'case-000000000001', rev: 3, reason: ERASED }] })).toBe(true);
    view.unmount();
});

test('both forms of a marker are shown as erased, and marks around one are no words', () => {
    const full = '[erased 2027-01-02 14:05 UTC #1.17]';
    expect(shown(`(${full}), then ${MAP_ERASED_SHORT}!`)).toBe('(Erased · 2027-01-02), then Erased!');
    for (const text of [full, MAP_ERASED_SHORT, `“${full}”.`, `${MAP_ERASED_SHORT}…`, ' ']) expect(is_marker(text)).toBe(true);
    for (const text of [`${full} boats`, `${MAP_ERASED_SHORT} x`, '?!', 'erased']) expect(is_marker(text)).toBe(false);
    const nine = '9'.repeat(9);
    for (const [digits, known] of [[nine, true], [`${nine}.${nine}`, true], [`${nine}9`, false], [`3.${nine}9`, false], ['٩', false]] as const) {
        const made_up = `[erased 2027-01-02 14:05 UTC #${digits}]`;
        expect([is_marker(made_up), MAP_ERASED_RE.test(made_up)]).toEqual([known, known]);
    }
});

test('leaving out what only begins like the text still hides it in all later answers', async () => {
    const [own, other] = first_preview.things;
    const preview = { ...first_preview, everywhere: true, things: [own, { ...other, whole: false }] };
    const { dialog } = await erase_dialog(Response.json(preview));
    await dialog.get('input').setValue(false);
    expect(dialog.text()).toContain('Hidden in all later answers');
    dialog.unmount();
});

test('a refused name stays in the feature editor with the reason, without accepting arbitrary bridge text', async () => {
    const reason = 'a text in this was erased on 2027-01-02 14:05 UTC (#3), so the map does not take it: say it without that';
    const refusal = (error: string) => Response.json({ ok: false, code: 'invalid', error }, { status: 400 });
    const { view, press } = await edit_features(tree_list(), refusal(reason), refusal(hostile));
    const field = view.get<HTMLInputElement>('.feature-name');
    await field.setValue('A new name for this area');
    await press('Preview rules');
    expect(view.get('[role=alert]').text()).toBe(reason);
    expect(field.element.value).toBe('A new name for this area');
    await press('Preview rules');
    expect(view.get('[role=alert]').text()).not.toContain(hostile);
    expect(field.element.value).toBe('A new name for this area');
    view.unmount();
});
