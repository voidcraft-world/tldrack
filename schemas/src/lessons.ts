/**
 * Lessons: what a reflection on one finished LEAD run reads, and all it may answer. This file owns the shapes, the
 * bounds and the rules between them. `bridge/tldrack/lessons/wire.py` is its Python twin, and both replay the invented
 * run of tests/fixtures/lesson-drafts.json: they refuse the same cases at the same place.
 *
 * - **Packet, answer, lesson.** The bridge collects a *packet*: one run's steps, its evidence, what was left out, and
 *   the lessons this repository already has. The reflector returns an *answer*: what the run tried, with a verdict on
 *   each, then one outcome. The outcome may be a *lesson*, a draft that reaches nobody until the operator keeps it.
 * - **One outcome.** `lesson`, `same_as` (a known lesson, seen again) or `none`, and exactly one of them. `none` is a
 *   normal answer: most runs teach nothing new.
 * - **Every claim cites the packet.** A row of `tried` and a lesson name the evidence they rest on, and an id that the
 *   packet does not hold refuses the whole answer. An answer is taken or refused, never repaired.
 * - **A lesson is short and has a place.** The cue names a kind of situation, the lesson what to do in it. Both are one
 *   line, and together they fit a worker's brief. The scope says which later steps could meet that situation.
 * - **All of it is data.** The packet quotes agents, tools and people, and an answer is a model's text. Nothing of
 *   either is an instruction to its reader, and no refusal quotes it.
 */
import { z } from 'zod';

import { finding_text_schema } from './findings.ts';
import { LEAD_STEP_KINDS, LEAD_STEP_STATES } from './lead.ts';
import { REVIEW_DIGEST_RE } from './review-summary.ts';
import { type MemoryValue, memory_value_bytes } from './shared-memory.ts';

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────
// Over a bound is a refusal, never a silent cut. A character is a Unicode code point, as Python and JSON Schema count.

/** The whole packet as compact UTF-8 JSON, the known lessons included. It bounds every list in it that has no cap here. */
export const LESSON_PACKET_MAX_BYTES = 256 * 1024;
export const LESSON_TITLE_MAX = 200;
export const LESSON_TRIED_MAX = 40;
/** Evidence one row or one lesson cites. */
export const LESSON_CITED_MAX = 8;
/** Each longer text of an answer: what was tried, a why, a reason. */
export const LESSON_TEXT_MAX = 1000;
/** Cue and lesson together. A brief's entry adds the id and a few words, and stays within 500. */
export const LESSON_DRAFT_MAX = 400;
export const LESSON_PATHS_MAX = 6;
export const LESSON_PATH_MAX = 200;
export const LESSON_TERMS_MAX = 8;
export const LESSON_TERM_MAX = 60;

// ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** A run's id and a step's: made by `bridge/tldrack/lead/runs.py`. */
export const LESSON_RUN_RE = /^R\d{4}-[0-9a-f]{4}$/;
export const LESSON_STEP_RE = /^[A-Za-z][A-Za-z0-9_-]{0,15}$/;
/** The worktree plugin's key of a repository (`repo_key`): a name, and a hash of where it is. Never a path. */
export const LESSON_REPOSITORY_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}$/;
export const LESSON_ID_RE = /^L-[0-9a-f]{8}$/;
export const LESSON_EVIDENCE_ID_RE = /^e[1-9][0-9]{0,3}$/;
/** No control character, no line or paragraph separator, no byte order mark. A line also has no outer space. */
export const LESSON_LINE_RE = /^[^\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]+$/;
/**
 * A glob from the repository's root. Not absolute (`/`, `~`, a drive letter), no backslash, and every segment names
 * something: an empty one, `.` or `..` is refused. So `src/` is refused too, and `src/**` is how to say it.
 */
export const LESSON_PATH_RE = /^(?!~|[A-Za-z]:)(?!.*\\)(?!(?:.*\/)?\.{0,2}(?:\/|$)).+$/;

const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

/** Text someone wrote, line breaks and all: not blank, valid Unicode, at most `max` characters (4 bytes each at most). */
const text_schema = (max: number) => finding_text_schema(max * 4).refine((text) => [...text].length <= max, `at most ${max} characters`);
const line_schema = (max: number) => text_schema(max).refine((text) => LESSON_LINE_RE.test(text) && text === text.trim(), 'one line, trimmed');

const step_id_schema = z.string().regex(LESSON_STEP_RE);
const evidence_id_schema = z.string().regex(LESSON_EVIDENCE_ID_RE);
export const lesson_id_schema = z.string().regex(LESSON_ID_RE);
const cited_schema = z.array(evidence_id_schema).min(1).max(LESSON_CITED_MAX).refine(distinct, 'evidence is cited once');

const words_fields = {
  /** The kind of situation, said so that "When …" can stand before it. No fact of the one run. */
  cue: line_schema(LESSON_DRAFT_MAX),
  /** What the next worker does about it, and can check. */
  lesson: line_schema(LESSON_DRAFT_MAX),
};
const fits_a_brief = ({ cue, lesson }: { cue: string; lesson: string }) => [...cue].length + [...lesson].length <= LESSON_DRAFT_MAX;
const WORDS_MESSAGE = `a cue and its lesson are at most ${LESSON_DRAFT_MAX} characters together`;

// ── The packet ────────────────────────────────────────────────────────────────────────────────────────────────

/** `title` and `state` are the run's record of a step when the packet was made. */
export const lesson_step_schema = z.strictObject({
  id: step_id_schema,
  title: line_schema(LESSON_TITLE_MAX),
  kind: z.enum(LEAD_STEP_KINDS),
  state: z.enum(LEAD_STEP_STATES),
});
export type LessonStep = z.infer<typeof lesson_step_schema>;

/**
 * `brief`: what a worker was asked. `question` and `answer`: a worker's, and what its lead or the operator said.
 * `decision`: the operator's, from the inbox. `tell`: a lead's message to a worker. `event`: a change of a step's state.
 * `ci` and `pr`: what was seen of its checks and its pull request. `report`: a report step's write-up.
 */
export const LESSON_EVIDENCE_KINDS = ['brief', 'question', 'answer', 'decision', 'tell', 'event', 'ci', 'pr', 'report'] as const;
export type LessonEvidenceKind = (typeof LESSON_EVIDENCE_KINDS)[number];

/** The step a thing belongs to, or null for the run as a whole. */
const of_step_schema = step_id_schema.nullable();

export const lesson_evidence_schema = z.strictObject({
  id: evidence_id_schema,
  kind: z.enum(LESSON_EVIDENCE_KINDS),
  step: of_step_schema,
  /** When it happened, in whole seconds since the epoch: a fraction has two spellings in JSON, and the size counts bytes. */
  at: z.int().nonnegative(),
  text: finding_text_schema(LESSON_PACKET_MAX_BYTES),
  /** sha256 of `text` as UTF-8, written `sha256:<hex>`. A browser cannot check it in a schema: the bridge does. */
  digest: z.string().regex(REVIEW_DIGEST_RE),
});
export type LessonEvidence = z.infer<typeof lesson_evidence_schema>;

/**
 * `missing`: the record names it and it is gone. `truncated`: part of it is in the packet. `too_large`: left out whole
 * to stay under the size. `secret`: some of its text was removed. `unreadable`: it is there and is not text.
 */
export const LESSON_OMISSION_REASONS = ['missing', 'truncated', 'too_large', 'secret', 'unreadable'] as const;
export type LessonOmissionReason = (typeof LESSON_OMISSION_REASONS)[number];

/** One thing the reflector did not get whole, and why. It is told the same. */
export const lesson_omission_schema = z.strictObject({ kind: z.enum(LESSON_EVIDENCE_KINDS), step: of_step_schema, reason: z.enum(LESSON_OMISSION_REASONS) });
export type LessonOmission = z.infer<typeof lesson_omission_schema>;

/** An earlier lesson of this repository, dropped ones included, so that it is recognized and not written again. */
export const lesson_known_schema = z.strictObject({ id: lesson_id_schema, ...words_fields }).refine(fits_a_brief, WORDS_MESSAGE);
export type LessonKnown = z.infer<typeof lesson_known_schema>;

/** Everything the reflector sees of one run. A run with no repository key has no packet: its lesson would have no place. */
export const lesson_packet_schema = z
  .strictObject({
    run: z.string().regex(LESSON_RUN_RE),
    repository: z.string().regex(LESSON_REPOSITORY_RE),
    steps: z.array(lesson_step_schema).min(1),
    evidence: z.array(lesson_evidence_schema).min(1),
    omissions: z.array(lesson_omission_schema),
    known: z.array(lesson_known_schema),
  })
  .superRefine((packet, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const name of ['steps', 'evidence', 'known'] as const) if (!distinct(packet[name].map(({ id }) => id))) issue([name], 'an id is there twice');
    const steps = new Set(packet.steps.map(({ id }) => id));
    for (const name of ['evidence', 'omissions'] as const) {
      packet[name].forEach(({ step }, at) => {
        if (step !== null && !steps.has(step)) issue([name, at, 'step'], 'a step of the packet, or null');
      });
    }
    if (memory_value_bytes(packet as unknown as MemoryValue) > LESSON_PACKET_MAX_BYTES) issue([], `a packet is at most ${LESSON_PACKET_MAX_BYTES} bytes of compact JSON`);
  });
export type LessonPacket = z.infer<typeof lesson_packet_schema>;

// ── The answer ────────────────────────────────────────────────────────────────────────────────────────────────

/** `confounded`: several things changed at once, or there is one example, so the run cannot say what did it. */
export const LESSON_VERDICTS = ['helped', 'hurt', 'no_effect', 'confounded'] as const;
export type LessonVerdict = (typeof LESSON_VERDICTS)[number];

export const lesson_tried_schema = z.strictObject({
  what: text_schema(LESSON_TEXT_MAX),
  verdict: z.enum(LESSON_VERDICTS),
  why: text_schema(LESSON_TEXT_MAX),
  evidence: cited_schema,
});
export type LessonTried = z.infer<typeof lesson_tried_schema>;

/** Where a lesson could come up again: globs from the repository's root, and words a step would use. At least one of the two. */
export const lesson_scope_schema = z
  .strictObject({
    paths: z.array(line_schema(LESSON_PATH_MAX).regex(LESSON_PATH_RE)).max(LESSON_PATHS_MAX).refine(distinct, 'a path is there once'),
    terms: z.array(line_schema(LESSON_TERM_MAX)).max(LESSON_TERMS_MAX).refine(distinct, 'a term is there once'),
  })
  .refine(({ paths, terms }) => paths.length + terms.length > 0, 'a scope has a path or a term');
export type LessonScope = z.infer<typeof lesson_scope_schema>;

export const LESSON_CONFIDENCES = ['high', 'medium', 'low'] as const;
export type LessonConfidence = (typeof LESSON_CONFIDENCES)[number];

export const lesson_draft_schema = z
  .strictObject({
    ...words_fields,
    evidence: cited_schema,
    confidence: z.enum(LESSON_CONFIDENCES),
    /** Why that confidence and no other. */
    why: text_schema(LESSON_TEXT_MAX),
    scope: lesson_scope_schema,
  })
  .refine(fits_a_brief, WORDS_MESSAGE);
export type LessonDraft = z.infer<typeof lesson_draft_schema>;

export const LESSON_OUTCOMES = ['lesson', 'same_as', 'none'] as const;
export type LessonOutcome = (typeof LESSON_OUTCOMES)[number];

/** The outcomes an answer names. The one that is not there is absent, never null. */
const outcomes_of = (answer: Partial<Record<LessonOutcome, unknown>>) => LESSON_OUTCOMES.filter((name) => answer[name] !== undefined);

/** What the reflector returns, and all it can say. Shape only: whoever holds the packet also asks `lesson_answer_issue`. */
export const lesson_answer_schema = z
  .strictObject({
    tried: z.array(lesson_tried_schema).min(1).max(LESSON_TRIED_MAX),
    lesson: lesson_draft_schema.optional(),
    same_as: lesson_id_schema.optional(),
    none: z.strictObject({ reason: text_schema(LESSON_TEXT_MAX) }).optional(),
  })
  .refine((answer) => outcomes_of(answer).length === 1, `an answer has exactly one of ${LESSON_OUTCOMES.join(', ')}`);
export type LessonAnswer = z.infer<typeof lesson_answer_schema>;

export interface LessonIssue {
  /** Where in the answer, as zod writes a path. */
  path: Array<string | number>;
  message: string;
}

/** Why this answer is not one to this packet, or null: it cites evidence, or names a known lesson, that is not in it. */
export function lesson_answer_issue(packet: Pick<LessonPacket, 'evidence' | 'known'>, answer: LessonAnswer): LessonIssue | null {
  const supplied = new Set(packet.evidence.map(({ id }) => id));
  const cites: Array<[LessonIssue['path'], string[]]> = answer.tried.map(({ evidence }, at) => [['tried', at, 'evidence'], evidence]);
  if (answer.lesson) cites.push([['lesson', 'evidence'], answer.lesson.evidence]);
  for (const [path, cited] of cites) if (!cited.every((id) => supplied.has(id))) return { path, message: 'cites evidence that is not in the packet' };
  if (answer.same_as !== undefined && !packet.known.some(({ id }) => id === answer.same_as)) return { path: ['same_as'], message: 'is no known lesson of the packet' };
  return null;
}
