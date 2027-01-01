import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { map_trial_reply_schema, map_summary_reply_schema } from '@tldrack/schemas/map-trial.ts';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import fixture from '../../../schemas/tests/fixtures/map-trial.json';
import PilotPanel from '../../src/project-map/PilotPanel.vue';

const reply = (note: string) => fixture.exchange.find((item) => item.note === note)!.reply;
const trial = map_trial_reply_schema.parse(reply('What is kept so far'));
const summary = map_summary_reply_schema.parse(reply('No measured outcomes'));
const project = trial.project.id;

async function panel(results: unknown = summary, places = trial.places) {
    const requests: Record<string, unknown>[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        expect(new Headers(init.headers).has(DECISION_SECRET_HEADER)).toBe(true);
        const body = JSON.parse(String(init.body));
        requests.push(body);
        switch (body.op) {
            case 'trial':
                return Response.json(requests.at(-2)?.op === 'withdraw_trial' ? reply('Nothing is left but that there was one') : { ...trial, places });
            case 'trial_batch':
                return Response.json(reply('A question was answered since'));
            case 'pilot_summary':
                return Response.json(results);
            case 'record_exposure':
                return Response.json({ ok: true, case: body.case, sampled: true, place: 1, replayed: false });
            case 'rate_result':
                return Response.json({ ok: true, record: body.record, replayed: false });
            case 'sample_followup':
                return Response.json(reply('What was typed after the turns since'));
            case 'compare_briefs':
                return Response.json({ ok: true });
            case 'allow_replies':
                return Response.json({ ok: true, since: null });
            case 'withdraw_trial':
                return Response.json({ ok: true, begun: 1 });
            default:
                throw new Error('unexpected operation');
        }
    });
    const view = mount(PilotPanel, { props: { project }, attachTo: document.body });
    await flushPromises();
    const press = async (label: string) => {
        await view
            .findAll('button')
            .find((node) => node.text().includes(label))!
            .trigger('click');
        await flushPromises();
    };
    return { view, requests, press };
}

afterEach(() => {
    sessionStorage.clear();
    vi.restoreAllMocks();
});

test('only deliberate feedback from this comparison is recorded, with blanks left unanswered', async () => {
    const { view, requests, press } = await panel();
    expect(requests).toEqual([{ op: 'trial', project }]);
    await view.get('details').trigger('click');
    const reading = view.get('form');
    await reading.trigger('submit');
    expect(requests).toHaveLength(1);
    const [time, opens] = reading.findAll('input');
    await time!.setValue(32);
    await opens!.setValue(0);
    await reading.trigger('submit');
    await flushPromises();
    const first = trial.batch!.reading[0]!;
    expect(requests[1]).toMatchObject({ op: 'record_exposure', ...first, seconds: 32, opens: 0, chosen_after: null, begun: 1 });
    expect(view.text()).toContain('Reading counted');
    await press('Open the evidence');
    const rating = view.findAll('form')[1]!;
    await rating.get('select').setValue('useful');
    await rating.trigger('submit');
    await flushPromises();
    expect(requests[3]).toMatchObject({ op: 'rate_result', record: first.case, rating: 'useful', changed: null, begun: 1 });
    expect(requests[3]!.press).not.toBe(requests[1]!.press);
});

test('each view names the work without revealing the answer, including two cases on one step', async () => {
    const places = structuredClone(trial.places);
    for (const where of Object.values(places)) {
        if (where !== 'multiple' && where.run) where.title = 'Choose canvas';
    }
    const { view, press } = await panel(summary, places);
    await press('Check evidence');
    expect(view.text()).toContain('3 distinct decisions · 1 quiet case · 2 of 2 workers represented');
    expect(view.text()).toContain('2 readings · 1 feedback entry · 1 reply to 2 sampled turns');
    const select = view.get('select');
    expect(select.findAll('option').map((option) => option.text())).toEqual([
        '1 · Project recap · R0101-ab12 S12',
        '2 · Result card · boats-1',
        '3 · Ordinary close · R0101-ab12 S12',
        '4 · Result card · Place unknown',
    ]);
    for (const [index, item] of trial.batch!.reading.entries()) {
        await select.setValue(String(index));
        expect(view.get('.identity').text()).toBe(item.case);
        expect(view.text()).not.toMatch(/contradicted|decided|outcome|rating|already answered|no longer visible|check case|choose canvas|check the folds/i);
        const links = view.findAll('a[href*="record="]');
        if (item.view === 'return') {
            expect(view.text()).toContain('Use the project recap');
            expect(links).toHaveLength(0);
        }
        if (index === 1) {
            expect(view.text()).toContain('Session · boats-1');
            expect(links.map((link) => link.text())).toEqual(['Result · ' + item.case]);
        }
        if (item.view === 'close') {
            expect(links).toHaveLength(0);
            expect(view.text()).toContain('Read the ordinary close in the rack for R0101-ab12 · S12');
            expect(view.get('.place').text()).toContain(new Date(1797000000000).toLocaleString());
            expect(view.get('a').attributes('href')).toBe('index.html#session=boats-12');
        }
        if (index === 3) {
            expect(view.text()).toContain('No visible step or session');
            expect(view.text()).toContain('No result card is available');
            expect(links).toHaveLength(0);
        }
        await press('Open the evidence');
        expect(view.text()).toContain('Check case · ' + item.case);
        expect(view.text()).toContain('decided');
        if (item.view !== 'card') {
            expect(view.get('.place').text()).toContain('Choose canvas');
            expect(view.get('.place').text()).toContain('Check the folds');
        }
    }
});

test('a close with several possible steps still advises skipping', async () => {
    const { view } = await panel(summary, { 'decision-000000000003': 'multiple' });
    await view.get('select').setValue('2');
    expect(view.text()).toContain('several steps');
    expect(view.text()).toContain('Skip this reading');
    expect(view.find('a').exists()).toBe(false);
});

test('the assigned card opens before deciding while the case stays closed', async () => {
    const place = { run: 'R0101-ab12', title: 'Choose canvas', step: 'S4', name: 'Blue won', session: null, at: 1797000000 };
    const { view, press } = await panel(summary, { 'decision-000000000001': place });
    await view.get('select').setValue('3');
    expect(view.text()).not.toMatch(/Choose canvas|Blue won/);
    const links = () => view.findAll('a[href*="record="]').map((link) => link.attributes('href'));
    const result = '#project=' + project + '&record=result-0000000000b1&reading=1';
    expect(links()).toEqual([result]);
    expect(view.text()).not.toContain('Check case');
    await press('Open the evidence');
    expect(view.get('.place').text()).toContain('Blue won');
    expect(view.get('.place').text()).toContain('Choose canvas');
    expect(links()).toEqual([result, '#project=' + project + '&record=decision-000000000001']);
});

test('comparison includes losses, later changes and uncertainty alongside the point estimate', async () => {
    const side = { ...summary.brief, assigned: 3, observed: 3, known: 2, corrected: 1, missing: 1 };
    const { view, press } = await panel({
        ...summary,
        reviewed: 1,
        no_match: 6,
        failed: 2,
        brief: { ...side, timed: 2, seconds: 15000 },
        excerpt: side,
        difference: { points: 0, low: -5734, high: 5734, least: -10000, most: 10000, runs: 2, usable: 2 },
        views: [
            {
                view: 'card',
                replay: true,
                quiet: false,
                assigned: 1,
                read: 1,
                chosen: 1,
                seconds: 10,
                opens: 1,
                choice_seconds: 8,
                matched: 0,
                matched_seconds: 0,
                matched_choices: 0,
            },
        ],
    });
    await press('Check evidence');
    await press('Open the evidence');
    for (const text of [
        'Excerpt delivery and map lookups are unknown',
        '6 without a match',
        '2 failed',
        '1 distinct decision reviewed',
        '10 s average across 1 reading · 1 source opened',
        '1 missing outcome',
        'Spawn to verification · 2 h 5 min average across 2 steps',
        'no longer visible',
        'decided',
        'Replay',
        'includes zero',
        '-57.34',
        '2 of 2 omissions',
    ]) {
        expect(view.text()).toContain(text);
    }
    expect(view.text()).not.toMatch(/\b1 (?:missing outcomes|sources|readings|distinct decisions)\b/);
    await press('Sample turns');
    expect(view.text()).not.toContain('includes zero');
    await press('Compare worker briefs');
    await press('Look at later replies');
    await press('Withdraw pilot');
    await press('Confirm withdrawal');
    expect(view.text()).toContain('Pilot withdrawn');
});

test('an answer from another project or a malformed aggregate clears the evidence', async () => {
    for (const answer of [
        { ...summary, project: { ...trial.project, id: 'prj-123456789abc' } },
        { ...summary, rating: 'private' },
    ]) {
        const { view, press } = await panel(answer);
        await press('Check evidence');
        expect(view.get('[role=alert]').text()).toContain('Could not confirm');
        expect(view.text()).not.toContain('Fixed batch');
        expect(view.text()).not.toContain('private');
        await press('Reload pilot');
        expect(view.text()).toContain('Fixed batch');
        view.unmount();
        vi.restoreAllMocks();
    }
});

test('a measured excerpt differs from an assignment with no size', async () => {
    const { view, press } = await panel(reply('Equal rates from two small groups'));
    await press('Check evidence');
    await press('Open the evidence');
    expect(view.text()).toContain('327 UTF-8 bytes');
    expect(view.text()).toContain('Delivery unconfirmed for 1 of 2');
    expect(view.text()).toContain('Steps with a map lookup (crossover) · 1');
});

test('unmeasured excerpts never appear as zero bytes', async () => {
    const results = map_summary_reply_schema.parse(reply('Equal rates from two small groups'));
    results.excerpt.exposure = { lookup: 1, sized: 0, bytes: 0 };
    const { view, press } = await panel(results);
    await press('Check evidence');
    await press('Open the evidence');
    expect(view.text()).toContain('Delivery unconfirmed for 2 of 2 assignments without a recorded size');
    expect(view.text()).not.toContain('UTF-8 bytes');
});

test('only the exposed case is marked, and a reload restores the case without its evidence', async () => {
    const { view, press } = await panel();
    await view.get('select').setValue('2');
    await press('Open the evidence');
    expect(view.text()).toContain('Skip this case');
    const saved = JSON.stringify(sessionStorage);
    expect(saved).toContain(trial.batch!.reading[2].case);
    expect(saved).not.toMatch(/R0101|boats|folds|S12|Check the/i);
    view.unmount();
    vi.restoreAllMocks();
    const reopened = await panel();
    const select = reopened.view.get('select');
    expect(select.element.value).toBe('2');
    expect(reopened.view.text()).not.toContain('Check the folds');
    expect(reopened.view.text()).toContain('Already shown');
    await select.setValue('0');
    expect(reopened.view.text()).not.toContain('Already shown');
    await reopened.press('Withdraw pilot');
    await reopened.press('Confirm withdrawal');
    expect(JSON.stringify(sessionStorage)).not.toContain(trial.batch!.reading[2].case);
});
