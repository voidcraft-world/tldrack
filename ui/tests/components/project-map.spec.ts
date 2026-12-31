import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi, type Mock } from 'vitest';
import { map_projects_reply_schema, map_select_reply_schema } from '@tldrack/schemas/project-map.ts';
import fixture from '../../../schemas/tests/fixtures/project-map.json';
import { open_project_map } from '../../src/agent-rack/map-open.ts';
import { LocalAccessBlocked } from '../../src/engine/terminal/local-network-gate.ts';
import { map_hash, PICK_PROJECT, type MapAddress } from '../../src/project-map/address.ts';
import ResultCard from '../../src/project-map/ResultCard.vue';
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

test('discard labels, records and slot content on offline, denied, removed or mismatched reads', async () => {
    visit(first);
    const read = vi.fn(load);
    const page = mount(ProjectMapPage, { props: { load: read }, slots: { split: 'Scene', main: 'Result', detail: 'Proof' } });
    await flushPromises();
    expect(page.text()).toContain('Scene');
    expect(page.text()).toContain('Proof');
    window.dispatchEvent(new Event('offline'));
    await flushPromises();
    expect(page.text()).toContain('Bridge offline');
    for (const word of [projects[0].label, 'Scene', 'Proof', records[0].title]) expect(page.text()).not.toContain(word);
    read.mockRejectedValueOnce(new LocalAccessBlocked('denied'));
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

test('a turn card distinguishes no next decision from an unknown one and keeps its words inert', async () => {
    if (report.kind !== 'result') throw new Error('Missing report');
    const next = { decision: 'Try a larger sail?', changes: 'Choose a hull', unless: 'The deck leaks' };
    const card = { standing: 'provisional' as const, how: hostile, next };
    const record = { ...report, card, limits: 'Only in calm water' };
    const view = mount(ResultCard, { props: { record, page: sample, checked: new Map() } });
    for (const text of [hostile, record.limits, ...Object.values(next), card.standing]) expect(view.text()).toContain(text);
    expect(view.find('img, a').exists()).toBe(false);
    await view.setProps({ record: { ...record, card: { ...card, standing: 'settled', next: null } } });
    expect(view.text()).toContain('Nothing left to decide');
    expect(view.text()).not.toContain(next.decision);
    await view.setProps({ record: { ...record, card: null } });
    expect(view.text()).toContain('no method recorded');
    expect(view.text()).not.toContain('Nothing left to decide');
});

async function open_card(record: typeof report) {
    HTMLDialogElement.prototype.showModal = vi.fn();
    const selection = { project, ref: record.id, known_at: null };
    visit(selection);
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
        const body = JSON.parse(String(init?.body));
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

test('a report has limits, a conflicting claim and inert selectable proof, and Back restores the exact citation', async () => {
    const page = await open_card(report);
    const card = page.get('article');
    for (const text of ['Saved report', 'Outcome', 'How', 'no method recorded', 'Weakest point', 'Next decision', 'Conflict', 'Stale'])
        expect(card.text()).toContain(text);
    const opener = card.get('.citation button');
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
    if (code === 'denied') fetches.mockRejectedValueOnce(new LocalAccessBlocked('denied'));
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

test('the path keeps the card revision, distinguishes incomplete coverage and restores focus through both Back actions', async () => {
    const page = await open_card(report);
    const selection = { project, ref: report.id, known_at: null };
    const fetches = vi.mocked(globalThis.fetch);
    const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(JSON.parse(String(fetches.mock.calls.at(-1)![1]?.body))).toEqual({ op: 'tree', ...selection, rev: sample.rev });
    const path = page.get('.trace');
    expect(path.get('.coverage').text()).toContain('decision · partial older unread');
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

test('a different time or revision cannot replace a card with an unrelated path', async () => {
    const page = await open_card(report);
    const fetches = vi.mocked(globalThis.fetch);
    fetches.mockResolvedValueOnce(Response.json(replies('tree')[0]));
    await page.get('[aria-label=Selection] > button').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.text()).toContain('Cannot read the map');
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
        const { op } = JSON.parse(String(init?.body));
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
    expect(fetches.mock.calls.map(([, init]) => JSON.parse(String(init?.body)).op)).toEqual(['projects', 'runs', 'select', 'tree']);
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
