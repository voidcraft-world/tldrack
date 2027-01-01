import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { map_idea_reply_schema, map_select_reply_schema } from '@tldrack/schemas/project-map.ts';
import fixture from '../../../schemas/tests/fixtures/project-map.json';
import IdeasTab from '../../src/findings-page/IdeasTab.vue';
import { idea_hash } from '../../src/project-map/address.ts';
import IdeaActions from '../../src/project-map/IdeaActions.vue';

const reply = (op: string) => fixture.exchange.find((step) => step.request.op === op && step.status === 200)!.reply;
const sample = map_select_reply_schema.parse(reply('select'));
const pin = map_idea_reply_schema.parse(reply('pin')).idea;
const draft = map_idea_reply_schema.parse(reply('propose')).idea;
const project = pin.project;
const selection = { project, ref: null, known_at: null };
const latest = { ...pin, rev: draft.rev + 1, title: 'Question changed by another window' };

afterEach(() => {
    history.replaceState(null, '', '/');
    vi.restoreAllMocks();
});

test('a missing acknowledgement repeats only the identical pin, even after a second press', async () => {
    const sent: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        sent.push(String(init.body));
        if (sent.length === 1) throw new Error('lost reply');
        return Response.json({ ok: true, idea: pin, replayed: true });
    });
    const view = mount(IdeaActions, { props: { project, origin: pin.origin! }, attachTo: document.body });
    await view.get('[data-action=pin]').trigger('click');
    await view.get('input').setValue(pin.title);
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(view.get('[role=alert]').text()).toContain('unconfirmed');
    expect(view.get('fieldset').attributes()).toHaveProperty('disabled');
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(sent).toHaveLength(2);
    expect(sent[1]).toBe(sent[0]);
    expect(JSON.parse(sent[0])).toMatchObject({ op: 'pin', project, title: pin.title, origin: pin.origin });
    expect(view.emitted('pinned')).toHaveLength(1);
    expect(view.get('a').attributes('href')).toBe('findings.html' + idea_hash(project, pin.id));
});

test('a stale edit shows the new revision beside the input and another decision is required to save', async () => {
    history.replaceState(null, '', idea_hash(project, pin.id));
    const writes: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        const request = JSON.parse(String(init.body));
        if (request.op === 'projects') return Response.json({ projects: [sample.project] });
        if (request.op === 'select') {
            const records = writes.length ? [latest, draft] : [draft, pin];
            return Response.json({ ...sample, rev: latest.rev, read_at: 2000000, selection, records, edges: [], absent: [], next_before: null });
        }
        writes.push(String(init.body));
        if (writes.length === 1) return Response.json({ ok: false, code: 'stale_rev', error: 'Conflict', current: latest }, { status: 409 });
        return Response.json({ ok: true, idea: latest, replayed: false });
    });
    const page = mount(IdeasTab, { attachTo: document.body });
    await flushPromises();
    expect(page.get('article h3').text()).toBe(pin.title);
    expect(page.findAll('.queue__row[tabindex="0"]')).toHaveLength(1);
    await page.get('[data-action=edit]').trigger('click');
    await page.get('input').setValue('Keep my question?');
    await page.get('form').trigger('submit');
    await flushPromises();
    expect(page.get('article h3').text()).toBe(latest.title);
    expect(page.get('[role=alert]').text()).toContain('Changed elsewhere');
    expect(page.get('input').element.value).toBe('Keep my question?');
    await page.get('form').trigger('submit');
    expect(writes).toHaveLength(1);
    await page.get('form button').trigger('click');
    expect(writes).toHaveLength(1);
    await page.get('form').trigger('submit');
    await flushPromises();
    const [first, second] = writes.map((body) => JSON.parse(body));
    expect(first.if_rev).toBe(pin.rev);
    expect(second.if_rev).toBe(latest.rev);
    expect(second.press).not.toBe(first.press);
    expect(second.changes).toEqual({ title: 'Keep my question?' });
    await page.get(`[data-item="${draft.id}"]`).trigger('click');
    expect(page.get('article h3').text()).toBe(draft.title);
    expect(page.get('[data-action=accept]').text()).toBe('Accept draft');
    expect(page.find('[data-action=reopen]').exists()).toBe(false);
    await page.get('[data-action=decline]').trigger('click');
    expect(page.get('textarea').element.required).toBe(true);
    await page.get('form').trigger('keydown', { key: 'Escape' });
    expect(page.find('form').exists()).toBe(false);
});

test('invalid links start no map read and an unavailable project never falls back to another one', async () => {
    history.replaceState(null, '', '#ideas/' + pin.id);
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(Response.json({ projects: [sample.project] }));
    const tab = mount(IdeasTab);
    await flushPromises();
    expect(tab.text()).toContain('Invalid idea link');
    expect(fetch).not.toHaveBeenCalled();
    history.replaceState(null, '', idea_hash('prj-000000000099', pin.id));
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(tab.text()).toContain('unavailable');
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(tab.find('article').exists()).toBe(false);
});

test('accepting a draft takes a deliberate save and its history only reads the named idea', async () => {
    const writes: string[] = [];
    const accepted = map_idea_reply_schema.parse(reply('decide'));
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'b'.repeat(32) });
        const request = JSON.parse(String(init.body));
        if (request.op === 'history') {
            const other = { ...draft, id: pin.id, title: 'Other record' };
            const records = request.before ? [draft] : [accepted.idea];
            return Response.json({
                project: sample.project, records: request.record === draft.id ? records : [other],
                next_before: request.before ? null : accepted.idea.rev,
            });
        }
        writes.push(String(init.body));
        return Response.json(accepted);
    });
    const view = mount(IdeaActions, { props: { project, idea: draft } });
    const history = view.get('details');
    history.element.setAttribute('open', '');
    await history.trigger('toggle');
    await flushPromises();
    await history.get('button').trigger('click');
    await flushPromises();
    expect(history.findAll('li')).toHaveLength(2);
    expect(history.text()).not.toContain('Other record');
    await view.get('[data-action=accept]').trigger('click');
    expect(writes).toHaveLength(0);
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(JSON.parse(writes[0])).toMatchObject({ op: 'decide', project, idea: draft.id, if_rev: draft.rev, decision: 'accept' });
    expect(view.emitted('refresh')).toHaveLength(1);
});

test('two presses link one finding and a lost acknowledgement retries the original request', async () => {
    const { default: GoalEditor } = await import('../../src/project-map/GoalEditor.vue');
    const defect = { id: 'f-0123456789ab', state: 'open', title: 'The seam tears', actor: 'inspector', reason: null };
    const writes: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'c'.repeat(32) });
        const body = String(init.body);
        if (JSON.parse(body).op === 'idea_links') {
            const row = { idea: pin, goals: {}, findings: writes.length ? [{ link: 'sha256:' + '1'.repeat(64), finding: defect }] : [] };
            return Response.json({ project, idea: pin.id, goals: [], questions: [row], findings_on: true });
        }
        writes.push(body);
        if (writes.length === 1) throw new Error('lost reply');
        return Response.json({ ok: true, replayed: true });
    });
    const editor = mount(GoalEditor, { props: { idea: pin, has_memory: true } });
    await flushPromises();
    const input = editor.get('input[placeholder]');
    await input.setValue(defect.id);
    const form = input.element.closest('form')!;
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flushPromises();
    expect(writes).toHaveLength(1);
    expect(JSON.parse(writes[0])).toMatchObject({ op: 'attach_finding', project, idea: pin.id, if_rev: pin.rev, finding: defect.id });
    expect(editor.text()).toContain('Save unconfirmed');
    await editor.get('button').trigger('click');
    await flushPromises();
    expect(writes).toEqual([writes[0], writes[0]]);
    expect(editor.get('a').attributes('href')).toBe('#finding=' + defect.id);
    await editor.setProps({ has_memory: false });
    expect(editor.text()).not.toContain(defect.title);
});
