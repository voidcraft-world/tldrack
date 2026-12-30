import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import DeviceEntry from '../../src/agent-rack/DeviceEntry.vue';
import { device_rows, parse_devices } from '../../src/engine/terminal/device-readout.ts';

// Every value is invented.
const GB = 1024 ** 3;
const SAMPLE = { state: 'up', cores: 8, cpu_busy: 1, mem_used: 4 * GB, mem_total: 16 * GB, age_s: 1 };
const job = (state: string) => ({
    key: 'train', label: 'TRAIN', state, procs: 2, cores: state === 'running' ? 5 : 0, rss: GB, age_s: 60,
    groups: [{ name: 'train-worker', count: 2, state, cores: 5, rss: GB }],
});
const jobs = (rows: object[], error?: string) => ({ jobs: { window_s: 10, rows, error } });
const local = {
    name: 'local', local: true,
    session_memory: { sessions: [{ session: 'fix-login', rss: GB, procs: 3 }], more: 2, orphans: { rss: GB, procs: 1 } },
    cpu_causes: { window_s: 60, unseen: 0, causes: [{ cause: 'browsers', cores: 4.1, sessions: [], more: 0 }] },
    test_gate: { error: 'no such flag' },
};

function entry(extra: object, open: boolean, expanded: string[] = []) {
    const [device] = device_rows(parse_devices({ sample_s: 2, devices: [{ name: 'box-1', ...SAMPLE, ...extra }] })!);
    return mount(DeviceEntry, { props: { device, open, expanded_jobs: new Set(expanded) } });
}
const DETAIL = '.job, .device__line, .device__memory, .causes';

test('busy: folded it is one line and its meters; open, its processes, and the line stops repeating them', async () => {
    const view = entry(jobs([job('running')]), false);
    const line = view.get('button.device__name');
    expect(view.findAll('button')).toHaveLength(1);
    expect(line.attributes('aria-expanded')).toBe('false');
    expect(line.attributes('aria-label')).toContain('TRAIN: running');
    expect(view.get('.device__busiest').text()).toBe('TRAIN');
    expect(view.findAll('.device__meter')).toHaveLength(2);
    expect(view.find(DETAIL).exists()).toBe(false);
    await line.trigger('click');
    expect(view.emitted('toggle')).toHaveLength(1);

    await view.setProps({ open: true });
    expect(line.attributes('aria-expanded')).toBe('true');
    expect(view.find('.device__busiest').exists()).toBe(false);
    const head = view.get('.device__line');
    expect(head.text()).toBe('PROCESSES');
    expect(head.attributes('title')).toContain('queued work is not shown');
    expect(view.text()).not.toContain('Live processes grouped by task');
    expect(view.get('.job__label').text()).toBe('TRAIN');
    await view.get('.job__head').trigger('click');
    expect(view.emitted('toggle_job')).toEqual([['box-1/train']]);
    await view.setProps({ expanded_jobs: new Set(['box-1/train']) });
    expect(view.get('.job__group-name').text()).toBe('2× train-worker');
});

test('a rented machine opens its processes like any other', async () => {
    const view = entry({ ...jobs([job('running')]), cloud: true }, false);
    expect(view.get('.device__busiest').text()).toBe('TRAIN');
    await view.get('button.device__name').trigger('click');
    expect(view.emitted('toggle')).toHaveLength(1);
    await view.setProps({ open: true });
    expect(view.get('.job__label').text()).toBe('TRAIN');
});

test('idle: the folded line is the name alone, and it still opens', () => {
    const folded = entry(jobs([job('idle')]), false);
    expect(folded.find('.device__busiest, .device__mark').exists()).toBe(false);
    expect(entry(jobs([job('idle')]), true).get('.job__status').text()).toBe('IDLE');
});

test('a failed jobs readout is marked while folded, and says so when open', () => {
    const folded = entry(jobs([], 'the connection stalled'), false);
    expect(folded.get('.device__mark').text()).toBe('! PROCESSES');
    expect(folded.get('button').attributes('aria-label')).toContain('the connection stalled');
    const open = entry(jobs([], 'the connection stalled'), true);
    expect(open.find('.device__mark').exists()).toBe(false);
    expect(open.get('.device__line-text--warn').text()).toBe('unreadable');
});

test('this machine: memory, causes and TESTS only when open; the cause that took over and the failed gate while folded', () => {
    const folded = entry(local, false);
    expect(folded.get('.device__busiest').text()).toBe('BROWSERS 4.1');
    expect(folded.get('.device__mark').text()).toBe('! TESTS');
    expect(folded.find(DETAIL).exists()).toBe(false);
    const open = entry(local, true);
    expect(open.findAll('.device__memory li').map((row) => row.text())).toEqual(['fix-login1.0 GB', '+2 MORE', 'ORPHANS1.0 GB']);
    expect(open.find('.causes').exists()).toBe(true);
    expect(open.get('.device__line').text()).toBe('TESTSno such flag');
});

test('with nothing past its meters it is no button, whatever was remembered', async () => {
    for (const extra of [{}, { ...jobs([job('running')]), state: 'down', error: 'no route to host' }]) {
        const view = entry(extra, true);
        expect(view.find('button').exists()).toBe(false);
        expect(view.find(DETAIL).exists()).toBe(false);
        await view.get('.device__name').trigger('click');
        expect(view.emitted('toggle')).toBeUndefined();
    }
});
