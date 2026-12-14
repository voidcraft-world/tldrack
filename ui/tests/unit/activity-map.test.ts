import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
    activity_limit, activity_map_image, activity_target, activity_view, activity_map, ranked_activity, type ActivityMap,
} from '../../src/agent-rack/activity-map.ts';
import { map_station } from '../../src/agent-rack/activity-stations.ts';
import { MAP_SAMPLE_LIMIT, observe_activity } from '../../src/agent-rack/activity-history.ts';
import type { RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';

const row: RackSession = { session: 'agent-a', state: 'busy', live: true };
function sample_map(previous: ActivityMap | null, agent: RackSession): ActivityMap {
    return activity_map(observe_activity(previous?.board, agent, 123), agent);
}
const svg_of = (image: string): string => decodeURIComponent(image.split(',')[1]);

test('classifies the shared rack activity without reading commands or prompts', () => {
    for (const [tool, zone, expected] of [
        ['Read', 'codebase', 'files'], ['Bash', 'tests', 'shell'], ['Bash', 'aws', 'web'],
        ['Skill', 'computer', 'skills'], ['Agent', 'computer', 'agents'],
        ['functions.spawn_agent', 'computer', 'agents'], ['mcp__cua_repl__js', 'computer', 'browser'],
        ['mcp__memory__recall', 'computer', 'memory'], ['functions.apply_patch', 'computer', 'files'],
        ['NotebookEdit', 'computer', 'files'], ['TaskStop', 'computer', 'agents'],
        ['SendUserFile', 'computer', 'you'], ['Artifact', 'computer', 'web'],
        ['mcp__claude-in-chrome__tab', 'computer', 'browser'], ['mcp__terminal__run', 'computer', 'shell'],
        ['mcp__visualize__draw', 'computer', 'you'], ['mcp__ccd_demo__show', 'computer', 'you'],
        ['mcp__plugin-authoring__check', 'computer', 'skills'], ['mcp__other__lookup', 'computer', 'web'],
        ['mcp__other__', 'computer', 'shell'], ['constructor', 'computer', 'shell'],
        ['WebSearch', 'web', 'web'], ['AskUserQuestion', 'computer', 'you'],
    ]) {
        assert.equal(map_station({ ...row, activity: { tool, zone, detail: 'private' } }), expected);
    }
    assert.equal(map_station(row), 'model');
    assert.equal(map_station({ ...row, session: 'svc-vite' }), null);
    assert.equal(map_station({ ...row, state: 'unknown' }), null);
    assert.equal(map_station({ ...row, live: false }), null);
});

test('a server a plugin or a connector provides is read by its own name, not its prefix', () => {
    for (const [tool, expected] of [
        ['mcp__plugin_notes_memory__recall', 'memory'], ['mcp__plugin_dev-tools_terminal__run', 'shell'],
        ['mcp__plugin_two_words_memory__recall', 'memory'], ['mcp__plugin_notes_plugin-authoring__check', 'skills'],
        ['mcp__plugin_notes_search__find', 'web'], ['mcp__claude_ai_Shared_Docs__read', 'web'],
        ['mcp__claude_ai_memory__recall', 'memory'], ['mcp__shared_memory__recall', 'web'],
    ]) {
        assert.equal(map_station({ ...row, activity: { tool, zone: 'computer', detail: '' } }), expected, tool);
    }
});

test('counts observations, deduplicates polls and never fabricates tool outcomes or durations', () => {
    const active = { ...row, activity: { tool: 'Read', zone: 'codebase', detail: 'private.ts' } };
    const first = sample_map(null, active);
    const second = sample_map(first, { ...active });
    assert.deepEqual(second.board.trail, first.board.trail);
    assert.equal(second.board.counts.files, 1);
    const third = sample_map(second, { ...active, activity: { ...active.activity, detail: 'other.ts' } });
    assert.equal(third.board.counts.files, 2);
    assert.deepEqual(third.board.trail, [{ id: 'files', at: 123 }, { id: 'files', at: 123 }]);
    const stopped = sample_map(third, { ...active, state: 'free' });
    assert.equal(stopped.label, 'Idle');
    assert.equal(stopped.board.trail.length, 2);
});

test('model and used context belong to the current row', () => {
    const first = sample_map(null, { ...row, context_left: 40, model_label: 'opus' });
    assert.equal(first.board.context, 60);
    const next = sample_map(first, { ...row, state: 'free' });
    assert.equal(next.board.model, undefined);
    assert.equal(next.board.context, undefined);
    assert.equal(sample_map(null, { ...row, context_left: NaN }).board.context, undefined);
});

test('retains bounded history, only names enter SVG, and reduced motion removes SMIL', () => {
    let map = sample_map(null, row);
    for (let i = 1; i <= MAP_SAMPLE_LIMIT + 1; i++) {
        map = sample_map(map, { ...row, activity: { tool: 'Read', zone: 'codebase', detail: `secret-${i}` } });
    }
    assert.equal(map.board.trail.length, MAP_SAMPLE_LIMIT);
    assert.equal(map.board.counts.files, MAP_SAMPLE_LIMIT + 1);
    const svg = svg_of(activity_map_image(map, 10000, false));
    assert.ok(svg.includes('<svg'));
    assert.ok(!svg.includes('<animate'));
    assert.ok(!svg.includes('secret-'));
    const hostile = sample_map(null, { ...row, model_label: '<script>alert(1)</script>' });
    assert.ok(!decodeURIComponent(activity_map_image(hostile, 100, true)).includes('<script>'));
});

test('the trail names each change of station once, oldest first', () => {
    let map = sample_map(null, row);
    for (const [tool, zone, detail] of [['Read', 'codebase', 'a'], ['Read', 'codebase', 'b'], ['Bash', 'tests', 'c'], ['Read', 'codebase', 'd']]) {
        map = sample_map(map, { ...row, activity: { tool, zone, detail } });
    }
    assert.deepEqual(map.board.trail.map(({ id }) => id), ['model', 'files', 'files', 'shell', 'files']);
    const svg = svg_of(activity_map_image(map, 0, false, { width: 832, height: 510 }));
    const drawn = svg.slice(svg.indexOf('>TRAIL</text>') + 1);
    assert.deepEqual([...drawn.matchAll(/>(\w+)(?: ›)?<\/text>/g)].map(found => found[1]), ['Model', 'Files', 'Shell', 'Files']);
});

test('the board highlights only the current category and keeps idle history without live activity', () => {
    const active = sample_map(null, { ...row, auto_name: 'Demo task', context_left: 40,
        activity: { tool: 'Bash', zone: 'tests', detail: 'private command' } });
    const svg = svg_of(activity_map_image(active, 0, true));
    assert.ok(svg.includes('Demo task'));
    assert.ok(svg.includes('CTX 60% USED'));
    assert.ok(svg.includes('data-station="shell" data-active="true"'));
    assert.equal((svg.match(/data-active="true"/g) ?? []).length, 1);
    assert.ok(svg.includes('<animateMotion'));
    assert.ok(!svg.includes('private command'));
    const idle = sample_map(active, { ...row, state: 'free' });
    const stopped = svg_of(activity_map_image(idle, 1, false));
    assert.ok(!stopped.includes('data-active="true"'));
    assert.ok(!stopped.includes('<animate'));
    assert.equal(idle.board.counts.shell, 1);
});

test('wide and narrow boards retain all ten categories without importing upstream artwork', () => {
    const map = sample_map(null, { ...row, auto_name: 'Example', activity: { tool: 'Read', zone: 'codebase', detail: '' } });
    for (const size of [{ width: 832, height: 510 }, { width: 384, height: 440 }]) {
        const svg = svg_of(activity_map_image(map, 0, false, size));
        assert.equal((svg.match(/data-station=/g) ?? []).length, 10);
        assert.ok(svg.includes(`viewBox="0 0 ${size.width} ${size.height}"`));
        assert.ok(svg.includes('fill="#2d3035"'));
        assert.ok(!svg.includes('#111a15'));
        assert.ok(svg.includes('Counts and trail show observed changes, not tool-call totals.'));
        assert.ok(!svg.includes('<script'));
        assert.ok(!svg.includes('foreignObject'));
    }
});

test('session names and tool names are escaped, and context is absent when unavailable', () => {
    const map = sample_map(null, { ...row, auto_name: '"><svg onload="alert(1)">',
        activity: { tool: '<image href="bad"/>', zone: 'computer', detail: 'never render' } });
    const svg = svg_of(activity_map_image(map, 0, false));
    assert.ok(!svg.includes('<svg onload'));
    assert.ok(!svg.includes('<image href'));
    assert.ok(!svg.includes('never render'));
    assert.ok(svg.includes('CTX —'));
});

test('cleans control characters and limits display labels in snapshots', () => {
    const map = sample_map(null, { ...row, auto_name: ' A\n ‮ B ',
        activity: { tool: 'tool\u0085name', zone: 'computer', detail: '' }, model_label: 'm'.repeat(61) });
    assert.equal(map.name, 'A B');
    assert.equal(map.label, 'tool name');
    assert.equal(map.board.model, 'm'.repeat(59) + '…');
});

test('a label holds no format character or line separator, and a joined emoji stays one glyph', () => {
    const label = (auto_name: string): string => sample_map(null, { ...row, auto_name }).name;
    assert.equal(label('x؜y z​q﻿'), 'xy zq');
    assert.equal(label('a  b'), 'a b');
    assert.equal(label('a‍b \u{1f680}‍x'), 'ab \u{1f680}x');
    const family = '\u{1f468}‍\u{1f469}‍\u{1f467}', pilot = '\u{1f469}\u{1f3fd}‍\u{1f680}', flag = '\u{1f3f3}️‍\u{1f308}';
    assert.equal(label(`${family} ${pilot} ${flag}`), `${family} ${pilot} ${flag}`);
});

test('a long name with an emoji at the cut still draws, and so does an unpaired surrogate', () => {
    const cut = sample_map(null, { ...row, auto_name: 'a'.repeat(78) + '\u{1f680}bb', model_label: 'm'.repeat(58) + '\u{1f680}mm' });
    assert.equal(cut.name, 'a'.repeat(78) + '\u{1f680}…');
    assert.equal(cut.board.model, 'm'.repeat(58) + '\u{1f680}…');
    assert.ok(svg_of(activity_map_image(cut, 0, false)).includes('\u{1f680}…'));
    assert.equal(sample_map(null, { ...row, auto_name: 'a\ud83db' }).name, 'a b');
    const unnamed = sample_map(null, { ...row, session: '\ud83d', auto_name: '' });
    assert.equal(unnamed.name, '');
    assert.ok(svg_of(activity_map_image(unnamed, 0, false)).includes('� activity'));
});


test('the current category gets a fourth row only when it falls outside the top three', () => {
    let map = sample_map(null, row);
    for (const tool of ['Read', 'Bash', 'Read', 'Bash', 'Playwright']) {
        map = sample_map(map, { ...row, activity: { tool, zone: 'computer', detail: null } });
    }
    assert.deepEqual(ranked_activity(map, 3), ['files', 'shell', 'model', 'browser']);
    assert.deepEqual(ranked_activity(map, 4), ['files', 'shell', 'model', 'browser']);
    const all = ranked_activity(map, 'all');
    assert.equal(all.length, 10);
    assert.equal(new Set(all).size, 10);
    assert.ok(all.includes('hooks'));
    const changed = sample_map(map, { ...row, activity: { tool: 'Read', zone: 'codebase', detail: null } });
    assert.deepEqual(ranked_activity(changed, 3), ['files', 'shell', 'model']);
    for (const state of ['done', 'attention'] as const) {
        const waiting = sample_map(map, { ...row, state });
        assert.deepEqual(ranked_activity(waiting, 3), ['files', 'shell', 'model', 'you']);
    }
});

test('short lists omit unused stations, stale data keeps observations without a current marker', () => {
    const fresh = sample_map(null, row);
    assert.deepEqual(ranked_activity(fresh, 3), ['model']);
    const stale = activity_view(fresh, true);
    assert.equal(stale.active, null);
    assert.equal(stale.state, 'unknown');
    assert.equal(stale.board, fresh.board);
    assert.ok(!svg_of(activity_map_image(stale, 0, false)).includes('data-active="true"'));
    assert.equal(activity_view(fresh, false).active, 'model');
    assert.deepEqual(ranked_activity(sample_map(null, { ...row, state: 'free' }), 3), []);
});

test('the saved category limit accepts only the displayed options', () => {
    for (const value of [null, '', '0', '3.5', '10', 'NaN', 'all']) assert.equal(activity_limit(value), 3);
    for (const value of [3, 4, 5]) assert.equal(activity_limit(String(value)), value);
});

test('only a file tool with a matching basename adds detail to the current task', () => {
    const target = (tool: string, detail: string) => activity_target({ ...row, activity: { tool, detail, zone: 'codebase' } });
    assert.equal(target('Edit', 'edit: Widget.vue'), 'Widget.vue');
    assert.equal(target('Read', 'read: dir/file'), '');
    assert.equal(target('Read', 'bash: echo private'), '');
    assert.equal(target('Bash', 'bash: echo private'), '');
    assert.equal(target('Grep', 'grep: search'), '');
    assert.equal(activity_target({ ...row, state: 'free', activity: { tool: 'Edit', detail: 'edit: last', zone: 'codebase' } }), '');
});
