import test from 'node:test';
import assert from 'node:assert/strict';

import { DEFAULT_RACK_PREFS, LITE_RACK_PREFS } from '../../src/config/rack-prefs.ts';
import { cost_readout, feature_lines, group_tally, lines_tip, preset_plan, preset_tip } from '../../src/settings/feature-rows.ts';
import type { Feature } from '../../src/settings/features-client.ts';

/** One row as `GET /features` sends it (`bridge/tldrack/features.py` `view`). */
function row(over: Partial<Feature> = {}): Feature {
    return {
        key: 'code_watch',
        group: 'bridge',
        title: 'Code watch',
        does: 'Notices when the source changed, so `tldrack status` can say so.',
        cost: 'Hashes the source every 5 s.',
        without: 'The bridge no longer knows its code is stale.',
        on: true,
        applies: 'now',
        pending: false,
        lite: true,
        default: true,
        ...over,
    };
}
const auto = row({ key: 'auto_update', title: 'Auto-update', on: false, lite: false, default: false });
const laya = row({ key: 'plugin:laya', group: 'plugins', title: 'laya', applies: 'restart', lite: false });

test('a cost shows its cadence or its size, or the moment it falls; a sentence in no known shape shows nothing', () => {
    const cases: Array<[string, string]> = [
        ['Hashes the bridge and plugin source every 5 s.', '↻ 5 s'],
        ['One CLI run per Claude account every 15 s, every 5 s while the two disagree.', '↻ 15 s'],
        ['A low-priority child process every 15 minutes; the first run on a long history takes minutes.', '↻ 15 min'],
        ['One `git fetch` of the checkout’s own remote every 5 minutes: a network request this machine makes unasked.', '↻ 5 min'],
        ['A file watcher every 1.5 s, and a page in the rack that polls it.', '↻ 1.5 s'],
        ['One disk check every 2 hours per host.', '↻ 2 h'],
        ['About 2 GB of disk, and a model server that loads on demand and stops after 15 idle minutes.', '2 GB'],
        // The costs `bridge/tldrack/features.py` prints with no number in them: when each one falls.
        ['The update check’s `git fetch`, then a page build and a bridge restart of a few seconds each time main moves. Sessions keep running.', 'ON MOVE'],
        ['Reads git and `gh pr list` while a rack page is open.', 'PAGE OPEN'],
        ['One scan when the bridge starts.', 'AT START'],
        ['A model call per audit, when one is asked for.', 'PER AUDIT'],
        // A plugin the bridge knows nothing about: the cost is unknown, and the readout says so.
        ['Whatever it starts when it mounts.', '?'],
        // A number wins over a moment: the cadence is the first thing a glance needs.
        ['One CLI run per Claude account every 15 s.', '↻ 15 s'],
        ['A sampler every 2 s while the section is open; closed, one disk check an hour per host.', '↻ 2 s'],
        ['Something this page has never seen.', ''],
        ['', ''],
    ];
    for (const [cost, readout] of cases) assert.equal(cost_readout(cost), readout, cost);
});

test('a feature’s sentences all reach its detail and its title, in the page’s order', () => {
    const lines = feature_lines(row());
    assert.deepEqual(lines.map((line) => line.label), ['', 'Costs', 'Without it']);
    assert.equal(
        lines_tip(lines),
        'Notices when the source changed, so tldrack status can say so.\nCosts: Hashes the source every 5 s.\nWithout it: The bridge no longer knows its code is stale.',
    );
    // An empty sentence is not drawn as a bare label.
    assert.deepEqual(feature_lines(row({ cost: '' })).map((line) => line.label), ['', 'Without it']);
});

test('a restart switch says when it applies, and a pending one names the command', () => {
    assert.equal(feature_lines(laya).at(-1)?.text, 'at the bridge’s next start');
    const pending = feature_lines({ ...laya, on: false, pending: true }).at(-1);
    assert.equal(pending?.label, 'Applies');
    assert.match(lines_tip([pending!]), /^Applies: at the next start: tldrack kill && tldrack up$/);
    assert.equal(feature_lines(row()).some((line) => line.label === 'Applies'), false);
});

test('a group counts what is on and what waits for a restart', () => {
    assert.deepEqual(group_tally([row(), auto]), { on: 1, total: 2, pending: 0, restart_only: false });
    assert.deepEqual(group_tally([laya, { ...laya, key: 'plugin:b', on: false, pending: true }]), { on: 1, total: 2, pending: 1, restart_only: true });
    assert.equal(group_tally([]).restart_only, false);
});

test('LITE’s plan names exactly what a press would move, in this browser and on the bridge', () => {
    const plan = preset_plan('lite', { ...DEFAULT_RACK_PREFS }, [row(), auto, laya]);
    assert.deepEqual(plan.browser, ['3D office off', 'Office quality LIGHT', 'Motion off', 'Shader effects off']);
    assert.deepEqual([plan.bridge_off, plan.bridge_on], [['Code watch'], []]);
    assert.equal(plan.moves, 5);
    const tip = preset_tip('lite', plan);
    assert.match(tip, /^LITE is the rack with its costly parts off/);
    assert.match(tip, /A press changes 5\. This browser: 3D office off, Office quality LIGHT, Motion off, Shader effects off\. Bridge, off: Code watch\./);
    assert.match(tip, /Press twice\.$/);
});

test('a preset already in place moves nothing and says so', () => {
    const plan = preset_plan('lite', { ...LITE_RACK_PREFS }, [row({ on: false }), auto, laya]);
    assert.equal(plan.moves, 0);
    assert.match(preset_tip('lite', plan), /Already in place: a press changes nothing\./);
});

test('DEFAULTS puts a switched-off part back on and never switches on a part that ships off', () => {
    const plan = preset_plan('defaults', { ...LITE_RACK_PREFS }, [row({ on: false }), auto, { ...auto, key: 'x', title: 'Was on', on: true }]);
    assert.deepEqual(plan.browser, ['3D office on', 'Office quality SHARP', 'Motion on', 'Shader effects on']);
    assert.deepEqual([plan.bridge_on, plan.bridge_off], [['Code watch'], ['Was on']]);
    assert.match(preset_tip('defaults', plan), /Bridge, off: Was on\. Bridge, on: Code watch\./);
});

test('with the bridge’s switches unread, a plan covers this browser alone and its title says so', () => {
    const plan = preset_plan('lite', { ...DEFAULT_RACK_PREFS }, null);
    assert.deepEqual([plan.moves, plan.bridge_read], [4, false]);
    assert.match(preset_tip('lite', plan), /were not read, so a press sets this browser alone\./);
});
