import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { LESSONS_FEATURE } from '@tldrack/schemas/lessons.ts';

import { SCRIPT_RUNNER_FEATURE } from '../../src/agent-rack/launch-fork.ts';
import { parse_reviews_command } from '../../src/agent-rack/review-client.ts';
import { SHARED_MEMORY_FEATURE } from '../../src/agent-rack/shared-memory-client.ts';
import { PAGE_TABS, SECTION_SWITCHES, page_view, review_in_hash, tab_in_hash, tabs_on } from '../../src/findings-page/page-tabs.ts';

const ALL = SECTION_SWITCHES.map(({ key }) => key);

test('a hash names its tab, on or off, and anything else names none', () => {
    for (const tab of PAGE_TABS) assert.equal(tab_in_hash(`#${tab.id}`), tab.id);
    assert.equal(tab_in_hash('#SCRIPT-RUNS'), 'script-runs');
    for (const hash of ['', '#', '#nope', '#lessons/extra', '#__proto__', '# lessons']) assert.equal(tab_in_hash(hash), null, hash);
});

test('an address of one review, or of one session to review, is REVIEWS, and one that its client would refuse is none', () => {
    const id = 'audit-000000000001';
    const lineage = 'a0a0a0a0-0000-4000-8000-00000000000a';
    for (const [hash, ask] of [[`#review=${id}`, { do: 'read', id }], [`#review-of=${lineage}`, { do: 'open', lineage }]] as const) {
        assert.equal(tab_in_hash(hash), 'reviews');
        assert.deepEqual(review_in_hash(hash), ask);
        assert.deepEqual(parse_reviews_command(JSON.stringify(review_in_hash(hash))), ask);
    }
    for (const hash of ['', '#', '#reviews', '#review=', '#review=../../x', '#review-of=', `#plan=${id}`, `#review=${id}&x`, `#review=${id}0`, `#review=${lineage}`, `#review-of=${id}`]) {
        assert.equal(review_in_hash(hash), null, hash);
        if (hash !== '#reviews') assert.equal(tab_in_hash(hash), null, hash);
    }
});

test('a section whose switch is off has no tab', () => {
    const ids = (on: readonly string[]) => tabs_on(on).map((tab) => tab.id);
    assert.deepEqual(ids(ALL), ['findings', 'lessons', 'reviews', 'memory', 'trial', 'script-runs']);
    assert.deepEqual(ids(['shared_memory']), ['findings', 'memory']);
    assert.deepEqual(ids(['script_runner', 'lead_lessons']), ['lessons', 'trial', 'script-runs']);
    assert.deepEqual(ids(['playbooks']), []);
});

test('the page shows what was asked for, says when that is off, and else opens the first tab that is on', () => {
    const shown = (...args: Parameters<typeof page_view>) => {
        const view = page_view(...args);
        return view && [view.tab.id, view.off];
    };
    assert.deepEqual(shown('trial', ALL), ['trial', false]);
    assert.deepEqual(shown('trial', ['shared_memory']), ['trial', true]);
    assert.deepEqual(shown('trial', []), ['trial', true]);
    assert.deepEqual(shown(null, ['lead_lessons']), ['lessons', false]);
    assert.equal(shown(null, []), null);
});

test('the switches are the bridge’s own, by key and by the title Settings draws', () => {
    assert.deepEqual(ALL, [SHARED_MEMORY_FEATURE, LESSONS_FEATURE, 'adversarial_review', SCRIPT_RUNNER_FEATURE]);
    const features = readFileSync(new URL('../../../bridge/tldrack/features.py', import.meta.url), 'utf8');
    for (const { key, title } of SECTION_SWITCHES) {
        const name = new RegExp(`^([A-Z_]+) = "${key}"$`, 'm').exec(features)?.[1];
        assert.ok(name, `features.py names no switch ${key}`);
        assert.match(features, new RegExp(`Feature\\(\\s*${name},\\s*BRIDGE,\\s*"${title}",`), key);
    }
});
