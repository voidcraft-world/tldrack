/**
 * The rules in the header of `src/fixes.ts`, in the fewest lines and without its caps. Replaying fixtures/fixes-exchange.json
 * through it proves the fixture says what that header says, so a store that replays the fixture too agrees with both. It
 * stands in for the store, the engine that starts sessions and the routes. What only the bridge can know is told: which
 * session a claim made, whether it came up, what it does now, and where the reporting sessions worked.
 */
import { isDeepStrictEqual } from 'node:util';

import {
  type FindingDetailReply,
  type FindingPageReply,
  type FindingRecord,
  finding_action_schema,
  finding_problem,
  finding_submission_schema,
  parse_finding_counts_query,
  parse_findings_query,
} from '../src/findings.ts';
import {
  FIXES_FEATURE,
  FIX_AT_WORK,
  FIX_LIMIT_DEFAULT,
  FIX_READY_HOLDS,
  FIX_REFUSALS,
  FIX_UNSETTLED,
  type FixAction,
  type FixCounts,
  type FixEvent,
  type FixFinish,
  type FixHeld,
  type FixJob,
  type FixReadRequest,
  type FixRefusal,
  type FixReport,
  type FixSessionState,
  type FixStanding,
  type FixStart,
  type FixStarted,
  type FixVerb,
  type FixWait,
  fix_action_schema,
  fix_can_start,
  fix_commit,
  fix_job_holds,
  fix_lesson_standing,
  fix_next_state,
  fix_pull_request,
  fix_subject_kind,
  fix_verb_schema,
  parse_fixes_query,
} from '../src/fixes.ts';
import { type LessonDetailReply, lesson_action_schema, parse_lessons_query } from '../src/lessons.ts';
import { ReferenceFindings } from './reference-findings.ts';
import { type Chosen, type Ended, NOT_OPERATOR as NO_LESSON_OPERATOR, ReferenceLessons, type Settled } from './reference-lessons.ts';

export interface Answer {
  status: number;
  reply: Record<string, unknown>;
}
/** A session, by its pane. */
export interface Session {
  lineage: string;
  name: string;
}
export interface World {
  /** What the worktree plugin serves. */
  repositories: string[];
  /** Where each reporting session worked, by lineage. */
  places: Record<string, string>;
}
/** One step of the exchange: its `about` says how it is read. */
export interface Step {
  note: string;
  at: number;
  as?: string;
  off?: true;
  finding?: { submit?: unknown; act?: unknown; read?: string; count?: string };
  lesson?: { end?: Ended; act?: unknown; settle?: Settled; assign?: Chosen; read?: string };
  act?: { action: string };
  verb?: { verb: string };
  read?: string;
  count?: '';
  claim?: string;
  came?: { session: string; event: 'up' | 'lost' };
  hold?: { job: string; why: FixHeld };
  now?: { session: string; now: FixSessionState | null };
  finisher?: { job: string; event: 'waits' | 'repair' | 'sent' | 'merged'; why?: FixWait };
  lessons?: 'on' | 'off';
  status?: number;
  reply?: Record<string, unknown>;
}
/** A subject as it stands. A finding that is no head stands nowhere of its own. */
interface Subject {
  rev: number;
  standing: FixStanding | null;
  /** Every finding of its problem, or the lesson. */
  ids: string[];
}

const ok = (reply: Record<string, unknown>): Answer => ({ status: 200, reply });
const refuse = (code: FixRefusal, more: Record<string, unknown> = {}): Answer => ({ status: FIX_REFUSALS[code], reply: { ok: false, code, ...more } });
const asked = (at: number): FixFinish => ({ asked_at: at, waits: null, repairs: 0, merged_at: null, resolved_at: null });
const is_one_of = (names: readonly string[], value: string) => names.includes(value);

const OFF = refuse('off', { feature: FIXES_FEATURE });
const NOT_OPERATOR = refuse('not_operator');

export class ReferenceFixes {
  private readonly jobs: FixJob[] = [];
  private readonly presses = new Map<string, { body: FixStart; made: Array<Omit<FixStarted, 'job'> & { job: string | null }> }>();
  private limit = FIX_LIMIT_DEFAULT;
  private readonly world: World;
  private readonly findings: ReferenceFindings;
  private readonly lessons: ReferenceLessons;
  /** The finding revs that each job's first `ready` found, and the jobs whose merge was sent. */
  private readonly found = new Map<string, Record<string, number>>();
  private readonly sent = new Set<string>();
  /** Set while lessons are off. */
  lessons_off = false;

  constructor(world: World, findings: ReferenceFindings, lessons: ReferenceLessons) {
    this.world = world;
    this.findings = findings;
    this.lessons = lessons;
  }

  act(action: FixAction, at: number): Answer {
    switch (action.action) {
      case 'start':
        return this.start(action, at);
      case 'stop': {
        const job = this.jobs.find(({ id }) => id === action.job);
        if (job === undefined) return refuse('unknown_job');
        if (job.state !== 'stopped' && !this.move(job, 'stop', at)) return refuse('bad_state', { state: job.state });
        return ok({ ok: true, job: { ...job } });
      }
      case 'stop_queued': {
        const queued = this.jobs.filter(({ state }) => state === 'queued');
        for (const job of queued) this.move(job, 'stop', at);
        return ok({ ok: true, stopped: queued.length });
      }
      case 'start_now': {
        const job = this.jobs.find(({ id }) => id === action.job);
        if (job === undefined) return refuse('unknown_job');
        if (!is_one_of([...FIX_UNSETTLED, 'ready'], job.state)) return refuse('bad_state', { state: job.state });
        // The hold that a pull request makes ends. That no later one comes is the engine's, which is not in the exchange.
        if (job.held?.startsWith('pull_')) job.held = null;
        return ok({ ok: true, job: { ...job } });
      }
      case 'finish': {
        const job = this.jobs.find(({ id }) => id === action.job);
        if (job === undefined) return refuse('unknown_job');
        if ((job.finish !== null) !== action.on) {
          if (job.finish?.merged_at || fix_subject_kind(job.subject) === 'lesson' || !is_one_of([...FIX_UNSETTLED, 'ready'], job.state)) return refuse('bad_state', { state: job.state });
          if (this.sent.has(job.id)) return refuse('merging');
          job.finish = action.on ? asked(at) : null;
        }
        return ok({ ok: true, job: { ...job } });
      }
      case 'finish_off': {
        const wanted = this.jobs.filter(({ state, finish }) => finish && finish.merged_at === null && is_one_of([...FIX_UNSETTLED, 'ready'], state));
        const left = wanted.filter(({ id }) => this.sent.has(id));
        const off = wanted.filter((job) => !left.includes(job));
        for (const job of off) job.finish = null;
        return ok({ ok: true, off: off.length, left: left.map(({ id }) => id) });
      }
      case 'limit':
        this.limit = action.limit;
        return ok({ ok: true, limit: this.limit });
      case 'close_sessions': {
        const open = this.jobs.filter(({ id, session }) => action.jobs.includes(id) && session !== null && session.now !== 'gone');
        const closed = open.filter(({ state, session }) => !is_one_of(FIX_UNSETTLED, state) && session!.now === 'idle');
        for (const job of closed) this.now(job.session!.lineage, 'gone', at);
        const ids = (jobs: FixJob[]) => action.jobs.filter((id) => jobs.some((job) => job.id === id));
        return ok({ ok: true, closed: ids(closed), left: ids(open.filter((job) => !closed.includes(job))) });
      }
    }
  }

  /** `session` is the pane's, whatever it asks for. */
  verb(verb: FixVerb, session: Session, at: number): Answer {
    const job = this.jobs.find((one) => one.session?.lineage === session.lineage);
    if (job === undefined) return refuse('no_job');
    if (job.state === 'starting') this.move(job, 'up', at);
    if (verb.verb === 'cannot' && job.state === 'cannot' && job.reason === verb.reason) return ok({ ok: true, job: job.id, replayed: true });
    if (is_one_of(['cannot', 'ended', 'stopped'], job.state)) return refuse('job_over', { state: job.state });
    if (verb.verb === 'brief') return this.brief(job);
    if (verb.verb === 'cannot') {
      if (!this.move(job, 'cannot', at)) return refuse('bad_state', { state: job.state });
      job.reason = verb.reason;
      return ok({ ok: true, job: job.id, replayed: false });
    }
    const proof = 'proof' in verb ? verb.proof : undefined;
    const pr = 'commit' in verb ? fix_commit(verb.commit) : fix_pull_request(verb.pr);
    if (pr === null) return refuse(proof === undefined ? 'not_a_pull_request' : 'not_a_commit');
    if (proof !== undefined && fix_subject_kind(job.subject) === 'lesson') return refuse('bad_state', { state: job.state });
    if (job.pr === pr && job.finish && job.finish.merged_at === null) job.finish = { ...job.finish, waits: null };
    if (job.state === 'ready') return job.pr === pr ? ok({ ok: true, job: job.id, pr, replayed: true }) : refuse('other_pull_request', { pr: job.pr });
    this.move(job, 'ready', at);
    job.pr = pr;
    // GitHub is not in the exchange: every commit it names has landed, so nothing else has to be asked for.
    if (proof !== undefined) Object.assign(job, { proof, finish: job.finish ?? asked(job.at) });
    if (fix_subject_kind(job.subject) === 'lesson') this.lessons.claim(job.subject, pr, session, at);
    else {
      const observer = { kind: 'agent', ...session } as const;
      const place = { source: { lineage: session.lineage, label: session.name }, run: null, turn: null, revision: null };
      this.findings.claim({ submission_id: job.id, id: job.subject, ref: pr }, { observer, place }, at);
      this.found.set(job.id, this.revs(job.subject));
    }
    return ok({ ok: true, job: job.id, pr, replayed: false });
  }

  /** What the finisher learned of a `ready` job that finishes by itself. `merged`: it is proven, so the problem is resolved if it is as it was. */
  finisher(id: string, event: 'waits' | 'repair' | 'sent' | 'merged', why: FixWait | undefined, at: number): void {
    const job = this.jobs.find((one) => one.id === id)!;
    const finish = job.finish!;
    if (event === 'waits') job.finish = { ...finish, waits: why! };
    if (event === 'repair') job.finish = { ...finish, waits: 'repairing', repairs: finish.repairs + 1 };
    if (event === 'sent') {
      this.sent.add(id);
      job.finish = { ...finish, waits: 'merging' };
    }
    if (event !== 'merged') return;
    this.sent.delete(id);
    const head = this.head(job.subject);
    const { fix, standing } = finding_problem(this.problem(head));
    let left: FixWait | null = null;
    if (standing === 'came_back') left = 'came_back';
    else if (fix?.ref !== job.pr) left = 'other_fix';
    else if (!is_one_of(FIX_READY_HOLDS, standing)) left = 'decided';
    else if (!isDeepStrictEqual(Object.keys(this.revs(head)).sort(), Object.keys(this.found.get(id)!).sort())) left = 'grouped';
    else if (!isDeepStrictEqual(this.revs(head), this.found.get(id))) left = 'new_report';
    if (left === null) this.findings.resolve(head, job.pr!, { job: id, asked_at: finish.asked_at }, at);
    job.finish = { ...finish, waits: left, merged_at: at, resolved_at: left === null ? at : null };
  }

  private revs(subject: string): Record<string, number> {
    return Object.fromEntries(this.problem(this.head(subject)).map(({ id, rev }) => [id, rev]));
  }

  /** The engine asks for the next job, with the session it would start. Null: none is queued, or the limit is reached. */
  claim(session: Session, at: number): string | null {
    const at_work = this.jobs.filter(({ state }) => is_one_of(FIX_AT_WORK, state)).length;
    const next = this.jobs.find(({ state }) => state === 'queued');
    if (next === undefined || at_work >= this.limit) return null;
    this.move(next, 'claim', at);
    Object.assign(next, { held: null, started_at: at, session: { ...session, now: null } });
    return next.id;
  }

  /** The session was started, or never came. Said of a job that was stopped meanwhile, it moves nothing. */
  came(lineage: string, event: 'up' | 'lost', at: number): void {
    const job = this.jobs.find((one) => one.session?.lineage === lineage)!;
    if (event === 'up') this.now(lineage, 'busy', at);
    const moved = this.move(job, event, at);
    if (event !== 'lost') return;
    if (moved) Object.assign(job, { session: null, started_at: null });
    else this.now(lineage, 'gone', at);
  }

  hold(id: string, why: FixHeld): void {
    this.jobs.find((job) => job.id === id)!.held = why;
  }

  /** What a session does from now on. Null: the live sessions cannot be read, and that ends nothing. */
  now(lineage: string, now: FixSessionState | null, at: number): void {
    const job = this.jobs.find((one) => one.session?.lineage === lineage)!;
    job.session = { ...job.session!, now };
    if (now === 'gone') this.move(job, 'gone', at);
  }

  read(request: FixReadRequest): Answer {
    if ('subjects' in request) {
      return ok({
        jobs: request.subjects.flatMap((subject) => {
          const job = this.jobs_of(subject).at(-1);
          return job === undefined ? [] : [{ subject, job: { ...job } }];
        }),
      });
    }
    if ('suggest' in request) return ok({ suggested: request.suggest.map((subject) => ({ subject, repository: this.suggested(subject) })), repositories: this.world.repositories, finish: true });
    if ('checks' in request) return ok({ checks: request.checks.map((repository) => ({ repository, checks: null })) });
    const { subject, state, limit, before } = request;
    const matching = (subject === undefined ? [...this.jobs] : this.jobs_of(subject)).filter((job) => (state === undefined || job.state === state) && (before === undefined || job.seq < before)).reverse();
    const jobs = matching.slice(0, limit).map((job) => ({ ...job }));
    return ok({ jobs, next_before: matching.length > limit ? jobs.at(-1)!.seq : null });
  }

  count(): Answer {
    const among = (states: readonly string[]) => this.jobs.filter(({ state }) => is_one_of(states, state)).length;
    const newest = this.jobs.flatMap((job) => {
      const { standing } = this.subject(this.head(job.subject))!;
      return standing !== null && this.jobs_of(this.head(job.subject)).at(-1) === job ? [{ state: job.state, standing }] : [];
    });
    return ok({
      queued: among(['queued']),
      working: among(FIX_AT_WORK),
      ready: newest.filter(({ state, standing }) => state === 'ready' && fix_job_holds(state, standing)).length,
      short: newest.filter(({ state, standing }) => is_one_of(['cannot', 'ended'], state) && fix_can_start(standing)).length,
      limit: this.limit,
    } satisfies FixCounts);
  }

  private start(body: FixStart, at: number): Answer {
    const before = this.presses.get(body.press);
    if (before !== undefined && !isDeepStrictEqual(before.body, body)) return refuse('press_conflict');
    const made = before?.made ?? body.subjects.map((one) => this.start_one(one, body.finish ? asked(at) : null, at));
    if (made.some(({ outcome }) => outcome === 'queued')) this.presses.set(body.press, { body, made });
    const subjects = made.map((one) => ({ ...one, job: one.job === null ? null : { ...this.jobs.find(({ id }) => id === one.job)! } }));
    return ok({ ok: true, subjects, replayed: before !== undefined });
  }

  private start_one({ id: subject, if_rev, repository }: FixStart['subjects'][number], finish: FixFinish | null, at: number) {
    const said = (outcome: FixStarted['outcome'], job: string | null = null) => ({ subject, outcome, job });
    if (this.lessons_off && fix_subject_kind(subject) === 'lesson') return said('off');
    const found = this.subject(subject);
    if (found === undefined) return said('unknown_subject');
    const { rev, standing } = found;
    const about = this.jobs_of(subject);
    const may_hold = fix_subject_kind(subject) === 'lesson' ? about.slice(-1) : about;
    const holding = standing && may_hold.findLast((job) => fix_job_holds(job.state, standing));
    if (holding) return said('has_job', holding.id);
    if (rev !== if_rev) return said('stale_rev');
    if (standing === null || !fix_can_start(standing)) return said('bad_state');
    if (!this.world.repositories.includes(repository)) return said('unknown_repository');
    const seq = this.jobs.length + 1;
    const id = `FIX-${String(seq).padStart(8, '0')}`;
    this.jobs.push({ id, seq, subject, repository, state: 'queued', held: null, session: null, pr: null, reason: null, at, started_at: null, settled_at: null, finish });
    return said('queued', id);
  }

  private move(job: FixJob, event: FixEvent, at: number): boolean {
    const to = fix_next_state(job.state, event);
    if (to === null) return false;
    job.state = to;
    job.held = null;
    job.settled_at = is_one_of(FIX_UNSETTLED, to) ? null : at;
    return true;
  }

  private brief(job: FixJob): Answer {
    const about = { ok: true, job: job.id, repository: job.repository };
    if (fix_subject_kind(job.subject) === 'lesson') {
      const { lesson: record, source, history, assignments } = this.lessons.read({ id: job.subject }, 0).reply as unknown as LessonDetailReply;
      const { runs: _runs, ...lesson } = record!;
      const given = assignments.flatMap(({ arm, run, step, title, at, lessons }) => (arm === 'given' ? [{ run, step, title, at, match: lessons.find(({ id }) => id === job.subject)!.match }] : []));
      return ok({ ...about, problem: null, lesson: { lesson, source, history, given } });
    }
    const [first, ...rest] = this.problem(this.head(job.subject));
    const report = (finding: string, { description, impact, evidence, next_check }: Pick<FixReport, 'description' | 'impact' | 'evidence' | 'next_check'>, when: number) => ({ finding, at: when, description, impact, evidence, next_check });
    const later: FixReport[] = rest.map((one) => report(one.id, one, one.created_at));
    for (const { id } of [first, ...rest]) {
      const { history } = this.findings.read({ id }).reply as unknown as FindingDetailReply;
      later.push(...history.flatMap((entry) => (entry.kind === 'repeated' ? [report(id, entry, entry.at)] : [])));
    }
    const reports = [report(first.id, first, first.created_at), ...later.sort((a, b) => b.at - a.at)];
    return ok({ ...about, problem: { reports, left_out: 0, fix: finding_problem([first, ...rest]).fix }, lesson: null });
  }

  /** A problem's repository is the one where every session that reported it worked. */
  private suggested(id: string): string | null {
    const lesson = this.lessons.find(id);
    const problem = lesson === undefined ? this.all().filter((one) => one.id === id || one.same_as === id) : [];
    const repeats = problem.flatMap((one) => (this.findings.read({ id: one.id }).reply as unknown as FindingDetailReply).history.flatMap((entry) => (entry.kind === 'repeated' ? [entry.source.lineage] : [])));
    const places = new Set(lesson ? [lesson.repository] : [...problem.map(({ source }) => source.lineage), ...repeats].map((lineage) => this.world.places[lineage]));
    const [only] = places;
    return places.size === 1 && only !== undefined && this.world.repositories.includes(only) ? only : null;
  }

  private all(): FindingRecord[] {
    return (this.findings.read({ limit: 100 }).reply as unknown as FindingPageReply).findings;
  }

  /** The head of the problem a finding is in now. A lesson is its own. */
  private head(id: string): string {
    return this.all().find((one) => one.id === id)?.same_as ?? id;
  }

  private problem(head: string): [FindingRecord, ...FindingRecord[]] {
    const all = this.all();
    return [all.find(({ id }) => id === head)!, ...all.filter(({ same_as }) => same_as === head)];
  }

  private subject(id: string): Subject | undefined {
    const lesson = this.lessons.find(id);
    if (lesson !== undefined) return { rev: lesson.rev, standing: fix_lesson_standing(lesson), ids: [id] };
    const finding = this.all().find((one) => one.id === id);
    if (finding === undefined) return undefined;
    if (finding.same_as) return { rev: finding.rev, standing: null, ids: [id] };
    const problem = this.problem(id);
    return { rev: finding.rev, standing: finding_problem(problem).standing, ids: problem.map((one) => one.id) };
  }

  /** Every job about a subject, the oldest first. */
  private jobs_of(id: string): FixJob[] {
    const ids = this.subject(id)?.ids ?? [];
    return this.jobs.filter(({ subject }) => ids.includes(subject));
  }
}

/** The findings, the lessons and the jobs of one bridge, empty at first. */
export class ReferenceRack {
  private readonly findings = new ReferenceFindings();
  private readonly lessons = new ReferenceLessons(0, [], true);
  private readonly fixes: ReferenceFixes;
  private readonly sessions: Record<string, Session>;

  constructor(world: World, sessions: Record<string, Session>) {
    this.fixes = new ReferenceFixes(world, this.findings, this.lessons);
    this.sessions = sessions;
  }

  /** What a step answers. Null: it has no reply. */
  play({ at, as, ...step }: Step): Answer | null {
    const session = this.sessions[as ?? '']!;
    if (step.off) return OFF;
    if (step.finding !== undefined) return this.play_finding(step.finding, as, at);
    if (step.lesson !== undefined) return this.play_lesson(step.lesson, as, at);
    if (step.act !== undefined) return as === 'operator' ? this.fixes.act(fix_action_schema.parse(step.act), at) : NOT_OPERATOR;
    if (step.verb !== undefined) return this.fixes.verb(fix_verb_schema.parse(step.verb), session, at);
    if (step.read !== undefined) return this.fixes.read(parse_fixes_query(new URLSearchParams(step.read)).data!);
    if (step.count !== undefined) return this.fixes.count();
    if (step.claim !== undefined) return ok({ job: this.fixes.claim(this.sessions[step.claim]!, at) });
    if (step.came !== undefined) this.fixes.came(this.sessions[step.came.session]!.lineage, step.came.event, at);
    if (step.hold !== undefined) this.fixes.hold(step.hold.job, step.hold.why);
    if (step.now !== undefined) this.fixes.now(this.sessions[step.now.session]!.lineage, step.now.now, at);
    if (step.finisher !== undefined) this.fixes.finisher(step.finisher.job, step.finisher.event, step.finisher.why, at);
    if (step.lessons !== undefined) this.fixes.lessons_off = step.lessons === 'off';
    return null;
  }

  private play_finding({ submit, act, read, count }: NonNullable<Step['finding']>, as: string | undefined, at: number): Answer {
    if (submit !== undefined) {
      const { lineage, name } = this.sessions[as!]!;
      const place = { source: { lineage, label: name }, run: null, turn: null, revision: null };
      return this.findings.submit(finding_submission_schema.parse(submit), { observer: { kind: 'agent', lineage, name }, place }, at);
    }
    if (act !== undefined) return this.findings.act(finding_action_schema.parse(act), at);
    if (count !== undefined) return this.findings.count(parse_finding_counts_query(new URLSearchParams(count)).data!);
    return this.findings.read(parse_findings_query(new URLSearchParams(read)).data!);
  }

  private play_lesson({ end, act, settle, assign, read }: NonNullable<Step['lesson']>, as: string | undefined, at: number): Answer | null {
    if (act !== undefined) return as === 'operator' ? this.lessons.act(lesson_action_schema.parse(act), at) : NO_LESSON_OPERATOR;
    if (settle !== undefined) return this.lessons.settle(settle, at);
    if (assign !== undefined) return this.lessons.assign(assign, at);
    if (read !== undefined) return this.lessons.read(parse_lessons_query(new URLSearchParams(read)).data!, at);
    this.lessons.end(end!, at);
    return null;
  }
}
