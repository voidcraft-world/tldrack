// Re-measures tests/fixtures/edge_labels.json: what the VENDORED Mermaid says of each source.
// Run it after a vendored update (assets/vendor/VENDORED.md § Updating), from anywhere:
//
//     (cd ui && npm ci && npx playwright install chromium)    # once: this borrows ui's browser
//     node plugins/agent-canvas/tests/fixtures/measure-edge-labels.mjs
//
// Why a browser: agent_canvas/drawn.py — see the note there. The sources are the corpus and are
// edited by hand; this file only rewrites `mermaid` and each `verdict`. What the verdicts hold
// to: agent_canvas/edge_labels.py — see the note there.
import { readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { gunzipSync } from 'node:zlib';

const plugin = new URL('../../', import.meta.url);
const fixture_url = new URL('tests/fixtures/edge_labels.json', plugin);
const { chromium } = createRequire(new URL('../../ui/package.json', plugin))('playwright');

const version = /MERMAID_VERSION = "([^"]+)"/.exec(readFileSync(new URL('agent_canvas/vendor.py', plugin), 'utf8'))[1];
const bundle = gunzipSync(readFileSync(new URL('agent_canvas/assets/vendor/mermaid/mermaid.min.js.gz', plugin))).toString('utf8');
const fixture = JSON.parse(readFileSync(fixture_url, 'utf8'));

const browser = await chromium.launch();
const page = await browser.newPage();
await page.addScriptTag({ content: bundle });
const verdicts = await page.evaluate(async (sources) => {
    window.mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true });
    const said = [];
    for (const source of sources) {
        try {
            await window.mermaid.parse(source);
            said.push('ok');
        } catch (error) {
            said.push(String(error.message).startsWith('Lexical error') ? 'lexical' : 'parse');
        }
    }
    return said;
}, fixture.cases.map((entry) => entry.source));
await browser.close();

const cases = fixture.cases.map((entry, index) => ({ source: entry.source, verdict: verdicts[index] }));
const lines = cases.map((entry) => `    ${JSON.stringify(entry)}`).join(',\n');
writeFileSync(fixture_url, `{\n  "mermaid": ${JSON.stringify(version)},\n  "cases": [\n${lines}\n  ]\n}\n`);
const count = (verdict) => verdicts.filter((said) => said === verdict).length;
console.log(`mermaid ${version}: ${count('ok')} ok, ${count('lexical')} lexical, ${count('parse')} parse`);
