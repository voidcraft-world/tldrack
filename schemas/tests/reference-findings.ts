/**
 * The rules in the header of `src/findings.ts`, in the fewest lines and without its caps. Replaying
 * fixtures/findings-exchange.json through it proves the fixture says what that header says, so a store that replays the
 * fixture too agrees with both.
 */
import { isDeepStrictEqual } from 'node:util';

import {
  FINDING_HISTORY_PAGE,
  FINDING_REFUSALS,
  FINDING_STATES,
  type FindingAction,
  type FindingCountsRequest,
  type FindingEntry,
  type FindingObserver,
  type FindingReadRequest,
  type FindingRecord,
  type FindingRefusal,
  type FindingSubmission,
  finding_next_state,
  finding_note_description,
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
  record: FindingRecord;
  history: FindingEntry[];
}
/** An entry before the store gives it a rev and a time. */
type NewEntry = FindingEntry extends infer E ? (E extends FindingEntry ? Omit<E, 'rev' | 'at'> : never) : never;

const ok = (reply: Record<string, unknown>): Answer => ({ status: 200, reply });
const refuse = (code: FindingRefusal, more: Record<string, unknown> = {}): Answer => ({ status: FINDING_REFUSALS[code], reply: { ok: false, code, ...more } });

export class ReferenceFindings {
  private readonly held = new Map<string, Held>();
  private readonly submissions = new Map<string, { body: FindingSubmission; id: string; rev: number }>();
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

  submit(body: FindingSubmission, { observer, place }: Producer, at: number): Answer {
    const producer = observer.kind === 'agent' ? observer.lineage : observer.audit_id;
    const key = JSON.stringify([observer.kind, producer, body.submission_id]);
    const before = this.submissions.get(key);
    if (before !== undefined) {
      if (!isDeepStrictEqual(before.body, body)) return refuse('submission_conflict', { id: before.id });
      return ok({ ok: true, id: before.id, rev: before.rev, replayed: true });
    }
    const { repeats, ...report } = body;
    let record: FindingRecord;
    if (repeats === undefined) {
      record = this.create({ ...report, note: null, author: observer, ...place }, { kind: 'captured', actor: observer }, at);
    } else {
      const target = this.held.get(repeats);
      if (target === undefined) return refuse('unknown_finding');
      record = this.append(target, { kind: 'repeated', actor: observer, ...place, ...report }, at, { repeats: target.record.repeats + 1 });
    }
    this.submissions.set(key, { body, id: record.id, rev: record.rev });
    return ok({ ok: true, id: record.id, rev: record.rev, replayed: false });
  }

  act(action: FindingAction, at: number): Answer {
    if (action.action === 'promote') return this.promote(action.key, action.rev, at);
    const target = this.held.get(action.id);
    if (target === undefined) return refuse('unknown_finding');
    if (target.record.rev !== action.if_rev) return refuse('stale_rev', { current: target.record });
    const actor = { kind: 'operator' } as const;
    if (action.action === 'link') {
      if (action.link.kind === 'repeat' && !this.held.has(action.link.finding)) return refuse('unknown_finding');
      return ok({ ok: true, finding: this.append(target, { kind: 'linked', actor, link: action.link }, at) });
    }
    const from = target.record.state;
    const to = finding_next_state(from, action.action);
    if (to === null) return refuse('bad_transition');
    return ok({ ok: true, finding: this.append(target, { kind: 'decided', actor, decision: action.action, from, to, reason: action.reason }, at, { state: to }) });
  }

  read(request: FindingReadRequest): Answer {
    if ('id' in request) {
      const found = this.held.get(request.id);
      const { before } = request;
      const history = (found?.history ?? []).filter((entry) => before === undefined || entry.rev < before).reverse();
      const shown = history.slice(0, FINDING_HISTORY_PAGE);
      return ok({ finding: found?.record ?? null, history: shown, next_before: history.length > shown.length ? shown.at(-1)!.rev : null });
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
    return ok(Object.fromEntries(FINDING_STATES.map((state) => [state, records.filter((record) => record.state === state).length])));
  }

  private promote(key: string, rev: number, at: number): Answer {
    const once = JSON.stringify([key, rev]);
    const before = this.promotions.get(once);
    if (before !== undefined) return ok({ ok: true, finding: this.held.get(before)!.record });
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
    return [...this.held.values()].map(({ record }) => record).filter((record) => lineage === undefined || record.source.lineage === lineage);
  }

  private create(fields: Omit<FindingRecord, 'id' | 'seq' | 'rev' | 'state' | 'repeats' | 'created_at' | 'updated_at'>, first: NewEntry, at: number): FindingRecord {
    const seq = this.held.size + 1;
    const record: FindingRecord = { id: `f-${String(seq).padStart(12, '0')}`, seq, rev: 1, state: 'open', ...fields, repeats: 0, created_at: at, updated_at: at };
    this.held.set(record.id, { record, history: [{ ...first, rev: 1, at }] });
    return record;
  }

  private append(target: Held, entry: NewEntry, at: number, change: Partial<FindingRecord> = {}): FindingRecord {
    const rev = target.record.rev + 1;
    target.history.push({ ...entry, rev, at });
    target.record = { ...target.record, ...change, rev, updated_at: at };
    return target.record;
  }
}
