/**
 * A scripted bridge under the PLAYBOOKS page: it keeps playbooks and their runs as the routes do
 * (`bridge/tldrack/playbooks/routes.py`), and a test moves the steps. The page reads every answer through the zod schemas, so
 * one that the real routes could not give fails there. The names are invented.
 */
import exchange from '../../schemas/tests/fixtures/playbooks-exchange.json' with { type: 'json' };
import {
    PLAYBOOK_FORMAT,
    playbook_action_schema,
    playbook_freed,
    playbook_joined,
    playbook_run_schema,
    playbook_written_schema,
    type Playbook,
    type PlaybookAction,
    type PlaybookBody,
    type PlaybookDraft,
    type PlaybookRun,
    type PlaybookRunStep,
    type PlaybookSkillsReply,
    type PlaybookWritten,
    type PlaybookVersion,
    type PlaybookWriter,
} from '@tldrack/schemas/playbooks';

export const FERN = '/garden/fern';
export const MOSS = '/garden/moss';
export const CEDAR = '/garden/cedar';
export const directories = [FERN, MOSS, CEDAR];

function body_of(title: string, steps: PlaybookWritten['steps']): PlaybookBody {
    return playbook_written_schema.parse({ format: PLAYBOOK_FORMAT, title, steps });
}

export const UPDATE = body_of('Update dependencies', [
    {
        id: 'fern',
        kind: 'agent',
        title: 'Update the client',
        directory: FERN,
        instruction: 'Update it.',
        skills: ['check-deps'],
        ask_first: true,
    },
    { id: 'moss', kind: 'agent', title: 'Update the server', directory: MOSS, instruction: 'Update it too.' },
    { id: 'review', kind: 'you', title: 'Review both changes', after: ['fern', 'moss'], position: { x: 360, y: 80 } },
]);
export const SYNC = body_of('Sync pull requests', [
    { id: 'fern', kind: 'agent', title: 'Sync the client', directory: FERN, instruction: 'Refresh open pull requests.' },
    { id: 'cedar', kind: 'agent', title: 'Sync the docs', directory: CEDAR, instruction: 'Flag conflicts.', after: ['fern'] },
]);

/** The loop of the contract's own example, `mix → (fix → look → taste) → note`, and its runs: before the first round, in the second,
 *  green in the third, stopped in the second, and one that no round of the four made green. */
export const LOOPED = playbook_written_schema.parse(exchange.bodies.looped.written);
export const LOOP_RUNS: PlaybookRun[] = exchange.looping.map(({ run }) => playbook_run_schema.parse({ ...run, body: LOOPED }));
LOOP_RUNS.push(spent_run(LOOP_RUNS[2]!));
function spent_run(green: PlaybookRun): PlaybookRun {
    const run = structuredClone(green);
    const [loop] = run.loops!;
    const third = structuredClone(loop!.past[1]!);
    third.steps.forEach((step, at) => Object.assign(step, { started_at: step.started_at && step.started_at + 100, ended_at: step.ended_at + 100 }, at === 2 && { result: 'Not green: it is dry.' }));
    Object.assign(loop!, { round: 4, ended: 'spent', past: [...loop!.past, { ...third, round: 3 }] });
    for (const step of run.steps.slice(1, 4)) Object.assign(step, { started_at: step.started_at && step.started_at + 100, ended_at: step.ended_at! + 100 });
    run.steps[3]!.result = 'Not green: it is still dry.';
    return playbook_run_schema.parse(run);
}

type Answer = { status: number; body: unknown };
const refused = (status: number, code: string, more: object = {}): Answer => ({
    status,
    body: { ok: false, code, error: `refused: ${code}`, ...more },
});

const AUTHOR = { lineage: 'b0b0b0b0-0000-4000-8000-000000000001', name: 'vc-9' };

export function playbooks_bridge() {
    let seconds = 1_790_000_000;
    let ids = 0;
    const next = (prefix: string) => `${prefix}-${(++ids).toString(16).padStart(8, '0')}`;
    const playbooks: Playbook[] = [];
    const runs: PlaybookRun[] = [];
    const drafts: PlaybookDraft[] = [];
    /** Every body a playbook had, by `id/rev`. */
    const bodies = new Map<string, PlaybookBody>();
    const log: { path: string; query: Record<string, string>; action?: PlaybookAction; secret: string | null }[] = [];
    const state = {
        /** Nothing answers. */
        down: false,
        /** The next action is carried out, and its answer is lost. */
        lose_answer: false,
        /** What the next action gets in place of its answer. */
        refuse: null as Answer | null,
        /** A draft can disappear, or its read fail, between the list and the detail request. */
        draft_answer: null as Answer | null,
        /** Holds every answer to an action back until it resolves. */
        hold: null as Promise<void> | null,
        /** Keeps the answer to each read of a run, which is what the bridge had when it was asked. */
        hold_run: null as Promise<void> | null,
        on: true as boolean | null,
        delivered: 0,
        /** The session DESCRIBE IT gets. Null: no account can start one. */
        starts: 'vc-7' as string | null,
        /** Those it started whose draft has not come. */
        writers: [] as PlaybookWriter[],
        versions: [] as PlaybookVersion[],
        page_size: 10,
        /** What each directory has. */
        skills: {} as Record<string, PlaybookSkillsReply['skills']>,
    };

    const find = (id: string) => playbooks.find((one) => one.id === id)!;
    const find_run = (id: string) => runs.find((one) => one.id === id)!;

    /** Another page's save, or this one's. */
    function write(body: PlaybookBody, id?: string): Playbook {
        seconds += 60;
        const made = id === undefined ? undefined : find(id);
        const playbook = {
            id: id ?? next('P'),
            rev: (made?.rev ?? 0) + 1,
            updated_at: seconds,
            archived: false,
            open_run: made?.open_run ?? null,
            body,
        };
        if (made) playbooks.splice(playbooks.indexOf(made), 1, playbook);
        else playbooks.unshift(playbook);
        bodies.set(`${playbook.id}/${playbook.rev}`, body);
        return playbook;
    }

    /** A session's draft: of a new playbook, or of a change to the one that is there now. */
    function propose(body: PlaybookBody, id?: string): PlaybookDraft {
        const draft = {
            id: next('DRAFT'),
            at: ++seconds,
            by: AUTHOR,
            playbook: id ?? null,
            rev: id === undefined ? 0 : find(id).rev,
            body,
        };
        drafts.unshift(draft);
        return draft;
    }

    function matches_base(draft: PlaybookDraft, playbook: Playbook): boolean {
        const base = bodies.get(`${playbook.id}/${draft.rev}`);
        const work = (body: PlaybookBody) => JSON.stringify(body, (key, value) => key === 'position' ? undefined : value);
        return !!base && work(base) === work(playbook.body);
    }

    function settle(action: Extract<PlaybookAction, { action: 'accept' | 'discard' }>): Answer {
        const draft = drafts.find(({ id }) => id === action.draft);
        if (!draft) return refused(422, 'unknown_draft');
        const playbook = draft.playbook === null ? null : find(draft.playbook);
        if (action.action === 'accept' && playbook && (playbook.rev !== action.if_rev || !matches_base(draft, playbook)))
            return refused(409, 'stale_rev', { playbook });
        drafts.splice(drafts.indexOf(draft), 1);
        if (action.action === 'discard') return { status: 200, body: { ok: true } };
        return { status: 200, body: { ok: true, playbook: write(action.body ?? draft.body, playbook?.id) } };
    }

    function free(run: PlaybookRun): void {
        for (const id of playbook_freed(run.body.steps, new Map(run.steps.map(({ step, state: is }) => [step, is])))) {
            const you = run.body.steps.find((step) => step.id === id)!.kind === 'you';
            Object.assign(
                run.steps.find(({ step }) => step === id)!,
                { state: 'ready', needs: you ? 'you' : null }
            );
        }
    }

    const new_step = (step: string): PlaybookRunStep => ({
        step,
        state: 'waiting',
        rev: 1,
        attempt: 0,
        note: null,
        needs: null,
        line: null,
        session: null,
        result: null,
        by: null,
        started_at: null,
        ended_at: null,
        sub_steps: [],
        caveats: [],
    });

    function start(playbook: Playbook, note: string | null = null, notes: { step: string; text: string }[] = []): PlaybookRun {
        const steps = playbook.body.steps.map(({ id }) => ({ ...new_step(id), note: notes.find(({ step }) => step === id)?.text ?? null }));
        const run: PlaybookRun = {
            id: next('RUN'),
            seq: runs.length + 1,
            playbook: playbook.id,
            playbook_rev: playbook.rev,
            state: 'open',
            note,
            started_at: seconds,
            ended_at: null,
            rev: 1,
            body: playbook.body,
            steps,
            learned: [],
            taught: [],
        };
        free(run);
        runs.unshift(run);
        playbook.open_run = run.id;
        return run;
    }

    function end(run: PlaybookRun, how: 'done' | 'stopped'): void {
        Object.assign(run, { state: how, ended_at: seconds, rev: 2 });
        for (const step of run.steps) Object.assign(step, { needs: null, line: null });
        find(run.playbook).open_run = runs.find((one) => one.playbook === run.playbook && one.state === 'open')?.id ?? null;
    }

    function join({ draft: id, run: run_id, waits, save, body }: Extract<PlaybookAction, { action: 'join' }>): Answer {
        const draft = drafts.find((one) => one.id === id);
        if (!draft) return refused(422, 'unknown_draft');
        const [run, playbook] = [find_run(run_id), find(draft.playbook!)];
        if (!matches_base(draft, playbook)) return refused(409, 'stale_rev', { playbook });
        if (run.state !== 'open') return refused(422, 'run_over');
        const states = new Map(run.steps.map(({ step, state: is }) => [step, is]));
        const joined = playbook_joined(run, states, playbook.body, body ?? draft.body);
        if (!joined || JSON.stringify(joined.waits) !== JSON.stringify(waits)) return refused(422, 'bad_state');
        run.body = joined.body;
        run.steps = [...run.steps, ...joined.added.map(new_step)];
        run.added = [...(run.added ?? []), ...joined.added.map((step) => ({ step, saved_as: save ? step : null }))];
        free(run);
        drafts.splice(drafts.indexOf(draft), 1);
        if (save) write(body ?? draft.body, playbook.id);
        return { status: 200, body: { ok: true, run } };
    }

    function act(action: PlaybookAction): Answer {
        const playbook = 'id' in action && action.id ? find(action.id) : undefined;
        if (action.action === 'save') {
            if (playbook && JSON.stringify(playbook.body) === JSON.stringify(action.body))
                return { status: 200, body: { ok: true, playbook } };
            if (playbook && playbook.rev !== action.if_rev) return refused(409, 'stale_rev', { playbook });
            return { status: 200, body: { ok: true, playbook: write(action.body, action.id) } };
        }
        if (action.action === 'run' && playbook) {
            if (playbook.open_run && !(playbook.body.parallel && action.request_id)) return refused(409, 'run_open', { run: find_run(playbook.open_run) });
            if (playbook.rev !== action.if_rev) return refused(409, 'stale_rev', { playbook });
            const missing = playbook.body.steps.flatMap((step) =>
                step.kind === 'agent'
                    ? step.skills.flatMap((skill) =>
                          (state.skills[step.directory] ?? []).some(({ name }) => name === skill) ? [] : [{ step: step.id, skill }]
                      )
                    : []
            );
            const run = start(playbook, action.note, action.notes);
            if (action.request_id) run.request_id = action.request_id;
            return { status: 200, body: { ok: true, run, replayed: false, missing } };
        }
        if (action.action === 'archive' && playbook) {
            if (playbook.rev !== action.if_rev) return refused(409, 'stale_rev', { playbook });
            if (playbook.archived) return refused(422, 'bad_state');
            if (playbook.open_run) return refused(409, 'run_open', { run: find_run(playbook.open_run) });
            playbook.archived = true;
            return { status: 200, body: { ok: true, playbook } };
        }
        if (action.action === 'delete') {
            if (!playbook) return refused(422, 'unknown_playbook');
            if (playbook.rev !== action.if_rev) return refused(409, 'stale_rev', { playbook });
            if (playbook.open_run) return refused(409, 'run_open', { run: find_run(playbook.open_run) });
            playbooks.splice(playbooks.indexOf(playbook), 1);
            for (const list of [runs, drafts])
                list.splice(0, list.length, ...(list.filter((one) => one.playbook !== playbook.id) as never[]));
            return { status: 200, body: { ok: true } };
        }
        if (action.action === 'undo' && playbook) {
            if (playbook.rev !== action.if_rev) return refused(409, 'stale_rev', { playbook });
            return { status: 200, body: { ok: true, playbook: write(bodies.get(`${playbook.id}/${action.to}`)!, playbook.id) } };
        }
        if (action.action === 'accept' || action.action === 'discard') return settle(action);
        if (action.action === 'join') return join(action);
        if (action.action === 'describe') {
            if (playbook && playbook.rev !== action.if_rev) return refused(409, 'stale_rev', { playbook });
            if (!directories.includes(action.directory)) return refused(422, 'unknown_directory');
            if (state.starts !== null)
                state.writers.push({
                    session: state.starts,
                    label: 'playbook-draft',
                    state: 'writing',
                    playbook: action.id ?? null,
                    drafted: false,
                });
            return state.starts === null
                ? refused(503, 'cannot_start')
                : { status: 200, body: { ok: true, session: state.starts, directory: action.directory } };
        }
        if (action.action === 'stop') {
            const run = find_run(action.run);
            if (run.state !== 'open') return refused(422, 'run_over');
            end(run, 'stopped');
            return { status: 200, body: { ok: true, run } };
        }
        return refused(400, 'invalid');
    }

    function read(query: Record<string, string>): Answer {
        if (query.run) return { status: 200, body: { run: runs.find(({ id }) => id === query.run) ?? null } };
        if (query.draft) return state.draft_answer ?? { status: 200, body: { draft: drafts.find(({ id }) => id === query.draft) ?? null } };
        if (query.id && query.rev) {
            const [body, rev] = [bodies.get(`${query.id}/${query.rev}`), Number(query.rev)];
            const version = {
                rev,
                at: seconds,
                by: 'operator',
                run: null,
                back_to: null,
                previous: null,
                changes: { fields: [], steps: [] },
                body,
            };
            return { status: 200, body: { version: body ? version : null } };
        }
        if (query.id) {
            const older = state.versions.filter(({ rev }) => !query.before || rev < Number(query.before));
            const versions = older.slice(0, state.page_size);
            const next_before = older.length > versions.length ? versions.at(-1)!.rev : null;
            return { status: 200, body: { playbook: find(query.id) ?? null, versions, next_before } };
        }
        const rows = playbooks
            .filter(({ archived }) => archived === (query.show === 'archived'))
            .map(({ body, ...more }) => {
                const last = runs.find((run) => run.playbook === more.id && run.state !== 'open');
                const last_run = last ? { id: last.id, state: last.state, ended_at: last.ended_at } : null;
                return { ...more, title: body.title, summary: body.summary, steps: body.steps.length, last_run };
            });
        const listed = runs
            .filter((run) =>
                query.runs
                    ? run.playbook === query.runs && run.state !== 'open' && (!query.before || run.seq < Number(query.before))
                    : run.state === 'open'
            )
            .map(({ body, steps, rev: _rev, learned: _learned, taught: _taught, added: _added, ...more }) => ({
                ...more,
                title: body.title,
                steps: steps.map(({ step, state: is, needs, delivery }, at) => {
                    const work = body.steps[at]!;
                    return { step, title: work.title, state: is, needs, artifact: work.kind === 'agent' ? work.artifact : undefined, delivery };
                }),
                caveats: [],
            }));
        if (query.runs) {
            const past = listed.slice(0, state.page_size);
            return { status: 200, body: { runs: past, next_before: listed.length > past.length ? past.at(-1)!.seq : null } };
        }
        const places = directories.map((path) => ({ label: path.slice(8), path }));
        return {
            status: 200,
            body: {
                playbooks: rows,
                archived: playbooks.filter(({ archived }) => archived).length,
                runs: listed,
                drafts: drafts.map(({ body, ...row }) => ({ ...row, title: body.title })),
                writers: state.writers,
                directories: places,
            },
        };
    }

    async function answer(url: URL, init?: RequestInit): Promise<Answer> {
        const query = Object.fromEntries(url.searchParams);
        const secret = new Headers(init?.headers).get('X-VC-Decision-Secret');
        const entry: (typeof log)[number] = { path: url.pathname, query, secret };
        log.push(entry);
        if (url.pathname === '/features') return { status: 200, body: { features: [{ key: 'playbooks', on: state.on }] } };
        if (url.pathname === '/decision-secret') return { status: 200, body: { secret: 'a'.repeat(64) } };
        if (url.pathname === '/snapshot') return { status: 200, body: { bridge: { port: 7681 } } };
        if (url.pathname === '/kill-session') {
            state.writers = state.writers.filter(({ session }) => session !== query.session);
            return { status: 200, body: { ok: true, killed: true } };
        }
        if (url.pathname === '/focus') return { status: 200, body: { ok: true, delivered: state.delivered } };
        if (url.pathname === '/playbooks') {
            const given = structuredClone(read(query));
            if (query.run && state.hold_run) await state.hold_run;
            return given;
        }
        if (url.pathname === '/playbooks/skills') {
            const { directory } = query;
            return directories.includes(directory!)
                ? { status: 200, body: { directory, skills: state.skills[directory!] ?? [] } }
                : refused(422, 'unknown_directory');
        }
        if (secret === null) return refused(403, 'not_operator');
        const action = playbook_action_schema.parse(JSON.parse(String(init?.body)));
        entry.action = action;
        if (state.hold) await state.hold;
        const given = state.refuse ?? act(action);
        state.refuse = null;
        if (state.lose_answer) {
            state.lose_answer = false;
            throw new TypeError('Failed to fetch');
        }
        return given;
    }

    return {
        state,
        log,
        playbooks,
        runs,
        drafts,
        bodies,
        write,
        propose,
        start: (id: string) => start(find(id)),
        /** What the engine and the agents do to one step. */
        move: (run: PlaybookRun, id: string, more: Partial<PlaybookRunStep>) => {
            const step = run.steps.find((one) => one.step === id)!;
            const works = more.state === 'running';
            const settled = more.state === 'done';
            Object.assign(
                step,
                { needs: null, line: null, rev: step.rev + 1 },
                works && !step.session
                    ? {
                          attempt: 1,
                          started_at: seconds,
                          session: { lineage: `a0a0a0a0-0000-4000-8000-${String(++ids).padStart(12, '0')}`, name: `vc-${id}` },
                      }
                    : {},
                settled ? { ended_at: seconds, by: 'agent', result: 'Done.' } : {},
                more
            );
            free(run);
            if (run.steps.every(({ state: is }) => is === 'done')) end(run, 'done');
        },
        actions: () => log.flatMap(({ action }) => action ?? []),
        fetch: async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
            if (state.down) throw new TypeError('Failed to fetch');
            const { status, body } = await answer(new URL(String(input)), init);
            return new Response(JSON.stringify(body), { status });
        },
    };
}
export type PlaybooksBridge = ReturnType<typeof playbooks_bridge>;
