/**
 * The rack API's types (`bridge/tldrack/rack_script/rack.d.ts`, what `tldrack run --api` prints), held to scripts an
 * agent would write: one example per API group must type-check against them, under `strict`, and the calls the API
 * leaves out on purpose must not. The bridge's own tests (`bridge/tests/test_rack_api.py`) run the same surface under
 * Node; this side is the compiler's word that the types say what the API does.
 *
 * Each example is a script BODY, as `tldrack run` takes one, so it is checked the way it runs: inside an async
 * function, with `rack`, `args` and `scratch_dir` the declaration file's globals.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import ts from 'typescript';

const TYPES = new URL('../../../bridge/tldrack/rack_script/rack.d.ts', import.meta.url);

const EXAMPLES: Record<string, string> = {
    rows: `
        const me = await rack.me();
        const rows = await rack.sessions();
        return rows
            .filter((row) => row.state === 'attention' || row.stuck)
            .map((row) => ({ name: row.name, done: row.plan?.done ?? row.tasks?.done ?? null, mine: row.name === me?.name }));`,
    state_and_waits: `
        const name = args[0] ?? 'rs-dev-a';
        const status = await rack.status(name);
        const one = await rack.wait(name, ['free', 'attention'], { timeout_ms: 30_000 });
        const any = await rack.wait_any(['rs-dev-a', 'rs-dev-b'], ['free']);
        const screen = await rack.capture(name, 5);
        return { was: status.state, now: one.state, first: any.session, tail: screen.lines.at(-1) ?? null, live: screen.live };`,
    memory: `
        const key = 'claims/' + (args[0] ?? 'next');
        const held = await rack.memory.get(key, { scope: 'run' });
        try {
            const record = await rack.memory.set(key, { by: 'me', at: Date.now() }, { scope: 'run', if_rev: held?.rev ?? 0 });
            return { claimed: true, rev: record.rev };
        } catch (thrown) {
            const error = thrown as RackError;
            if (error.code !== 'stale_rev') throw thrown;
            return { claimed: false, by: error.current?.author.name ?? null };
        } finally {
            const page = await rack.memory.list({ prefix: 'claims/', limit: 10 });
            if (page.next_before !== null) await rack.memory.list({ prefix: 'claims/', before: page.next_before });
            const stale = page.records.find((record) => record.key === 'claims/old');
            if (stale) await rack.memory.delete(stale.key, { if_rev: stale.rev });
        }`,
    checklist: `
        const mine = await rack.plan.get();
        const next = mine?.items.find((item) => item.state !== 'done');
        if (next) await rack.plan.step(next.id, 'working');
        const theirs = await rack.plan.step('2', 'done', { of: 'rs-dev-a' });
        const other = await rack.plan.get('rs-dev-b');
        return { progress: mine?.progress ?? null, theirs: theirs.progress, other: other?.title ?? null };`,
    lead: `
        const workers = await rack.lead.workers();
        const stuck = workers.filter((worker) => worker.row?.stuck);
        for (const worker of stuck) {
            await rack.lead.call('tell', { step: worker.step_id, text: 'you look stuck: say what blocks you' });
        }
        const peeked = await rack.lead.call('peek', { step: 'S1' });
        const runs = await rack.lead.state();
        return { total: workers.length, stuck: stuck.map((worker) => worker.step_id), peeked: peeked !== null, runs: runs !== null };`,
    lead_reads: `
        const me = await rack.lead.call('whoami');
        const receipt = await rack.lead.call('receipt', { tell: 'T-1' });
        const question = await rack.lead.call('question', { id: 'Q-1' });
        return { me, receipt, question };`,
    mission_plugin_scratch: `
        await rack.mission.note('found the cause: a stale cache');
        const mission = await rack.mission.status();
        const repos = await rack.plugin('worktree').get('state', { repo: 'tldrack' });
        return { mission: mission !== null, repos: repos !== null, same: rack.scratch_dir === scratch_dir };`,
};

/** What the API leaves out on purpose, and what it types narrowly: each must be a compile error. */
const REFUSED: Record<string, string> = {
    spawn_is_not_a_script_verb: `await rack.lead.call('spawn', { step: 'S9' });`,
    status_marks_news_read: `await rack.lead.call('status');`,
    a_lead_wait_is_not_a_verb: `await rack.lead.call('wait');`,
    lead_writes_stay_in_the_cli: `await rack.lead.call('merge', { step: 'S1' });`,
    worker_verbs_are_not_in_v1: `await rack.lead.call('ask', { text: 'q' });`,
    no_checklist_sync_in_v1: `await rack.plan.set(['x']);`,
    no_kill: `await (rack as unknown as Rack).kill('rs-dev-a');`,
    a_write_names_its_revision: `await rack.memory.set('k', 1, { scope: 'rack' });`,
    a_wait_names_real_states: `await rack.wait('rs-dev-a', ['idle']);`,
    a_value_is_json: `await rack.memory.set('k', () => 1, { if_rev: 0 });`,
    no_plugin_post: `await rack.plugin('worktree').post('create', {});`,
};

function diagnostics(bodies: Record<string, string>): Map<string, string[]> {
    const dir = mkdtempSync(join(tmpdir(), 'rack-api-'));
    try {
        const types = join(dir, 'rack.d.ts');
        writeFileSync(types, readFileSync(TYPES, 'utf8'));
        const files = Object.entries(bodies).map(([name, body]) => {
            const file = join(dir, `${name}.ts`);
            writeFileSync(file, `export {};\nasync function example() {\n${body}\n}\nvoid example;\n`);
            return [name, file] as const;
        });
        const program = ts.createProgram([types, ...files.map(([, file]) => file)], {
            strict: true,
            noUncheckedIndexedAccess: true,
            noEmit: true,
            target: ts.ScriptTarget.ES2022,
            lib: ['lib.es2023.d.ts'],
            types: [],
        });
        const found = new Map<string, string[]>();
        found.set('rack.d.ts', ts.getPreEmitDiagnostics(program, program.getSourceFile(types)).map(said));
        for (const [name, file] of files) {
            found.set(name, ts.getPreEmitDiagnostics(program, program.getSourceFile(file)).map(said));
        }
        return found;
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

function said(diagnostic: ts.Diagnostic): string {
    return ts.flattenDiagnosticMessageText(diagnostic.messageText, '\n');
}

test('the declaration file is itself clean', () => {
    assert.deepEqual(diagnostics({}).get('rack.d.ts'), []);
});

test('an example for every API group type-checks against rack.d.ts', () => {
    const found = diagnostics(EXAMPLES);
    for (const name of Object.keys(EXAMPLES)) {
        assert.deepEqual(found.get(name), [], `${name} should type-check`);
    }
});

test('what the API leaves out, or types narrowly, does not', () => {
    const found = diagnostics(REFUSED);
    for (const name of Object.keys(REFUSED)) {
        assert.ok((found.get(name) ?? []).length > 0, `${name} should be a compile error`);
    }
});
