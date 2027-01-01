import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { RESULTS_DIR, RESULTS_MODULE, STUDIES_DIR, STUDY_MODULE, bench_results, results_module_code, study_source } from '../../src/evals/results-plugin.ts';

/** A folder of results files, each `{}`: the plugin reads names only. */
function folder(...names: string[]): string {
    const dir = mkdtempSync(join(tmpdir(), 'bench-results-'));
    after(() => rmSync(dir, { recursive: true, force: true }));
    for (const name of names) writeFileSync(join(dir, name), '{}');
    return dir;
}

test('a page carries only the file it shows: the newest real run, never the older ones', () => {
    const dir = folder('fixture.json', '2026-11-14.json', '2026-12-06.json', '2026-11-26.json', '.gitkeep');
    const code = results_module_code(dir);
    assert.equal(
        code,
        `export const file = "2026-12-06.json";\nexport { default as raw } from ${JSON.stringify(join(dir, '2026-12-06.json'))};\n`,
    );
    for (const other of ['fixture.json', '2026-11-14.json', '2026-11-26.json']) assert.ok(!code.includes(other), other);
});

test('the fixture rides only when there is no real run, and nothing rides from an empty or missing folder', () => {
    const dir = folder('fixture.json');
    assert.ok(results_module_code(dir).startsWith('export const file = "fixture.json";'));
    const empty = 'export const file = null;\nexport const raw = null;\n';
    assert.equal(results_module_code(folder('.gitkeep')), empty);
    assert.equal(results_module_code(join(dir, 'missing')), empty);
});

test('the plugin answers its own module only, and reads the repository folder by default', () => {
    const plugin = bench_results(folder('fixture.json'));
    const resolve = plugin.resolveId as (id: string) => string | null;
    const load = plugin.load as (this: { addWatchFile(path: string): void }, id: string) => string | null;
    const resolved = resolve(RESULTS_MODULE);
    assert.ok(resolved !== null && resolved.startsWith('\0'));
    assert.equal(resolve('./evals-model.ts'), null);
    const watched: string[] = [];
    const context = { addWatchFile: (path: string) => void watched.push(path) };
    assert.ok(load.call(context, resolved)!.includes('fixture.json'));
    assert.equal(load.call(context, 'other'), null);
    assert.equal(watched.length, 1);
    assert.ok(RESULTS_DIR.replaceAll('\\', '/').endsWith('/bench/results/'));
});

test('the study module picks and watches its own folder independently of the benchmark', () => {
    const studies = folder('fixture.json', '2026-11-26.json', '2026-12-03.json');
    const plugin = bench_results(folder('2026-12-05.json'), studies);
    const resolve = plugin.resolveId as (id: string) => string;
    const load = plugin.load as (this: { addWatchFile(path: string): void }, id: string) => string;
    const watched: string[] = [];
    const code = load.call({ addWatchFile: (path) => void watched.push(path) }, resolve(STUDY_MODULE));
    assert.equal(code, results_module_code(studies));
    assert.match(code, /2026-12-03/);
    assert.doesNotMatch(code, /fixture|2026-11-26|2026-12-05/);
    assert.deepEqual(watched, [studies]);
    assert.ok(STUDIES_DIR.replaceAll('\\', '/').endsWith('/bench/studies/'));
});

test('the public build rejects fixture studies by filename and by flag even after renaming', () => {
    assert.equal(study_source(folder()), 'none');
    const dir = folder('fixture.json');
    assert.equal(study_source(dir), 'fixture');
    writeFileSync(join(dir, '2026-12-01.json'), JSON.stringify({ fixture: true }));
    assert.equal(study_source(dir), 'fixture');
    writeFileSync(join(dir, '2026-12-02.json'), JSON.stringify({ blocks: [] }));
    assert.equal(study_source(dir), 'measured');
});

test('a benchmark-only export resolves the study to null without reading or watching a folder', () => {
    const plugin = bench_results(RESULTS_DIR, null);
    const resolve = plugin.resolveId as (id: string) => string;
    const load = plugin.load as (this: { addWatchFile(path: string): void }, id: string) => string;
    const code = load.call({ addWatchFile: () => assert.fail('unexpected study dependency') }, resolve(STUDY_MODULE));
    assert.equal(code, 'export const file = null;\nexport const raw = null;\n');
});
