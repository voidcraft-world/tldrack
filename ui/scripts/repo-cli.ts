/**
 * The harbor from the shell: the same triage, the same CLEANUP plan, the same walk.
 *
 * The rack's harbor buttons were the only door to CLEANUP, so an agent finishing a merge loop
 * could only tell the operator to go press one. This drives the SAME modules the rack does:
 * `build_harbor_view` (the triage), `plan_cleanup` / `plan_absorbed` (what may go), and
 * `harbor_service.run_cleanup` (one POST at a time, never forced except where a DELETE ABSORBED
 * step carries it), so there is no second answer to "is this branch safe to delete?". It talks to
 * the bridge's worktree plugin like the rack does; no bridge, no harbor, exit 2.
 *
 * `tldrack repo <command>` runs this file under node (`bridge/tldrack/repo_cli.py`); `USAGE` below
 * owns the command list. The bridge is `TLDRACK_STATUS_URL` (default http://127.0.0.1:7682), the
 * status port, which `tldrack repo` sets for this process.
 *
 * Exit codes: 0 done; 1 refused or a step failed (`cleanup` without `--yes` prints the plan and
 * exits 1; `absorbed` without `--yes` prints it and exits 0); 2 no bridge, no plugin, bad usage.
 */
import {
    build_harbor_view,
    cleanup_item_count,
    island_action_availability,
    plan_absorbed,
    plan_cleanup,
} from '../src/engine/terminal/harbor-logic.ts';
import { kept_name, landed_word, type AutoCleanup, type AutoKept } from '../src/engine/terminal/auto-cleanup.ts';
import { legend_rows, LEGEND_FOOTNOTE } from '../src/engine/terminal/harbor-legend.ts';
import { create_harbor_service } from '../src/engine/terminal/harbor-service.ts';
import { parse_session_rows, type PortSnapshotRow } from '../src/engine/terminal/terminal-status-logic.ts';
import {
    auto_cleanup_preview,
    fetch_worktree_repos,
    repo_base_url,
    REPO_KEY,
    type BaseUrl,
    type WorktreeRepo,
} from '../src/agent-rack/worktree-client.ts';
import type { CleanupPlan, HarborView } from '../src/engine/terminal/harbor-types.ts';

const USAGE = `usage: tldrack repo [--repo <key>] [--json] <command>

  status              the triage: bands, counts, every NEED YOU row with its reason, the archived tips
  key                 what each mark in the harbor means, with live counts
  fetch               FETCH: git fetch --prune every remote and the PR index, and wait for it
  plan                what CLEANUP would take and what it leaves, and why
  cleanup --yes       run CLEANUP (without --yes: print the plan, exit 1)
  absorbed [--yes]    DELETE ABSORBED: forced deletes on evidence, every tip pinned first
  auto [--dry-run]    the automatic cleanup: on or off, today's removals, what the last pass kept and why;
                      with --dry-run, what the next passes would take and keep. It changes nothing
  restore <branch>    an archived tip back as a branch of the same name

  --repo <key>        one repository of several: a key or label the worktree plugin lists
  --json              any read as JSON on stdout

The bridge is TLDRACK_STATUS_URL (default http://127.0.0.1:7682).`;

const COMMANDS = ['status', 'key', 'fetch', 'plan', 'cleanup', 'absorbed', 'auto', 'restore'] as const;
type Command = typeof COMMANDS[number];

const DEFAULT_STATUS_URL = 'http://127.0.0.1:7682';
const FETCH_WAIT_MS = 180_000;
const POLL_MS = 1500;
/** A cold plugin cache answers `warming` for a few seconds; that is a wait, not an error. */
const WARMING_WAIT_MS = 30_000;
const SNAPSHOT_TIMEOUT_MS = 4000;
/** A repository of a few hundred worktrees is read one at a time, at low priority. */
const DRY_RUN_WAIT_MS = 30 * 60_000;
const WORKTREE_PREFIX = '/plugin/worktree/';

interface Args {
    command: Command;
    /** `restore`'s branch. */
    target: string | null;
    repo: string | null;
    json: boolean;
    yes: boolean;
    dry_run: boolean;
    help: boolean;
}

function fail(message: string, code = 1): never {
    process.stderr.write(`repo: ${message}\n`);
    process.exit(code);
}

function parse_args(argv: readonly string[]): Args {
    const args: Args = { command: 'status', target: null, repo: null, json: false, yes: false, dry_run: false, help: false };
    const positional: string[] = [];
    for (let i = 0; i < argv.length; i++) {
        const arg = argv[i];
        if (arg === '--json') args.json = true;
        else if (arg === '--yes') args.yes = true;
        else if (arg === '--dry-run') args.dry_run = true;
        else if (arg === '--help' || arg === '-h' || arg === 'help') args.help = true;
        else if (arg === '--repo' || arg.startsWith('--repo=')) {
            const value = arg === '--repo' ? argv[++i] : arg.slice('--repo='.length);
            if (!value) fail('--repo needs a key', 2);
            args.repo = value;
        } else if (arg.startsWith('-')) fail(`unknown option ${arg}\n\n${USAGE}`, 2);
        else positional.push(arg);
    }
    const [command, ...rest] = positional;
    if (command !== undefined) {
        if (!(COMMANDS as readonly string[]).includes(command)) fail(`unknown command ${command}\n\n${USAGE}`, 2);
        args.command = command as Command;
    }
    // Any other verb would run for real under a flag that promises it will not.
    if (args.dry_run && args.command !== 'auto') fail(`${args.command} has no --dry-run: only auto has one`, 2);
    if (args.command === 'restore') {
        if (rest.length !== 1) fail('restore takes one branch: tldrack repo restore <branch>', 2);
        args.target = rest[0];
    } else if (rest.length > 0) fail(`${args.command} takes no argument (${rest.join(' ')})`, 2);
    return args;
}

const args = parse_args(process.argv.slice(2));
if (args.help) {
    console.log(USAGE);
    process.exit(0);
}

const STATUS_URL = (process.env.TLDRACK_STATUS_URL || DEFAULT_STATUS_URL).replace(/\/+$/, '');
const bridge_url: BaseUrl = (path) => `${STATUS_URL}${path}`;
// Node has no local-network gate to ask; the rack's default `local_fetch` is the browser's.
const fetch_impl = (...call: Parameters<typeof fetch>) => fetch(...call);

/**
 * `--repo` binds only the worktree plugin's routes. `/snapshot` and the coordinator's `/live` are
 * the whole rack's, and a session in another repository simply matches no branch here.
 */
function harbor_url(repo: string | null): BaseUrl {
    if (repo === null) return bridge_url;
    const bound = repo_base_url(bridge_url, repo);
    return (path) => (path.startsWith(WORKTREE_PREFIX) ? bound(path) : bridge_url(path));
}

/**
 * The key `--repo` names: a key the plugin lists, or the one repository whose label it is. A
 * plugin with no `/repos` serves one repository, so a well-formed key goes through unchecked and the
 * plugin answers for it.
 */
async function resolve_repo(wanted: string | null, repos: WorktreeRepo[] | null): Promise<string | null> {
    if (wanted === null) return null;
    if (repos === null) {
        if (!REPO_KEY.test(wanted)) fail(`--repo ${wanted} is not a repository key`, 2);
        return wanted;
    }
    const by_key = repos.find((repo) => repo.key === wanted);
    if (by_key) return by_key.key;
    const by_label = repos.filter((repo) => repo.label === wanted);
    if (by_label.length === 1) return by_label[0].key;
    const listed = repos.map((repo) => `${repo.key} (${repo.label})`).join(', ');
    fail(by_label.length > 1
        ? `--repo ${wanted} names ${by_label.length} repositories: use a key: ${listed}`
        : `no repository ${wanted}: ${listed || 'the plugin lists none'}`, 2);
}

const repos = await fetch_worktree_repos(bridge_url, fetch_impl);
const repo_key = await resolve_repo(args.repo, repos);
if (repo_key === null && repos !== null && repos.length > 1) {
    const chosen = repos.find((repo) => repo.default) ?? repos[0];
    const others = repos.filter((repo) => repo !== chosen).map((repo) => repo.key).join(', ');
    process.stderr.write(`repo: ${chosen.label} (the default); others by --repo: ${others}\n`);
}

const service = create_harbor_service({
    base_url: harbor_url(repo_key),
    fetch_impl,
    // No timers: this process reads on demand and exits.
    set_interval: () => null,
    clear_interval: () => {},
});

async function sessions(): Promise<PortSnapshotRow[]> {
    try {
        const response = await fetch_impl(bridge_url('/snapshot'), { signal: AbortSignal.timeout(SNAPSHOT_TIMEOUT_MS) });
        if (!response.ok) return [];
        const body = await response.json() as { sessions?: unknown };
        // The committed display state needs the rack's debounce; the raw hook state is the
        // honest stand-in here, and only `live` + cwd decide whether a branch is IN USE.
        return parse_session_rows(body.sessions).map((row) => ({ ...row, display: row.state }));
    } catch {
        return [];
    }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function read_view(): Promise<HarborView> {
    const deadline = Date.now() + WARMING_WAIT_MS;
    let view: HarborView;
    for (;;) {
        await service.refresh();
        const feed = service.get_feed();
        view = build_harbor_view(
            feed?.branches ?? null, feed?.reachable ?? false, await sessions(), feed?.agents ?? null,
            Date.now(), Number.MAX_SAFE_INTEGER,
        );
        if (view.status !== 'warming' || Date.now() > deadline) break;
        await sleep(POLL_MS);
    }
    if (view.status !== 'ready') {
        const why = view.status === 'unreachable'
            ? `no worktree plugin at ${STATUS_URL}: is the bridge up? (tldrack up)`
            : view.status === 'warming' ? 'the plugin is still building its first document: retry in a few seconds'
            : view.error ?? 'git error';
        fail(why, 2);
    }
    return view;
}

function absorbed_count(view: HarborView): number {
    return plan_absorbed(view).steps.filter((step) => step.kind === 'delete_branch').length;
}

function print_status(view: HarborView): void {
    console.log(`${view.summary}   (${view.summary_title})`);
    if (view.base_behind_remote) console.log(`! ${view.base} is ↓${view.base_behind_remote} behind its upstream`);
    const band = (label: string, disposition: string) => {
        const rows = view.islands.filter((island) => island.disposition === disposition);
        if (rows.length === 0) return;
        console.log(`\n${label}`);
        for (const island of rows) console.log(`  ${island.branch.padEnd(44)} ${island.verdict}`);
    };
    band('NEED YOU', 'needs_you');
    band('IN USE', 'in_use');
    if (view.archived.length) {
        console.log('\nARCHIVED (tldrack repo restore <branch>)');
        for (const tip of view.archived) console.log(`  ${tip.branch.padEnd(44)} ${tip.sha} ${tip.subject}`);
    }
    console.log(`\nCLEANUP ${cleanup_item_count(plan_cleanup(view))} · DELETE ABSORBED ${absorbed_count(view)}`);
}

function print_plan(title: string, plan: CleanupPlan): void {
    console.log(title);
    const section = (label: string, names: string[]) => {
        if (names.length === 0) return;
        console.log(`  ${label} (${names.length})`);
        for (const name of names) console.log(`    ${name}`);
    };
    section('remove worktree, then delete its branch', plan.remove_worktrees);
    section('remove outside worktree, then delete its branch', plan.remove_outside.map((row) => `${row.branch}  ${row.path_label}`));
    section('delete branch', plan.delete_branches);
    section('prune records', plan.prune);
    if (plan.steps.length === 0) console.log('  nothing to do');
    const groups = new Map<string, string[]>();
    for (const refusal of plan.refused) groups.set(refusal.reason, [...(groups.get(refusal.reason) ?? []), refusal.branch]);
    if (groups.size) console.log('  NOT TOUCHED');
    for (const [reason, names] of groups) console.log(`    ${names.length} · ${reason}: ${names.slice(0, 6).join(', ')}${names.length > 6 ? ', …' : ''}`);
}

async function walk(plan: CleanupPlan): Promise<void> {
    const progress = await service.run_cleanup(plan.steps, (step) => {
        process.stderr.write(`\r  ${step.done}/${step.total}`);
    });
    process.stderr.write('\n');
    for (const failure of progress.failures) console.log(`  ✗ ${failure.label}: ${failure.error}`);
    console.log(`${progress.done - progress.failures.length} of ${progress.total} steps ok`);
    if (progress.failures.length) process.exit(1);
}

async function run_fetch(): Promise<void> {
    await read_view();
    const outcome = await service.start_fetch();
    if (!outcome.ok) fail(outcome.error ?? 'fetch refused');
    const deadline = Date.now() + FETCH_WAIT_MS;
    for (;;) {
        await sleep(POLL_MS);
        const view = await read_view();
        if (!view.fetch.running) {
            if (view.fetch.error) fail(`fetch: ${view.fetch.error}`);
            console.log(`fetched · ${view.summary}`);
            return;
        }
        if (Date.now() > deadline) fail('fetch still running after 3 min');
    }
}

/** Only a tip the harbor lists: the plugin would refuse any other, but this says why in words. */
async function run_restore(view: HarborView, branch: string): Promise<void> {
    const tip = view.archived.find((row) => row.branch === branch);
    if (!tip) {
        const known = view.archived.map((row) => row.branch);
        fail(`no archived tip for ${branch}${known.length ? `: archived are ${known.join(', ')}` : ': nothing is archived'}`);
    }
    const outcome = await service.restore_archived(branch);
    if (args.json) console.log(JSON.stringify({ branch, sha: tip.sha, ...outcome }, null, 2));
    if (!outcome.ok) fail(`restore ${branch}: ${outcome.error ?? 'refused'}`);
    if (!args.json) console.log(`restored ${branch} at ${tip.sha} ${tip.subject}`);
}

function print_kept(rows: readonly AutoKept[]): void {
    const width = Math.min(60, Math.max(0, ...rows.map((row) => kept_name(row).length)));
    for (const row of [...rows].sort((a, b) => a.code.localeCompare(b.code))) console.log(`  ${kept_name(row).padEnd(width)}  ${row.reason}`);
}

/** Every tree, judged now by the rules a pass uses. The plugin does the reading; this only asks and waits. */
async function run_dry_run(view: HarborView): Promise<void> {
    const auto = view.auto_cleanup;
    if (!auto) fail('this bridge has no automatic cleanup: restart it on a newer tldrack', 2);
    const base = harbor_url(repo_key);
    let preview = await auto_cleanup_preview(base, fetch_impl, true);
    const deadline = Date.now() + DRY_RUN_WAIT_MS;
    while (preview === null || preview.status === 'running') {
        if (Date.now() > deadline) fail('the dry run is still reading worktrees: ask again');
        if (preview !== null && preview.total > 0 && process.stderr.isTTY) process.stderr.write(`\r  ${preview.done}/${preview.total}`);
        await sleep(POLL_MS);
        preview = await auto_cleanup_preview(base, fetch_impl, false);
    }
    if (process.stderr.isTTY) process.stderr.write('\r');
    if (preview.status === 'error') fail(preview.error);
    if (args.json) {
        console.log(JSON.stringify({ repo: repo_key, on: auto.on, wait_hours: auto.wait_hours, take: preview.take, keep: preview.keep }, null, 2));
        return;
    }
    console.log(`DRY RUN: nothing was changed. The switch is ${auto.on ? 'ON' : 'OFF'}; wait ${auto.wait_hours} h, `
        + `${auto.no_work_wait_hours} h for a branch with no commit of its own.`);
    console.log(`\nWOULD TAKE ${preview.take.length}, at most ${auto.per_pass} a pass, oldest first`);
    for (const [index, row] of preview.take.entries()) {
        if (index % auto.per_pass === 0) console.log(`  pass ${index / auto.per_pass + 1}`);
        console.log(`    ${row.branch}  ${landed_word(row)}`);
    }
    console.log(`\nWOULD KEEP ${preview.keep.length}`);
    print_kept(preview.keep);
}

function print_auto(auto: AutoCleanup): void {
    const pass = auto.last_pass;
    const stamp = (at: number): string => new Date(at * 1000).toLocaleString();
    console.log(`automatic cleanup is ${auto.on ? 'ON' : 'OFF (Settings → FEATURES)'}; wait ${auto.wait_hours} h; ${auto.today} removed today`);
    if (auto.next_pass_at !== null) console.log(`next pass ${stamp(auto.next_pass_at)}`);
    if (auto.removed.length) console.log('\nREMOVED (tldrack repo restore <branch>)');
    for (const row of auto.removed) console.log(`  ${row.branch.padEnd(44)} ${stamp(row.at)}  ${landed_word(row)}`);
    if (pass === null) return;
    console.log(`\nLAST PASS ${stamp(pass.at)}: removed ${pass.removed}, kept ${pass.kept.length}, ${pass.waiting} for a later pass`);
    if (pass.stopped) console.log(`  stopped: ${pass.stopped}`);
    print_kept(pass.kept);
}

async function main(): Promise<void> {
    if (args.command === 'fetch') {
        await run_fetch();
        return;
    }

    const view = await read_view();
    switch (args.command) {
        case 'status':
            if (args.json) {
                console.log(JSON.stringify({
                    repo: repo_key,
                    summary: view.summary,
                    counts: view.counts,
                    base_behind_remote: view.base_behind_remote,
                    cleanup: cleanup_item_count(plan_cleanup(view)),
                    absorbed: absorbed_count(view),
                    islands: view.islands.map((i) => ({ branch: i.branch, disposition: i.disposition, verdict: i.verdict })),
                    archived: view.archived.map((tip) => ({ branch: tip.branch, sha: tip.sha, subject: tip.subject, age_days: tip.age_days })),
                }, null, 2));
            } else print_status(view);
            return;
        case 'key': {
            const rows = legend_rows(view);
            if (args.json) console.log(JSON.stringify(rows, null, 2));
            else {
                for (const row of rows) console.log(`${row.label.padEnd(10)} ${row.count === null ? '   ' : String(row.count).padStart(3)}  ${row.meaning}`);
                console.log(`\n${LEGEND_FOOTNOTE}`);
            }
            return;
        }
        case 'plan':
        case 'cleanup': {
            const plan = plan_cleanup(view);
            if (args.json && args.command === 'plan') {
                console.log(JSON.stringify(plan, null, 2));
                return;
            }
            print_plan(`CLEANUP ${cleanup_item_count(plan)}`, plan);
            if (args.command === 'plan') return;
            const availability = island_action_availability(view, null, 'cleanup');
            if (!availability.ok) fail(`CLEANUP refused: ${availability.why}`);
            if (!args.yes) fail('add --yes to run it', 1);
            await walk(plan);
            return;
        }
        case 'absorbed': {
            const plan = plan_absorbed(view);
            if (args.json) {
                console.log(JSON.stringify(plan, null, 2));
                return;
            }
            print_plan('DELETE ABSORBED (forced, every tip pinned under refs/tldrack/archived/)', plan);
            if (!args.yes || plan.steps.length === 0) return;
            await walk(plan);
            return;
        }
        case 'auto': {
            if (args.dry_run) {
                await run_dry_run(view);
                return;
            }
            if (!view.auto_cleanup) fail('this bridge has no automatic cleanup: restart it on a newer tldrack', 2);
            if (args.json) console.log(JSON.stringify(view.auto_cleanup, null, 2));
            else print_auto(view.auto_cleanup);
            return;
        }
        case 'restore':
            await run_restore(view, args.target as string);
            return;
    }
}

main().catch((error: unknown) => fail(error instanceof Error ? error.message : String(error)));
