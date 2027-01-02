/** A goal with a case for each load, with 3D on and off. What was measured under one is read against another only by the operator. */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, open_page, start_rack, stop_rack, watch } from './harness.ts';
import { ask_map, enroll_project, measuring_session, serve_map } from './map-desk.ts';

const ON_TIME = 'The end of a turn is confirmed within a second';
const CONDITIONS = ['quiet', 'busy', 'queued input'].flatMap((load) => [`${load}, 3D off`, `${load}, 3D on`]);

describe('the cases of a goal that still have no proof', () => {
    before(() => start_rack({ reviewer: 'double' }));
    after(() => stop_rack());

    test('a processor result is near a case and never shows it, and a trace against one is never hidden', async () => {
        await serve_map();
        const map = await open_page(MAP_PAGE, 'phone');
        map.setDefaultTimeout(UI_TIMEOUT_MS);
        await enroll_project(map);

        const measure = await measuring_session('testers');
        await measure('Processor time with 3D on', 'It took 4% of one core.', 'busy, 3D on, nobody scrolled');
        await measure('A trace of a busy session', 'One ending was confirmed after 6 seconds.', 'busy, 3D off');

        const project = (await ask_map(map, { op: 'projects' })).projects[0].id;
        const { features } = await ask_map(map, {
            op: 'commit_features', press: 'case-press-1', project, if_version: 0, overrides: [],
            features: [{ id: 'new-1', name: 'Endings', globs: ['endings/**'] }],
        });
        await ask_map(map, {
            op: 'create_goal', press: 'case-press-2', project, state: 'active', reason: null,
            says: {
                title: 'Turns that end on time', owner: null, intent: 'Nobody waits for a turn that is over.', revisit: null,
                cases: CONDITIONS.map((conditions, i) => ({ id: 'new-' + (i + 1), title: ON_TIME, conditions })),
                exclusions: [{ title: 'Nobody queues with 3D on', feature: null, case: 'new-6' }],
                features: [features[0].id], plans: [], decisions: [],
            },
        });

        await map.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
        await map.getByText('Search, tools & 3D').tap();
        await map.getByRole('button', { name: /GOAL CASES/ }).tap();
        const table = map.getByRole('grid', { name: 'Cases by evidence' });
        const row = (conditions: string) => table.getByRole('row').filter({ hasText: conditions });
        const cell = (conditions: string, group: string) => row(conditions).getByRole('button', { name: new RegExp('^' + group + ':') });
        const evidence = map.getByRole('region', { name: 'Evidence of the case' });
        await map.getByText('5 cases to prove · 5 unmeasured · 1 excluded').waitFor();
        assert.equal(await table.getByRole('columnheader').count(), 6, 'the narrow table is still one');

        async function read(conditions: string, title: string, verdict: string, why: string) {
            await cell(conditions, 'Not read yet').tap();
            const record = evidence.getByRole('article').filter({ hasText: title });
            await record.getByText('Nobody has said whether it covers this case').waitFor();
            await record.getByRole('button', { name: 'Read against this case' }).tap();
            await record.getByLabel(verdict).check();
            await record.getByLabel('Why').fill(why);
            await record.getByRole('button', { name: 'Save reading' }).tap();
            await evidence.getByText('Reading saved.').waitFor();
            await record.getByText(why).waitFor();
        }
        await read('busy, 3D on', 'Processor time', 'Does not cover', 'It has processor time, and nobody scrolled.');
        await map.getByText('5 cases to prove · 5 unmeasured · 1 excluded').waitFor();
        await read('busy, 3D off', 'A trace of', 'Contradicts', 'One took 6 seconds.');
        await map.getByText('5 cases to prove · 1 contradicted · 4 unmeasured · 1 excluded').waitFor();
        await row('queued input, 3D on').getByText('Left out · Nobody queues with 3D on').waitFor();
        await map.getByText('findings · unavailable · off').waitFor();

        for (const colorScheme of ['dark', 'light'] as const) {
            await map.emulateMedia({ colorScheme });
            assert.ok(await map.evaluate(() => document.documentElement.scrollWidth <= innerWidth), colorScheme);
        }
        for (const button of await table.getByRole('button').all()) assert.ok((await button.boundingBox())!.height >= 44);

        await map.setViewportSize({ width: 1280, height: 900 });
        await cell('busy, 3D off', 'Contradicts').focus();
        await map.keyboard.press('ArrowDown');
        await map.keyboard.press('ArrowRight');
        assert.match((await map.locator(':focus').getAttribute('aria-label'))!, /^Does not cover: 1 record\. .*busy, 3D on\. Unmeasured\.$/);
        await map.keyboard.press('Enter');
        await evidence.getByText('It has processor time, and nobody scrolled.').waitFor();
        await map.keyboard.press('Escape');
        await evidence.waitFor({ state: 'detached' });
        assert.match((await map.locator(':focus').getAttribute('aria-label'))!, /^Does not cover/);
        assert.deepEqual(watch(map).problems(), []);
        await map.close();
    });
});
