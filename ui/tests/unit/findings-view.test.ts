/**
 * The words of a finding, and the actions a press makes of what was typed (`findings-view.ts`). The drawn pane is
 * `tests/components/problems-page.spec.ts`; when the client asks is `findings-client.test.ts`.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { FINDING_NOTE_MAX_BYTES, type FindingDetailReply } from '@tldrack/schemas/findings.ts';

import { actor_text, link_text, readable_name, entry_text, link_href, make_decision, make_fix, progress_text } from '../../src/agent-rack/findings-view.ts';

const { steps, problems } = JSON.parse(
    readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8'),
) as { steps: { read?: string; reply: unknown }[]; problems: { steps: { reply: Partial<FindingDetailReply> }[] } };
const read = <T>(query: string): T => steps.find((step) => step.read === query)!.reply as T;
const DETAIL = read<FindingDetailReply>('id=f-000000000001');
const ID = DETAIL.finding!.id;
const FOUR = { done: 4, total: 4, current: null, title: 'Rename' };

describe('what is said of a finding', () => {
    test('generated worker names have readable fallbacks without changing ordinary names', () => {
        assert.equal(readable_name('wt-lead-r0101-abcd-s9'), 'LEAD worker · step 9');
        assert.equal(readable_name('wt-fix-abcd1234'), 'Fix worker');
        assert.equal(readable_name('wt-fix-sidebar'), 'wt-fix-sidebar');
        assert.equal(readable_name('Board import'), 'Board import');
    });

    test('its session’s steps are counted or said to be unknown, never guessed', () => {
        assert.equal(progress_text(FOUR), '4 of 4 done');
        assert.equal(progress_text(undefined), 'steps unknown');
        assert.equal(progress_text(null), 'steps unknown');
    });

    test('a decision needs words within the bound', () => {
        assert.equal(make_decision(ID, 1, 'resolve', ' \n').ok, false);
        assert.equal(make_decision(ID, 1, 'resolve', 'x'.repeat(FINDING_NOTE_MAX_BYTES + 1)).ok, false);
        assert.deepEqual(make_decision(ID, 2, 'defer', ' Later. '), {
            ok: true,
            action: { action: 'defer', id: ID, if_rev: 2, reason: 'Later.' },
        });
    });

    test('a fix is an https link or a whole commit, and only the link is an address', () => {
        assert.equal(make_fix(ID, 1, 'b'.repeat(40)).ok, true);
        assert.equal(make_fix(ID, 1, ' https://example.com/pull/7 ').ok, true);
        for (const ref of ['', 'javascript:alert(1)', 'http://example.com', 'abc123']) assert.equal(make_fix(ID, 1, ref).ok, false);
        assert.equal(link_href('b'.repeat(40)), null);
        assert.equal(link_href('https://example.com/a'), 'https://example.com/a');
        assert.equal(link_href(undefined), null);
    });

    test('history names each step', () => {
        for (const entry of DETAIL.history) assert.ok(entry_text(entry));
        for (const { reply } of problems.steps) for (const entry of reply.history ?? []) assert.ok(entry_text(entry), entry.kind);
    });
});

test('only an agent uses the current session label and only a fix displays its reference', () => {
    const label = (id: string, name: string) => id === 'current' ? 'Now' : name;
    assert.equal(actor_text({ kind: 'agent', name: 'Then', lineage: 'current' }, label), 'agent Now');
    assert.equal(actor_text({ kind: 'reviewer', name: 'Audit', audit_id: 'first' }, label), 'reviewer Audit');
    assert.equal(actor_text({ kind: 'operator' }, label), 'operator');
    assert.equal(link_text({ kind: 'fix', ref: 'b'.repeat(40) }), 'b'.repeat(40));
    assert.equal(link_text({ kind: 'repeat', finding: ID }), ID);
});
