/**
 * A bridge's `/lessons` for tests, over the lessons, the runs and the fix jobs that a test holds: it lists, decides and claims as the real one
 * does, and every action and every reply is checked against the wire. Its fix jobs are `fixes-bridge.ts`. Every text is invented.
 */
import { fix_lesson_standing, type FixLandedRequest, type FixLandedState } from '@tldrack/schemas/fixes.ts';
import {
    lesson_action_schema, lesson_applied_again, lesson_detail_reply_schema, lesson_next_state, lesson_page_reply_schema, lesson_preview_reply_schema, lesson_record_schema, lesson_run_listed,
    lesson_runs_reply_schema, type LessonAction, type LessonDetailReply, type LessonPreviewReply, type LessonRecord, type LessonRun,
} from '@tldrack/schemas/lessons.ts';

import { fixes_bridge, lineage_of, over, type FixesBridge } from './fixes-bridge.ts';
import { DRAFT, KEPT, WAITING_RUN, reply } from './lessons-exchange.ts';

const T = 1_797_003_000;
export const NO_ANSWER = (): Response => {
    throw new TypeError('Failed to fetch');
};
export const status = (code: number, body: unknown = {}): Response => Response.json(body, { status: code });
export const id_of = (seq: number): string => `L-${seq.toString(16).padStart(8, '0')}`;
export const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;
export const claim = (number: number, at = T + 200) => ({ link: pull(number), at });

const KNOWN = { again: 0, runs: 0, claim: null, applied: null, came_back: null, back: null };
export const kept = (seq: number, more: Partial<LessonRecord> = {}): LessonRecord =>
    lesson_record_schema.parse({ ...KEPT, id: id_of(seq), seq, expires_at: 4_000_000_000, cue: `cue ${seq}`, lesson: `Lesson ${seq}`, ...KNOWN, ...more });
export const draft = (seq: number, more: Partial<LessonRecord> = {}): LessonRecord =>
    lesson_record_schema.parse({ ...DRAFT, id: id_of(seq), seq, cue: `cue ${seq}`, lesson: `Lesson ${seq}`, ...KNOWN, ...more });
export const paused = (seq: number, reason = 'The view is gone'): LessonRecord =>
    kept(seq, { state: 'paused', reports: 1, wrong: { run: KEPT.run!, step: 'S2', reason, at: T } });
/** It became code. */
export const fixed = (seq: number, number: number, more: Partial<LessonRecord> = {}): LessonRecord =>
    kept(seq, { state: 'retired', claim: claim(number, T - 1), applied: claim(number, T), ...more });
export const back = (seq: number, number: number, more: Partial<LessonRecord> = {}): LessonRecord =>
    fixed(seq, number, { again: 1, came_back: { runs: 1, run: KEPT.run!, at: T + 5 }, back: 'applied_came_back', ...more });
export const run_of = (n: number, more: Partial<LessonRun> = {}): LessonRun => ({
    ...WAITING_RUN, run: `R0500-${n.toString(16).padStart(4, '0')}`, title: `Run ${n}`, ended_at: T + n, ...more,
});

const QUEUED = reply<{ run: LessonRun }>('The operator presses REFLECT: the first').run.reflection!;
const DRAFTED = reply<NonNullable<LessonRun['reflection']>>('It drafts a lesson');
const DETAIL = reply<LessonDetailReply>('The draft, what its run tried');

export interface LessonsBridge {
    store: LessonRecord[];
    runs: LessonRun[];
    /** Each decision and REFLECT that was stored, in order. */
    actions: LessonAction[];
    /** What the next press on a lesson or a run gets in place of the answer. */
    instead: (() => Response)[];
    /** More of what one lesson is read with. */
    details: Record<string, Partial<LessonDetailReply>>;
    preview: LessonPreviewReply;
    /** Every scope that was tried. */
    tried: unknown[];
    landed: Record<string, FixLandedState>;
    /** The fix jobs; null: a bridge from before them. */
    fixes: FixesBridge | null;
    /** The bridge cannot turn a lesson into code. */
    older: boolean;
    /** How many of all its runs one read gives. */
    runs_page: number;
    unassigned: number;
    lesson: (seq: number) => LessonRecord;
    /** Something else moved this lesson. */
    change: (seq: number, more?: Partial<LessonRecord>) => LessonRecord;
    /** Its job's session opened this pull request, which claims it. */
    claims: (seq: number, number: number) => void;
    /** The session of this run starts, or ends with a draft. */
    reads: (n: number, session?: string) => void;
    drafts: (n: number, lesson: LessonRecord) => void;
    routes: Record<string, (query: URLSearchParams, init?: RequestInit) => unknown>;
}

export function lessons_bridge(): LessonsBridge {
    const at = (id: string) => bridge.store.findIndex((one) => one.id === id);
    const drawn = (lesson: LessonRecord): Partial<LessonRecord> => {
        if (!bridge.older) return lesson;
        const { runs: _runs, claim: _claim, applied: _applied, came_back: _came_back, back: _back, ...known } = lesson;
        return known;
    };
    const change = (id: string, more: Partial<LessonRecord>): LessonRecord => {
        const { rev, ...held } = bridge.store[at(id)]!;
        return (bridge.store[at(id)] = lesson_record_schema.parse({ ...held, rev: rev + 1, ...more }));
    };
    const move_run = (run: string, more: Partial<LessonRun>): LessonRun => {
        const i = bridge.runs.findIndex((one) => one.run === run);
        return (bridge.runs[i] = { ...bridge.runs[i]!, ...more });
    };
    const refused = (code: string, error: string, code_of = 422): Response => status(code_of, { ok: false, code, error });

    function decide(action: LessonAction): unknown {
        if (action.action === 'reflect_problem') throw new Error('no problem here');
        if (action.action === 'reflect') {
            const run = bridge.runs.find((one) => one.run === action.run)!;
            const attempt = run.rev + 1;
            return { ok: true, replayed: false, run: move_run(run.run, { rev: attempt, reflection: { ...QUEUED, run: run.run, attempt } }) };
        }
        const lesson = bridge.store[at(action.id)];
        if (!lesson) return refused('unknown_lesson', 'no such lesson');
        if (lesson.rev !== action.if_rev) return status(409, { ok: false, code: 'stale_rev', error: 'it has changed', lesson: drawn(lesson) });
        const state = lesson_applied_again(lesson, action.action) ? lesson.state : lesson_next_state(lesson.state, action.action);
        if (state === null) return refused('bad_transition', `it is ${lesson.state}`);
        if (action.action === 'applied') return { ok: true, lesson: change(lesson.id, { state, applied: { link: action.link, at: T + 900 }, came_back: null, back: null }) };
        const words = action.action === 'keep' ? { cue: action.cue ?? lesson.cue, lesson: action.lesson ?? lesson.lesson, scope: action.scope ?? lesson.scope } : {};
        return { ok: true, lesson: change(lesson.id, { ...words, state, ...(state === 'kept' ? { expires_at: 4_000_000_000 } : {}) }) };
    }

    const bridge: LessonsBridge = {
        store: [],
        runs: [],
        actions: [],
        instead: [],
        details: {},
        preview: { steps: 9, matched: 1, shown: [{ run: KEPT.run!, step: 'S1', title: 'Rename the shelf', match: { paths: [], terms: ['view'] } }] },
        tried: [],
        landed: {},
        fixes: null,
        older: false,
        runs_page: 25,
        unassigned: 0,
        lesson: (seq) => bridge.store[at(id_of(seq))]!,
        change: (seq, more = {}) => change(id_of(seq), more),
        claims: (seq, number) => {
            const job = bridge.fixes!.jobs.find(({ subject }) => subject === id_of(seq))!;
            bridge.fixes!.move(id_of(seq), over(job.seq, { state: 'ready', pr: pull(number) }));
            change(id_of(seq), { claim: claim(number), ...(bridge.lesson(seq).back ? { back: 'applied_fix_waits' } : {}) });
        },
        reads: (n, session) => {
            const { run, reflection } = bridge.runs.find((one) => one.run === run_of(n).run)!;
            move_run(run, { reflection: { ...reflection!, sent_at: reflection!.started_at, packet_digest: DRAFTED.packet_digest }, ...(session ? { session } : {}) });
        },
        drafts: (n, lesson) => {
            const { run } = run_of(n);
            const { reflection } = bridge.runs.find((one) => one.run === run)!;
            const { usage, packet_digest } = DRAFTED;
            const { started_at } = reflection!;
            const ended = { ...reflection!, state: 'lesson' as const, lesson: lesson.id, sent_at: started_at, ended_at: started_at + 9, usage, packet_digest };
            const { session: _session, ...held } = move_run(run, { reflection: ended });
            bridge.runs = bridge.runs.map((one) => (one.run === run ? held : one));
            bridge.store.push(lesson);
        },
        routes: {
            '/decision-secret': () => ({ secret: 'c'.repeat(64) }),
            '/lessons/counts': () => ({ waiting: 0, oldest_waiting_at: null, drafts: 0, paused: 0, expired: 0 }),
            '/lessons': (query) => {
                const id = query.get('id');
                if (id) {
                    const lesson = bridge.store[at(id)];
                    if (!lesson) return reply('A lesson that is not there');
                    const steps = { assignments: [], given: 0, held_out: 0 };
                    return lesson_detail_reply_schema.parse({ ...DETAIL, lesson: drawn(lesson), history: [], next_before: null, ...steps, ...bridge.details[id] });
                }
                if (query.has('preview')) {
                    bridge.tried.push(JSON.parse(query.get('scope')!));
                    return lesson_preview_reply_schema.parse(bridge.preview);
                }
                const newest = bridge.runs.toSorted((a, b) => b.ended_at - a.ended_at);
                if (query.has('runs')) {
                    if (query.get('runs') === 'waiting') return lesson_runs_reply_schema.parse({ runs: newest.filter(lesson_run_listed), next_before_run: null });
                    const from = newest.findIndex(({ run }) => run === query.get('before_run')) + 1;
                    const some = newest.slice(from, from + bridge.runs_page);
                    return lesson_runs_reply_schema.parse({ runs: some, next_before_run: newest.length > from + some.length ? some.at(-1)!.run : null });
                }
                const before = Number(query.get('before') ?? Infinity);
                const rest = bridge.store.filter(({ seq }) => seq < before).sort((a, b) => b.seq - a.seq);
                const page = rest.slice(0, Number(query.get('limit')));
                return lesson_page_reply_schema.parse({ lessons: page.map(drawn), next_before: rest.length > page.length ? page.at(-1)!.seq : null, unassigned: bridge.unassigned });
            },
            '/lessons/action': (_, init) => {
                const action = lesson_action_schema.parse(JSON.parse(String(init!.body)));
                const instead = bridge.instead.shift();
                if (instead) return instead();
                const answer = decide(action);
                if (!(answer instanceof Response)) bridge.actions.push(action);
                return answer;
            },
            '/fixes/landed': (_, init) => ({
                fixes: (JSON.parse(String(init!.body)) as FixLandedRequest).fixes.map(({ ref }) => ({
                    ref, state: bridge.landed[ref] ?? 'unknown', reason: bridge.landed[ref] ? null : 'signed_out',
                })),
            }),
            '/fixes': (query) => bridge.fixes?.get('/fixes', query),
            '/fixes/counts': (query) => bridge.fixes?.get('/fixes/counts', query),
            '/fixes/action': (_, init) => bridge.fixes?.act(JSON.parse(String(init!.body))),
        },
    };
    bridge.fixes = fixes_bridge((id) => {
        const lesson = bridge.store[at(id)];
        return lesson && { rev: lesson.rev, standing: fix_lesson_standing(lesson) };
    });
    return bridge;
}
export { lineage_of };
