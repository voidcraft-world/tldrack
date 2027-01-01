/**
 * A bridge's `/fixes` for tests, as `schemas/src/fixes.ts` says it answers, over whatever problems a test holds. Every request
 * and every reply is checked against the wire. No job starts here by itself: a test moves one. Every text is invented.
 */
import {
    FIX_AT_WORK, FIX_LIMIT_DEFAULT, FIX_UNSETTLED, fix_action_schema, fix_can_start, fix_checks_reply_schema, fix_closed_reply_schema, fix_counts_reply_schema,
    fix_finish_off_reply_schema, fix_finish_reply_schema, fix_job_holds,
    fix_job_schema, fix_page_reply_schema, fix_start_now_reply_schema, fix_start_reply_schema, fix_suggest_reply_schema, parse_fixes_query,
    type FixAction, type FixFinish, type FixJob, type FixStanding,
} from '@tldrack/schemas/fixes.ts';

export const SHOP = 'shop-0123abcd';
export const TIDES = 'tide-table-4567cdef';
export const lineage_of = (seq: number): string => `d${String(seq).padStart(7, '0')}-0000-4000-8000-000000000000`;

/** What the bridge knows of a subject: its rev and where it stands. Undefined: it is not in the store. */
export type Stands = (subject: string) => { rev: number; standing: FixStanding } | undefined;

export interface FixesBridge {
    jobs: FixJob[];
    limit: number;
    /** It can finish a job by itself, and says so. Off: a bridge from before that. */
    finishes: boolean;
    /** Whether the pull requests of a repository get checks: they do unless it says another. */
    checks: Record<string, boolean | null>;
    /** Each action that arrived, in order. */
    actions: FixAction[];
    repositories: string[];
    /** Which repository each subject is about; the first of `repositories` unless it says another, or null. */
    suggests: Record<string, string | null>;
    /** What becomes of the next actions in place of an answer. `lost`: carried out, and the answer never came. */
    instead: ('lost' | 'dropped' | Response)[];
    /** Change a job as the bridge or its session would. */
    move: (subject: string, more: Partial<FixJob>) => FixJob;
    work: (subject: string, now?: 'busy' | 'asks' | 'idle' | 'gone') => FixJob;
    get: (path: string, query: URLSearchParams) => unknown;
    act: (body: unknown) => unknown;
}

export function make_job(seq: number, subject: string, more: Partial<FixJob> = {}): FixJob {
    return fix_job_schema.parse({
        id: `FIX-${seq.toString(16).padStart(8, '0')}`, seq, subject, repository: SHOP, state: 'queued', held: null, session: null,
        pr: null, reason: null, at: 1_797_003_000 + seq, started_at: null, settled_at: null, ...more,
    });
}
/** A job that finishes by itself, as far as it is. */
export const finish_of = (more: Partial<FixFinish> = {}): FixFinish => ({ asked_at: 1_797_003_050, waits: null, repairs: 0, merged_at: null, resolved_at: null, ...more });
const session_of = (seq: number, now: 'busy' | 'asks' | 'idle' | 'gone' = 'busy'): FixJob['session'] => ({
    lineage: lineage_of(seq), name: `fix-${seq}`, now,
});
/** A job at work, or one that has ended. */
export const at_work = (seq: number, now?: 'busy' | 'asks' | 'idle' | 'gone'): Partial<FixJob> => ({
    state: 'working', session: session_of(seq, now), started_at: 1_797_003_100,
});
export const over = (seq: number, more: Partial<FixJob>, now: 'busy' | 'idle' | 'gone' = 'idle'): Partial<FixJob> => ({
    ...at_work(seq, now), settled_at: 1_797_003_200, ...more,
});

export function fixes_bridge(stands: Stands): FixesBridge {
    const presses = new Map<string, { subject: string; outcome: string; job: string | null }[]>();
    const newest = (subject: string) => bridge.jobs.filter((job) => job.subject === subject).sort((a, b) => b.seq - a.seq)[0];
    const by_id = (id: string | null) => bridge.jobs.find((job) => job.id === id) ?? null;
    const many = (...states: string[]) => bridge.jobs.filter(({ state }) => states.includes(state)).length;

    /** What a job says of finishing by itself, with a bridge that can. */
    const wish = (on: boolean): Partial<FixJob> => (bridge.finishes ? { finish: on ? finish_of() : null } : {});
    const is_open = ({ state, finish }: FixJob): boolean => (state === 'ready' || (FIX_UNSETTLED as readonly string[]).includes(state)) && !finish?.merged_at;

    function start({ press, subjects, finish }: Extract<FixAction, { action: 'start' }>): unknown {
        const before = presses.get(press);
        const made = before ?? subjects.map(({ id, if_rev, repository }) => {
            const now = stands(id);
            const last = newest(id);
            const say = (outcome: string, job: string | null = null) => ({ subject: id, outcome, job });
            if (!now) return say('unknown_subject');
            if (last && fix_job_holds(last.state, now.standing)) return say('has_job', last.id);
            if (now.rev !== if_rev) return say('stale_rev');
            if (!fix_can_start(now.standing)) return say('bad_state');
            if (!bridge.repositories.includes(repository)) return say('unknown_repository');
            const job = make_job(bridge.jobs.length + 1, id, { repository, ...wish(finish === true) });
            bridge.jobs.push(job);
            return say('queued', job.id);
        });
        presses.set(press, made);
        return fix_start_reply_schema.parse({ ok: true, subjects: made.map((one) => ({ ...one, job: by_id(one.job) })), replayed: before !== undefined });
    }

    function carry_out(action: FixAction): unknown {
        switch (action.action) {
            case 'start':
                return start(action);
            case 'stop': {
                const job = by_id(action.job)!;
                return { ok: true, job: bridge.move(job.subject, { state: 'stopped', held: null, settled_at: 1_797_009_000 }) };
            }
            case 'stop_queued': {
                const queued = bridge.jobs.filter(({ state }) => state === 'queued');
                for (const { subject } of queued) bridge.move(subject, { state: 'stopped', held: null, settled_at: 1_797_009_000 });
                return { ok: true, stopped: queued.length };
            }
            case 'start_now': {
                const job = by_id(action.job)!;
                return fix_start_now_reply_schema.parse({ ok: true, job: job.held?.startsWith('pull_') ? bridge.move(job.subject, { held: null }) : job });
            }
            case 'finish': {
                const job = by_id(action.job)!;
                return fix_finish_reply_schema.parse({ ok: true, job: bridge.move(job.subject, wish(action.on)) });
            }
            case 'finish_off': {
                const asked = bridge.jobs.filter((job) => job.finish && is_open(job));
                const left = asked.filter(({ finish }) => finish!.waits === 'merging');
                const off = asked.filter((job) => !left.includes(job));
                for (const { subject } of off) bridge.move(subject, wish(false));
                return fix_finish_off_reply_schema.parse({ ok: true, off: off.length, left: left.map(({ id }) => id) });
            }
            case 'limit':
                bridge.limit = action.limit;
                return { ok: true, limit: action.limit };
            case 'close_sessions': {
                const closed = action.jobs.filter((id) => by_id(id)?.session?.now === 'idle');
                for (const id of closed) Object.assign(by_id(id)!.session!, { now: 'gone' });
                return fix_closed_reply_schema.parse({ ok: true, closed, left: action.jobs.filter((id) => by_id(id)?.session?.now === 'busy') });
            }
        }
    }

    const bridge: FixesBridge = {
        jobs: [],
        limit: FIX_LIMIT_DEFAULT,
        finishes: false,
        checks: {},
        actions: [],
        repositories: [SHOP, TIDES],
        suggests: {},
        instead: [],
        move: (subject, more) => {
            const at = bridge.jobs.indexOf(newest(subject)!);
            return (bridge.jobs[at] = fix_job_schema.parse({ ...bridge.jobs[at], ...more }));
        },
        work: (subject, now) => bridge.move(subject, at_work(newest(subject)!.seq, now)),
        get: (path, query) => {
            if (path === '/fixes/counts') {
                const holds = (state: 'ready' | 'cannot' | 'ended') => bridge.jobs.filter((job) => job.state === state && newest(job.subject) === job).length;
                return fix_counts_reply_schema.parse({ queued: many('queued'), working: many(...FIX_AT_WORK), ready: holds('ready'), short: holds('cannot') + holds('ended'), limit: bridge.limit });
            }
            const asked = parse_fixes_query(query).data!;
            if ('suggest' in asked) {
                const suggested = asked.suggest.map((subject) => ({ subject, repository: subject in bridge.suggests ? bridge.suggests[subject]! : (bridge.repositories[0] ?? null) }));
                return fix_suggest_reply_schema.parse({ suggested, repositories: bridge.repositories, ...(bridge.finishes ? { finish: true } : {}) });
            }
            if ('checks' in asked) return fix_checks_reply_schema.parse({ checks: asked.checks.map((repository) => ({ repository, checks: bridge.checks[repository] ?? (repository in bridge.checks ? null : true) })) });
            if ('subjects' in asked) throw new Error('this page reads whole pages');
            const { limit, before = Number.MAX_SAFE_INTEGER } = asked;
            const rest = bridge.jobs.filter(({ seq }) => seq < before).sort((a, b) => b.seq - a.seq);
            return fix_page_reply_schema.parse({ jobs: rest.slice(0, limit), next_before: rest.length > limit ? rest[limit - 1]!.seq : null });
        },
        act: (body) => {
            const action = fix_action_schema.parse(body);
            const instead = bridge.instead.shift();
            if (instead instanceof Response) return instead;
            bridge.actions.push(action);
            if (instead !== 'dropped') {
                const answer = carry_out(action);
                if (instead !== 'lost') return answer;
            }
            throw new TypeError('Failed to fetch');
        },
    };
    return bridge;
}
