import type { RackRow } from '../engine/terminal/multi-terminal-layout.ts';
import { shows_service_mark } from '../engine/terminal/service-sessions.ts';
import { PAUSED_COHORT_LABEL, is_paused_family } from '../engine/terminal/paused-sessions.ts';

interface SidebarFolds {
    directories?: ReadonlyMap<string, boolean>;
    services?: boolean;
    completed?: boolean;
    paused?: boolean;
}

const DIRECTORY_PREFIX = 'directory:';

export function is_directory_heading(row: RackRow): boolean {
    return row.kind === 'cohort' && row.cohort?.startsWith(DIRECTORY_PREFIX) === true;
}

/** An ask moves a family to the front of its directory, even when folded. Keep the parent's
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
        if (!asking && is_paused_family(members)) paused.push(...family);
        else if (!asking && members.every((row) => row.complete)) completed.push(...family);
        else if (!asking && members.every((row) => shows_service_mark(row))) services.push(...family);
        else {
            const label =
                members.map((row) => (row.session ? directories.get(row.session) : undefined)).find((value) => value !== undefined) ??
                'No directory';
            const group = projects.get(label) ?? { first: [], rest: [], count: 0 };
            (asking ? group.first : group.rest).push(...family);
            group.count += members.length;
            projects.set(label, group);
        }
    }

    const result: RackRow[] = [];
    for (const [label, group] of projects) {
        const cohort = DIRECTORY_PREFIX + label;
        result.push(
            { kind: 'cohort', cohort, text: label, cohort_count: group.count, dim: false, focused: false, actions: [] },
            ...group.first
        );
        if (!folds.directories?.get(cohort)) result.push(...group.rest);
    }
    function append_band(label: string, members: RackRow[], folded?: boolean): void {
        if (!members.length) return;
        const count = members.filter((row) => row.kind === 'session').length;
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
