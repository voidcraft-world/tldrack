/**
 * The page's side of the worktree plugin's automatic cleanup: its block on `GET /branches`, its dry run, and the
 * words the REPO view and `tldrack repo auto` share. What it may remove and every rule that keeps a tree: owned by
 * `plugins/worktree/worktree/auto_cleanup.py` — see the note there. Nothing here decides anything.
 *
 * Pure, and free of packages: `ui/scripts/repo-cli.ts` runs it under a bare node.
 */

/** A tree that stays, and why. */
export interface AutoKept {
    /** Null for a detached worktree; `path` then names it. */
    branch: string | null;
    path: string;
    /** The rule, in one stable word (`ignored`, `turn`, …). */
    code: string;
    reason: string;
}

export interface AutoRemoved {
    /** Unix seconds. */
    at: number;
    branch: string;
    how: string | null;
    pr: number | null;
}

export interface AutoCleanup {
    on: boolean;
    wait_hours: number;
    no_work_wait_hours: number;
    per_pass: number;
    /** Removed since local midnight on the bridge's machine. */
    today: number;
    next_pass_at: number | null;
    /** The newest removals, newest first. */
    removed: AutoRemoved[];
    /** `kept` names every tree the pass judged; `waiting` counts the ones it left for a later pass. */
    last_pass: { at: number; removed: number; waiting: number; stopped: string | null; kept: AutoKept[] } | null;
}

export interface AutoTake {
    branch: string;
    how: string | null;
    pr: number | null;
    committed_at: number | null;
}

export type AutoPreview =
    | { status: 'running'; done: number; total: number }
    | { status: 'error'; error: string }
    | { status: 'ready'; take: AutoTake[]; keep: AutoKept[] };

type Raw = Record<string, unknown>;
const object_of = (value: unknown): Raw | null => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Raw) : null);
const number_of = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null);
const text_of = (value: unknown): string | null => (typeof value === 'string' && value !== '' ? value : null);
const rows_of = <T>(value: unknown, read: (raw: Raw) => T | null): T[] =>
    (Array.isArray(value) ? value : [])
        .map((item) => object_of(item))
        .map((raw) => (raw === null ? null : read(raw)))
        .filter((row): row is T => row !== null);

function kept_of(raw: Raw): AutoKept | null {
    const reason = text_of(raw.reason);
    const path = text_of(raw.path) ?? '';
    const branch = text_of(raw.branch);
    return reason === null || (branch === null && path === '') ? null : { branch, path, code: text_of(raw.code) ?? 'unknown', reason };
}

function take_of(raw: Raw): AutoTake | null {
    const branch = text_of(raw.branch);
    return branch === null ? null : { branch, how: text_of(raw.how), pr: number_of(raw.pr), committed_at: number_of(raw.committed_at) };
}

function removed_of(raw: Raw): AutoRemoved | null {
    const branch = text_of(raw.branch);
    const at = number_of(raw.at);
    return branch === null || at === null ? null : { at, branch, how: text_of(raw.how), pr: number_of(raw.pr) };
}

/** The `auto_cleanup` block, or null from a plugin that predates it. */
export function auto_cleanup_of(value: unknown): AutoCleanup | null {
    const raw = object_of(value);
    const wait_hours = number_of(raw?.wait_hours);
    if (raw === null || typeof raw.on !== 'boolean' || wait_hours === null) return null;
    const pass = object_of(raw.last_pass);
    const at = number_of(pass?.at);
    return {
        on: raw.on,
        wait_hours,
        no_work_wait_hours: number_of(raw.no_work_wait_hours) ?? wait_hours,
        per_pass: number_of(raw.per_pass) ?? 0,
        today: number_of(raw.today) ?? 0,
        next_pass_at: number_of(raw.next_pass_at),
        removed: rows_of(raw.removed, removed_of),
        last_pass:
            pass === null || at === null
                ? null
                : {
                      at,
                      removed: number_of(pass.removed) ?? 0,
                      waiting: number_of(pass.waiting) ?? 0,
                      stopped: text_of(pass.stopped),
                      kept: rows_of(pass.kept, kept_of),
                  },
    };
}

/** The dry run on `GET /auto-cleanup`, or null when none was asked for. */
export function auto_preview_of(value: unknown): AutoPreview | null {
    const raw = object_of(value);
    if (raw === null) return null;
    if (raw.status === 'running') return { status: 'running', done: number_of(raw.done) ?? 0, total: number_of(raw.total) ?? 0 };
    if (raw.status === 'ready') return { status: 'ready', take: rows_of(raw.take, take_of), keep: rows_of(raw.keep, kept_of) };
    return { status: 'error', error: text_of(raw.error) ?? 'the dry run failed' };
}

export const kept_name = (row: AutoKept): string => row.branch ?? row.path;

/** How a branch's work was proven landed: `PR #12`, `squash`, `no commit of its own`. */
export const landed_word = (row: { how: string | null; pr: number | null }): string =>
    row.pr !== null ? `PR #${row.pr}` : (row.how ?? 'landed');

/** `AUTO-CLEANED 12 TODAY · KEPT 40`, or null while it is off and took nothing today. */
export function auto_headline(auto: AutoCleanup | null | undefined): string | null {
    if (!auto || (!auto.on && auto.today === 0)) return null;
    const pass = auto.last_pass;
    return [
        `AUTO-CLEANED ${auto.today} TODAY`,
        pass === null ? (auto.on ? 'FIRST PASS SOON' : null) : `KEPT ${pass.kept.length}`,
        pass !== null && pass.waiting > 0 ? `${pass.waiting} NEXT` : null,
        pass?.stopped ? 'STOPPED' : null,
        auto.on ? null : 'OFF',
    ]
        .filter((part) => part !== null)
        .join(' · ');
}
