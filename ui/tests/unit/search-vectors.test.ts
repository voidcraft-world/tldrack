/** The search box's grammar against the vectors the bridge reads too (bridge/tests/test_search_terms.py). */
import test from 'node:test';
import assert from 'node:assert/strict';
import vectors from '../../../schemas/tests/fixtures/search-vectors.json' with { type: 'json' };
import { chat_query, highlight_terms, query_terms, search_rack_rows } from '../../src/agent-rack/rack-search.ts';
import type { RackRow } from '../../src/engine/terminal/multi-terminal-layout.ts';

for (const { why, query, terms } of vectors.queries) {
    test(`terms: ${why}`, () => {
        assert.deepEqual(query_terms(query), terms);
        // What the page sends the bridge asks for the same.
        assert.deepEqual(query_terms(chat_query(query)), terms);
    });
}

for (const { why, query, text, says } of vectors.texts) {
    test(`text: ${why}`, () => {
        const row: RackRow = { kind: 'session', auto_name: text, text, dim: false, focused: false, actions: [] };
        assert.equal(search_rack_rows([row], query).length === 1, says);
        if (says) assert.ok(highlight_terms(text, query).some((part) => part.match));
    });
}
