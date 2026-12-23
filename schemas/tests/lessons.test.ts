import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import * as lessons from '../src/lessons.ts';
import { type MemoryValue, memory_value_bytes } from '../src/shared-memory.ts';

/** tests/fixtures/lesson-drafts.json: its `note` says how a case is read. `bridge/tests/test_lesson_wire.py` replays it too. */
type Path = Array<string | number>;
interface Case {
  why: string;
  of: 'packet' | lessons.LessonOutcome;
  at: Path;
  value?: unknown;
  repeat?: [string, number];
  copies?: number;
  absent?: true;
}
const fixture = JSON.parse(readFileSync(new URL('./fixtures/lesson-drafts.json', import.meta.url), 'utf8')) as {
  packet: lessons.LessonPacket;
  answers: Record<lessons.LessonOutcome, lessons.LessonAnswer>;
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};
const { packet, answers } = fixture;

const sha256 = (text: string) => `sha256:${createHash('sha256').update(text, 'utf8').digest('hex')}`;
const place = (root: string, path: readonly PropertyKey[]) => [root, ...path].join('.');

/** Where a packet is refused, or null. The digest is the one check a schema cannot make: whoever holds the bytes does. */
function packet_refused_at(value: unknown): string | null {
  const parsed = lessons.lesson_packet_schema.safeParse(value);
  if (!parsed.success) return place('packet', parsed.error.issues[0]!.path);
  const wrong = parsed.data.evidence.findIndex(({ text, digest }) => sha256(text) !== digest);
  return wrong < 0 ? null : place('packet', ['evidence', wrong, 'digest']);
}

/** Where an answer to the fixture's packet is refused, or null: its shape, then what it cites. */
function answer_refused_at(value: unknown): string | null {
  const parsed = lessons.lesson_answer_schema.safeParse(value);
  if (!parsed.success) return place('answer', parsed.error.issues[0]!.path);
  const issue = lessons.lesson_answer_issue(packet, parsed.data);
  return issue && place('answer', issue.path);
}

function changed({ of, at, value, repeat, copies, absent }: Case): unknown {
  const root = { it: structuredClone(of === 'packet' ? packet : answers[of]) as unknown };
  const path: Path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce<Record<string | number, unknown>>((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else if (copies !== undefined) parent[last] = Array.from({ length: copies }, () => (parent[last] as unknown[])[0]);
  else parent[last] = repeat ? repeat[0].repeat(repeat[1]) : value;
  return root.it;
}
const refused_at = (one: Case) => (one.of === 'packet' ? packet_refused_at : answer_refused_at)(changed(one));

describe('the lessons of the fixture', () => {
  it('are a packet and one answer of each outcome, with no field a reader would drop', () => {
    assert.equal(packet_refused_at(packet), null);
    assert.deepEqual(lessons.lesson_packet_schema.parse(packet), packet);
    assert.deepEqual(Object.keys(answers), [...lessons.LESSON_OUTCOMES]);
    for (const [name, answer] of Object.entries(answers)) {
      assert.equal(answer_refused_at(answer), null, name);
      assert.deepEqual(lessons.lesson_answer_schema.parse(answer), answer, name);
    }
  });

  it('show every kind of evidence', () => {
    assert.deepEqual(new Set(packet.evidence.map(({ kind }) => kind)), new Set(lessons.LESSON_EVIDENCE_KINDS));
  });

  for (const one of fixture.accepted) it(`accepts: ${one.why}`, () => assert.equal(refused_at(one), null));
  for (const one of fixture.refused) it(`refuses: ${one.why}`, () => assert.equal(refused_at(one), one.refused_at));
});

describe('a packet’s size', () => {
  it('is its compact JSON in UTF-8 bytes, at most 256 KiB', () => {
    const sized = (bytes: number) => {
      const copy = structuredClone(packet);
      const item = copy.evidence[0]!;
      item.text = 'é';
      item.text += 'x'.repeat(bytes - memory_value_bytes(copy as unknown as MemoryValue));
      item.digest = sha256(item.text);
      assert.equal(memory_value_bytes(copy as unknown as MemoryValue), bytes);
      return packet_refused_at(copy);
    };
    assert.equal(sized(lessons.LESSON_PACKET_MAX_BYTES), null);
    assert.equal(sized(lessons.LESSON_PACKET_MAX_BYTES + 1), 'packet');
  });
});

describe('a lesson in a brief', () => {
  it('fits in 500 characters with its id', () => {
    const longest = lessons.LESSON_DRAFT_MAX + 'L-0123abcd When : '.length;
    assert.ok(longest <= 500);
  });
});
