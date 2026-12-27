import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import type { LessonComparisonReply } from '@tldrack/schemas/lessons.ts';
import LessonsBar from '../../src/agent-rack/LessonsBar.vue';
import LessonsComparison from '../../src/agent-rack/LessonsComparison.vue';
import type { LessonsComparison as Comparison, LessonsList, LessonsView } from '../../src/agent-rack/lessons-client.ts';
import { COMPARED, report_of } from '../lesson-comparisons.ts';
import { DRAFT } from '../lessons-exchange.ts';

const ready = (reply: LessonComparisonReply): Comparison => ({ status: 'ready', ...reply });
const draw = (comparison: Comparison | null, more = {}) => mount(LessonsComparison, { props: { comparison, ...more } });
type View = ReturnType<typeof draw>;
const words = (view: View) => view.get('.compared__words').text();
const cells = (view: View, label: string) =>
    view.findAll('tbody tr').find((row) => row.find('th').text() === label)!.findAll('td').map((cell) => cell.text());

test('folded it draws its question and no figure; the head opens and folds it', async () => {
    const view = draw(null);
    expect(view.text()).toBe('DO LESSONS HELP? ▸');
    await view.get('.compared__head').trigger('click');
    await view.setProps({ comparison: ready(COMPARED.too_few) });
    expect(view.get('.compared__head').attributes('aria-expanded')).toBe('true');
    await view.get('.compared__head').trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'compare' }], [{ do: 'uncompare' }]]);
});

test('still needed, out of reach and the result are each said in the bridge’s own words, over both arms', async () => {
    const view = draw(ready(COMPARED.too_few));
    expect(words(view)).toMatch(/^Not enough steps yet: \d+ of the \d+ steps .* about \d+ weeks\.$/);
    for (const name of ['too_few', 'out_of_reach', 'reached'] as const) {
        const { arms, words: said } = report_of(name);
        await view.setProps({ comparison: ready(COMPARED[name]) });
        expect(words(view)).toBe(said);
        expect(view.findAll('thead th').map((head) => head.text())).toEqual(['With lessons', 'Without']);
        expect(cells(view, 'Clean')).toEqual([String(arms.given.clean), String(arms.held_out.clean)]);
        // Only the bridge says a share or a difference, and only once the number of steps was reached.
        expect(view.text().includes('%')).toBe(name === 'reached');
    }
    expect(words(view)).toContain('95% interval');
    expect(view.text()).toContain(`${report_of('reached').later} steps finished later: not in this result.`);
});

test('an empty arm has its counts, and a figure that is missing is a dash with the reason', () => {
    const view = draw(ready(COMPARED.first_steps));
    expect(cells(view, 'Steps')).toEqual(['2', '0']);
    expect(cells(view, 'Hours to merge')).toEqual(['1.5', '— none merged']);
    expect(cells(view, 'Reported wrong')).toEqual(['0', '— had none to report']);
    expect(cells(view, 'Failing checks')).toEqual(['1 of 1 step', '— no checks seen']);
});

test('with nothing to compare it says so, and draws no table', async () => {
    const view = draw(ready(COMPARED.none));
    expect(view.get('[role=status]').text()).toBe('There is no lesson yet, so there is nothing to compare.');
    await view.setProps({ comparison: ready(COMPARED.not_started) });
    expect(words(view)).toBe(report_of('not_started').words);
    expect(view.find('table').exists()).toBe(false);
});

test('reading, an older bridge and a failure say which they are, and a failure can be read again', async () => {
    const repository = COMPARED.too_few.repositories[1]!;
    const none = { repositories: [], report: null };
    const view = draw({ status: 'loading', ...none });
    expect(view.get('[role=status]').text()).toBe('comparing…');
    await view.setProps({ comparison: { status: 'missing', ...none } });
    expect(view.get('[role=status]').text()).toContain('This bridge cannot compare lessons yet');
    await view.setProps({ comparison: { status: 'failed', error: 'Offline', ...none } });
    expect(view.get('[role=status]').text()).toContain('Could not read the comparison: Offline');
    await view.get('[data-act=compare_again]').trigger('click');
    await view.setProps({ comparison: { repository, status: 'failed', error: 'Offline', ...none } });
    await view.get('[data-act=compare_again]').trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'compare', repository: undefined }], [{ do: 'compare', repository }]]);
    expect(view.find('table, .compared__words').exists()).toBe(false);
});

test('more than one repository is a choice, and the one that is shown is marked', async () => {
    const view = draw(ready(COMPARED.too_few));
    const [here, there] = view.findAll('.compared__repository');
    expect([here, there].map((one) => one!.attributes('aria-pressed'))).toEqual(['true', 'false']);
    await there!.trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'compare', repository: COMPARED.too_few.repositories[1] }]]);
    await view.setProps({ disabled: true });
    expect(view.findAll('button').every((button) => button.attributes('disabled') !== undefined)).toBe(true);
    await view.setProps({ comparison: ready(COMPARED.reached) });
    expect(view.find('.compared__repository').exists()).toBe(false);
});

test('it stands over the list of an open section, passes its presses on, and is not on a lesson or an older bridge', async () => {
    const list: LessonsList = { tab: 'draft', status: 'ready', runs: [], lessons: [DRAFT], whole: true, more: false, more_loading: false, detail: null, comparison: null };
    const lessons = (more: Partial<LessonsList> = {}): LessonsView => ({ count: { status: 'loading' }, list: { ...list, ...more }, press: null, busy: false });
    const view = mount(LessonsBar, { props: { lessons: lessons() } });
    await view.get('.compared__head').trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'compare' }]]);
    await view.setProps({ lessons: lessons({ comparison: ready(COMPARED.reached) }) });
    expect(view.text()).toContain(report_of('reached').words);
    expect(view.findAll('.lessons__open')).toHaveLength(1);
    await view.setProps({ lessons: lessons({ status: 'missing' }) });
    expect(view.find('.compared').exists()).toBe(false);
    const detail = { id: DRAFT.id, status: 'loading' as const, lesson: DRAFT, source: null, history: [], more: false, more_loading: false, steps: null, preview: null };
    await view.setProps({ lessons: lessons({ detail }) });
    expect(view.find('.compared').exists()).toBe(false);
});
