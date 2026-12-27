/**
 * A GROUPING FILE: which findings are one bug, prepared outside the rack and applied by the operator (`GroupingFile.vue`).
 * This file owns its format, what is checked before anything is offered, and the order in which it is sent:
 *
 *     {"groups": [{"head": "f-0123456789ab", "members": ["f-0123456789ac"], "fix": "https://github.com/example/shop/pull/12"}]}
 *
 * `head` keeps its name and `members` join it. `fix` may be left out; it is linked to the head, and resolves nothing.
 *
 * A GROUP IS APPLIED WHOLE, OR NOT OFFERED. One that cannot be read, or that names an id which is unknown, named twice, or
 * grouped somewhere else already, is refused with each such id and why. So is one that would bring along a report which the
 * file does not name: whoever wrote the file did not know of it. The other groups can still be applied.
 *
 * WHERE A GROUP STANDS IS READ FROM THE FINDINGS, NEVER REMEMBERED. What is already as the file says is not sent again. So a
 * file that stopped halfway goes on from there, also after a reload.
 *
 * The text stays in the page: only ids, revs and the fix are ever sent. Pure: it runs under bare `node --test`.
 */
import { z } from 'zod';

import { FINDING_GROUP_MAX, FINDING_ID_RE, finding_attachment_schema, type FindingRecord } from '@tldrack/schemas/findings.ts';

import type { FindingsCommand, FindingsOutcome } from '../agent-rack/findings-client.ts';
import { make_fix } from '../agent-rack/findings-view.ts';
import { counted, fix_text, group_problems, outcome_line, type Problem } from './problems-view.ts';

export const GROUPING_FILE_MAX_BYTES = 1024 * 1024;
/** Every group is drawn before it is applied, so a file holds no more than can be looked at. */
export const GROUPING_FILE_MAX_GROUPS = 200;

const id_schema = z.string('is not a finding id').regex(FINDING_ID_RE, 'is not a finding id (f- and 12 characters of 0-9 a-f)');
const group_schema = z.strictObject({
    head: id_schema,
    members: z
        .array(id_schema, 'is not a list of finding ids')
        .min(1, 'names no finding')
        .max(FINDING_GROUP_MAX - 1, `names more than ${FINDING_GROUP_MAX - 1} findings`),
    fix: z
        .string('is not a link')
        .refine((ref) => finding_attachment_schema.safeParse({ kind: 'fix', ref }).success, 'is not an https:// link or a full commit')
        .optional(),
});

/** One group as the file has it. */
export interface FileGroup {
    /** Its place in the file, from 1. */
    number: number;
    /** Null when it could not be read whole: `error` says why. */
    group: z.infer<typeof group_schema> | null;
    error: string | null;
    /** Every finding id it names, as often as it does, also when the rest of it could not be read. */
    ids: readonly string[];
}

const ids_in = (value: unknown): string[] =>
    [value].flat(2).filter((one): one is string => typeof one === 'string' && FINDING_ID_RE.test(one));

function read_group(value: unknown, at: number): FileGroup {
    const parsed = group_schema.safeParse(value);
    const { head, members } = (typeof value === 'object' && value !== null ? value : {}) as { head?: unknown; members?: unknown };
    const issue = parsed.error?.issues[0];
    const where = issue?.path.map((key) => (typeof key === 'number' ? `#${key + 1}` : String(key))).join(' ');
    return {
        number: at + 1,
        group: parsed.data ?? null,
        error: issue ? `It could not be read. ${where ? `${where} ` : ''}${issue.message}.` : null,
        ids: [...ids_in(head), ...ids_in(members)],
    };
}

export type ReadGrouping = { ok: true; groups: readonly FileGroup[] } | { ok: false; error: string };

/** The groups of a file, or why it is not a grouping file. A group that could not be read is one of them. */
export function read_grouping(text: string): ReadGrouping {
    let value: unknown;
    try {
        value = JSON.parse(text);
    } catch {
        return { ok: false, error: 'This file is not JSON.' };
    }
    const parsed = z.strictObject({ groups: z.array(z.unknown()) }).safeParse(value);
    if (!parsed.success) return { ok: false, error: 'This is not a grouping file: it holds one list, "groups", and nothing else.' };
    const { groups } = parsed.data;
    if (groups.length === 0) return { ok: false, error: 'This file has no groups.' };
    if (groups.length > GROUPING_FILE_MAX_GROUPS) {
        return { ok: false, error: `This file has ${groups.length} groups. Split it: one holds at most ${GROUPING_FILE_MAX_GROUPS}.` };
    }
    return { ok: true, groups: groups.map(read_group) };
}

// ── against the findings ─────────────────────────────────────────────────────

/** One finding that a group names. */
export interface GroupRow {
    id: string;
    /** Null when no finding has this id. */
    finding: FindingRecord | null;
    says: string;
    /** `says` is why its group is refused. */
    bad: boolean;
}

export interface CheckedGroup {
    number: number;
    /** `applied`: the findings are as it says. */
    standing: 'ready' | 'applied' | 'refused';
    /** Why it is refused, when that is not about one of its rows. */
    error: string | null;
    /** Its head first. Empty when it could not be read. */
    rows: readonly GroupRow[];
    /** How many rows of the list it makes one. */
    joins: number;
    fix: { ref: string; says: string } | null;
    /** What APPLY sends for it, in this order. Empty unless it is `ready`. */
    commands: readonly FindingsCommand[];
}

/** Whether a file's fix still has to be linked. Another one on the head may be newer, so it is never linked over. */
function check_fix(ref: string, { findings }: Problem): { link: boolean; says: string } {
    const [head] = findings;
    if (findings.some(({ fix }) => fix?.ref === ref)) return { link: false, says: 'is linked' };
    if (head.fix) return { link: false, says: `is not linked: the main report has another fix, ${fix_text(head.fix.ref)}` };
    return { link: true, says: 'will be linked' };
}

/** Every group of a file against the findings as they stand. `problems` holds every finding: one missing from it is unknown. */
export function check_grouping(groups: readonly FileGroup[], problems: readonly Problem[]): CheckedGroup[] {
    const problem_of = new Map(problems.flatMap((problem) => problem.findings.map(({ id }) => [id, problem] as const)));
    const named_in = new Map<string, number[]>();
    for (const { number, ids } of groups) for (const id of ids) named_in.set(id, [...(named_in.get(id) ?? []), number]);

    return groups.map(({ number, group, error, ids }) => {
        const refused = { number, standing: 'refused', error, rows: [], joins: 0, fix: null, commands: [] } as const;
        if (group === null) return refused;
        const { head: main } = group;
        const named = new Set(ids);

        function why_not(id: string): string | null {
            const others = (named_in.get(id) ?? []).filter((other) => other !== number);
            if (others.length) return `is also in group ${[...new Set(others)].join(', ')}`;
            if (ids.indexOf(id) !== ids.lastIndexOf(id)) return 'is named twice in this group';
            const problem = problem_of.get(id);
            if (!problem) return 'is unknown: no finding has this id';
            if (problem.id === main) return null;
            // Under another report that joins too, it comes along with that one.
            if (problem.id !== id) return id !== main && named.has(problem.id) ? null : `is already grouped under ${problem.id}`;
            const unnamed = problem.findings.filter((one) => !named.has(one.id)).length;
            return unnamed ? `already has ${counted(unnamed, 'report')} under it that the file does not name` : null;
        }
        const rows = [...named].map((id): GroupRow => {
            const problem = problem_of.get(id);
            const why = why_not(id);
            const says = why ?? (id === main ? 'is the main report' : problem?.id === main ? 'has joined' : 'will join');
            return { id, finding: problem?.findings.find((one) => one.id === id) ?? null, says, bad: why !== null };
        });
        const head = problem_of.get(main);
        if (!head || rows.some(({ bad }) => bad)) return { ...refused, rows };

        const joined = [...new Set(ids.flatMap((id) => problem_of.get(id) ?? []))];
        const commands: FindingsCommand[] = [];
        if (joined.length > 1) {
            const made = group_problems(joined, head.id);
            if (!made.ok) return { ...refused, rows, error: made.error };
            commands.push(made.command);
        }
        const fix = group.fix === undefined ? null : { ref: group.fix, ...check_fix(group.fix, head) };
        if (fix?.link) {
            const made = make_fix(head.id, head.findings[0].rev, fix.ref);
            if (!made.ok) return { ...refused, rows, error: made.error };
            // Last, so that a problem never has its fix before all of its reports.
            commands.push({ do: 'send', action: made.action });
        }
        return {
            number,
            standing: commands.length ? 'ready' : 'applied',
            error: null,
            rows,
            joins: joined.length,
            fix: fix && { ref: fix.ref, says: fix.says },
            commands,
        };
    });
}

// ── applying ─────────────────────────────────────────────────────────────────

/** What came of one APPLY. */
export interface Applied {
    /** How many groups it was pressed for, and the numbers of those that are stored whole. */
    of: number;
    done: readonly number[];
    /** The group that it stopped in, and why. Nothing after it was sent. */
    stopped: { number: number; why: string } | null;
}

const NOT_SENT = 'This page was hidden or the section went away, so no more was sent.';

/**
 * Send the groups that are ready, one press after another, each at the revs that were on screen at APPLY. It stops at the
 * first that is not stored: whatever stopped it may be true of the next one too. `send` settles with null when a press was
 * not sent.
 */
export async function apply_groups(
    groups: readonly CheckedGroup[],
    send: (command: FindingsCommand) => Promise<FindingsOutcome | null>,
    on_group: (number: number) => void = () => {}
): Promise<Applied> {
    const ready = groups.filter(({ standing }) => standing === 'ready');
    const done: number[] = [];
    for (const { number, commands } of ready) {
        on_group(number);
        for (const command of commands) {
            const outcome = await send(command);
            const batch = outcome?.batch;
            // The client may stop within a batch without a refusal. Then its last link is stored, and the rest was not sent.
            if (outcome?.status === 'done' && (!batch || batch.done === batch.of)) continue;
            const why = outcome === null || outcome.status === 'done' ? NOT_SENT : outcome_line(outcome);
            return { of: ready.length, done, stopped: { number, why } };
        }
        done.push(number);
    }
    return { of: ready.length, done, stopped: null };
}

/** What came of APPLY, in one line. */
export function applied_line({ of, done, stopped }: Applied): string {
    const said = `Applied ${done.length} of ${counted(of, 'group')}`;
    if (!stopped) return `${said}.`;
    const numbers = done.length ? ` (${done.join(', ')})` : '';
    return `${said}${numbers}, then stopped at group ${stopped.number}. ${stopped.why.replace(/\.$/, '')}. APPLY goes on from there.`;
}
