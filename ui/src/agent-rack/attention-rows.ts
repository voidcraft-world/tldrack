import type { RackRow } from '../engine/terminal/multi-terminal-layout.ts';
import { shows_service_mark } from '../engine/terminal/service-sessions.ts';
import { PAUSED_COHORT_LABEL, is_paused_family } from '../engine/terminal/paused-sessions.ts';

interface SidebarFolds {
    directories?: ReadonlyMap<string, boolean>;
    /** Which asks a folded directory's head counts, `asks` when left out: owned by `family-fold.ts` (`fold_asks`) — see the note there. */
    asks?: (row: RackRow) => boolean;
    services?: boolean;
    completed?: boolean;
    paused?: boolean;
}

const DIRECTORY_PREFIX = 'directory:';

/** A row that stands for a session, which the one of a closed parent and a playbook's head do not. */
export function is_session(row: RackRow): boolean {
    return row.kind === 'session' && !row.missing_parent;
}

export function is_directory_heading(row: RackRow): boolean {
    return row.kind === 'cohort' && row.cohort?.startsWith(DIRECTORY_PREFIX) === true;
}

/** An ask moves a family to the front of its directory. A folded directory hides every session, one that asks too: the
 * operator pressed it, and a family held out for an ask made the toggle look broken (2027-01-01). Its head then says how
 * many it hides and how many of those need the operator, by `folds.asks`: not a worker's ended turn that its live
 * coordinator answers. The bands below still let an ask out. Keep the parent's
 * directory across worktrees, falling back to the first known worker for a missing parent.
 * Search, stars and rename order use the full list by omitting folds. */
export function attention_rows(
    rows: readonly RackRow[],
    asks: (row: RackRow) => boolean,
    directories: ReadonlyMap<string, string> = new Map(),
    folds: SidebarFolds = {}
): RackRow[] {
    const families: RackRow[][] = [];
    const other: RackRow[] = [];
    for (const row of rows) {
        if (row.kind === 'cohort') continue;
        if (row.kind === 'session' && ((row.depth ?? 0) === 0 || !families.length)) families.push([]);
        const family = families.at(-1);
        if ((row.kind === 'session' || row.kind === 'note') && family) family.push(row);
        else other.push(row);
    }

    const projects = new Map<string, { first: RackRow[]; rest: RackRow[]; count: number }>();
    const services: RackRow[] = [];
    const completed: RackRow[] = [];
    const paused: RackRow[] = [];
    for (const family of families) {
        const members = family.filter((row) => row.kind === 'session');
        const asking = members.some(asks);
        // A playbook's head is no session: its sessions are paused one by one, and all of them make the family.
        const heads = members[0]?.playbook_group ? members.filter((row) => row.depth === 1) : members.slice(0, 1);
        if (!asking && is_paused_family(members, heads)) paused.push(...family);
        else if (!asking && members.every((row) => row.complete)) completed.push(...family);
        else if (!asking && members.every((row) => shows_service_mark(row))) services.push(...family);
        else {
            const known = members.flatMap((row) => directories.get(row.session ?? '') ?? []);
            // Those under a playbook are in the order of who asks, which must not move the family.
            if (members[0]?.playbook_group) known.sort();
            const label = known[0] ?? 'No directory';
            const group = projects.get(label) ?? { first: [], rest: [], count: 0 };
            (asking ? group.first : group.rest).push(...family);
            group.count += members.filter(is_session).length;
            projects.set(label, group);
        }
    }

    const result: RackRow[] = [];
    for (const [label, group] of projects) {
        const cohort = DIRECTORY_PREFIX + label;
        const folded = folds.directories?.get(cohort) === true;
        const members = [...group.first, ...group.rest];
        const hidden_asks = folded ? members.filter((row) => is_session(row) && (folds.asks ?? asks)(row)).length : 0;
        result.push(
            {
                kind: 'cohort',
                cohort,
                text: label,
                cohort_count: group.count,
                ...(folded && group.count ? { cohort_hidden: group.count } : {}),
                ...(hidden_asks ? { cohort_asks: hidden_asks } : {}),
                dim: false,
                focused: false,
                actions: [],
            },
            ...(folded ? [] : members)
        );
    }
    function append_band(label: string, members: RackRow[], folded?: boolean): void {
        if (!members.length) return;
        const count = members.filter(is_session).length;
        result.push({
            kind: 'cohort',
            cohort: label,
            text: label === PAUSED_COHORT_LABEL ? `${label} (${count})` : `${label} · ${count}`,
            dim: false,
            focused: false,
            actions: [],
            ...(members === completed ? { complete: true } : {}),
        });
        if (!folded) result.push(...members);
    }
    append_band('Services', services, folds.services);
    append_band('Completed', completed, folds.completed);
    append_band(PAUSED_COHORT_LABEL, paused, folds.paused);
    return [...result, ...other];
}
