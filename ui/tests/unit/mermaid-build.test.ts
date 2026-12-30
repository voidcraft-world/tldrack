import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { mermaid_metadata } from '../../scripts/mermaid-build.ts';

const keys = '/@mermaid-js/core/dist/config/generated/keys.js';
const icons = '/@mermaid-js/diagram-zenuml/dist/render/icons/reserved.js';

function bundled(id: string): string {
    const source = readFileSync(new URL(`../../node_modules${id}`, import.meta.url), 'utf8');
    const result = mermaid_metadata(source, id);
    assert.ok(result && result !== source, `Check Mermaid's metadata format in ${id}`);
    return result;
}

test('keep Mermaid config validation, reasons and replacement advice without internal references', () => {
    const js = bundled(keys);
    assert.ok(js.includes('export const KEY_TREE'));
    assert.ok(js.includes('Core draws labels as SVG text only.'));
    assert.ok(js.includes('themeVariables'));
    const sample = '{"reason": "Retired (R-DEMO-2).", "other": "Text (R-DEMO-2)."}';
    assert.equal(mermaid_metadata(sample, keys), '{"reason": "Retired.", "other": "Text (R-DEMO-2)."}');
    assert.equal(mermaid_metadata(sample, '/app/keys.js'), null);
});

test('ZenUML keeps its icon lookup but reserves no slots for absent host artwork', () => {
    const js = bundled(icons);
    assert.ok(js.includes('const RESERVED_ICON_NAMES = new Set();'));
    assert.ok(js.includes('export function reservesCoreIconSlot'));
});
