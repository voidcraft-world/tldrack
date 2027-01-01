import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { FINDING_ID_RE } from '@tldrack/schemas/findings.ts';
import { LESSONS_FEATURE } from '@tldrack/schemas/lessons.ts';

import { parse_reviews_command } from '../../src/agent-rack/review-client.ts';
import { SCRIPT_RUNNER_FEATURE } from '../../src/agent-rack/script-runs-client.ts';
import { SHARED_MEMORY_FEATURE } from '../../src/agent-rack/shared-memory-client.ts';
import { idea_hash, idea_in_hash } from '../../src/project-map/address.ts';
import {
    PAGE_TABS, SECTION_SWITCHES, finding_in_hash, page_view, review_in_hash, reviews_in_hash, tab_in_hash, tabs_on,
} from '../../src/findings-page/page-tabs.ts';

const ALL = SECTION_SWITCHES.map(({ key }) => key);

test('a hash names its tab, on or off, and anything else names none', () => {
    for (const tab of PAGE_TABS) assert.equal(tab_in_hash(`#${tab.id}`), tab.id);
    assert.equal(tab_in_hash('#SCRIPT-RUNS'), 'script-runs');
    for (const hash of ['', '#', '#nope', '#lessons/extra', '#__proto__', '# lessons']) assert.equal(tab_in_hash(hash), null, hash);
});

test('an address of the reviews, of one, or of one session to review is FINDINGS, and one that their client would refuse is none', () => {
    const id = 'audit-000000000001';
    const lineage = 'a0a0a0a0-0000-4000-8000-00000000000a';
    for (const [hash, ask] of [[`#review=${id}`, { do: 'read', id }], [`#review-of=${lineage}`, { do: 'open', lineage }]] as const) {
        assert.equal(tab_in_hash(hash), 'findings');
        assert.deepEqual(review_in_hash(hash), ask);
        assert.deepEqual(reviews_in_hash(hash), ask);
        assert.deepEqual(parse_reviews_command(JSON.stringify(review_in_hash(hash))), ask);
    }
    for (const hash of ['', '#', '#reviews', '#review=', '#review=../../x', '#review-of=', `#plan=${id}`, `#review=${id}&x`, `#review=${id}0`, `#review=${lineage}`, `#review-of=${id}`]) {
        assert.equal(review_in_hash(hash), null, hash);
        if (hash === '#reviews') continue;
        assert.equal(tab_in_hash(hash), null, hash);
        assert.equal(reviews_in_hash(hash), null, hash);
    }
    // REVIEWS was a tab, and every rack page that is still open links to it.
    assert.deepEqual([tab_in_hash('#reviews'), reviews_in_hash('#reviews')], ['findings', { do: 'list' }]);
    assert.equal(tab_in_hash('#REVIEWS'), 'findings');
});

test('an address of one finding is FINDINGS, in the shape the bridge gives it', () => {
    const id = 'f-0123456789ab';
    assert.match(id, FINDING_ID_RE);
    assert.deepEqual([tab_in_hash(`#finding=${id}`), finding_in_hash(`#finding=${id}`)], ['findings', id]);
    for (const hash of ['#finding=', '#finding=f-1', `#finding=${id}0`, `#finding=${id}/x`, '#finding=f-0123456789AB', '#finding=../../x']) {
        assert.equal(finding_in_hash(hash), null, hash);
        assert.equal(tab_in_hash(hash), null, hash);
    }
});

test('a section whose switch is off has no tab', () => {
    const ids = (on: readonly string[]) => tabs_on(on).map((tab) => tab.id);
    assert.deepEqual(ids(ALL), ['findings', 'ideas', 'lessons', 'memory', 'script-runs', 'messages']);
    assert.deepEqual(ids(['session_tell']), ['messages']);
    assert.deepEqual(ids(['shared_memory']), ['findings', 'memory']);
    assert.deepEqual(ids(['adversarial_review']), ['findings'], 'a report is read there with Shared memory off');
    assert.deepEqual(ids(['script_runner', 'lead_lessons']), ['lessons', 'script-runs']);
    assert.deepEqual(ids(['playbooks']), []);
});

test('the page shows what was asked for, says when that is off, and else opens the first tab that is on', () => {
    const shown = (...args: Parameters<typeof page_view>) => {
        const view = page_view(...args);
        return view && [view.tab.id, view.off];
    };
    assert.deepEqual(shown('script-runs', ALL), ['script-runs', false]);
    assert.deepEqual(shown('script-runs', ['shared_memory']), ['script-runs', true]);
    assert.deepEqual(shown('script-runs', []), ['script-runs', true]);
    assert.deepEqual(shown(null, ['lead_lessons']), ['lessons', false]);
    assert.equal(shown(null, []), null);
});

test('the switches are the bridge’s own, by key and by the title Settings draws', () => {
    assert.deepEqual(ALL, [SHARED_MEMORY_FEATURE, 'project_map', LESSONS_FEATURE, 'adversarial_review', SCRIPT_RUNNER_FEATURE, 'session_tell']);
    const features = readFileSync(new URL('../../../bridge/tldrack/features.py', import.meta.url), 'utf8');
    for (const { key, title } of SECTION_SWITCHES) {
        const name = new RegExp(`^([A-Z_]+) = "${key}"$`, 'm').exec(features)?.[1];
        assert.ok(name, `features.py names no switch ${key}`);
        assert.match(features, new RegExp(`Feature\\(\\s*${name},\\s*BRIDGE,\\s*"${title}",`), key);
    }
});

test('IDEAS belongs only to Project map and a scoped link cannot fall through to findings', () => {
    const project = 'prj-0123456789ab';
    const id = 'idea-000000000001';
    assert.deepEqual(tabs_on(['project_map']).map((tab) => tab.id), ['ideas']);
    assert.deepEqual(idea_in_hash(idea_hash(project)), { project, id: null });
    assert.deepEqual(idea_in_hash(idea_hash(project, id)), { project, id });
    for (const hash of [idea_hash(project, id), '#ideas/' + id, '#ideas/../x', idea_hash(project, 'result-0123456789ab'), idea_hash(project, id) + '/more']) {
        assert.equal(tab_in_hash(hash), 'ideas');
        assert.equal(page_view(tab_in_hash(hash), ['shared_memory'])?.off, true);
        if (hash !== idea_hash(project, id)) assert.equal(idea_in_hash(hash), null);
    }
});
