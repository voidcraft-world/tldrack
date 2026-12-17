import { readFileSync } from 'node:fs';
import { mount, flushPromises } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import EvalsPage from '../../src/evals/EvalsPage.vue';
import TrainingPage from '../../src/training/TrainingPage.vue';

const raw: unknown = JSON.parse(readFileSync('../bench/results/fixture.json', 'utf8'));
const props = { file: 'fixture.json', raw };

afterEach(() => vi.unstubAllGlobals());

test('a missing or invalid report cannot leave an old score on screen', async () => {
    const page = mount(EvalsPage, { props });
    expect(page.get('[role="note"]').text()).toContain('invented');
    expect(page.find('.ev-panels').exists()).toBe(true);
    await page.setProps({ raw: { voters: [] } });
    expect(page.find('.ev-panels').exists()).toBe(false);
    expect(page.get('.ev-refused').text()).toContain(props.file);
    await page.setProps({ file: null });
    expect(page.get('.ev-refused').text()).toContain('No results file');
});

test('switching the evaluation set updates the charts and voter focus follows the legend', async () => {
    const page = mount(EvalsPage, { props });
    const first = page.get('[aria-label^="ROC curves"]').attributes('aria-label');
    const other = page.get('.ev-seg button[aria-pressed="false"]');
    await other.trigger('click');
    expect(other.attributes('aria-pressed')).toBe('true');
    expect(page.get('[aria-label^="ROC curves"]').attributes('aria-label')).not.toBe(first);
    const voter = page.get('table.ev-legend button[aria-pressed="false"]');
    await voter.trigger('click');
    const active = page.findAll('table.ev-legend button[aria-pressed="true"]');
    expect(active.length).toBeGreaterThanOrEqual(2);
    expect(active.every((button) => button.attributes('title') === voter.attributes('title'))).toBe(true);
});

test.each(['ROC curves', 'Reliability on', 'Cost against'])('%s readouts follow keyboard navigation and close on blur', async (title) => {
    const page = mount(EvalsPage, { props });
    const plot = page.get('[aria-label^="' + title + '"]');
    await plot.trigger('keydown', { key: 'ArrowRight' });
    const first = page.get('.ev-tip').text();
    expect(first.length).toBeGreaterThan(0);
    await plot.trigger('keydown', { key: 'ArrowRight' });
    expect(page.get('.ev-tip').text()).not.toBe(first);
    await plot.trigger('keydown', { key: 'ArrowLeft' });
    expect(page.get('.ev-tip').text()).toBe(first);
    await plot.trigger('blur');
    expect(page.find('.ev-tip').exists()).toBe(false);
});

test('the bundled models remain usable when the training bridge is offline', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    const page = mount(TrainingPage, { props: { bench: raw } });
    await flushPromises();
    expect(page.find('[role="alert"]').exists()).toBe(true);
    await page.get('.roster__row').trigger('click');
    const name = page.get('.train__name').text();
    const selected = page.get('.roster__row[aria-pressed="false"]');
    await selected.trigger('click');
    expect(selected.attributes('aria-pressed')).toBe('true');
    expect(page.get('.train__name').text()).not.toBe(name);
    const matrix = page.get('[aria-label="Confusion at the cut"]');
    const start = matrix.text();
    await page.get('input[type=range]').setValue('0');
    expect(matrix.text()).not.toBe(start);
});
