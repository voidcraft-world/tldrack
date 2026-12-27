/**
 * The rules in the header of `src/lessons.ts`, in the fewest lines and without its caps. Replaying
 * fixtures/lessons-exchange.json through it proves the fixture says what that header says, so a store that replays the
 * fixture too agrees with both. It stands in for three parts of the bridge: the store, the end of an attempt, and the
 * choice of a step's arm, which it is told. That fixture is from before lessons could be applied. fixtures/fixes-exchange.json
 * has the rest, and `applies` is a store that says it. Neither holds a problem: fixtures/lesson-problems.json does.
 */
import { matchesGlob } from 'node:path';

import {
  LESSONS_FEATURE,
  LESSON_ASSIGNMENTS_SHOWN,
  LESSON_HISTORY_PAGE,
  LESSON_PREVIEW_SHOWN,
  LESSON_REFUSALS,
  type LessonAction,
  type LessonAnswer,
  type LessonAssignment,
  type LessonCounts,
  type LessonEntry,
  type LessonEvidence,
  type LessonFailedReason,
  type LessonKnown,
  type LessonMatch,
  type LessonReadRequest,
  type LessonRecord,
  type LessonReflection,
  type LessonRefusal,
  type LessonRun,
  type LessonScope,
  type LessonSource,
  type LessonWords,
  type LessonWrong,
  lesson_applied_again,
  lesson_can_reflect,
  lesson_edited,
  lesson_excerpt,
  lesson_expires_at,
  lesson_next_state,
  lesson_run_listed,
  lesson_run_stopped,
  lesson_run_waits,
  lesson_standing,
} from '../src/lessons.ts';

export interface Answer {
  status: number;
  reply: Record<string, unknown>;
}
/** A run as it ends. One with no repository key, or from before the switch, is not there for lessons. */
export type Ended = Pick<LessonRun, 'run' | 'title' | 'friction'> & { repository: string | null };
/** How an attempt ends: an answer to a packet, or why there is none. */
export interface Settled {
  run: string;
  sent_at: number | null;
  packet_digest: string | null;
  usage: LessonReflection['usage'];
  answer?: LessonAnswer;
  evidence?: LessonEvidence[];
  reason?: 'no_friction' | LessonFailedReason;
}
/** A lesson the operator kept in the backtest, from a run that is not there: the attempt as it was recorded, with its answer. */
export type Imported = { run: string } & Pick<LessonReflection, 'started_at' | 'sent_at' | 'ended_at' | 'packet_digest' | 'usage'> & {
  repository: string;
  answer: LessonAnswer;
  evidence: LessonEvidence[];
};
/** A step's first spawn, with the arm and the matches `assign.py` chose. */
export type Chosen = Pick<LessonAssignment, 'run' | 'step' | 'title' | 'repository' | 'arm'> & { lessons: Array<{ id: string; match: LessonMatch }> };
export type Worker = Pick<LessonAssignment, 'run' | 'step'>;
/** A past step of a repository, as `match.py` `step_facts` reads its brief. */
export interface Past extends Worker {
  title: string;
  repository: string;
  paths: string[];
  words: string;
}
interface Held {
  record: LessonRecord;
  history: LessonEntry[];
  source: LessonSource;
}
/** An entry before the store gives it a rev and a time. */
type NewEntry = LessonEntry extends infer E ? (E extends LessonEntry ? Omit<E, 'rev' | 'at'> : never) : never;

const ok = (reply: Record<string, unknown>): Answer => ({ status: 200, reply });
const refuse = (code: LessonRefusal, more: Record<string, unknown> = {}): Answer => ({ status: LESSON_REFUSALS[code], reply: { ok: false, code, ...more } });
const words_of = ({ cue, lesson, scope }: LessonWords): LessonWords => ({ cue, lesson, scope });
const newest_run_first = (a: LessonRun, b: LessonRun) => b.ended_at - a.ended_at || (a.run < b.run ? 1 : -1);

export const OFF = refuse('off', { feature: LESSONS_FEATURE });
export const NOT_OPERATOR = refuse('not_operator');
export const NO_WORKER = refuse('no_worker');

export class ReferenceLessons {
  private readonly runs = new Map<string, LessonRun>();
  private readonly held = new Map<string, Held>();
  private readonly assignments = new Map<string, LessonAssignment>();
  private readonly switched_on: number;
  private readonly past: readonly Past[];
  private readonly applies: boolean;

  constructor(switched_on: number, past: readonly Past[], applies = false) {
    this.switched_on = switched_on;
    this.past = past;
    this.applies = applies;
  }

  /** The lesson as it stands, for the jobs about it. */
  find(id: string): LessonRecord | undefined {
    return this.held.get(id)?.record;
  }

  /** The session `by` says that `link` makes the lesson code. */
  claim(id: string, link: string, by: { lineage: string; name: string }, at: number): void {
    this.append(this.held.get(id)!, { kind: 'claimed', by, link }, at, { claim: { link, at } });
  }

  end({ repository, ...run }: Ended, at: number): void {
    if (repository !== null && at >= this.switched_on) this.runs.set(run.run, { ...run, repository, ended_at: at, rev: 0, reflection: null });
  }

  act(action: LessonAction, at: number): Answer {
    if (action.action === 'reflect') return this.reflect(action.run, action.if_rev, at);
    if (action.action === 'reflect_problem') return refuse('unknown_problem');
    const target = this.held.get(action.id);
    if (target === undefined) return refuse('unknown_lesson');
    const { record } = target;
    if (record.rev !== action.if_rev) return refuse('stale_rev', { lesson: record });
    const decision = action.action;
    const again = lesson_applied_again(record, decision);
    const from = again ? target.history.flatMap((entry) => (entry.kind === 'decided' && entry.decision === 'applied' ? [entry.from] : [])).at(-1)! : record.state;
    const to = lesson_next_state(from, decision);
    if (to === null) return refuse('bad_transition');
    const words = action.action === 'keep' ? lesson_edited(record, action) : null;
    if (action.action === 'keep' && words === null) return refuse('invalid');
    const reason = action.action === 'keep' ? null : (action.reason ?? null);
    const expires_at = lesson_expires_at(record, decision, at);
    const link = action.action === 'applied' ? action.link : undefined;
    this.append(target, { kind: 'decided', decision, from, to, reason, words, expires_at, ...(link && { link }), ...(again && { again }) }, at, { ...words, state: to, expires_at, ...(link && { applied: { link, at }, came_back: null }) });
    return ok({ ok: true, lesson: target.record });
  }

  settle({ run: id, answer, evidence, reason, ...sent }: Settled, at: number): Answer {
    const run = this.runs.get(id)!;
    const attempt = { ...run.reflection!, ...sent, ended_at: at };
    if (answer === undefined) {
      run.reflection = { ...attempt, state: reason === 'no_friction' ? 'none' : 'failed', reason: reason! };
    } else if (answer.none !== undefined) {
      run.reflection = { ...attempt, state: 'none', reason: 'nothing_new', said: answer.none.reason };
    } else if (answer.same_as !== undefined) {
      const known = this.held.get(answer.same_as)!;
      const { again, applied, came_back } = known.record;
      const back = applied && run.ended_at > applied.at && { came_back: { runs: (came_back?.runs ?? 0) + 1, run: id, at: run.ended_at } };
      known.record = { ...known.record, again: again + 1, ...back };
      this.stand(known);
      run.reflection = { ...attempt, state: 'same_as', lesson: answer.same_as };
    } else {
      run.reflection = { ...attempt, state: 'lesson', lesson: this.draft(run, answer, evidence!, at) };
    }
    return ok({ ...run.reflection });
  }

  /** Drafted when the backtest ended its call, kept now. */
  import({ repository, answer, evidence, ...attempt }: Imported, at: number): Answer {
    const lesson = this.draft({ run: attempt.run, repository, rev: 1 }, answer, evidence, attempt.ended_at!);
    const kept = this.act({ action: 'keep', id: lesson, if_rev: 1 }, at);
    const reflection: LessonReflection = { ...attempt, attempt: 1, state: 'lesson', reason: null, said: null, lesson };
    return ok({ reflection, lesson: kept.reply.lesson });
  }

  assign({ lessons, ...step }: Chosen, at: number): Answer {
    const key = JSON.stringify([step.run, step.step]);
    const row = this.assignments.get(key) ?? { ...step, at, lessons: lessons.map(({ id, match }) => ({ id, rev: this.held.get(id)!.record.rev, match })), read_at: null };
    this.assignments.set(key, row);
    for (const { id } of this.applies ? row.lessons : []) {
      const runs = new Set([...this.assignments.values()].flatMap((one) => (one.lessons.some((given) => given.id === id) ? [one.run] : []))).size;
      const target = this.held.get(id)!;
      target.record = { ...target.record, runs };
    }
    return ok({ ...row });
  }

  /** What a worker's brief says of lessons. */
  brief({ run, step }: Worker, at: number): Answer {
    const row = this.assignments.get(JSON.stringify([run, step]));
    const lessons: LessonKnown[] = [];
    for (const { id, rev } of row?.arm === 'given' ? row.lessons : []) {
      const { record, history } = this.held.get(id)!;
      if (record.state === 'retired') continue;
      const { cue, lesson } = history.flatMap((entry) => (entry.rev <= rev && 'words' in entry && entry.words !== null ? [entry.words] : [])).at(-1)!;
      lessons.push({ id, cue, lesson });
    }
    if (lessons.length > 0) row!.read_at ??= at;
    return ok({ lessons });
  }

  wrong({ lesson: id, reason }: LessonWrong, { run, step }: Worker, at: number): Answer {
    const row = this.assignments.get(JSON.stringify([run, step]));
    if (row?.arm !== 'given' || !row.lessons.some((given) => given.id === id)) return refuse('not_assigned');
    const target = this.held.get(id)!;
    const same = target.history.find((entry) => entry.kind === 'reported' && entry.run === run && entry.step === step && entry.reason === reason);
    if (same !== undefined) return ok({ ok: true, lesson: id, rev: same.rev, replayed: true });
    const from = target.record.state;
    const to = lesson_next_state(from, 'wrong')!;
    const wrong = { run, step, reason, at };
    this.append(target, { kind: 'reported', run, step, reason, from, to }, at, { state: to, reports: target.record.reports + 1, wrong });
    return ok({ ok: true, lesson: id, rev: target.record.rev, replayed: false });
  }

  count(now: number): Answer {
    const waiting = [...this.runs.values()].filter(lesson_run_waits).sort(newest_run_first);
    const pressed = [...this.runs.values()].flatMap(({ reflection }) => (reflection?.state === 'running' ? [reflection] : []));
    const standing = (name: string) => [...this.held.values()].filter(({ record }) => lesson_standing(record, now) === name).length;
    const oldest_waiting_at = waiting.at(-1)?.ended_at ?? null;
    return ok({ waiting: waiting.length, oldest_waiting_at, drafts: standing('draft'), paused: standing('paused'), expired: standing('expired'), stopped: waiting.filter(lesson_run_stopped).length, queued: pressed.filter(({ sent_at }) => sent_at === null).length, reading: pressed.filter(({ sent_at }) => sent_at !== null).length } satisfies LessonCounts);
  }

  read(request: LessonReadRequest, now: number): Answer {
    if ('id' in request) return this.detail(request.id, request.before);
    if ('preview' in request) return this.preview(request.preview, request.scope);
    if ('runs' in request) {
      const { limit, before_run } = request;
      const all = [...this.runs.values()].sort(newest_run_first);
      if (before_run !== undefined && !this.runs.has(before_run)) return refuse('unknown_run');
      const later = before_run === undefined ? all : all.slice(all.findIndex(({ run }) => run === before_run) + 1);
      const matching = later.filter((run) => request.runs === 'all' || lesson_run_listed(run));
      const runs = matching.slice(0, limit);
      return ok({ runs, next_before_run: matching.length > limit ? runs.at(-1)!.run : null });
    }
    if ('problem' in request) return ok({ problem: null });
    const { state, limit, before } = request;
    const matching = [...this.held.values()]
      .map(({ record }) => record)
      .filter((record) => (state === undefined || lesson_standing(record, now) === state) && (before === undefined || record.seq < before))
      .sort((a, b) => b.seq - a.seq);
    const lessons = matching.slice(0, limit);
    return ok({ lessons, next_before: matching.length > limit ? lessons.at(-1)!.seq : null, unassigned: 0 });
  }

  private reflect(id: string, if_rev: number, at: number): Answer {
    const run = this.runs.get(id);
    if (run === undefined) return refuse('unknown_run');
    if (run.reflection?.state === 'running') return ok({ ok: true, run: { ...run }, replayed: true });
    if (run.rev !== if_rev) return refuse('stale_rev', { run: { ...run } });
    if (!lesson_can_reflect(run)) return refuse('bad_transition');
    run.rev += 1;
    const ends = { reason: null, said: null, lesson: null, packet_digest: null, started_at: at, sent_at: null, ended_at: null, usage: null };
    run.reflection = { run: id, attempt: run.rev, state: 'running', ...ends };
    return ok({ ok: true, run: { ...run }, replayed: false });
  }

  private draft(run: Pick<LessonRun, 'run' | 'repository' | 'rev'>, { tried, lesson: drafted }: LessonAnswer, evidence: LessonEvidence[], at: number): string {
    const { evidence: cited, confidence, why } = drafted!;
    const seq = this.held.size + 1;
    const id = `L-${String(seq).padStart(8, '0')}`;
    const words = words_of(drafted!);
    const ids = new Set([...tried.flatMap((row) => row.evidence), ...cited]);
    const kept = evidence.filter((item) => ids.has(item.id)).map(({ digest: _digest, text, ...item }) => ({ ...item, ...lesson_excerpt(text) }));
    const made = { id, seq, rev: 1, repository: run.repository, run: run.run, at, updated_at: at, state: 'draft', expires_at: null } as const;
    this.held.set(id, {
      record: { ...made, ...words, evidence: cited, confidence, why, again: 0, reports: 0, wrong: null, ...(this.applies && { runs: 0, claim: null, applied: null, came_back: null, again_problems: null, came_back_problems: null, back: null }) },
      history: [{ kind: 'drafted', rev: 1, at, words }],
      source: { attempt: run.rev, tried, cited: kept },
    });
    return id;
  }

  private append(target: Held, entry: NewEntry, at: number, change: Partial<LessonRecord>): void {
    const rev = target.record.rev + 1;
    target.history.push({ ...entry, rev, at });
    target.record = { ...target.record, ...change, rev, updated_at: at };
    this.stand(target);
  }

  /** Where it stands once it came back: by which came last, its newest `applied` or a claim. */
  private stand({ record, history }: Held): void {
    if (!this.applies) return;
    const last = history.findLast((entry) => entry.kind === 'claimed' || (entry.kind === 'decided' && entry.decision === 'applied'));
    record.back = !record.came_back ? null : last?.kind === 'claimed' ? 'applied_fix_waits' : 'applied_came_back';
  }

  private detail(id: string, before: number | undefined): Answer {
    const found = this.held.get(id);
    const history = (found?.history ?? []).filter((entry) => before === undefined || entry.rev < before).reverse();
    const shown = history.slice(0, LESSON_HISTORY_PAGE);
    const naming = [...this.assignments.values()].filter(({ lessons }) => lessons.some((given) => given.id === id)).reverse();
    const in_arm = (arm: string) => naming.filter((row) => row.arm === arm).length;
    return ok({
      lesson: found?.record ?? null,
      source: found?.source ?? null,
      history: shown,
      next_before: history.length > shown.length ? shown.at(-1)!.rev : null,
      assignments: naming.slice(0, LESSON_ASSIGNMENTS_SHOWN),
      given: in_arm('given'),
      held_out: in_arm('held_out'),
    });
  }

  private preview(id: string, scope: LessonScope | undefined): Answer {
    const found = this.held.get(id);
    if (found === undefined) return refuse('unknown_lesson');
    const steps = this.past.filter(({ repository }) => repository === found.record.repository);
    const matched = steps.flatMap(({ run, step, title, ...facts }) => {
      const match = fits(scope ?? found.record.scope, facts);
      return match === null ? [] : [{ run, step, title, match }];
    });
    return ok({ steps: steps.length, matched: matched.length, shown: matched.slice(0, LESSON_PREVIEW_SHOWN) });
  }
}

/** As much of `match.py` as the fixture asks for: a glob on a path, or two terms (all of them when there are fewer). */
function fits({ paths, terms }: LessonScope, step: Pick<Past, 'paths' | 'words'>): LessonMatch | null {
  const by_path = paths.flatMap((glob) => {
    const path = step.paths.find((one) => matchesGlob(one, glob));
    return path === undefined ? [] : [{ glob, path }];
  });
  const by_term = terms.filter((term) => step.words.toLowerCase().includes(term.toLowerCase()));
  return by_path.length > 0 || (by_term.length > 0 && by_term.length >= Math.min(2, terms.length)) ? { paths: by_path, terms: by_term } : null;
}
