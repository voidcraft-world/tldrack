import { mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import DeviceEntry from '../../src/agent-rack/DeviceEntry.vue';
import { device_rows, parse_devices } from '../../src/engine/terminal/device-readout.ts';

// Every value is invented.
const GB = 1024 ** 3;
const OFF = {
    name: 'rented', provider: null, state: 'off', type: null, region: null, ssh: null,
    started_at: null, ends_at: null, reclaim_at: null, usd_per_h: 0.61, usd_spent: null,
};
const SAMPLE = { name: 'rented', cloud: true, state: 'up', cores: 8, cpu_busy: 1, mem_used: 4 * GB, mem_total: 16 * GB, age_s: 1 };

function row(machine: object, over: object = {}, devices: object[] = []) {
    const cloud = { machines: [{ ...OFF, ...machine }], usd_limit: 5, usd_total: 1.1, can_start: true, why_not: null, age_s: 1, error: null, action: null, ...over };
    return device_rows(parse_devices({ sample_s: 2, devices, cloud })!)[0];
}
const entry = (device: ReturnType<typeof row>, props: object = {}) =>
    mount(DeviceEntry, { props: { device, open: false, expanded_jobs: new Set<string>(), ...props } });

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

test('off is one row: the name, the line and START', () => {
    const view = entry(row({}));
    expect(view.find('.device__name').exists()).toBe(false);
    expect(view.get('.cloud-line').text()).toContain('RENTED');
    expect(view.get('.cloud-line__text').text()).toBe('OFF · $1.10 of $5');
    expect(view.findAll('button').map((button) => button.text())).toEqual(['START']);
});

test('one press arms and never runs; the second runs once, and the next has to arm again', async () => {
    const view = entry(row({}));
    const button = view.get('button');
    await button.trigger('click');
    expect(button.text()).toBe('START: UP TO $3.90?');
    expect(view.emitted('cloud')).toBeUndefined();
    await button.trigger('click');
    expect(view.emitted('cloud')).toEqual([['start']]);
    expect(button.text()).toBe('START');
    await button.trigger('click');
    expect(view.emitted('cloud')).toHaveLength(1);
});

test('STOP takes two presses too, on a machine that is up and keeps its meters', async () => {
    const view = entry(row({ state: 'live', ssh: 'rented' }, {}, [SAMPLE]));
    expect(view.get('.device__name').text()).toContain('RENTED');
    expect(view.findAll('.device__meter')).toHaveLength(2);
    const button = view.get('.cloud-line button');
    await button.trigger('click');
    expect(button.text()).toBe('STOP?');
    expect(view.emitted('cloud')).toBeUndefined();
    await button.trigger('click');
    expect(view.emitted('cloud')).toEqual([['stop']]);
});

test('an arm drops with time, with a cost that moved, and when START becomes STOP', async () => {
    const view = entry(row({}));
    const press = () => view.get('.cloud-line button').trigger('click');
    await press();
    vi.advanceTimersByTime(6000);
    await press();
    await view.setProps({ device: row({}, { usd_total: 2 }) });
    expect(view.get('button').text()).toBe('START');
    await press();
    await view.setProps({ device: row({ state: 'live' }) });
    await press();
    await view.setProps({ device: row({}) });
    await press();
    expect(view.emitted('cloud')).toBeUndefined();
});

test('START that is not allowed is disabled with the reason, drops an arm, and does not come back armed', async () => {
    const view = entry(row({}));
    await view.get('button').trigger('click');
    await view.setProps({ device: row({}, { can_start: false, why_not: 'not signed in' }) });
    const button = view.get('button');
    expect(button.attributes('disabled')).toBeDefined();
    expect(button.attributes('title')).toBe('not signed in');
    expect(button.text()).toBe('START');
    expect(view.get('.cloud-line__note').text()).toBe('not signed in');
    await view.setProps({ device: row({}) });
    await button.trigger('click');
    expect(view.emitted('cloud')).toBeUndefined();
    await view.setProps({ disabled: true });
    expect(button.attributes('disabled')).toBeDefined();
});
