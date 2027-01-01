/** `tldrack repo`: the real script, run as the bridge runs it, against a scripted worktree plugin. */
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

const REPOS = [
    { key: 'shop', label: 'Shop', path: '~/shop', default: true },
    { key: 'store', label: 'Store', path: '~/store' },
];
const READY = { status: 'ready', git_ok: true, branches: [] };

interface Replies {
    auto?: unknown;
    previews?: unknown[];
    repos?: unknown;
    documents?: unknown[];
    refuse?: string;
    broken_snapshot?: boolean;
}

/** Only the loopback double sees requests. Documents and previews answer in order, repeating the last. */
async function run(argv: string[], options: Replies = {}) {
    const { auto = AUTO, previews = [], repos = REPOS.slice(0, 1), documents = [{ ...READY, auto_cleanup: auto }] } = options;
    const requests: Array<[string, string | null]> = [];
    let reads = 0;
    const posts: Array<[string, unknown]> = [];
    const body_of = async (request: IncomingMessage) => {
        const parts: Buffer[] = [];
        for await (const part of request) parts.push(part as Buffer);
        return JSON.parse(Buffer.concat(parts).toString() || 'null') as unknown;
    };
    const server = createServer(async (request, response) => {
        const url = new URL(request.url ?? '/', 'http://x');
        const path = url.pathname.replace('/plugin/worktree', '');
        requests.push([path, url.searchParams.get('repo')]);
        const say = (status: number, value: unknown) =>
            response.writeHead(status, { 'content-type': 'application/json' }).end(JSON.stringify(value));
        if (request.method === 'POST') {
            posts.push([path, await body_of(request)]);
            if (options.refuse) return say(409, { error: options.refuse });
            return say(202, { ok: true, started: true });
        }
        if (path === '/repos') return say(200, { repos });
        if (path === '/branches') return say(200, documents[Math.min(reads++, documents.length - 1)]);
        if (path === '/snapshot' && options.broken_snapshot) return response.end('not JSON');
        if (path === '/auto-cleanup') return say(200, { preview: previews.length > 1 ? previews.shift() : previews[0] });
        return say(200, { sessions: [] });
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const env = { ...process.env, TLDRACK_STATUS_URL: `http://127.0.0.1:${(server.address() as AddressInfo).port}` };
    try {
        return await new Promise<{ code: number; out: string; err: string; posts: typeof posts; requests: typeof requests }>((resolve) => {
            const args = ['--import', './tests/register.mjs', 'scripts/repo-cli.ts', ...argv];
            execFile(process.execPath, args, { cwd: UI, env }, (error, out, err) =>
                resolve({ code: error ? Number(error.code) : 0, out, err, posts, requests })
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

const TIP = { branch: 'feat/old', oid: 'a'.repeat(40), subject: 'old work' };
function branch(name: string, landed: boolean) {
    return {
        branch: name, session: 'wt-' + name, is_base: name === 'main', sha: 'abc1234', author: 'operator', subject: name, committed_at: 1_788_700_000,
        ahead: landed ? 0 : 1, behind: 0, merged: landed, landed,
        worktree: null, pr: null, pr_job: null, upstream: null,
        delete_verdict: landed ? 'ok' : 'needs_force',
    };
}
const BUSY = {
    ...READY, archived: [TIP],
    branches: [
        { ...branch('main', true), upstream: { name: 'origin/main', behind: 2, ahead: 0 } },
        branch('feat/open', false),
        branch('feat/done', true),
        { ...branch('feat/copy', false), absorption: { status: 'measured', lines: 100, present: 97,
            missing_files: [], missing_file_count: 0, absorbed: true } },
    ],
};

test('help and invalid choices exit without contacting the plugin', async () => {
    const help = await run(['--help']);
    assert.equal(help.code, 0);
    assert.match(help.out, /usage: tldrack repo/);
    assert.deepEqual(help.requests, []);
    for (const argv of [['--repo'], ['restore'], ['restore', 'a', 'b'], ['plan', 'extra'], ['--unknown'], ['unknown']]) {
        const result = await run(argv);
        assert.equal(result.code, 2, argv.join(' '));
        assert.match(result.err, /^repo: /);
        assert.deepEqual(result.requests, []);
    }
});

test('status defaults to the designated repository and retries a warming view', async () => {
    const { code, out, err, posts } = await run([], {
        repos: REPOS, documents: [{ ...READY, status: 'warming' }, BUSY], broken_snapshot: true,
    });
    assert.equal(code, 0, err);
    assert.match(err, /Shop \(the default\); others by --repo: store/);
    assert.match(out, /main is ↓2 behind[^]*NEED YOU\n +feat\/open[^]*ARCHIVED[^]*feat\/old +aaaaaaaaa old work/);
    assert.match(out, /CLEANUP 1 · DELETE ABSORBED 1/);
    assert.deepEqual(posts, []);
});

test('key or unique label binds only worktree routes, and status JSON preserves the verdicts', async () => {
    for (const choice of [['--repo=store'], ['--repo', 'Store']]) {
        const result = await run(['status', '--json', ...choice], { repos: REPOS, documents: [BUSY] });
        assert.equal(result.code, 0, result.err);
        assert.ok(result.requests.some(([path, key]) => path === '/branches' && key === 'store'));
        assert.ok(result.requests.some(([path, key]) => path === '/snapshot' && key === null));
        const status = JSON.parse(result.out);
        assert.equal(status.repo, 'store');
        assert.equal(status.cleanup, 1);
        assert.equal(status.absorbed, 1);
        assert.equal(status.base_behind_remote, 2);
        assert.equal(status.archived[0].branch, TIP.branch);
        assert.equal(status.islands.find((row: { branch: string }) => row.branch === 'feat/open').disposition, 'needs_you');
        assert.deepEqual(result.posts, []);
    }
});

test('ambiguous and unknown labels stop before loading branches, older plugins accept only valid keys', async () => {
    const repos = [...REPOS, { key: 'warehouse', label: 'Store', path: '~/warehouse' }];
    for (const [wanted, message] of [['Store', 'names 2 repositories'], ['Other', 'no repository Other']]) {
        const result = await run(['--repo', wanted], { repos });
        assert.equal(result.code, 2);
        assert.ok(result.err.includes(message));
        assert.deepEqual(result.requests, [['/repos', null]]);
    }
    const legacy = await run(['--repo=shop', '--json'], { repos: null });
    assert.equal(JSON.parse(legacy.out).repo, 'shop');
    const invalid = await run(['--repo=bad/key'], { repos: null });
    assert.equal(invalid.code, 2);
    assert.match(invalid.err, /not a repository key/);
});

test('an unavailable plugin and a git error both prevent cleanup', async () => {
    for (const [document, why] of [[null, /no worktree plugin/], [{ ...READY, git_ok: false, git_error: 'no git' }, /no git/]] as const) {
        const result = await run(['cleanup', '--yes'], { documents: [document] });
        assert.equal(result.code, 2);
        assert.match(result.err, why);
        assert.deepEqual(result.posts, []);
    }
});

test('key shows the live legend and counts in text and JSON', async () => {
    const text = await run(['key'], { documents: [BUSY] });
    assert.match(text.out, /NEED YOU +1[^]*Grass = keep/);
    const rows = await run(['key', '--json'], { documents: [BUSY] });
    assert.ok(JSON.parse(rows.out).some((row: { label: string; count: number }) => row.label === 'NEED YOU' && row.count === 1));
});

test('plan and cleanup preview leave unmerged and absorbed branches alone and never post', async () => {
    const plan = await run(['plan', '--json'], { documents: [BUSY] });
    assert.deepEqual(JSON.parse(plan.out).delete_branches, ['feat/done']);
    for (const verb of ['plan', 'cleanup']) {
        const result = await run([verb], { documents: [BUSY] });
        assert.equal(result.code, verb === 'plan' ? 0 : 1);
        assert.match(result.out, /CLEANUP 1[^]*delete branch \(1\)\n +feat\/done[^]*NOT TOUCHED[^]*feat\/open/);
        if (verb === 'cleanup') assert.match(result.err, /add --yes/);
        assert.deepEqual(result.posts, []);
    }
    const empty = await run(['cleanup', '--yes']);
    assert.equal(empty.code, 1);
    assert.match(empty.err, /nothing to clean up/);
    assert.deepEqual(empty.posts, []);
});

test('confirmed cleanup posts an ordinary delete and reports successful and refused steps', async () => {
    const done = await run(['cleanup', '--yes'], { documents: [BUSY] });
    assert.equal(done.code, 0, done.err);
    assert.deepEqual(done.posts, [['/delete-branch', { branch: 'feat/done', force: false }]]);
    assert.match(done.err, /1\/1/);
    assert.match(done.out, /1 of 1 steps ok/);
    const refused = await run(['cleanup', '--yes'], { documents: [BUSY], refuse: 'now in use' });
    assert.equal(refused.code, 1);
    assert.match(refused.out, /now in use[^]*0 of 1 steps ok/);
    assert.deepEqual(refused.posts, done.posts);
});

test('absorbed previews the forced delete, and only --yes without --json posts it', async () => {
    const view = await run(['absorbed'], { documents: [BUSY] });
    assert.match(view.out, /DELETE ABSORBED[^]*feat\/copy/);
    assert.deepEqual(view.posts, []);
    const plan = await run(['absorbed', '--json', '--yes'], { documents: [BUSY] });
    assert.deepEqual(JSON.parse(plan.out).delete_branches, ['feat/copy']);
    assert.deepEqual(plan.posts, []);
    const done = await run(['absorbed', '--yes'], { documents: [BUSY] });
    assert.equal(done.code, 0, done.err);
    assert.deepEqual(done.posts, [['/delete-branch', { branch: 'feat/copy', force: true }]]);
});

test('restore is limited to an archived tip, shows the hash and preserves a plugin refusal', async () => {
    const missing = await run(['restore', 'other'], { documents: [BUSY] });
    assert.equal(missing.code, 1);
    assert.match(missing.err, /no archived tip for other: archived are feat\/old/);
    assert.deepEqual(missing.posts, []);
    const done = await run(['restore', TIP.branch], { documents: [BUSY] });
    assert.equal(done.code, 0, done.err);
    assert.match(done.out, /restored feat\/old at aaaaaaaaa old work/);
    assert.deepEqual(done.posts, [['/restore-branch', { branch: TIP.branch }]]);
    const refused = await run(['restore', TIP.branch, '--json'], { documents: [BUSY], refuse: 'already exists' });
    assert.equal(refused.code, 1);
    assert.deepEqual(JSON.parse(refused.out), { branch: TIP.branch, sha: 'aaaaaaaaa', ok: false, status: 409, error: 'already exists' });
});

test('fetch starts once, polls until idle and surfaces both immediate and delayed failures', async () => {
    const done = await run(['fetch'], { documents: [READY, { ...READY, fetch: { status: 'running' } }, READY] });
    assert.equal(done.code, 0, done.err);
    assert.match(done.out, /fetched · /);
    assert.deepEqual(done.posts, [['/fetch', {}]]);
    assert.equal(done.requests.filter(([path]) => path === '/branches').length, 3);
    const refused = await run(['fetch'], { refuse: 'busy' });
    assert.equal(refused.code, 1);
    assert.match(refused.err, /busy/);
    const failed = await run(['fetch'], { documents: [READY, { ...READY, fetch: { status: 'error', error: 'offline' } }] });
    assert.equal(failed.code, 1);
    assert.match(failed.err, /fetch: offline/);
});
