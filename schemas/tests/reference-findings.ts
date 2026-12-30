/**
 * The rules in the header of `src/findings.ts`, in the fewest lines and without its caps. Replaying
 * fixtures/findings-exchange.json through it proves the fixture says what that header says, so a store that replays the
 * fixture too agrees with both.
 */
import { isDeepStrictEqual } from 'node:util';

import {
  FINDING_HISTORY_PAGE,
  FINDING_MATCHES_MAX,
  FINDING_REFUSALS,
  FINDING_STATES,
  type FindingAction,
  type FindingCountsRequest,
  type FindingDecisionAction,
  type FindingEntry,
  type FindingFixClaim,
  type FindingMatchRequest,
  type FindingObserver,
  type FindingReadRequest,
  type FindingRecord,
  type FindingRefusal,
  type FindingResolution,
  type FindingSubmission,
  finding_next_state,
  finding_note_description,
  finding_problem,
} from '../src/findings.ts';
import type { MemoryRecord, MemoryWriteRequest } from '../src/shared-memory.ts';

/** What the bridge resolves for a caller, never the request: who saw it, and where. */
export interface Producer {
  observer: FindingObserver;
  place: Pick<FindingRecord, 'source' | 'run' | 'turn' | 'revision'>;
}
export interface Answer {
  status: number;
  reply: Record<string, unknown>;
}
interface Held {
  /** `same_as` here is the finding's own newest group entry; what is served is where the chain of them ends. */
  record: FindingRecord & { same_as: string | null };
  history: FindingEntry[];
}
/** An entry before the store gives it a rev and a time. */
type NewEntry = FindingEntry extends infer E ? (E extends FindingEntry ? Omit<E, 'rev' | 'at'> : never) : never;

type Decided = Extract<FindingEntry, { kind: 'decided' }>;

const ok = (reply: Record<string, unknown>): Answer => ({ status: 200, reply });
const refuse = (code: FindingRefusal, more: Record<string, unknown> = {}): Answer => ({ status: FINDING_REFUSALS[code], reply: { ok: false, code, ...more } });

/** A submission id belongs to its producer. */
const sender_key = ({ observer }: Producer, submission_id: string) =>
  JSON.stringify([observer.kind, observer.kind === 'agent' ? observer.lineage : observer.audit_id, submission_id]);

export class ReferenceFindings {
  private readonly held = new Map<string, Held>();
  private readonly submissions = new Map<string, { body: FindingSubmission | FindingFixClaim; id: string; rev: number }>();
  private readonly promotions = new Map<string, string>();
  private readonly notes = new Map<string, MemoryRecord>();
  private note_rev = 0;

  /** The rack scope of shared memory, as far as promotion reads it: owned by shared-memory.test.ts. */
  memory(write: MemoryWriteRequest, producer: Producer, at: number): Answer {
    if (write.op === 'rm') {
      this.notes.delete(write.key);
      return ok({ ok: true, scope: write.scope, key: write.key, removed_rev: write.if_rev });
    }
    if (producer.observer.kind !== 'agent') throw new Error('only a session writes memory');
    const { lineage, name } = producer.observer;
    const record = { scope: write.scope, key: write.key, value: write.value, rev: ++this.note_rev, author: { lineage, name }, updated_at: at };
    this.notes.set(write.key, record);
    return ok({ ok: true, record });
  }

  submit(body: FindingSubmission, producer: Producer, at: number): Answer {
    const { observer, place } = producer;
    return this.once(body, producer, () => {
      const { repeats, ...report } = body;
      if (repeats === undefined) return this.create({ ...report, note: null, author: observer, ...place }, { kind: 'captured', actor: observer }, at);
      const target = this.held.get(repeats);
      return target && this.append(target, { kind: 'repeated', actor: observer, ...place, ...report }, at, { repeats: target.record.repeats + 1, seen_at: at });
    });
  }

  /** No producer: no pane, or one the bridge cannot tie to a session. */
  claim(body: FindingFixClaim, producer: Producer | undefined, at: number, unproven?: FindingResolution): Answer {
    if (producer?.observer.kind !== 'agent') return refuse('no_writer');
    const { observer: actor, place } = producer;
    const { proof, ...said } = body;
    const { id, submission_id, ref } = said;
    const answer = this.once(said, producer, () => {
      const target = this.held.get(id);
      return target && this.append(target, { kind: 'claimed', actor, submission_id, ...place, ref }, at, { fix: { ref, at, by: 'agent' } });
    });
    if (answer.status !== 200 || proof === undefined) return answer;
    const problem = this.problems().find((held) => held.includes(this.held.get(id)!))!;
    const resolution = this.left(problem, ref) ?? unproven ?? 'resolved';
    if (resolution === 'resolved') for (const held of problem) this.decide(held, { action: 'resolve', id: problem[0].record.id, if_rev: 1, reason: proof }, at, { group: problem[0].record.id, actor });
    return ok({ ...answer.reply, resolution });
  }

  /** Why a claim that is stored cannot resolve its problem, or that it is resolved already. */
  private left(problem: [Held, ...Held[]], ref: string): FindingResolution | undefined {
    const { standing, fix } = this.stands(problem);
    if (standing === 'resolved' || standing === 'came_back') return standing;
    const history = problem.flatMap((held) => held.history).sort((a, b) => a.at - b.at);
    const named = history.findIndex((entry) => entry.kind === 'claimed' && entry.ref === ref);
    if (standing !== 'fix_waits' || history.slice(named).some((entry) => entry.kind === 'decided' && entry.decision === 'reopen')) return 'decided';
    if (fix?.ref !== ref) return 'other_fix';
    return problem.some(({ record }) => record.seen_at! > fix.at) ? 'new_report' : undefined;
  }

  /** `by` is a session that sends an action: it has no decision secret, whatever it asks for. */
  act(action: FindingAction, at: number, by?: Producer): Answer {
    if (by !== undefined) return refuse('not_operator');
    if (action.action === 'promote') return this.promote(action.key, action.rev, at);
    const target = this.held.get(action.id);
    if (target === undefined) return refuse('unknown_finding');
    if ('group' in action) return this.decide_problem(action, target, at);
    if (target.record.rev !== action.if_rev) return refuse('stale_rev', { current: this.wire(target) });
    const actor = { kind: 'operator' } as const;
    if (action.action === 'link') {
      const { link } = action;
      if (link.kind === 'fix') return ok({ ok: true, finding: this.append(target, { kind: 'linked', actor, link }, at, { fix: { ref: link.ref, at, by: 'operator' } }) });
      const other = this.held.get(link.finding);
      if (other === undefined) return refuse('unknown_finding');
      const head = this.head(other).record.id;
      if (head === action.id) return refuse('group_cycle');
      return ok({ ok: true, finding: this.append(target, { kind: 'linked', actor, link: { kind: 'repeat', finding: head } }, at, { same_as: head }) });
    }
    if (action.action === 'ungroup') {
      if (target.record.same_as === null) return refuse('not_grouped');
      return ok({ ok: true, finding: this.append(target, { kind: 'ungrouped', actor, finding: this.head(target).record.id }, at, { same_as: null }) });
    }
    const finding = this.decide(target, action, at);
    return finding === null ? refuse('bad_transition') : ok({ ok: true, finding });
  }

  /** Same words, ignoring case, is strong; nothing else matches. The real matcher is the bridge's. */
  match({ description, submission_id }: FindingMatchRequest, producer: Producer): Answer {
    if (submission_id !== undefined && this.submissions.has(sender_key(producer, submission_id))) return ok({ matches: [] });
    const said = description.toLowerCase();
    const matches = this.problems()
      .filter((problem) => problem.some(({ record }) => record.description.toLowerCase() === said))
      .slice(0, FINDING_MATCHES_MAX)
      .map((problem) => {
        const { state, fix } = this.stands(problem);
        const { id, description } = problem[0].record;
        return { id, description, state, fix, strength: 'strong' };
      });
    return ok({ matches });
  }

  read(request: FindingReadRequest): Answer {
    if ('id' in request) {
      const found = this.held.get(request.id);
      const { before } = request;
      const history = (found?.history ?? []).filter((entry) => before === undefined || entry.rev < before).reverse();
      const shown = history.slice(0, FINDING_HISTORY_PAGE);
      return ok({ finding: found ? this.wire(found) : null, history: shown, next_before: history.length > shown.length ? shown.at(-1)!.rev : null });
    }
    const { state, lineage, limit, before } = request;
    const matching = this.records(lineage)
      .filter((record) => (state === undefined || record.state === state) && (before === undefined || record.seq < before))
      .sort((a, b) => b.seq - a.seq);
    const findings = matching.slice(0, limit);
    return ok({ findings, next_before: matching.length > limit ? findings.at(-1)!.seq : null });
  }

  count({ lineage }: FindingCountsRequest): Answer {
    const records = this.records(lineage);
    const standings = this.problems()
      .filter((problem) => lineage === undefined || problem.some(({ record }) => record.source.lineage === lineage))
      .map((problem) => this.stands(problem).standing);
    return ok({
      ...Object.fromEntries(FINDING_STATES.map((state) => [state, records.filter((record) => record.state === state).length])),
      problems: Object.fromEntries((['open', 'fix_waits', 'came_back'] as const).map((waits) => [waits, standings.filter((standing) => standing === waits).length])),
    });
  }

  /** The receipt of a request that a producer sends once: `store` runs only for an id it has not used. */
  private once(body: FindingSubmission | FindingFixClaim, producer: Producer, store: () => FindingRecord | undefined): Answer {
    const key = sender_key(producer, body.submission_id);
    const before = this.submissions.get(key);
    if (before !== undefined) {
      if (!isDeepStrictEqual(before.body, body)) return refuse('submission_conflict', { id: before.id });
      return ok({ ok: true, id: before.id, rev: before.rev, replayed: true });
    }
    const record = store();
    if (record === undefined) return refuse('unknown_finding');
    this.submissions.set(key, { body, id: record.id, rev: record.rev });
    return ok({ ok: true, id: record.id, rev: record.rev, replayed: false });
  }

  private head(held: Held): Held {
    return held.record.same_as === null ? held : this.head(this.held.get(held.record.same_as)!);
  }

  /** Every problem: its head, then its members, newest first. */
  private problems(): Array<[Held, ...Held[]]> {
    const newest = [...this.held.values()].sort((a, b) => b.record.seq - a.record.seq);
    return newest.filter((held) => held.record.same_as === null).map((head) => [head, ...newest.filter((held) => held !== head && this.head(held) === head)]);
  }

  private stands([head, ...members]: [Held, ...Held[]]) {
    return finding_problem([head.record, ...members.map(({ record }) => record)]);
  }

  /** The record as served. */
  private wire(held: Held): FindingRecord {
    return { ...held.record, same_as: held.record.same_as === null ? null : this.head(held).record.id };
  }

  /** Resolve a whole problem for a job that finished by itself. */
  resolve(head: string, reason: string, by_itself: { job: string; asked_at: number }, at: number): void {
    for (const held of this.problems().find(([first]) => first!.record.id === head)!) this.decide(held, { action: 'resolve', id: head, if_rev: 1, reason }, at, { group: head, by_itself });
  }

  private decide(target: Held, { action, reason }: FindingDecisionAction, at: number, more: Partial<Pick<Decided, 'actor' | 'group' | 'by_itself'>> = {}): FindingRecord | null {
    const from = target.record.state;
    const to = finding_next_state(from, action);
    if (to === null) return null;
    const entry = { kind: 'decided', actor: { kind: 'operator' }, decision: action, from, to, reason, ...more } as const;
    const { decided_by: _before, ...record } = target.record;
    target.record = record;
    return this.append(target, entry, at, { state: to, decided_at: at, ...(more.actor?.kind === 'agent' && { decided_by: 'agent' }) });
  }

  private decide_problem(action: FindingDecisionAction, target: Held, at: number): Answer {
    const problem = this.problems().find((held) => held[0] === this.head(target))!;
    const [head, ...members] = problem;
    const read = new Map((action.members ?? []).map((member) => [member.id, member.if_rev]));
    const seen = head === target && head.record.rev === action.if_rev && members.length === read.size && members.every(({ record }) => read.get(record.id) === record.rev);
    if (!seen) return refuse('stale_group', { current: problem.map((held) => this.wire(held)) });
    const decided = problem.map((held) => this.decide(held, action, at, { group: action.id }));
    if (decided.every((record) => record === null)) return refuse('bad_transition');
    return ok({ ok: true, finding: this.wire(head), members: members.map((held) => this.wire(held)) });
  }

  private promote(key: string, rev: number, at: number): Answer {
    const once = JSON.stringify([key, rev]);
    const before = this.promotions.get(once);
    if (before !== undefined) return ok({ ok: true, finding: this.wire(this.held.get(before)!) });
    const note = this.notes.get(key) ?? null;
    if (note?.rev !== rev) return refuse('stale_note', { current: note });
    const description = finding_note_description(note.value);
    if (description === null) return refuse('not_a_note');
    const { lineage, name } = note.author;
    const finding = this.create(
      {
        submission_id: null,
        note: { key, rev, text: note.value as string, updated_at: note.updated_at },
        author: { kind: 'agent', lineage, name },
        source: { lineage, label: name },
        run: null,
        turn: null,
        revision: null,
        description,
        impact: null,
        evidence: [],
        next_check: null,
      },
      { kind: 'promoted', actor: { kind: 'operator' } },
      at,
    );
    this.promotions.set(once, finding.id);
    return ok({ ok: true, finding });
  }

  private records(lineage: string | undefined): FindingRecord[] {
    return [...this.held.values()].map((held) => this.wire(held)).filter((record) => lineage === undefined || record.source.lineage === lineage);
  }

  private create(fields: Omit<FindingRecord, 'id' | 'seq' | 'rev' | 'state' | 'repeats' | 'created_at' | 'updated_at' | 'same_as' | 'fix' | 'decided_at' | 'seen_at'>, first: NewEntry, at: number): FindingRecord {
    const seq = this.held.size + 1;
    const made = { id: `f-${String(seq).padStart(12, '0')}`, seq, rev: 1, state: 'open', ...fields } as const;
    const record = { ...made, repeats: 0, created_at: at, updated_at: at, same_as: null, fix: null, decided_at: null, seen_at: at };
    this.held.set(record.id, { record, history: [{ ...first, rev: 1, at }] });
    return record;
  }

  private append(target: Held, entry: NewEntry, at: number, change: Partial<Held['record']> = {}): FindingRecord {
    const rev = target.record.rev + 1;
    target.history.push({ ...entry, rev, at });
    target.record = { ...target.record, ...change, rev, updated_at: at };
    return this.wire(target);
  }
}
