/** `tldrack repo auto`: the real script, run as the bridge runs it, against a scripted worktree plugin. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createServer, type IncomingMessage } from 'node:http';
import type { AddressInfo } from 'node:net';
import { fileURLToPath } from 'node:url';

const UI = fileURLToPath(new URL('../../', import.meta.url));
const KEPT = [
    { branch: 'feat/lamp', path: '~/w/feat-lamp', code: 'ignored', reason: 'would lose .env' },
    { branch: null, path: '~/w/loose', code: 'detached', reason: 'no branch is checked out' },
];
const AUTO = {
    on: false, wait_hours: 24, no_work_wait_hours: 72, per_pass: 2, today: 1, next_pass_at: null,
    removed: [{ at: 1_788_700_000, branch: 'feat/gone', how: 'pr', pr: 7 }],
    last_pass: { at: 1_788_700_000, removed: 1, waiting: 4, stopped: 'feat/x: fatal: no', kept: KEPT },
};
const TAKE = ['a', 'b', 'c'].map((name, i) => ({ branch: `feat/${name}`, how: 'squash', pr: i || null, committed_at: i }));

/** Run the script against a plugin whose `/branches` carries `auto_cleanup`; its previews answer in order. */
async function run(argv: string[], options: { auto?: unknown; previews?: unknown[] } = {}) {
    const { auto = AUTO, previews = [] } = options;
    const posts: Array<[string, unknown]> = [];
    const body_of = async (request: IncomingMessage) => {
        const parts: Buffer[] = [];
        for await (const part of request) parts.push(part as Buffer);
        return JSON.parse(Buffer.concat(parts).toString() || 'null') as unknown;
    };
    const server = createServer(async (request, response) => {
        const path = new URL(request.url ?? '/', 'http://x').pathname.replace('/plugin/worktree', '');
        const say = (status: number, value: unknown) =>
            response.writeHead(status, { 'content-type': 'application/json' }).end(JSON.stringify(value));
        if (request.method === 'POST') {
            posts.push([path, await body_of(request)]);
            return say(202, { ok: true, started: true });
        }
        if (path === '/repos') return say(200, { repos: [{ key: 'shop', label: 'shop', default: true }] });
        if (path === '/branches') return say(200, { status: 'ready', git_ok: true, branches: [], auto_cleanup: auto });
        if (path === '/auto-cleanup') return say(200, { preview: previews.length > 1 ? previews.shift() : previews[0] });
        return say(200, { sessions: [] });
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const env = { ...process.env, TLDRACK_STATUS_URL: `http://127.0.0.1:${(server.address() as AddressInfo).port}` };
    try {
        return await new Promise<{ code: number; out: string; err: string; posts: typeof posts }>((resolve) => {
            const args = ['--import', './tests/register.mjs', 'scripts/repo-cli.ts', ...argv];
            execFile(process.execPath, args, { cwd: UI, env }, (error, out, err) =>
                resolve({ code: error ? Number(error.code) : 0, out, err, posts })
            );
        });
    } finally {
        server.closeAllConnections();
        server.close();
    }
}

test('--dry-run asks once, waits, and names every tree it would take or keep', async () => {
    const { code, out, posts } = await run(['auto', '--dry-run'], {
        previews: [{ status: 'running', done: 1, total: 5 }, { status: 'ready', take: TAKE, keep: KEPT }],
    });
    assert.equal(code, 0);
    assert.deepEqual(posts, [['/auto-cleanup', { action: 'preview' }]]);
    assert.match(out, /nothing was changed\. The switch is OFF; wait 24 h, 72 h/);
    assert.match(out, /WOULD TAKE 3, at most 2 a pass[^]*pass 1\n +feat\/a {2}squash\n +feat\/b {2}PR #1\n +pass 2\n +feat\/c/);
    assert.match(out, /WOULD KEEP 2\n +~\/w\/loose +no branch is checked out\n +feat\/lamp +would lose \.env/);
});

test('--json is the same answer, whole', async () => {
    const { out } = await run(['auto', '--dry-run', '--json'], { previews: [{ status: 'ready', take: TAKE, keep: KEPT }] });
    assert.deepEqual(JSON.parse(out), { repo: null, on: false, wait_hours: 24, take: TAKE, keep: KEPT });
});

test('without the flag it only reads: the switch, today, and why the last pass kept what it kept', async () => {
    const { code, out, posts } = await run(['auto']);
    assert.equal(code, 0);
    assert.deepEqual(posts, []);
    assert.match(out, /automatic cleanup is OFF[^]*1 removed today/);
    assert.match(out, /feat\/gone[^]*PR #7[^]*LAST PASS[^]*removed 1, kept 2, 4 for a later pass\n +stopped: feat\/x: fatal: no[^]*would lose \.env/);
});

test('a failed dry run, an older bridge and a --dry-run no other verb has all exit non-zero, and post nothing more', async () => {
    const failed = await run(['auto', '--dry-run'], { previews: [{ status: 'error', error: 'git listed no worktrees' }] });
    assert.ok(failed.code !== 0 && /git listed no worktrees/.test(failed.err));
    const old = await run(['auto', '--dry-run'], { auto: null });
    assert.ok(old.code !== 0 && /no automatic cleanup/.test(old.err) && old.posts.length === 0);
    const wrong = await run(['cleanup', '--yes', '--dry-run']);
    assert.ok(wrong.code !== 0 && /has no --dry-run/.test(wrong.err) && wrong.posts.length === 0);
});
