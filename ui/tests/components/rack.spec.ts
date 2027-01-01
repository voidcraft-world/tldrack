import { mount, flushPromises } from '@vue/test-utils';
import { nextTick } from 'vue';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import AgentRackComponent from '../../src/agent-rack/AgentRackComponent.vue';
import {
    CANVAS_LAYOUT_KEY,
    CANVAS_MIN_COLUMN_PX,
    CANVAS_MIN_UNDER_PX,
    CANVAS_SIZE_KEY,
    LEAD_DECISIONS_SLOT_ID,
    PLAN_SLOT_ID,
    SETTINGS_REQUESTS_SLOT_ID,
    canvas_slot_id,
} from '../../src/agent-rack/agent-canvas.ts';
import { SPLIT_STORAGE_KEY, TERM_MIN_PX } from '../../src/agent-rack/rack-window-geometry.ts';
import { REMOTE_STORAGE_KEY } from '../../src/agent-rack/rack-remote.ts';
import { set_office_enabled } from '../../src/composables/useRackPrefs.ts';
import { open_project_map } from '../../src/agent-rack/map-open.ts';
import ProjectMapPage from '../../src/project-map/ProjectMapPage.vue';
import AgentRackWindow from '../../src/agent-rack/AgentRackWindow.vue';
import { device_rows, parse_devices } from '../../src/engine/terminal/device-readout.ts';
import { to_rack_session } from '../../src/engine/terminal/rack-view.ts';
import { MESSAGE_TERMINAL_ATTACHED, MESSAGE_TERMINAL_FIND, MESSAGE_TERMINAL_SWITCH } from '../../src/events/messages.ts';
import vectors from '../../../schemas/tests/fixtures/plan-vectors.json';
import type { RackPane } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload, RackTransport } from '../../src/agent-rack/rack-transport.ts';

// Real Vue tree, synthetic bridge. No network, terminal or host actions leave the test.
const listeners = new Set<(payload: RackPayload) => void>();
const send = vi.fn<RackTransport['send']>();
const dispose = vi.fn();
const transport = {
    send,
    dispose,
    subscribe(listener: (payload: RackPayload) => void) {
        listeners.add(listener);
        return () => listeners.delete(listener);
    },
};
let pane: RackPane | undefined;
vi.mock('../../src/agent-rack/rack-http-transport.ts', () => ({
    create_http_transport: (_config: unknown, given: RackPane) => {
        pane = given;
        return transport;
    },
}));

const page_env = vi.hoisted(() => ({ dev: true }));
vi.mock('../../src/global/environment.ts', async (original) => ({
    ...(await original<typeof import('../../src/global/environment.ts')>()),
    get DEV_SERVER() {
        return page_env.dev;
    },
}));

const rows: RackPayload = {
    focused: 'alpha',
    max_sessions: 8,
    reachable: true,
    summary: 'two agents',
    sessions: [
        { session: 'alpha', live: true, state: 'busy', repo: 'project', starred: true },
        { session: 'beta', live: true, state: 'free', repo: 'project', starred: false },
    ],
    profiles: [
        {
            id: 'shell',
            label: 'Shell',
            kind: 'shell',
            default: true,
            hooks_ok: null,
            cli_found: true,
            model_label: null,
            usage: null,
            standing: null,
        },
    ],
};

async function update(data: Partial<RackPayload> = {}) {
    for (const listener of listeners) listener({ ...rows, ...data });
    await nextTick();
}

beforeEach(() => {
    localStorage.clear();
    set_office_enabled(false); // WebGL belongs to the sealed browser journey.
    vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('{}', { status: 404 }))
    );
    vi.stubGlobal('matchMedia', (media: string) => ({ matches: false, media, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe() {}
            unobserve() {}
            disconnect() {}
        }
    );
    HTMLElement.prototype.scrollIntoView = vi.fn();
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
});
afterEach(() => {
    listeners.clear();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
});

function list() {
    const open_history = vi.fn();
    const view = mount(AgentRackComponent, { props: { transport, open_history } });
    const names = () => view.findAll('.row__name').map((n) => n.text());
    return { view, names, open_history };
}

test('one panel of counts stands where the sections were, over DEVICES, and there is no band with neither', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const { view } = list();
    await update({});
    expect(view.find('.section-band').exists()).toBe(false);
    await update({ devices: [], devices_open: true });
    expect(view.findAll('.section-band__body > section').map((part) => part.classes()[0])).toEqual(['rack__devices']);
    const problems = { open: 2, fix_waits: 0, came_back: 0 };
    const findings = { status: 'ready', counts: { open: 2, deferred: 0, resolved: 0, dismissed: 0, problems } } as const;
    await update({ devices: [], review_counts: { findings, lessons: { status: 'off' } } });
    await vi.waitFor(() => expect(view.find('.review-counts').exists()).toBe(true));
    expect(view.findAll('.section-band__body > section').map((part) => part.classes()[0])).toEqual(['review-counts', 'rack__devices']);
    for (const gone of ['memory', 'findings', 'lessons', 'reviews', 'script-runs']) expect(view.find(`.${gone}`).exists(), gone).toBe(false);
    await view.get('[data-count=open]').trigger('click');
    expect(open.mock.lastCall![0]).toMatch(/\/findings\.html#findings$/);
    expect(transport.send).not.toHaveBeenCalled();
    view.unmount();
});

test('three folded devices show no process; one press opens that device alone, and a reload keeps it open', async () => {
    const job = { key: 'train', label: 'TRAIN', state: 'running', procs: 1, cores: 5, rss: 1, age_s: 1, groups: [] };
    const devices = device_rows(parse_devices({ sample_s: 2, devices: ['box-1', 'box-2', 'box-3'].map((name) => ({
        name, state: 'up', cores: 8, cpu_busy: 1, mem_used: 1, mem_total: 2, age_s: 1, jobs: { window_s: 10, rows: [job] },
    })) })!);
    // What the two switches this replaced left behind opens nothing.
    for (const key of ['tldrack:rack-jobs-open', 'tldrack:rack-memory-open']) localStorage.setItem(key, '1');
    const first = list().view;
    await update({ devices, devices_open: true });
    const open = (view: typeof first) => view.findAll('.device').map((row) => row.findAll('.job').length);
    expect(open(first)).toEqual([0, 0, 0]);
    await first.findAll('.device__name')[1].trigger('click');
    expect(open(first)).toEqual([0, 1, 0]);
    first.unmount();

    const second = list().view;
    await update({ devices: [...devices].reverse().slice(0, 2), devices_open: true });
    expect(open(second), 'by name, not by place').toEqual([0, 1]);
    await second.findAll('.device__name')[1].trigger('click');
    expect(open(second)).toEqual([0, 0]);
    // The same choice made in another rack document on this origin.
    const key = 'tldrack:rack-device-folds';
    localStorage.setItem(key, JSON.stringify([['box-3', false]]));
    window.dispatchEvent(new StorageEvent('storage', { key }));
    await nextTick();
    expect(open(second)).toEqual([1, 0]);
    second.unmount();
});

test('the second press of START on a rented machine is one action with the verb, and a rack nothing answers sends none', async () => {
    const machine = {
        name: 'cloud-0', provider: null, state: 'off', type: null, region: null, ssh: null,
        started_at: null, ends_at: null, reclaim_at: null, usd_per_h: null, usd_spent: null,
    };
    const cloud = { machines: [machine], usd_limit: 5, usd_total: 1, can_start: true, why_not: null, age_s: 1, error: null, action: null };
    const devices = device_rows(parse_devices({ sample_s: 2, devices: [], cloud })!);
    const { view } = list();
    await update({ devices, devices_open: true });
    const start = view.get('.cloud-line button');
    await start.trigger('click');
    expect(transport.send).not.toHaveBeenCalled();
    await start.trigger('click');
    expect(vi.mocked(transport.send).mock.calls).toEqual([['cloud', undefined, 'start']]);
    await update({ devices, devices_open: true, attached: false });
    expect(start.attributes('disabled')).toBeDefined();
    view.unmount();
});

test('dedicated launches have searchable role marks alongside status, with the crown taking priority', async () => {
    const { view, names } = list();
    const session = (name: string, purpose: 'plan' | 'fix' | 'skill') => ({
        session: name, live: true, state: 'attention' as const, repo: 'project', lineage: { id: name, purpose },
    });
    await update({
        sessions: [
            ...rows.sessions,
            { ...session('vc-2', 'plan'), auto_name: 'Faster first load' },
            session('renamed', 'fix'),
            session('audit', 'skill'),
            { ...session('lead', 'plan'), lead: { run: null, open_decisions: 0 } },
        ],
    });
    const marks = view.findAll('.row__role-mark');
    expect(marks.map((m) => m.attributes('aria-label')).sort()).toEqual(['Auto-fix', 'Coordinator session', 'Planner', 'Skill run']);
    expect(new Set(marks.map((m) => m.get('path').attributes('d'))).size).toBe(4);
    await view.get('input[type=search]').setValue('plan faster');
    expect(names()).toEqual(['Faster first load']);
    expect(view.get('.row__role-mark').attributes('title')).toBe('Planner');
    expect(view.find('.row--session .mark').exists()).toBe(true);
    view.unmount();
});

test('a planner that holds a step of a plan wears the crown until it holds none, and a coordinator stays one', async () => {
    const { view } = list();
    const row = { session: 'vc-2', live: true, display: 'busy', state: 'busy', repo: 'project', lineage: { id: 'vc-2', purpose: 'plan' } };
    const show = (more: object) => update({ sessions: [...rows.sessions, to_rack_session({ ...row, ...more } as never)] });
    const mark = () => view.get('.row__role-mark');
    const drawn = () => mark().get('path').attributes('d');
    const plan_run = { done: 4, total: 11, current: '4.2 Test and deploy', title: 'Shelf progress' };
    await show({});
    const pencil = drawn();
    expect(mark().attributes('title')).toBe('Planner');
    await show({ plan_run });
    expect(mark().attributes('aria-label')).toBe('Running a plan');
    expect(mark().attributes('title')).toBe('Running a plan · Now: 4.2 Test and deploy · 4 of 11 steps of Shelf progress done');
    expect(drawn()).not.toBe(pencil);
    await show({ plan_run, lead: { run: null, open_decisions: 0 } });
    expect(mark().attributes('title')).toBe('Coordinator session');
    await show({});
    expect(mark().attributes('title')).toBe('Planner');
    view.unmount();
});

test("a playbook step's session has the step's title until it is renamed, and its mark opens the board on that run", async () => {
    const { view, names } = list();
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const playbook = { run: 'RUN-0a1b2c3d', playbook: 'P-0a1b2c3d', step: 'fern', title: 'Morning round', step_title: 'Water the fern' };
    const row = { live: true, display: 'busy', state: 'busy', repo: 'project', lineage: { id: 'vc-2', purpose: 'playbook' }, playbook };
    const show = (more: object) => update({ sessions: [...rows.sessions, to_rack_session({ ...row, ...more } as never)] });
    await show({ session: 'vc-2', auto_name: 'water-fern' });
    expect(names()).toContain('Water the fern');
    const name = view.findAll('button.row__name').find(button => button.text() === 'Water the fern')!;
    expect(name.attributes('aria-label')).toContain(name.text());
    const marks = view.findAll('.row__role-mark');
    expect(marks).toHaveLength(1);
    expect(marks[0].element.tagName).toBe('BUTTON');
    expect(marks[0].attributes('aria-label')).toBe("Playbook step of 'Morning round' · click to open its board");
    const sent = send.mock.calls.length;
    await marks[0].trigger('click');
    expect(open).toHaveBeenCalledExactlyOnceWith(new URL('playbooks.html#run=RUN-0a1b2c3d', location.href).href, 'tldrack-playbooks');
    expect(send).toHaveBeenCalledTimes(sent); // the row was not pressed
    await show({ session: 'fern-again' });
    expect(names()).toContain('fern-again');
    expect(names()).not.toContain('Water the fern');
    expect(view.find('button.row__role-mark').exists()).toBe(true);
    await show({ session: 'vc-2', auto_name: 'water-fern', lead: { run: null, open_decisions: 0 } });
    expect(view.findAll('.row__role-mark').map((mark) => mark.element.tagName)).toEqual(['BUTTON', 'SPAN']);
    await show({ session: 'vc-2', auto_name: 'water-fern', playbook: undefined }); // the switch is off
    expect(view.find('button.row__role-mark').exists()).toBe(false);
    expect(names()).toContain('water-fern');
    view.unmount();
});

test("a playbook's sessions stand under its title, whose mark opens the board", async () => {
    const { view, names } = list();
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    open.mockClear();
    const group = { playbook: 'P-0a1b2c3d', title: 'Morning round' };
    const run = { id: 'RUN-0a1b2c3d', done: 1, total: 3 };
    const chat = { session: 'vc-2', live: true, display: 'busy', state: 'busy', repo: 'project', lineage: { id: 'vc-2' } };
    const show = (playbook_group: object) => update({ sessions: [...rows.sessions, to_rack_session({ ...chat, playbook_group } as never)] });
    await show({ ...group, run });
    expect(names()).toEqual(expect.arrayContaining(['Morning round', 'vc-2']));
    const head = () => view.findAll('.row--session').find((row) => row.text().includes('Morning round'))!;
    expect(head().text()).toContain('1/3');
    expect(head().text()).not.toContain('parent closed');
    expect([head().classes(), head().find('.row__actions').exists(), head().find('.dot, .glyph').exists()]).toEqual([
        expect.not.arrayContaining(['row--dim']), false, false,
    ]); // prettier-ignore
    const sent = send.mock.calls.length;
    await head().trigger('click');
    expect(send).toHaveBeenCalledTimes(sent); // it is no session to show
    expect(open).toHaveBeenCalledOnce();
    open.mockClear();
    const mark = () => head().get('.row__role-mark');
    expect(mark().attributes('aria-label')).toBe("Playbook 'Morning round', 1 of 3 steps done · click to open its board");
    await mark().trigger('click');
    await show(group);
    await mark().trigger('click');
    expect(open.mock.calls.map(([url]) => String(url).split('#')[1])).toEqual(['run=RUN-0a1b2c3d', 'playbook=P-0a1b2c3d']);
    await head().get('.row__family-toggle').trigger('click');
    expect(names()).not.toContain('vc-2');
    expect(head().find('.family-fold').exists()).toBe(false);
    const over = to_rack_session({ ...chat, display: 'free', state: 'free', work_done: true, open_work: false, playbook_group: group } as never);
    await update({ sessions: [...rows.sessions, over] });
    const close_all = view.get('[title^="Close all"]');
    expect(close_all.attributes('title')).toContain('Close all 1 finished sessions');
    view.unmount();
});

test('an inferred job stays in Services while focused and leaves when an agent reports', async () => {
    const { view, names } = list();
    const job = { session: 'render-all', live: true, state: 'unknown', inferred_job: true, repo: 'project' } as const;
    await update({ focused: job.session, sessions: [...rows.sessions, job] });
    expect(view.get('.row--service .row__name').text()).toBe(job.session);
    const fold = view.get('.row__fold');
    expect(fold.text()).toContain('Services');
    await fold.trigger('click');
    expect(names()).toEqual(['beta', 'alpha']);
    await update({ sessions: [...rows.sessions, { session: job.session, live: true, state: 'attention', repo: 'project' }] });
    expect(names()).toContain(job.session);
    expect(view.find('.row--service').exists()).toBe(false);
    view.unmount();
});

test.each(['off', 'on'])('Paused counts sessions folded and open with stats %s', async (stats) => {
    localStorage.setItem('tldrack:rack-session-stats', stats);
    const { view, names } = list();
    const sessions = rows.sessions.map((s) => ({ ...s, paused: true, state: 'free' as const }));
    await update({ sessions });
    const fold = view.get('.row__fold');
    expect(fold.text()).toContain('Paused (2)');
    expect(names()).toHaveLength(0);
    await fold.trigger('click');
    expect(fold.text()).toContain('Paused (2)');
    expect(names()).toHaveLength(2);
    await update({ sessions: [sessions[0]] });
    expect(view.get('.row__fold').text()).toContain('Paused (1)');
    view.unmount();
});

test('the lead mark and accessible title distinguish listening, a held run and other jobs', async () => {
    const { view } = list();
    const lead = { run: 'R1', open_decisions: 0, wait_only: true as const };
    const hold = { at: 100, by: 'alpha', reason: 'break', waiting: { events: 0, questions: 0, blocking: 0, decisions: 0 } };
    const session = { session: 'alpha', live: true, state: 'background' as const, background_jobs: 1, lead };
    const glyph = () => view.get('.mark .glyph');
    await update({ sessions: [session] });
    expect(glyph().text()).toBe('👂');
    expect(glyph().attributes('aria-label')).toContain('Listening for worker updates');
    expect(view.text()).toContain('listening for updates');
    const held = { ...session, lead: { ...lead, hold } };
    await update({ sessions: [held] });
    expect(glyph().text()).toBe('💤');
    expect(glyph().attributes('title')).toContain('Run paused. Safe to close');
    expect(view.text()).toContain('run paused');
    await update({ sessions: [{ ...held, background_jobs: 2 }] });
    expect(glyph().text()).toBe('⏳');
    expect(glyph().attributes('aria-label')).toContain('2 background jobs');
    view.unmount();
});

test('a search temporarily reveals folded rows and Enter carries the query to history', async () => {
    const { view, names, open_history } = list();
    await update();
    expect(names()).toEqual(['beta', 'alpha']);
    const hidden = () => view.find('.row__directory-hidden');
    expect(hidden().exists()).toBe(false);
    await view.get('.row__directory-toggle').trigger('click');
    expect(names()).toEqual([]);
    expect(hidden().text()).toBe('2 hidden');
    const search = view.get('input[type=search]');
    await search.setValue('BET');
    expect(hidden().exists()).toBe(false);
    expect(names()).toEqual(['beta']);
    await search.trigger('keydown.enter');
    expect(open_history).toHaveBeenCalledWith('BET');
    await search.trigger('keydown.esc');
    expect(names()).toEqual([]);
    await view.get('.rack__star-filter').trigger('click');
    expect(names()).toEqual(['alpha']);
    expect(view.get('.rack__star-filter').attributes('aria-pressed')).toBe('true');
    await view.get('.rack__star-filter').trigger('click');
    expect(names()).toEqual([]);
});

test('a folded directory hides a session that asks, and its head says one needs you', async () => {
    const { view, names } = list();
    const session = (name: string, state: string) => ({ session: name, live: true, state, repo: 'project' });
    await update({ sessions: [session('quiet', 'free'), session('asks', 'free')] } as never);
    await view.get('.row__directory-toggle').trigger('click');
    expect(view.find('.row__directory-asks').exists()).toBe(false);
    // An ask that arrives under the fold changes the head, not the list.
    await update({ sessions: [session('quiet', 'free'), session('asks', 'attention')] } as never);
    expect(names()).toEqual([]);
    expect(view.get('.row__directory-hidden').text()).toBe('2 hidden');
    expect(view.get('.row__directory-asks').text()).toBe('1 needs you');
    await view.get('.row__directory-toggle').trigger('click');
    expect(names()).toEqual(['asks', 'quiet']);
    expect(view.find('.row__directory-asks').exists()).toBe(false);
});

test('a stage chip shows only the sessions whose branch stands there, and lets go when the last one leaves', async () => {
    const { view, names } = list();
    const tree = (stage: string, more = {}) => ({ path: '~/w/x', label: null, title: 'Worktree', stage, ...more });
    const session = (name: string, island?: object) => ({ session: name, live: true, state: 'free', repo: 'project', ...(island && { island }) });
    const sessions = [
        session('on-main'),
        session('no-pr', tree('create')),
        session('no-pr-too', tree('create')),
        session('green', tree('merge', { ready: true })),
        session('conflicted', tree('fix')),
    ];
    await update({ sessions } as never);
    const chips = () => view.findAll('.pr-stages__chip').map((chip) => chip.text().replace(/\s+/g, ' '));
    expect(chips()).toEqual(['NEEDS PR 2', 'FIX PR 1', 'MERGE 1']);
    await view.get('.row__directory-toggle').trigger('click');
    expect(names()).toEqual([]);
    const needs = view.get('.pr-stages__chip--create');
    await needs.trigger('click');
    expect(needs.attributes('aria-pressed')).toBe('true');
    expect(names().sort()).toEqual(['no-pr', 'no-pr-too']);
    // One stage at a time; and FIND searches inside it.
    await view.get('.pr-stages__chip--merge').trigger('click');
    expect(names()).toEqual(['green']);
    expect(view.get('.pr-stages__chip--merge').attributes('title')).toContain('(1 ready now)');
    await needs.trigger('click');
    await view.get('input[type=search]').setValue('too');
    expect(names()).toEqual(['no-pr-too']);
    await view.get('input[type=search]').setValue('');
    // Both got their PR: the filter lets go, and the folded list is back as it was.
    await update({ sessions: sessions.filter((row) => !row.session.startsWith('no-pr')) } as never);
    expect(chips()).toEqual(['FIX PR 1', 'MERGE 1']);
    expect(names()).toEqual([]);
    await update();
    expect(view.find('.pr-stages').exists()).toBe(false);
    view.unmount();
});

test('a press selects another session, then rename waits for the pane and validates the draft', async () => {
    const { view } = list();
    await update();
    const current = () => view.findAll('.row--focused[aria-current="true"] .row__name').map((name) => name.text());
    expect(current()).toEqual(['alpha']);
    await view.get('[aria-label="Show session beta in the terminal"]').trigger('click');
    expect(send.mock.calls.find(([action]) => action === 'select')?.[1]).toBe('beta');
    await update({ focused: 'beta', pane_loading: 'beta' });
    expect(current()).toEqual(['beta']);
    const loading = view.get('button.row__name--locked');
    expect(loading.attributes('aria-label')).toContain(loading.text());
    expect(loading.attributes('aria-label')).toContain('once the terminal is up');
    await loading.trigger('click');
    expect(view.find('.row__rename').exists()).toBe(false);
    await update({ focused: 'beta' });
    const input = view.get('.row__rename');
    await input.setValue('invalid name');
    await input.trigger('keydown', { key: 'Enter' });
    expect(view.get('.row__rename-error').text()).toBeTruthy();
    expect(send.mock.calls.some(([a]) => a === 'rename')).toBe(false);
    await input.setValue('better');
    await input.trigger('keydown', { key: 'Enter' });
    expect(send).toHaveBeenCalledWith('rename', 'beta', 'better');
    expect(view.find('.row__rename').exists()).toBe(false);
});

test('a ⚠️ the blind study holds offers no grade and no way to the study', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const { view } = list();
    const warned = { session: 'beta', live: true, state: 'free', repo: 'project' } as const;
    await update({ sessions: [{ ...warned, open_work: { p: 0.9 } }] });
    await view.get('button.mark__open-work').trigger('click');
    const answers = () => view.findAll('.mark__answers button').map((b) => b.attributes('aria-label'));
    expect(answers()).toEqual(['Seen, not now', 'Not open, Laya was wrong', 'Still open, Laya was right']);
    await update({ sessions: [{ ...warned, open_work: { p: 0.9, held: true } }] });
    expect(answers()).toEqual(['Seen, not now', 'Not open, clear the mark']);
    // The mark is right beside it: a press that led to grading the turn would tie the two together.
    const held = view.get('.mark__held');
    expect([held.text(), held.attributes('aria-label')]).toEqual(['HELD', 'Held for the blind study: it takes no grade here']);
    await held.trigger('click');
    expect(open).not.toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
    expect(view.find('.mark__answers').exists()).toBe(true);
    open.mockRestore();
    view.unmount();
});

test('a vanished row or a cancelled rename invalidates a pending kill confirmation', async () => {
    const { view } = list();
    await update({ sessions: [rows.sessions[0]] });
    const press = () => view.get('.row__btn--danger').trigger('click');
    await press();
    await update({ sessions: [], focused: null });
    await update({ sessions: [rows.sessions[0]] });
    await press();
    await view.get('.row__name').trigger('click');
    await view.get('.row__rename').trigger('keydown', { key: 'Escape' });
    await press();
    expect(send.mock.calls.some(([a]) => a === 'kill')).toBe(false);
    await press();
    expect(send.mock.calls.filter(([a]) => a === 'kill').map(([, name]) => name)).toEqual(['alpha']);
});

test('active profiles stay consecutive across launches, usage and every session row', async () => {
    const { view } = list();
    const shell = rows.profiles![0]!;
    const accounts = ['First', 'Second', 'Third'].map((label) => ({
        ...shell, id: label.toLowerCase(), label, kind: 'claude' as const,
    }));
    const [first, second, third] = accounts;
    const profiles = [first!, shell, second!, third!];
    const sessions = rows.sessions.map((row, i) => ({ ...row, profile: i ? 'third' : 'second' }));
    const launch_pick = { id: 'third', label: 'Third', reason: 'free', spent: false };
    const labels = (selector: string) => view.findAll(selector).map((node) => node.text());
    await update({ profiles, sessions, launch_pick });
    expect(labels('.rack__chip-label')).toEqual([]);
    await view.get('.rack__create-toggle').trigger('click');
    expect(labels('.rack__chip-label')).toEqual(['P1', 'P2', 'P3']);
    const row_codes = () => Object.fromEntries(view.findAll('.row--session').map(row => [row.get('.row__name').text(), row.get('.row__profile').text()]));
    expect(row_codes()).toEqual({ alpha: 'P2', beta: 'P3' });
    expect(view.get('.row__profile[title="Launched as Second"]').text()).toBe('P2');
    await update({ sessions, launch_pick, profiles: [first!, shell, { ...second!, paused: true },
        { ...third!, usage: { seven_day: { used_percentage: 24, resets_at: null }, age_seconds: 0 } }] });
    expect(labels('.rack__chip-label')).toEqual(['P1', 'P2']);
    expect(row_codes()).toEqual({ alpha: 'P3', beta: 'P2' });
    expect(view.get('.rack__chip-target').text()).toBe('→ P2');
    expect(labels('.rack__weekly-profile b')).toEqual(['—', '24%']);
    await view.get('[aria-label="More options for P2"]').trigger('click');
    await view.get('.rack__fork-btn').trigger('click');
    expect(view.get('.usage-dialog strong').text()).toBe('P2 · Third');
    expect(send.mock.calls.some(([action]) => action === 'new')).toBe(false);
    await view.get('.usage-dialog').trigger('close');
    const launch = view.get('[aria-label="Launch P2 Third"]');
    expect(launch.attributes('title')).toContain('Third');
    await launch.trigger('click');
    expect(send).toHaveBeenCalledWith('new', undefined, 'third');
    await view.get('.rack__profile-edit').trigger('click');
    expect(view.get('.rack__profiles').text()).toContain('P3 · Second');
    await update({ profiles, sessions: [rows.sessions[0]!, { ...rows.sessions[1]!, profile: 'shell' }] });
    expect(row_codes()).toEqual({ alpha: '—', beta: '>_' });
    view.unmount();
});

test('a move uses the target position through paused profiles and follows the saved order on every row', async () => {
    const { view } = list();
    const profiles = ['one', 'paused', 'two'].map(id => ({ ...rows.profiles![0], id, label: id, kind: 'claude' as const }));
    const sessions = rows.sessions.map((row, i) => ({ ...row, profile: i ? 'two' : 'one' }));
    const render = (order: string[]) => update({ profiles, sessions,
        profile_availability: { state: { paused: ['paused'], order, error: null }, error: null, saving: false, saved: false },
    });
    await render(['one', 'paused', 'two']);
    await view.get('.rack__create-toggle').trigger('click');
    await view.get('[data-profile-id="one"] button').trigger('keydown', { key: 'ArrowRight', altKey: true });
    expect(send).toHaveBeenCalledWith('profile_move', undefined, JSON.stringify({ profile: 'one', position: 3 }));
    await render(['paused', 'two', 'one']);
    expect(view.get('.rack__chip-label').text()).toBe('P1');
    expect(view.get('.row__profile[title="Launched as two"]').text()).toBe('P1');
    expect(view.get('.row__profile[title="Launched as one"]').text()).toBe('P2');
    expect(view.get('.rack__tile').attributes('data-profile-id')).toBe('two');
    view.unmount();
});

test('the launch tooltip distinguishes the plan, AUTO weight and five-hour exemption', async () => {
    const { view } = list();
    const profile = { ...rows.profiles![0], id: 'a', label: 'A', kind: 'claude' as const, subscription: 'max', capacity: 0.5 };
    await update({ profiles: [{ ...profile, five_hour_limit: false }] });
    await view.get('.rack__create-toggle').trigger('click');
    expect(view.get('.rack__chip').attributes('title')).toContain('claude max · AUTO weight ×0.5 · no 5h cap');
    await update({ profiles: [profile] });
    expect(view.get('.rack__chip').attributes('title')).not.toContain('no 5h cap');
    view.unmount();
});

test('a project image keeps the fold action, accessible name and text fallback', async () => {
    const { view, names } = list();
    const path = '/work/project';
    const icon = 'data:image/png;base64,test';
    const state = { directories: [{ label: 'Custom', path, icon }], default_path: path, bridge_path: path };
    await update({ launch_directories: { state, saving: false, error: null, saved: false } });
    const toggle = view.get('.row__directory-toggle');
    expect(toggle.get('img').attributes('alt')).toBe('project');
    expect(toggle.get('img').attributes('src')).toBe(icon);
    expect(toggle.text()).not.toContain('project');
    await toggle.trigger('click');
    expect(names()).toEqual([]);
    expect(toggle.attributes('title')).toBe('Expand project');
    await toggle.get('img').trigger('error');
    expect(toggle.text()).toContain('project');
    await toggle.trigger('click');
    expect(names()).toHaveLength(2);
});

test('a refreshed directory heading keeps its image when one session worked in another project', async () => {
    const { view } = list();
    const path = '/work/project';
    const directories = [
        { label: 'Project', path, icon: 'data:image/png;base64,one' },
        { label: 'Other', path: '/work/other', icon: 'data:image/png;base64,two' },
    ];
    const state = { directories, default_path: path, bridge_path: path };
    const launch_directories = { state, saving: false, error: null, saved: false };
    const sessions = rows.sessions.map((row) => ({ ...row, cwd: path }));
    await update({ sessions, launch_directories });
    const heading = () => view.get('.row__directory-toggle img').attributes('src');
    expect(heading()).toBe(directories[0].icon);
    const work_tree = { by: 'cd' as const, main: directories[1].path, path: '/trees/fix', branch: 'fix' };
    await update({ sessions: [sessions[0], { ...sessions[1], work_tree }], launch_directories });
    expect(heading()).toBe(directories[0].icon);
    expect(view.get('[aria-label="New session in Project"] img').attributes('src')).toBe(heading());
});

test('only a picked directory reveals profiles and the entire profile starts a session there', async () => {
    const { view } = list();
    const main = { label: 'Project', path: '/work/project' };
    const docs = { label: 'Docs', path: '/work/docs' };
    const profiles = [{ ...rows.profiles![0]!, id: 'agent', label: 'Agent', kind: 'claude' as const }];
    const show = (directories = [main, docs]) => update({
        profiles, launch_cwd: true, worktrees: [], lead: { runs: [] },
        launch_pick: { id: 'agent', label: 'Agent', reason: 'free', spent: false },
        launch_directories: {
            state: { directories, default_path: main.path, bridge_path: main.path },
            saving: false, error: null, saved: false,
        },
    });
    const pick = (label: string) => view.get(`[aria-label="New session in ${label}"]`).trigger('click');
    const more = () => view.get('[aria-label="More options for P1"]').trigger('click');
    await show();
    expect(view.find('.rack__tile').exists()).toBe(false);
    await pick('Project');
    await more();
    expect(view.get('.rack__fork').text()).toContain('Coordinator');
    await pick('Docs');
    expect(view.find('.rack__fork').exists()).toBe(false);
    expect(send).not.toHaveBeenCalled();
    await view.get('[aria-label="Launch P1 Agent"] b').trigger('click');
    expect(send.mock.calls.filter(([action]) => action === 'new')).toEqual([
        ['new', undefined, JSON.stringify({ profile: 'agent', cwd: docs.path })],
    ]);
    await view.get('[aria-label="Auto → Agent"]').trigger('click');
    expect(send).toHaveBeenLastCalledWith('new', undefined, JSON.stringify({ profile: 'auto', cwd: docs.path }));
    await pick('Docs');
    expect(view.find('.rack__tile').exists()).toBe(false);
    await pick('Docs');
    await more();
    await show([main]);
    expect(view.find('.rack__tile').exists()).toBe(false);
    await pick('Project');
    expect(view.find('.rack__fork').exists()).toBe(false);
    await more();
    await view.get('.rack__fork-island').trigger('keydown', { key: 'Escape' });
    expect(view.find('.rack__fork').exists()).toBe(false);
    await more();
    await view.findAll('.rack__fork-btn').find(button => button.text() === 'Coordinator')!.trigger('click');
    expect(send).toHaveBeenLastCalledWith('lead', undefined, JSON.stringify({ profile: 'agent' }));
    view.unmount();
});

test('launch requests name the chosen profile and directory, then a detached feed disables them', async () => {
    const { view } = list();
    const path = '/work/docs';
    const launch_directories = {
        state: { directories: [{ label: 'Docs', path }], default_path: path, bridge_path: path },
        saving: false,
        error: null,
        saved: false,
    };
    await update({ launch_directories, launch_cwd: true });
    await view.get('[aria-label="New session in Docs"]').trigger('click');
    await view.get('.rack__chip').trigger('click');
    expect(send).toHaveBeenCalledWith('new', undefined, JSON.stringify({ profile: 'shell', cwd: path }));
    await update({ launch_directories, launch_cwd: true, attached: false });
    expect(view.get('.rack__chip').attributes('disabled')).toBeDefined();
});

test('the window keeps a single live frame, follows focus and persists split choices', async () => {
    const view = mount(AgentRackWindow);
    const frame = view.get('iframe.rack-window__term');
    const arg = () => new URL(frame.attributes('src') ?? '').searchParams.get('arg');
    expect(frame.attributes('src')).toBe('about:blank');
    await update();
    await flushPromises();
    expect(arg()).toBe('alpha');
    expect(document.title).toContain('two agents');
    await update({ focused: 'beta' });
    expect(arg()).toBe('beta');
    expect(view.findAll('iframe.rack-window__term')).toHaveLength(1);
    // A terminal that said it is attached is switched by its fragment. What it says of a session it left is not heard.
    const src = () => frame.attributes('src') ?? '';
    const post = vi.fn();
    const terminal = { postMessage: post };
    Object.defineProperty(frame.element, 'contentWindow', { configurable: true, value: terminal });
    const attached = async (session: string) => {
        const said = new MessageEvent('message', { data: { type: MESSAGE_TERMINAL_ATTACHED, session } });
        Object.defineProperty(said, 'source', { value: terminal });
        window.dispatchEvent(said);
        await flushPromises();
    };
    await attached('alpha');
    await update({ focused: 'alpha' });
    expect(src()).not.toContain('#');
    await attached('alpha');
    expect(src()).not.toContain('#');
    const loaded = src();
    const switches = () => post.mock.calls.map(([data]) => data).filter((data) => data.type === MESSAGE_TERMINAL_SWITCH);
    await update({ focused: 'beta' });
    expect(src()).toBe(`${loaded}#arg=beta`);
    await view.findAll('button.row__name').find((button) => button.text() === 'alpha')!.trigger('click');
    await update({ focused: 'alpha' });
    expect(src()).toBe(`${loaded}#arg=alpha`);
    // Only the one that was pressed may take what is typed before it answers.
    expect(switches()).toEqual([
        { type: MESSAGE_TERMINAL_SWITCH, arg: 'beta', typed: false },
        { type: MESSAGE_TERMINAL_SWITCH, arg: 'alpha', typed: true },
    ]);
    // No bridge, no terminal: the page that comes after it has not said anything yet.
    await update({ focused: null });
    expect(src()).toBe('about:blank');
    await update({ focused: 'beta' });
    expect(src()).not.toContain('#');
    expect(switches()).toHaveLength(2);
    const grip = view.get('.rack-window__grip');
    await grip.trigger('keydown.right');
    expect(Number(localStorage.getItem(SPLIT_STORAGE_KEY))).toBeGreaterThan(0);
    await grip.trigger('keydown.home');
    await view.get('[aria-label="Quick view"]').trigger('click');
    const placement = view.get('.rack-window__placement select');
    await placement.setValue('under');
    expect(localStorage.getItem(CANVAS_LAYOUT_KEY)).toBe('under');
    const canvas = view.get('.canvas--under');
    await canvas.get('.canvas__grip').trigger('keydown.up');
    expect(localStorage.getItem(CANVAS_SIZE_KEY)).toContain('under_px');
    await placement.setValue('off');
    expect(view.find('.canvas').exists()).toBe(false);
    expect(arg()).toBe('beta');
    view.unmount();
    expect(dispose).toHaveBeenCalledOnce();
    expect(listeners.size).toBe(0);
});

test('the playbook title takes the terminal and canvas together, with the fold and the current terminal independent', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const view = mount(AgentRackWindow, {
        attachTo: document.body,
        global: {
            stubs: {
                PlaybooksPage: {
                    props: ['target'],
                    template: `<div>
                        <button class="back" @click="$emit('close')">Exit</button>
                        <button class="visit" @click="$emit('select', 'beta')">{{ target.run }}</button>
                    </div>`,
                },
            },
        },
    });
    const group = { playbook: 'P-0a1b2c3d', title: 'Morning round', run: { id: 'RUN-0a1b2c3d', done: 1, total: 2 } };
    const playbook = { playbook: group.playbook, title: group.title, run: group.run.id, step: 'fern', step_title: 'Water' };
    await update({ sessions: [rows.sessions[0]!, { ...rows.sessions[1]!, playbook_group: group, playbook, state: 'attention' }] });
    const frame = view.get('iframe.rack-window__term').element;
    const head = () => view.get('.row--playbook');
    await head().get('.row__family-toggle').trigger('click');
    expect(head().text()).toContain('! 1');
    expect(view.find('.rack-window__board').exists()).toBe(false);
    await head().get('.row__name').trigger('click');
    expect(head().attributes('aria-current')).toBe('true');
    expect(view.get('.visit').text()).toBe(group.run.id);
    expect(view.find('.canvas').exists()).toBe(false);
    expect(view.get('.rack-window__screen').isVisible()).toBe(false);
    await head().get('.row__family-toggle').trigger('click');
    await view.get('.visit').trigger('click');
    expect(send).toHaveBeenCalledWith('select', 'beta', undefined);
    await view.get('.row--child .row__role-mark').trigger('click');
    await view.get('.back').trigger('click');
    await head().trigger('click');
    await view.findAll('button.row__name').find((button) => button.text() === 'alpha')!.trigger('click');
    expect(view.find('.rack-window__board').exists()).toBe(false);
    expect(view.get('iframe.rack-window__term').element).toBe(frame);
    expect(view.get('.rack-window__screen').isVisible()).toBe(true);
    expect(open).not.toHaveBeenCalled();
    view.unmount();
});

test('both split grips announce their size and its range, and follow a key, a placement and the window', async () => {
    const view = mount(AgentRackWindow);
    const announced = (grip: string) => {
        const [now, min, max] = ['now', 'min', 'max'].map((name) => Number(view.get(grip).attributes(`aria-value${name}`) ?? Number.NaN));
        expect(view.get(grip).attributes('aria-valuetext')).toBe(`${now} pixels`);
        expect(now).toBeGreaterThanOrEqual(min!);
        expect(now).toBeLessThanOrEqual(max!);
        return { now: now!, min: min!, max: max! };
    };
    const [list_grip, canvas_grip] = ['.rack-window__grip', '.canvas__grip'] as const;
    const resize_to = async (width: number) => {
        vi.stubGlobal('innerWidth', width);
        window.dispatchEvent(new Event('resize'));
        await flushPromises();
    };
    await update();
    await resize_to(1600);
    const [rail, column] = [announced(list_grip), announced(canvas_grip)];
    expect(rail).toMatchObject({ min: 220, max: 1600 - column.now - TERM_MIN_PX });
    expect(column).toMatchObject({ min: CANVAS_MIN_COLUMN_PX, max: 1600 - rail.now - TERM_MIN_PX });

    await view.get(list_grip).trigger('keydown.right');
    expect(announced(list_grip).now).toBe(rail.now + 16);
    expect(announced(canvas_grip).max).toBe(column.max - 16);

    await resize_to(1400);
    expect(announced(list_grip).max).toBe(1400 - announced(canvas_grip).now - TERM_MIN_PX);

    await view.get('[aria-label="Quick view"]').trigger('click');
    await view.get('.rack-window__placement select').setValue('under');
    await flushPromises();
    expect(announced(canvas_grip).min).toBe(CANVAS_MIN_UNDER_PX);
    expect(announced(list_grip).max).toBe(1400 - TERM_MIN_PX);
    view.unmount();
});

test('a bridge that did not serve the page is named with its port, and a built page takes no other from a link', async () => {
    const link = `?remote=${encodeURIComponent('http://127.0.0.1:7781')}&bridge=${encodeURIComponent('http://127.0.0.1:7791')}`;
    window.history.replaceState(null, '', link);
    page_env.dev = true;
    const dev = mount(AgentRackWindow);
    await update();
    expect(dev.get('.rack-window__tag--remote').text()).toBe('127.0.0.1:7791');
    expect(dev.text()).toContain('SWITCH MACHINE');
    dev.unmount();
    page_env.dev = false; // the bridge serves this page: the link, and the machine an earlier link left stored
    const built = mount(AgentRackWindow);
    await update();
    expect(built.find('.rack-window__tag--remote').exists()).toBe(false);
    expect(localStorage.getItem(REMOTE_STORAGE_KEY)).toBeNull();
    built.unmount();
    window.history.replaceState(null, '', window.location.pathname);
});

test('a narrow rack exposes soft keys only on the terminal pane', async () => {
    vi.stubGlobal('matchMedia', (media: string) => ({ media, matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    const view = mount(AgentRackWindow);
    await update();
    const [list_button, terminal_button] = view.findAll('.mobilebar__panes button');
    await terminal_button.trigger('click');
    expect(view.findAll('.mobilebar__key').map((key) => key.text())).toEqual(['ESC', 'TAB', '^C', '↑', '↓']);
    await list_button.trigger('click');
    expect(view.find('.mobilebar__keys').exists()).toBe(false);
});

test('the canvas opens an activity breakdown, remembers its cutoff and can hide it', async () => {
    const view = mount(AgentRackWindow);
    await update();
    await vi.waitFor(() => expect(view.find('.activity-map .tools').exists()).toBe(true), { timeout: 5000 });
    const map = view.get('.activity-map');
    await map.get('.tools button').trigger('click');
    expect(map.findAll('ul li')).toHaveLength(10);
    await map.get('[aria-haspopup="dialog"]').trigger('click');
    expect(map.get('dialog img').attributes('src')).toMatch(/^data:image/);
    await map.get('select').setValue('5');
    expect(localStorage.getItem('tldrack:activity-limit')).toBe('5');
    const map_toggle = view.get('.canvas__view-toggle');
    await map_toggle.trigger('click');
    expect(view.find('.activity-map').exists()).toBe(false);
    expect(map_toggle.attributes('aria-pressed')).toBe('false');
    await map_toggle.trigger('click');
    expect(map_toggle.attributes('aria-pressed')).toBe('true');
    const grip = view.get('[aria-label="Resize Artifacts and activity map"]');
    await grip.trigger('keydown.up');
    expect(localStorage.getItem('tldrack:canvas-section-height:details')).toBeTruthy();
    await grip.trigger('keydown.home');
    expect(localStorage.getItem('tldrack:canvas-section-height:details')).toBeNull();
});

test('a FOR YOU session link selects the requesting agent through the canvas', async () => {
    const item = { id: 1, session: 'vc-6', lineage: null, text: 'Restart the server', context: '', asked: 1234, done: null };
    vi.mocked(fetch).mockImplementation(async (input) =>
        String(input).endsWith('/inbox/tasks') ? Response.json({ items: [item], requested: 1 }) : new Response('{}', { status: 404 })
    );
    const view = mount(AgentRackWindow);
    const sessions = [rows.sessions[0]!, { ...rows.sessions[1]!, session: item.session, auto_name: 'Login flow' }];
    await update({ sessions, focused: 'alpha', for_you_rev: '123456789abcdef020261218' });
    await flushPromises();
    const card = view.get('.canvas [aria-label="For you"]');
    const decisions = view.get('#' + canvas_slot_id(LEAD_DECISIONS_SLOT_ID, 'column')).element;
    expect(decisions.compareDocumentPosition(card.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card.text()).not.toContain(item.text);
    await card.get('.heading').trigger('click');
    expect(card.text()).toContain(item.text);
    expect(card.get('.session').text()).toContain('Login flow');
    expect(card.text()).not.toContain(item.session);
    await card.get('.session').trigger('click');
    expect(send).toHaveBeenCalledWith('select', item.session, undefined);
    // A press on the task opens that session too, and asks its terminal for the task's place,
    // again once the frame has loaded the session.
    const frame = view.get('iframe.rack-window__term');
    const post = vi.fn();
    Object.defineProperty(frame.element, 'contentWindow', { value: { postMessage: post } });
    send.mockClear();
    await card.get('.task').trigger('click');
    expect(send).toHaveBeenCalledWith('select', item.session, undefined);
    const find = { type: MESSAGE_TERMINAL_FIND, session: item.session, text: item.text };
    expect(post).toHaveBeenLastCalledWith(find, '*');
    post.mockClear();
    await frame.trigger('load');
    expect(post).toHaveBeenCalledWith(find, '*');
});

const asking = (id: string): RackPayload['settings_requests'] => ({
    client: null,
    requests: [
        {
            request: {
                id, session: 'alpha', lineage: 'L-1', reason: 'why', state: 'open', created_at: 1, expires_at: 2, closed_at: null, settled: false, restart_due: false,
                lines: [
                    {
                        key: 'lamp', seen: false, asked: true, gone: false, now: false, title: 'Lamp', does: null, cost: null, marks: [], applies: 'now',
                        pending: false, scope: 'bridge', client: null, device: null, outcome: null, note: null,
                    },
                ],
            },
            pressing: null,
            problem: null,
        },
    ],
});

async function place_canvas(layout: 'under' | 'column' | 'off') {
    localStorage.setItem(CANVAS_LAYOUT_KEY, layout);
    window.dispatchEvent(new StorageEvent('storage', { key: CANVAS_LAYOUT_KEY, newValue: layout }));
    await flushPromises();
}

test('a settings request stays in sight when the canvas moves, and heads the list when it goes', async () => {
    localStorage.setItem(CANVAS_LAYOUT_KEY, 'column');
    const view = mount(AgentRackWindow, { attachTo: document.body });
    await update({ settings_requests: asking('r1') });
    await vi.dynamicImportSettled();
    await flushPromises();
    const card = () => document.querySelectorAll('[data-request="r1"]');
    const slot = (layout: 'column' | 'under') => document.getElementById(canvas_slot_id(SETTINGS_REQUESTS_SLOT_ID, layout));
    expect(slot('column')?.contains(card()[0]!)).toBe(true);
    const drawn = card()[0];
    for (const layout of ['under', 'column', 'off', 'under'] as const) {
        await place_canvas(layout);
        expect(card()).toHaveLength(1);
        expect(card()[0], 'the same card, with its ticks').toBe(drawn);
        if (layout === 'off') expect(document.querySelector('.canvas')?.contains(drawn!) ?? false).toBe(false);
        else expect(slot(layout)?.contains(drawn!)).toBe(true);
    }
    view.unmount();
});

test('a settings request that was reviewed hides neither the next one nor a worker that is blocked', async () => {
    const view = mount(AgentRackWindow, { attachTo: document.body });
    const show = (id: string, blocked = false) =>
        update({
            sessions: [{ ...rows.sessions[0]!, asks_settings: id }, rows.sessions[1]!] as RackPayload['sessions'],
            task_groups: (blocked ? [{ workers: [{ session: 'alpha', stage: 'blocked' }] }] : []) as unknown as RackPayload['task_groups'],
        });
    const count = () => view.findAll('button').find((each) => each.text().startsWith('Needs you'))!.text().replace(/\D/g, '');
    const review = async () => {
        await view.findAll('button').find((each) => each.text().startsWith('Needs you'))!.trigger('click');
        await view.get('dialog input[type=checkbox]').setValue(true);
        await view.findAll('dialog button').find((each) => /reviewed/i.test(each.text()))!.trigger('click');
    };
    await show('r1');
    expect(count()).toBe('1');
    await review();
    expect(count()).toBe('0');
    await show('r2');
    expect(count()).toBe('1');
    await review();
    await show('r2', true);
    expect(count()).toBe('1');
    view.unmount();
});

test('the rack and teleported plan share the map switch, and blocked windows leave the terminal alone', async () => {
    const open = vi.fn(() => null);
    vi.stubGlobal('open', open);
    let enabled = false;
    vi.mocked(fetch).mockImplementation(async (input) =>
        new URL(String(input), location.href).pathname === '/features'
            ? Response.json({ features: enabled ? [{ key: 'project_map', on: true }] : [] })
            : new Response('{}', { status: 404 })
    );
    const view = mount(AgentRackWindow, { attachTo: document.body });
    const id = 'R0101-beef';
    const worker = { run: id, step: 'S1' };
    const lead = { runs: [{ id, title: 'Paper boats', steps: [], decisions: [], state: 'open' }] } as unknown as RackPayload['lead'];
    await update({ sessions: [{ ...rows.sessions[0], worker }, rows.sessions[1]], lead });
    await vi.waitFor(() => expect(view.get('#' + canvas_slot_id(PLAN_SLOT_ID, 'column')).text()).toContain('Paper boats'));
    await place_canvas('under');
    expect(view.get('#' + canvas_slot_id(PLAN_SLOT_ID, 'under')).text()).toContain('Paper boats');
    await place_canvas('column');
    const buttons = () => view.findAll('button').filter(button => button.text().startsWith('PROJECT MAP'));
    expect(buttons()).toHaveLength(0);
    enabled = true;
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(buttons()).toHaveLength(2));
    expect(view.get('#' + canvas_slot_id(PLAN_SLOT_ID, 'column')).get('.plan__map').text()).toContain(id);
    expect(vi.mocked(fetch).mock.calls.some(([input]) => new URL(String(input), location.href).pathname === '/map')).toBe(false);
    send.mockClear();
    for (const button of buttons()) {
        await button.trigger('click');
        expect(document.activeElement).toBe(button.element);
    }
    expect(open).toHaveBeenCalledTimes(2);
    expect(send).not.toHaveBeenCalled();
    expect(view.findAll('[role=alert]').filter(item => item.text().includes('Allow popups'))).toHaveLength(2);
    view.unmount();
});

test('a rack run waits for a project choice and a miss names that project without opening another run', async () => {
    const projects = [{ id: 'prj-aaaaaaaaaaaa', label: 'Paper boats' }, { id: 'prj-bbbbbbbbbbbb', label: 'Gliders' }];
    const chosen = projects[1];
    const requests: object[] = [];
    vi.mocked(fetch).mockImplementation(async (_input, init) => {
        const request = JSON.parse(String(init?.body));
        requests.push(request);
        return Response.json(request.op === 'projects' ? { projects } : { project: chosen, runs: [], next_before: null });
    });
    vi.stubGlobal('open', vi.fn(() => ({ sessionStorage, location, focus: vi.fn() })));
    expect(open_project_map(new MouseEvent('click'), 'R0101-abcd')).toBe(true);
    const page = mount(ProjectMapPage);
    await flushPromises();
    expect(page.text()).toContain('Choose the project for this run.');
    expect(requests).toEqual([{ op: 'projects' }]);
    await page.get('select').setValue(chosen.id);
    await flushPromises();
    expect(requests).toEqual([{ op: 'projects' }, { op: 'projects' }, { op: 'runs', project: chosen.id }]);
    expect(page.text()).toContain('This run is not in Gliders.');
    expect(page.find('article, #map-runs').exists()).toBe(false);
    expect(location.hash).toBe('');
    page.unmount();
});

test('a second press keeps the project this window shows, and a run it does not hold asks again', async () => {
    const projects = [{ id: 'prj-aaaaaaaaaaaa', label: 'Paper boats' }, { id: 'prj-bbbbbbbbbbbb', label: 'Gliders' }];
    const chosen = projects[1];
    const held = { source: 'src-aaaaaaaaaaaaaaaa', run: 'R0101-abcd', title: 'Fold a glider', started_at: 1, ended_at: 2, read: false, record: null };
    vi.mocked(fetch).mockImplementation(async (_input, init) => {
        const { op } = JSON.parse(String(init?.body));
        return Response.json(op === 'projects' ? { projects } : { project: chosen, runs: [held], next_before: null });
    });
    vi.stubGlobal('open', vi.fn(() => ({ sessionStorage, location, focus: vi.fn() })));
    // Each press loads the named window again, at an address with no project.
    const press = async (run: string) => {
        history.replaceState(null, '', '/');
        expect(open_project_map(new MouseEvent('click'), run)).toBe(true);
        const page = mount(ProjectMapPage);
        await flushPromises();
        return page;
    };
    const asked = await press(held.run);
    expect(asked.text()).toContain('Choose the project for this run.');
    await asked.get('select').setValue(chosen.id);
    await flushPromises();
    expect(asked.get('#map-runs').text()).toContain(held.title);
    asked.unmount();

    const again = await press(held.run);
    expect(again.get('#map-runs').text()).toContain(held.title);
    expect(location.hash).toBe('#project=' + chosen.id);
    again.unmount();

    const other = await press('R0101-beef');
    expect(other.text()).toContain('Choose the project for this run.');
    expect(other.find('#map-runs').exists()).toBe(false);
    other.unmount();
    const after = await press(held.run);
    expect(after.text(), 'the picker shows no project, so none is kept').toContain('Choose the project for this run.');
    after.unmount();
    history.replaceState(null, '', '/');
});

test('MARK COMPLETE on the opened plan sends the state asked for, and nothing once the rack is frozen', async () => {
    const view = mount(AgentRackWindow, { attachTo: document.body });
    const plan = {
        key: 'bbbbbbbbbbbbbbbb',
        path: '/work/plan.html',
        synced_at: 100,
        followers: ['L-1'],
        has_page: true,
        completed_at: null as number | null,
        plan: vectors.base,
        view: { wave: {}, status: {}, progress: { done: 1, doing: 0, ready: 3, waiting: 0, dropped: 0, owed: 4 } },
    };
    const sessions = [{ ...rows.sessions[0]!, lineage: { id: 'L-1' } }, rows.sessions[1]!] as RackPayload['sessions'];
    const show = (completed_at: number | null, attached = true) =>
        update({ sessions, attached, plans: { plans: [{ ...plan, completed_at }] } as RackPayload['plans'] });
    await show(null);
    await flushPromises();
    const slot = view.get('#' + canvas_slot_id(PLAN_SLOT_ID, 'column'));
    // On the opened plan too: its own page is confined, so the button sits in the dialog's head.
    await vi.waitFor(() => expect(slot.find('.plan__title').exists()).toBe(true));
    await slot.get('.plan__title').trigger('click');
    const in_dialog = () => slot.findAll('dialog header button')[0]!;
    expect(in_dialog().text()).toBe('MARK COMPLETE');
    send.mockClear();
    await in_dialog().trigger('click');
    expect(send).toHaveBeenCalledWith('plan_complete', undefined, JSON.stringify({ key: plan.key, completed: true }));
    await show(1_764_300_000);
    expect(in_dialog().text()).toBe('REOPEN');
    expect(slot.text()).toContain('3 steps not done');
    // The button has just changed what it does: it takes no press for a moment.
    await vi.waitFor(() => expect(slot.get('.plan__mark-btn').attributes('aria-disabled')).toBe('false'));
    await slot.get('.plan__mark-btn').trigger('click');
    expect(send).toHaveBeenLastCalledWith('plan_complete', undefined, JSON.stringify({ key: plan.key, completed: false }));
    await show(null, false);
    expect(slot.get('.plan__mark-btn').attributes('disabled')).toBeDefined();
});

test('changing Terminal FX never replaces the iframe and the master switch suppresses the layer', async () => {
    const view = mount(AgentRackWindow, {attachTo: document.body});
    await update();
    const frame = view.get<HTMLIFrameElement>('iframe.rack-window__term').element;
    const key = 'tldrack:terminal-fx-v1';
    window.dispatchEvent(new StorageEvent('storage',{key,newValue:JSON.stringify({preset:'precision'})}));
    await nextTick();
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(view.find('.terminal-fx').exists()).toBe(true);
    const point = async (origin:string,focus:number) => {
        window.dispatchEvent(new MessageEvent('message',{origin,source:frame.contentWindow,data:{type:'tldrack-terminal-fx',focus}}));
        await nextTick();
    };
    await point('https://elsewhere.example',.5);
    expect(view.find('.fx-focus').exists()).toBe(false);
    await point(new URL(frame.src).origin,1.2);
    expect(view.find('.fx-focus').exists()).toBe(false);
    await point(new URL(frame.src).origin,.4);
    expect(view.get('.fx-focus').attributes('style')).toContain('40%');
    window.dispatchEvent(new StorageEvent('storage',{key:'tldrack:rack-prefs-v1',newValue:JSON.stringify({office:false,effects:false})}));
    await nextTick();
    expect(view.find('.terminal-fx').exists()).toBe(false);
    expect(view.get('iframe.rack-window__term').element).toBe(frame);
    view.unmount();
});

test('rack views keep one terminal, profile usage, both lower sections and the project layout', async () => {
    const view = mount(AgentRackWindow, { attachTo: document.body, global: { stubs: { AgentOfficeView: true } } });
    const frame = view.get('iframe.rack-window__term').element;
    const profile = { ...rows.profiles![0], id: 'a', label: 'A', kind: 'claude' as const,
        usage: { seven_day: { used_percentage: 41, resets_at: null }, five_hour: { used_percentage: 15, resets_at: null }, age_seconds: 1 } };
    const sessions = rows.sessions.map(row => ({ ...row, profile: 'a', context_left: 68 }));
    const problems = { open: 2, fix_waits: 0, came_back: 0 };
    const findings = { status: 'ready', counts: { open: 2, deferred: 0, resolved: 0, dismissed: 0, problems } } as const;
    await update({ profiles: [profile], sessions, devices: [], review_counts: { findings, lessons: { status: 'off' } } });
    await vi.dynamicImportSettled(); // the panel of counts loads on demand
    const click = (selector: string) => view.get(selector).trigger('click');
    const command = async (label: string) => {
        await click('[aria-label=Commands]');
        const input = view.get('.chooser input');
        await input.setValue(label);
        await input.trigger('keydown.enter');
    };
    expect(view.get('.terminal-info').text()).toContain('68% context left');
    expect(view.get('.terminal-info b').text()).toBe('P1');
    expect(view.get('.terminal-info b').attributes('title')).toBe('A');
    expect(view.find('.rack__weekly-profile').exists()).toBe(false);
    await click('.workspace button:nth-child(2)');
    await nextTick();
    expect(view.get('.rack-window__list').isVisible()).toBe(false);
    expect(view.get('.focus-usage .rack__weekly-profile--current').text()).toContain('41%');
    expect(view.get('.focus-usage .rack__chip-label').text()).toBe('P1');
    await click('.focus-usage .rack__weekly-profile');
    expect(view.get('.usage-dialog').text()).toContain('15% used');
    await click('.usage-dialog button');
    await view.get('.usage-dialog').trigger('close');
    await click('.quiet');
    await command('save project');
    await click('.columns');
    await click('.quiet');
    expect(view.get('.canvas--column').isVisible()).toBe(true);
    expect(view.get('.section-band__body').findAll('section').map(item => item.classes()[0])).toEqual(['review-counts', 'rack__devices']);
    await command('restore project');
    expect(view.get('.quiet').attributes('aria-pressed')).toBe('true');
    expect(view.get('.rack-window__list').isVisible()).toBe(false);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await nextTick();
    expect(view.get('.rack-window__list').isVisible()).toBe(true);
    await click('.workspace button:first-child');
    expect(view.get('.rack-window__screen').isVisible()).toBe(false);
    await click('.workspace button:first-child');
    expect(view.get('.rack-window__screen').isVisible()).toBe(true);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '3' }));
    await nextTick();
    expect(view.get('.workspace button:first-child').attributes('aria-pressed')).toBe('true');
    await click('.columns');
    await click('.canvas__view-toggle:nth-child(2)');
    expect(view.find('agent-office-view-stub').exists()).toBe(false);
    await click('.canvas__view-toggle:nth-child(2)');
    view.getComponent({ name: 'AgentOfficeView' }).vm.$emit('focus');
    await nextTick();
    expect(view.get('.rack-window__list').isVisible()).toBe(false);
    await command('Toggle 3 columns');
    expect(view.get('iframe.rack-window__term').element).toBe(frame);
    await command('Needs you');
    expect(view.get('.chooser').text()).toContain('No requests waiting');
    await click('.chooser header button');
    await command('Search conversation history');
    await vi.dynamicImportSettled();
    expect(view.findComponent({ name: 'AgentHistoryPane' }).exists()).toBe(true);
    view.unmount();
});

test('requests are acknowledged locally and new asks from the same session return to the queue', async () => {
    const view = mount(AgentRackWindow);
    const ask = { ...rows.sessions[0], state: 'attention' as const, message: 'Ready?' };
    const sessions = [ask, rows.sessions[1]];
    await update({ sessions: [{ ...ask, paused: true, pause_seen: true }, sessions[1]], focused: 'beta' });
    expect(view.get('.asks b').text()).toBe('0');
    await update({ sessions, focused: 'beta' });
    expect(view.get('.asks b').text()).toBe('1');
    await view.get('.asks').trigger('click');
    expect(view.get('.request').text()).toContain('Ready?');
    const batch = async () => {
        await view.get('.batch button').trigger('click');
        await view.get('.batch button:nth-child(2)').trigger('click');
    };
    await batch();
    await update({ sessions, focused: 'beta' });
    expect(view.get('.asks b').text()).toBe('0');
    await view.get('.batch button:last-child').trigger('click');
    await batch();
    await update({ sessions: [{ ...ask, message: 'Which branch?' }, sessions[1]], focused: 'beta' });
    expect(view.get('.asks b').text()).toBe('1');
    expect(send).not.toHaveBeenCalled();
    await view.get('.request button').trigger('click');
    expect(send).toHaveBeenCalledWith('select', 'alpha', undefined);
    await update();
    expect(view.find('.request').exists()).toBe(false);
    view.unmount();
});

test('previous skips ended sessions and command shortcuts leave search typing alone', async () => {
    const view = mount(AgentRackWindow, { attachTo: document.body });
    await update();
    await update({ focused: 'beta' });
    const key = async (key: string, target: EventTarget = window) => {
        target.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey: key === 'P', bubbles: true }));
        await nextTick();
    };
    expect(view.get('.recent').text()).toContain('alpha');
    await key('P');
    expect(send).toHaveBeenCalledWith('select', 'alpha', undefined);
    await key('/', view.get('.rack input[type=search]').element);
    expect(HTMLDialogElement.prototype.showModal).not.toHaveBeenCalled();
    await key('/');
    expect(HTMLDialogElement.prototype.showModal).toHaveBeenCalledOnce();
    await view.get('.chooser input').setValue('beta');
    await view.get('.result').trigger('click');
    expect(send).toHaveBeenCalledWith('select', 'beta', undefined);
    await update({ sessions: [{ ...rows.sessions[0], live: false }, rows.sessions[1]], focused: 'beta', attached: false });
    expect(view.find('.recent').exists()).toBe(false);
    expect(view.get('.result').attributes('disabled')).toBeDefined();
    view.unmount();
});

test('the offscreen session shortcut returns to the current row', async () => {
    let resized!: () => void;
    vi.stubGlobal('ResizeObserver', class {
        private notify: () => void;
        constructor(notify: () => void) {
            this.notify = notify;
        }
        observe(target: Element) {
            if (target.matches('.rack__list')) resized = this.notify;
        }
        unobserve() {}
        disconnect() {}
    });
    const schedule = vi.fn((_fn: FrameRequestCallback) => 42);
    vi.stubGlobal('requestAnimationFrame', schedule);
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    const { view } = list();
    await update();
    const scroll = view.get('.rack__list');
    Object.defineProperty(scroll.element, 'clientHeight', { value: 150 });
    vi.spyOn(scroll.element, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 10, 300, 150));
    const rect = vi.spyOn(view.get('.row--focused').element, 'getBoundingClientRect');
    rect.mockReturnValue(new DOMRect(0, 200, 300, 30));
    schedule.mockClear();
    resized();
    resized();
    expect(schedule).toHaveBeenCalledOnce();
    schedule.mock.calls[0][0](0);
    await nextTick();
    expect(view.get('.rack__jump').text()).toContain('↓ alpha');
    await view.get('.rack__jump').trigger('click');
    expect(HTMLElement.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'center' });
    rect.mockReturnValue(new DOMRect(0, 50, 300, 30));
    await scroll.trigger('scroll');
    expect(view.find('.rack__jump').exists()).toBe(false);
    resized();
    view.unmount();
    expect(cancelAnimationFrame).toHaveBeenCalledWith(42);
});

test('density changes spacing while keeping session emojis and worktree status words', async () => {
    const { view } = list();
    const cases = [
        ['attention', '🙋', { pr_state: 'none' }, 'NO PR'],
        ['busy', '🤔', { pr_state: 'open' }, 'PR OPEN'],
        ['done', '💬', { pr_state: 'merged' }, '✓ PR MERGED'],
        ['background', '⏳', { pr_state: 'closed' }, 'PR CLOSED'],
        ['free', '○', { landed: true }, '✓ LANDED'],
        ['busy', '🤔', { pr: 'handled' }, 'PR OPEN / MERGED'],
        ['free', '○', { idle: true }, 'NOTHING TO PR'],
        ['busy', '🤔', {}, 'PR UNKNOWN'],
    ] as const;
    const sessions = cases.map(([state, , island], i) => ({
        session: 'session-' + i, live: true, state, repo: 'project',
        island: { path: '~/w/' + i, title: 'Worktree ' + i, label: i ? 'feat/test-' + i : null, ...island },
    }));
    await update({ sessions, focused: 'session-0' });
    await view.get('[aria-label="Quick view"]').trigger('click');
    for (const density of ['dense', 'compact', 'comfortable']) {
        await view.get('#rack-density').setValue(density);
        const list_rows = view.findAll('.row--session');
        expect(list_rows).toHaveLength(cases.length);
        for (const [i, [, emoji, , status]] of cases.entries()) {
            const row = list_rows.find(item => item.get('.row__name').text() === sessions[i].session)!;
            expect(row.get('.mark .glyph').text()).toBe(emoji);
            expect(row.get('.island__status').text()).toBe(status);
            expect(row.get('.island').attributes('aria-label')).toContain('Worktree ' + i);
            // In the name's own cell, so the two share a line wherever both fit.
            expect(row.find('.row__title > .island').exists()).toBe(true);
            if (i) expect(row.get('.island__label').text()).toBe('feat/test-' + i);
        }
    }
    view.unmount();
});

test('the handoff keeps an idle coordinator visible and only suggests closing its idle planner', async () => {
    const { view, names } = list();
    const planner = { session: 'writer', state: 'free', live: true, lineage: { id: 'author', purpose: 'plan' } } as const;
    const coordinator = { session: 'coordinator', state: 'free', live: true, lineage: { id: 'lead' }, lead: { run: 'R7', open_decisions: 0 } } as const;
    const key = 'bbbbbbbbbbbbbbbb';
    const handoff = {
        focused: null,
        plans: { plans: [{ key, followers: ['author', 'lead'] }] } as RackPayload['plans'],
        lead: { runs: [{ id: 'R7', state: 'open', lead_live: true, lead_session: 'coordinator', plan_key: key }] } as RackPayload['lead'],
    };
    const show = (extra: Partial<RackPayload['sessions'][number]>) =>
        update({ ...handoff, sessions: [coordinator, { ...planner, ...extra }] });
    for (const state of ['busy', 'background', 'attention', 'unknown'] as const) {
        await show({ state });
        expect(view.find('.row__handoff').exists()).toBe(false);
    }
    await show({ open_work: { p: 0.9 } });
    expect(view.find('.row__handoff').exists()).toBe(false);
    await show({ state: 'done' });
    expect(view.get('.row__handoff').text()).toBe('Close?');
    await show({});
    expect(names()).toEqual(['writer', 'coordinator']);
    const author = view.get('.row--family');
    expect(author.get('.row__handoff').attributes('title')).toContain('coordinator');
    expect(view.get('.row--child .row__name').text()).toBe('coordinator');
    const close = () => author.get('.row__btn--danger').trigger('click');
    expect(send).not.toHaveBeenCalled();
    await close();
    expect(send).not.toHaveBeenCalled();
    expect(author.find('.row__handoff').exists()).toBe(false);
    expect(author.get('.row__btn--armed').text()).toBe('CLOSE?');
    await close();
    expect(send.mock.calls.filter(([action]) => action !== 'metric')).toEqual([['kill', 'writer', undefined]]);
    await update({ ...handoff, sessions: [coordinator] });
    expect(names()).toEqual(['coordinator']);
    expect(view.find('.row--child').exists()).toBe(false);
    view.unmount();
});

describe('the session that the address asks for', () => {
    const asked = (state: NonNullable<RackPayload['asked']>['state']) => ({ focused: null, asked: { session: 'boats-12', state } });
    const CLOSED = { count: 1, open: false, rows: null };
    const actions = () => send.mock.calls.filter(([action]) => action !== 'metric');

    test('is said in the place of the terminal, which shows no other, and a press on a row ends it', async () => {
        const view = mount(AgentRackWindow);
        await update(asked('ended'));
        const message = view.get('.rack-window__screen .asked');
        expect(message.get('[role=status]').text()).toContain('boats-12 is not running');
        expect(message.text()).toContain('No other session was opened in its place.');
        expect(view.get('iframe.rack-window__term').attributes('src')).toBe('about:blank');
        expect(view.find('.row--focused').exists()).toBe(false);
        await view.findAll('.row__name').find((name) => name.text() === 'beta')!.trigger('click');
        expect(actions()).toEqual([['select', 'beta', undefined]]);
        await update({ focused: 'beta' });
        expect(view.find('.asked').exists()).toBe(false);
        view.unmount();
    });

    test('is offered when the name is in use again, and waited for without a way on while nothing is known', async () => {
        const view = mount(AgentRackWindow);
        for (const [state, title] of [['looking', 'Looking for boats-12'], ['starting', 'boats-12 is starting']] as const) {
            await update(asked(state));
            expect(view.get('.asked h2').text()).toBe(title);
            expect(view.find('.asked button').exists()).toBe(false);
        }
        await update(asked('later'));
        expect(view.get('.asked').text()).toContain('It was not opened.');
        await view.findAll('.asked button').find((button) => button.text() === 'Open boats-12')!.trigger('click');
        expect(actions()).toEqual([['select', 'boats-12', undefined]]);
        view.unmount();
    });

    test('leads to the closed sessions, where the rack has any, and to the search of every conversation', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({ media, matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
        const view = mount(AgentRackWindow);
        const way = (words: string) => view.findAll('.asked button').find((button) => button.text() === words);
        await update(asked('ended'));
        expect(way('Recently closed sessions')).toBeUndefined();
        expect(view.find('.mobilebar__keys').exists()).toBe(false); // they would type into nothing
        await update({ ...asked('ended'), closed: CLOSED });
        await way('Recently closed sessions')!.trigger('click');
        expect(actions()).toEqual([['closed', undefined, undefined]]);
        expect(view.get('.rack-window__body').classes()).not.toContain('rack-window__body--show-term'); // a phone shows the list
        await update({ ...asked('ended'), closed: { ...CLOSED, open: true } });
        await way('Recently closed sessions')!.trigger('click');
        expect(actions()).toEqual([['closed', undefined, undefined]]); // it is open: a second press would close it
        await way('Search conversations for this name')!.trigger('click');
        await vi.waitFor(() => expect((view.get('.history__search').element as HTMLInputElement).value).toBe('boats-12'));
        pane!.arrive!(); // another link in this tab
        await nextTick();
        expect(view.find('.history__search').exists()).toBe(false);
        expect(view.get('.rack-window__body').classes()).toContain('rack-window__body--show-term');
        view.unmount();
    });
});
