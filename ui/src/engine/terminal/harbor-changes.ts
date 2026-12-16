/**
 * Branch Harbor — the CHANGES block's view model: what a forced
 * `git worktree remove` would destroy, shaped for a reader deciding whether to
 * press it.
 *
 * `git worktree remove` refuses a tree holding modified or untracked files.
 * That refusal is the harbor's most common dead end, and until this existed
 * the only way past it was a terminal: git's `fatal:` line names the WORKTREE,
 * never the work. This module is the other half — the plugin's
 * `GET /changes` rows (`agent-rack/worktree-client.ts::WorktreeChanges`)
 * turned into bands, readouts and one bar per row.
 *
 * ── Band the mark, never repeat it ─────────────────────────────────────────
 * Twenty rows each printing `M` is wallpaper, not information
 * (the repeat test), so the KIND is a band
 * head and no row carries it. With one band the head goes too: the caption
 * already says `4 UNTRACKED`, and saying it twice is the second telling.
 *
 * ── The bar is the visual, and it is a SPLIT ───────────────────────────────
 * Two numbers per row: `bar_pct`, this file's size against the largest change
 * in the list, and `add_pct`, how much of that is additions. A share between
 * two named parts is painted as both parts (the meters rule) — a single green
 * bar would read as progress toward something.
 *
 * ── Null is not zero ───────────────────────────────────────────────────────
 * A binary file and an untracked file too big to count both arrive with null
 * counts, and they are DIFFERENT facts: one is "not lines", the other is
 * "unmeasured, and here is how many bytes". Printing either as `+0` would say
 * a file is empty when it is 40 MB, which is the one reading that would make
 * someone press FORCE by mistake.
 *
 * Alias-free, import-free but for the wire types, no clock: bare `node --test`
 * loads it (`tests/unit/harbor-changes.test.ts`).
 */

import { format_bytes } from '../../utils/format-bytes.ts';
import type { WorktreeChangeRow, WorktreeChanges } from '../../agent-rack/worktree-client.ts';

/** Band order: what is GONE or new outranks what merely moved. A reader
 *  scanning for "can I throw this away" wants the unrecoverable rows first. */
const KIND_ORDER: readonly string[] = [
    'conflicted',
    'untracked',
    'added',
    'deleted',
    'renamed',
    'copied',
    'typechange',
    'modified',
    'ignored',
];

/** The band head's word. Uppercase mono is a head, never prose. */
const KIND_LABELS: Record<string, string> = {
    conflicted: 'UNMERGED',
    untracked: 'UNTRACKED',
    added: 'ADDED',
    deleted: 'DELETED',
    renamed: 'RENAMED',
    copied: 'COPIED',
    typechange: 'TYPE CHANGED',
    modified: 'MODIFIED',
    ignored: 'IGNORED',
};

/** One sentence-case line at most — the `title`, which is where the prose the
 *  readout does not print is allowed to live (the minimalism rule's channel 1). */
const KIND_TITLES: Record<string, string> = {
    conflicted: 'Unmerged — a conflict is still open in this file',
    untracked: 'Untracked — no commit anywhere holds this file',
    added: 'Added to the index, but not committed',
    deleted: 'Deleted from the working tree',
    renamed: 'Renamed',
    copied: 'Copied',
    typechange: 'Its type changed (a file became a symlink, or the reverse)',
    modified: 'Modified since the last commit',
    ignored: 'Ignored by .gitignore',
};

export interface ChangeRowView {
    /** The path — unique within one worktree, so it is the key. */
    key: string;
    path: string;
    /** `docs/guides/` — dimmed, so the eye lands on the name. */
    dir: string;
    /** `release-notes-2026.md`. */
    name: string;
    kind: WorktreeChangeRow['kind'];
    /** A rename's source; null otherwise. */
    from: string | null;
    /** `+10 −3`, `BINARY`, `34 KB`, or '' when there is nothing measurable. */
    stat: string;
    added: number | null;
    removed: number | null;
    binary: boolean;
    staged: boolean;
    /** 0–100 — this row's size against the biggest change in the list. */
    bar_pct: number;
    /** 0–100 of the bar that is additions; null when the row has no counts. */
    add_pct: number | null;
    /** The sentence version, for `title`. */
    title: string;
    /**
     * This exact content is held by the branch's adopt anchor, so a forced
     * REMOVE WORKTREE cannot destroy it. False also covers UNKNOWN — the
     * mark is a promise, and an unprobed row must not make one.
     */
    preserved: boolean;
}

export interface ChangeGroupView {
    kind: string;
    /** `MODIFIED 2` — empty when the caption already names the only band. */
    label: string;
    rows: ChangeRowView[];
}

export interface ChangesView {
    branch: string;
    path_label: string | null;
    /** `POST /remove` will look at this tree. False = read-only here. */
    managed: boolean;
    /** `4 FILES · 2 UNTRACKED · +696` — zero terms omitted. */
    summary: string;
    groups: ChangeGroupView[];
    files: number;
    /** The rows are a prefix of `files` — the list was capped, the count is true. */
    truncated: boolean;
    error: string | null;
    /** Nothing uncommitted: a plain REMOVE WORKTREE will do. */
    clean: boolean;
    /** The branch's adopt anchor, or null when it has never been adopted. */
    adopted: AdoptionView | null;
}

/**
 * What ADOPT left behind, and whether it still covers the tree.
 *
 * This is the whole answer to "is this forced delete destroying anything?" —
 * the question a `FORCE · DESTROY 4 FILES?` caption cannot distinguish from
 * "I already rescued these and just want the directory gone".
 */
export interface AdoptionView {
    /** Unix seconds. */
    at: number | null;
    /** `refs/tldrack/adopted/<branch>` — where the snapshot is held. */
    ref: string | null;
    /** Paths the worktree holds that the anchor does NOT. Null = unknown. */
    unpreserved: string[] | null;
    /**
     * Every uncommitted change is in the anchor, so a forced remove destroys
     * nothing. UNKNOWN is false, never true: this flag turns a red button
     * amber, and the failure worth avoiding is calling a real destroy safe.
     */
    safe: boolean;
    /** How many files a forced remove would still lose. */
    at_risk: number;
}

/** The row's one readout. U+2212 MINUS, not a hyphen: it sits beside `+` and a
 *  hyphen reads as a dash at this size. */
export function stat_for(row: WorktreeChangeRow): string {
    if (row.binary) return 'BINARY';
    if (row.added === null && row.removed === null) {
        return row.bytes === null ? '' : format_bytes(row.bytes);
    }
    const terms: string[] = [];
    if ((row.added ?? 0) > 0) terms.push(`+${row.added}`);
    if ((row.removed ?? 0) > 0) terms.push(`−${row.removed}`);
    // A tracked file with no line change is a mode change (or a lone newline
    // git normalised): say something, because a blank cell reads as a bug.
    return terms.length > 0 ? terms.join(' ') : '±0';
}

function split_path(path: string): { dir: string; name: string } {
    const cut = path.lastIndexOf('/');
    return cut < 0 ? { dir: '', name: path } : { dir: path.slice(0, cut + 1), name: path.slice(cut + 1) };
}

/** Lines this row is worth, for the bar's scale. A binary or uncounted row has
 *  no weight and draws no bar — its readout already carries the whole story. */
function weight_of(row: WorktreeChangeRow): number {
    if (row.binary) return 0;
    return (row.added ?? 0) + (row.removed ?? 0);
}

function title_for(row: WorktreeChangeRow): string {
    const parts = [KIND_TITLES[row.kind] ?? 'Changed'];
    if (row.orig_path !== null) parts.push(`from ${row.orig_path}`);
    if (row.staged) parts.push('staged');
    if (row.binary) parts.push('binary');
    else if (row.bytes !== null && row.added === null) parts.push(`${format_bytes(row.bytes)} on disk, not counted`);
    return `${parts.join(' · ')} — ${row.path}`;
}

function row_view(row: WorktreeChangeRow, max_weight: number, unpreserved: ReadonlySet<string> | null): ChangeRowView {
    const { dir, name } = split_path(row.path);
    const weight = weight_of(row);
    const total = (row.added ?? 0) + (row.removed ?? 0);
    return {
        // `null` is UNKNOWN and marks nothing: the tick says "this is safe",
        // which is not a claim a failed probe gets to make.
        preserved: unpreserved !== null && !unpreserved.has(row.path),
        key: row.path,
        path: row.path,
        dir,
        name,
        kind: row.kind,
        from: row.orig_path,
        stat: stat_for(row),
        added: row.added,
        removed: row.removed,
        binary: row.binary,
        staged: row.staged,
        bar_pct: max_weight > 0 ? Math.round((weight / max_weight) * 100) : 0,
        add_pct: total > 0 ? Math.round(((row.added ?? 0) / total) * 100) : null,
        title: title_for(row),
    };
}

function plural(count: number, one: string, many: string): string {
    return `${count} ${count === 1 ? one : many}`;
}

/**
 * The caption. `N FILES` sizes the decision; the kind terms name what those
 * files ARE, but only while there is more than one kind — with one kind the
 * bands are gone and this line is the only place it is said. `+A −R` is last,
 * and each term is dropped at zero.
 */
export function summary_line(changes: WorktreeChanges): string {
    const { summary } = changes;
    if (summary.files === 0) return 'NO UNCOMMITTED CHANGES';
    const terms = [plural(summary.files, 'FILE', 'FILES').toUpperCase()];
    const kinds = Object.entries(summary.kinds).filter(([, count]) => count > 0);
    if (kinds.length === 1) {
        terms.push(KIND_LABELS[kinds[0][0]] ?? kinds[0][0].toUpperCase());
    }
    if (summary.added > 0) terms.push(`+${summary.added}`);
    if (summary.removed > 0) terms.push(`−${summary.removed}`);
    if (summary.binary > 0) terms.push(`${summary.binary} BINARY`);
    return terms.join(' · ');
}

/**
 * The wire document → what the panel draws.
 *
 * Rows keep git's own order inside a band, which is path order — a list that
 * re-sorted itself by size would move under a reader between two polls of the
 * same worktree.
 */
export function build_changes_view(changes: WorktreeChanges): ChangesView {
    const max_weight = changes.files.reduce((best, row) => Math.max(best, weight_of(row)), 0);
    const adopted = adoption_view(changes);
    const unpreserved = adopted?.unpreserved === undefined || adopted.unpreserved === null ? null : new Set(adopted.unpreserved);

    const by_kind = new Map<string, ChangeRowView[]>();
    for (const row of changes.files) {
        const view = row_view(row, max_weight, unpreserved);
        const list = by_kind.get(row.kind);
        if (list) list.push(view);
        else by_kind.set(row.kind, [view]);
    }

    const single = by_kind.size === 1;
    const groups: ChangeGroupView[] = [];
    for (const kind of KIND_ORDER) {
        const rows = by_kind.get(kind);
        if (!rows) continue;
        groups.push({
            kind,
            // One band means the caption already named it (module header).
            label: single ? '' : `${KIND_LABELS[kind] ?? kind.toUpperCase()} ${rows.length}`,
            rows,
        });
        by_kind.delete(kind);
    }
    // A kind the table above does not know — drawn last rather than dropped.
    for (const [kind, rows] of by_kind) {
        groups.push({ kind, label: single ? '' : `${kind.toUpperCase()} ${rows.length}`, rows });
    }

    return {
        branch: changes.branch,
        path_label: changes.path_label,
        managed: changes.managed,
        summary: changes.error !== null ? 'COULD NOT READ' : summary_line(changes),
        groups,
        files: changes.summary.files,
        truncated: changes.truncated,
        error: changes.error,
        clean: changes.error === null && changes.summary.files === 0,
        adopted,
    };
}

/**
 * `WorktreeChanges.adopted` → the view shape, with `safe` decided once.
 *
 * `safe` requires a REAL empty list. A null `unpreserved` means the plugin
 * could not compare the tree against the anchor, and an unanswered question is
 * not a yes — the caption falls back to the destructive wording, which is the
 * only direction where being wrong costs nothing.
 */
function adoption_view(changes: WorktreeChanges): AdoptionView | null {
    const adopted = changes.adopted;
    if (!adopted) return null;
    const unpreserved = adopted.unpreserved;
    return {
        at: adopted.at,
        ref: adopted.ref,
        unpreserved,
        safe: unpreserved !== null && unpreserved.length === 0,
        at_risk: unpreserved === null ? changes.summary.files : unpreserved.length,
    };
}

/**
 * The forced remove's armed caption.
 *
 * Before the CHANGES block has loaded there is no count, so the button says
 * what it always said. Once there is one, it says the number — which is the
 * whole point of the block: the confirm names the thing being destroyed.
 *
 * ── Two different forced removes wear the same button ──────────────────────
 * One destroys work; the other is tidying up after ADOPT already rescued it.
 * A caption that says `DESTROY 4 FILES?` for both is crying wolf at the second
 * — and a warning that fires when nothing is at stake is how the operator learns to
 * click through the one that matters. So an anchored tree says so, and
 * `force_remove_is_safe` turns the armed button amber instead of red.
 *
 * A tree edited SINCE the adopt is the interesting third case: it counts only
 * what is genuinely at risk (`at_risk`), because "destroy 4 files" would be a
 * lie about the three already anchored.
 */
export function force_remove_caption(view: ChangesView | null): string {
    if (!view || view.error !== null || view.files === 0) return 'FORCE · uncommitted?';
    const adopted = view.adopted;
    if (adopted?.safe === true) {
        return `FORCE · ${plural(view.files, 'FILE', 'FILES').toUpperCase()} ADOPTED`;
    }
    if (adopted && adopted.unpreserved !== null && adopted.at_risk > 0) {
        return `FORCE · DESTROY ${plural(adopted.at_risk, 'UNSAVED FILE', 'UNSAVED FILES').toUpperCase()}?`;
    }
    return `FORCE · DESTROY ${plural(view.files, 'FILE', 'FILES').toUpperCase()}?`;
}

/**
 * May the forced REMOVE WORKTREE arm AMBER rather than red?
 *
 * Only on a positive answer: no view, no adoption, or an unknown comparison
 * all keep the red. The button is the last thing between the operator and a deleted
 * directory, and it downgrades only when something actually proved the work is
 * held elsewhere.
 */
export function force_remove_is_safe(view: ChangesView | null): boolean {
    return view?.adopted?.safe === true && view.error === null;
}

/** One patch → its lines, tagged for colour. Hunk heads and the `diff --git`
 *  preamble are structure, not content, and must not read as additions. */
export type PatchLineTone = 'add' | 'remove' | 'hunk' | 'meta' | 'context';

export interface PatchLine {
    tone: PatchLineTone;
    text: string;
}

export function patch_lines(text: string): PatchLine[] {
    if (text === '') return [];
    return text.split('\n').map((line) => {
        if (line.startsWith('@@')) return { tone: 'hunk' as const, text: line };
        // `+++` / `---` are file headers; the single-character forms are content.
        if (line.startsWith('+++') || line.startsWith('---')) return { tone: 'meta' as const, text: line };
        if (
            line.startsWith('diff --git') ||
            line.startsWith('index ') ||
            line.startsWith('new file') ||
            line.startsWith('deleted file') ||
            line.startsWith('similarity ') ||
            line.startsWith('rename ') ||
            line.startsWith('old mode') ||
            line.startsWith('new mode') ||
            line.startsWith('Binary files')
        ) {
            return { tone: 'meta' as const, text: line };
        }
        if (line.startsWith('+')) return { tone: 'add' as const, text: line };
        if (line.startsWith('-')) return { tone: 'remove' as const, text: line };
        return { tone: 'context' as const, text: line };
    });
}
