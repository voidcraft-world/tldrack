/**
 * One study file, `bench/studies/<date>.json`: what a decision study found, as blocks. Writer: `laya-lab study export`
 * (lab/laya_lab/decision_export.py).
 *
 * **Apart from `bench-results`** because a results file carries exactly one protocol and the page shows the newest one.
 * A study asks several sets several ways, so here every block names its own: the protocol, whose turns they are, how many,
 * and how its intervals were drawn. A block that leaves one of them out is refused.
 *
 * **Aggregates only.** Every object is strict, every name is an id, and the one sentence a block may hold is its
 * protocol's description, which the writer composes. No row, row key or text has a place to go.
 *
 * **Invented and operator-graded turns never mix.** A block is on one set and says its `kind`. The `gap` block alone
 * holds two, each side under its own name. Two numbers are comparable when their `protocol.id` is the same.
 *
 * **The win rule** (what a miss is, the limit, who wins): owned by lab/README.md § The win rule.
 */

import { z } from 'zod';

import { BENCH_PROTOCOL_ID, benchFeltSchema } from './bench-results.ts';

export const STUDY_RESULTS_VERSION = 1;
/** At most this many misses per 100 open turns. */
export const STUDY_MISS_LIMIT = 5;
export const STUDY_DATASET_KINDS = ['invented', 'operator_graded'] as const;
export type StudyDatasetKind = (typeof STUDY_DATASET_KINDS)[number];

/**
 * How a system stands with the limit, on its measured rate:
 * - `over`: more misses than the limit, or more NEEDS YOU misses than served Laya.
 * - `misses_only`: few enough misses, but the NEEDS YOU half was not measured, or a miss is still ungraded. Never a winner.
 * - `inside`: both halves hold. Not proven.
 * - `proven`: the one-sided 95% upper bound of its misses is inside too.
 */
export const STUDY_STANDINGS = ['over', 'misses_only', 'inside', 'proven'] as const;
export type StudyStanding = (typeof STUDY_STANDINGS)[number];

/** A voter, question, question set or set of turns. */
export const STUDY_NAME = /^[a-z0-9][a-z0-9._-]{0,63}$/;
/** A system: `kev-4b:q`, `laya-served+kev-4b/cascade-2q`, `laya-served (live)`. */
export const STUDY_SYSTEM_NAME = /^[a-z0-9][a-z0-9.+:/_-]{0,159}( \(live\))?$/;
/** Where something was timed: `macos-arm64-12c` (docs/TESTING.md § Numbers), `hosted`, or both for a mixed system. */
export const STUDY_HARDWARE = /^(?:[a-z0-9]+-[a-z0-9_]+-[1-9][0-9]*c(?:\+hosted)?|hosted)$/;
/** The operator's row keys are 16 hex characters and a conversation's hash is 12: a name that looks like one is refused. */
const ROW_KEY = /^(?:[0-9a-f]{12}|[0-9a-f]{16})$/;

const p01 = z.number().finite().min(0).max(1);
const count = z.number().int().nonnegative();
const amount = z.number().finite().nonnegative();
const no_row_key = (name: string) => !ROW_KEY.test(name);
const name = z.string().regex(STUDY_NAME).refine(no_row_key, { message: 'a row key is no name' });
const system_name = z.string().regex(STUDY_SYSTEM_NAME).refine(no_row_key, { message: 'a row key is no name' });

/** `count` of `n` per 100 with its exact interval; nulls over no rows. The shape and its rules: owned by `felt_checked` in
 *  bench-results.ts, and read off a rate that has it. */
export const studyShareSchema = benchFeltSchema.shape.false_warning
  .refine((s) => (s.n === 0) === (s.value === null), { message: 'a share has a value exactly when it has rows' })
  .refine((s) => s.value === null || Math.abs(s.value - (100 * s.count) / s.n) < 0.01, { message: 'value is count of n, per 100' });
export type StudyShare = z.infer<typeof studyShareSchema>;

/** An estimate with its interval. `lo` and `hi` are null together: too few conversations to redraw. */
function estimate(min: number, max: number) {
  const value = z.number().finite().min(min).max(max);
  return z
    .strictObject({ value, lo: value.nullable(), hi: value.nullable() })
    .refine((e) => (e.lo === null) === (e.hi === null), { message: 'an interval has two ends or none' })
    .refine((e) => e.lo === null || (e.lo <= e.value && e.value <= e.hi!), { message: 'lo ≤ value ≤ hi' });
}
export const studyAucSchema = estimate(0, 1);
export type StudyAuc = z.infer<typeof studyAucSchema>;

/** Latency of one decision, always with the hardware it was measured on. */
export const studyLatencySchema = z
  .strictObject({
    hardware: z.string().regex(STUDY_HARDWARE),
    mean_ms: amount.nullable(),
    p50_ms: amount,
    p90_ms: amount,
    p99_ms: amount.nullable(),
  })
  .refine((l) => l.p50_ms <= l.p90_ms && (l.p99_ms === null || l.p90_ms <= l.p99_ms), { message: 'p50 ≤ p90 ≤ p99' });
export type StudyLatency = z.infer<typeof studyLatencySchema>;

export const studyMemorySchema = z
  .strictObject({ hardware: z.string().regex(STUDY_HARDWARE), resident_mb: amount, peak_mb: amount })
  .refine((m) => m.resident_mb <= m.peak_mb, { message: 'resident ≤ peak' });
export type StudyMemory = z.infer<typeof studyMemorySchema>;

// ── what every block says of itself ─────────────────────────────────────────

export const studyProtocolSchema = z.strictObject({
  /** Names the rows, the questions and the method: two blocks with one id may be compared. */
  id: z.string().regex(BENCH_PROTOCOL_ID),
  /** The study's config, `lab/studies/<study>.json`. */
  study: name,
  question_version: z.number().int().positive(),
  question_set: name,
  /** The ids of the questions in it. */
  asked: z.array(name).min(1).max(64),
  /** `own`: each voter's ✅ at the cut it is drawn at. `other_conversations`: a cut picked without the turns it draws. */
  cut: z.enum(['own', 'other_conversations']),
  /** How many deals of whole conversations a fitted system was scored over. 1 when nothing was fitted. */
  deals: z.number().int().positive(),
  miss_limit: z.literal(STUDY_MISS_LIMIT),
  description: z.string().min(1).max(600),
});
export type StudyProtocol = z.infer<typeof studyProtocolSchema>;

export const studyDatasetSchema = z
  .strictObject({
    name,
    kind: z.enum(STUDY_DATASET_KINDS),
    turns: z.number().int().positive(),
    /** Null, both, for a set that is labelled for signals and not for open work. */
    open: count.nullable(),
    done: count.nullable(),
    /** Open turns graded NEEDS YOU. Null when nobody told them from RUNNING. */
    needs_you: count.nullable(),
    conversations: z.number().int().positive(),
    /** Labels nobody signed off yet. Null when the set does not say. */
    provisional: count.nullable(),
  })
  .refine((d) => (d.open === null ? d.done === null : d.done !== null && d.open + d.done === d.turns), {
    message: 'open and done count every turn once',
  })
  .refine((d) => d.needs_you === null || (d.open !== null && d.needs_you <= d.open), { message: 'a NEEDS YOU turn is open' })
  .refine((d) => d.conversations <= d.turns, { message: 'a conversation has a turn' });
export type StudyDataset = z.infer<typeof studyDatasetSchema>;

const interval_fields = {
  level: z.literal(0.95),
  /** Every count over a count. */
  counts: z.literal('clopper_pearson'),
  /** Every other interval: whole conversations redrawn. */
  scores: z.literal('conversation_bootstrap'),
  resamples: z.number().int().min(100).max(100_000),
  seed: count,
};
export const studyIntervalSchema = z.strictObject(interval_fields);
export type StudyInterval = z.infer<typeof studyIntervalSchema>;

const one_set = { protocol: studyProtocolSchema, dataset: studyDatasetSchema, interval: studyIntervalSchema };

// ── one system ──────────────────────────────────────────────────────────────

/** The win rule first, then what comes after it. */
const scored_fields = {
  misses: studyShareSchema,
  needs_misses: studyShareSchema,
  checked: studyShareSchema,
  standing: z.enum(STUDY_STANDINGS),
  /** Misses nobody told RUNNING from NEEDS YOU, the most of any deal: `needs_misses` is a floor by that many. */
  ungraded: count,
  auc: studyAucSchema.nullable(),
  pr_auc: p01.nullable(),
  brier: p01.nullable(),
  ece: p01.nullable(),
};
const scored_object = z.strictObject(scored_fields);
type Scored = z.infer<typeof scored_object>;

function scored_checked<T extends z.ZodType<Scored>>(schema: T) {
  return schema.superRefine((system, ctx) => {
    const { misses, needs_misses, standing, ungraded } = system;
    if (misses.n === 0) ctx.addIssue({ code: 'custom', path: ['misses'], message: 'no open turn, no standing' });
    if (standing !== 'over' && 100 * misses.count > STUDY_MISS_LIMIT * misses.n) {
      ctx.addIssue({ code: 'custom', path: ['standing'], message: 'more misses than the limit is over it' });
    }
    if ((standing === 'inside' || standing === 'proven') && (needs_misses.n === 0 || ungraded > 0)) {
      ctx.addIssue({ code: 'custom', path: ['standing'], message: 'inside needs the NEEDS YOU half, with no miss ungraded' });
    }
  });
}
export const studyScoredSchema = scored_checked(scored_object);
export type StudyScored = z.infer<typeof studyScoredSchema>;

/** A voter's own answer to the served question. */
export const studyModelSchema = scored_checked(
  z.strictObject({
    name,
    kind: z.enum(['laya', 'kev', 'hosted', 'endpoint', 'floor', 'rules']),
    /** Where its ✅ is drawn, and whether that cut was chosen on these very turns, which flatters it. */
    cut: z.strictObject({ at: p01, chosen_here: z.boolean() }),
    /** Turns of the set it is not scored on, because it trained on them. */
    left_out: count,
    /** Scored turns that fitted its temperature or chose its step. Null when its record does not say. */
    calibrated_on: count.nullable(),
    /** Scored turns that share a conversation with its training: at least this many. */
    near_training: count,
    ...scored_fields,
  }),
);
export type StudyModel = z.infer<typeof studyModelSchema>;

/** A difference of two shares, in points per 100: this system minus the other. */
const difference = estimate(-100, 100);

/** A ranked system. One voter's single answer is here too: it is what a combination has to beat. */
// The publication contains just the approved endpoints. Keep full exports strict as well.
const subset = z.strictObject({ count, n: count }).refine((s) => s.count <= s.n, { message: 'misses exceed subset' });
const checks = z.strictObject({
  kind: z.literal('checks'),
  name: system_name,
  misses: studyShareSchema,
  checked: studyShareSchema,
  standing: z.enum(['over', 'inside']),
  running: subset.optional(),
  misses_without_near: subset.optional(),
  auc: studyAucSchema.optional(),
}).superRefine((s, ctx) => {
  for (const part of [s.running, s.misses_without_near]) {
    if (part && (part.count > s.misses.count || part.n - part.count > s.misses.n - s.misses.count)) {
      ctx.addIssue({ code: 'custom', message: 'subset inconsistent with open turns' });
    }
  }
  if (!s.misses.n || (s.standing === 'inside' && 100 * s.misses.count > STUDY_MISS_LIMIT * s.misses.n)) {
    ctx.addIssue({ code: 'custom', path: ['standing'], message: 'invalid measured standing' });
  }
});

const ranked = scored_checked(
  z.strictObject({
    kind: z.undefined().optional(),
    name: system_name,
    voters: z.array(name).min(1).max(16),
    /** In how many of its deals it was inside the limit. */
    deals: z.strictObject({ inside: count, of: z.number().int().positive() }).refine((d) => d.inside <= d.of, { message: 'inside ≤ of' }),
    /** Requests a turn, over every voter. */
    requests: amount,
    latency: studyLatencySchema.nullable(),
    /** The share of turns it says nothing about. */
    withheld: p01,
    /** Null for served Laya itself, and where it was not ranked. `p_holm` is adjusted over every system of the block. */
    vs_served: z.strictObject({ misses: difference.nullable(), checked: difference.nullable(), p_holm: p01 }).nullable(),
    ...scored_fields,
    /** The one-sided 95% upper bound of `misses`, per 100: what `proven` holds to the limit. The blind final test alone has
     *  this and the next. */
    miss_upper: z.number().finite().min(0).max(100).optional(),
    /** Its AUC with the open turns of one grade only, against every finished turn. Null when a side has no turn. */
    auc_by_grade: z.strictObject({ needs_you: studyAucSchema.nullable(), running: studyAucSchema.nullable() }).optional(),
  }),
);
export const studyEnsembleSchema = z.discriminatedUnion('kind', [ranked, checks]);
export type StudyEnsemble = z.infer<typeof studyEnsembleSchema>;

const moved = z.strictObject({ mean: p01, most: p01 }).refine((m) => m.mean <= m.most, { message: 'mean ≤ most' }).nullable();

/** One question put to one voter. */
export const studyQuestionSchema = z
  .strictObject({
    voter: name,
    question: name,
    /** Whether a yes speaks for work still open. */
    opens: z.boolean(),
    /** The signal it asks after. Null for the served question, and when the study does not say. */
    signal: name.nullable(),
    /** What `finds` measures: the open turns, or the question's own signal. */
    target: z.enum(['open', 'signal']),
    /** Its AUC at finding the target. */
    finds: p01.nullable(),
    /** What it decides when it is the only question asked. Null where turns are not labelled open, or not ranked. */
    alone: studyScoredSchema.nullable(),
    /** In how many of the `fits` a search over this voter's questions kept it: grown from nothing, or cut down from all. */
    kept: z
      .strictObject({ grown: count, cut_down: count, fits: z.number().int().positive() })
      .refine((k) => k.grown <= k.fits && k.cut_down <= k.fits, { message: 'kept in at most every fit' })
      .nullable(),
    /** How far its p moves under another wording, another order, and without the other questions. */
    wording: moved,
    order: moved,
    company: moved,
    /** Rank correlation with the voter's other questions. */
    correlation: z.array(z.strictObject({ question: name, rho: z.number().finite().min(-1).max(1).nullable() })).max(64),
  })
  .refine((q) => q.alone === null || q.target === 'open', { message: 'only a turn labelled open or done can be decided' });
export type StudyQuestion = z.infer<typeof studyQuestionSchema>;

/** What a cascade is measured against, on the same turns and deals. */
const yardstick = z
  .strictObject({ name: system_name, misses: studyShareSchema, checked: studyShareSchema, latency: studyLatencySchema.nullable() })
  .nullable();

/** A system that asks its later voters about some turns only. */
export const studyRouteSchema = scored_checked(
  z.strictObject({
    name: system_name,
    first: z.array(name).min(1).max(16),
    /** Asked about the turns passed on, and no others. */
    later: z.array(name).min(1).max(16),
    /** The share of turns that reached the last voter, the largest. */
    passed_on: p01,
    requests: amount,
    latency: studyLatencySchema.nullable(),
    /** The first voter's answer to the served question, alone. */
    first_alone: yardstick,
    /** Every voter asked about every turn. */
    everyone: yardstick,
    ...scored_fields,
  }),
);
export type StudyRoute = z.infer<typeof studyRouteSchema>;

/** One side of a gap. */
const gap_side = z.strictObject({ turns: z.number().int().positive(), auc: studyAucSchema, misses: studyShareSchema, checked: studyShareSchema });

const auc_side = gap_side.pick({ turns: true, auc: true });
const auc_only = z.strictObject({ kind: z.literal('auc'), name, invented: auc_side, operator_graded: auc_side });
const gap_with_rates = z.strictObject({
  kind: z.undefined().optional(),
  name,
  invented: gap_side,
  operator_graded: gap_side,
  /** Invented minus operator-graded: how much worse it ranks real turns. */
  auc_drop: estimate(-1, 1),
});
export const studyGapSchema = z.discriminatedUnion('kind', [gap_with_rates, auc_only]);
export type StudyGap = z.infer<typeof studyGapSchema>;

/** One point of a learning curve. The released checkpoint is the one at 0 rows. */
export const studyLearningPointSchema = scored_checked(
  z.strictObject({
    name,
    /** The released voter it was tuned from. */
    from: name,
    /** Which rows it was given (`laya-lab kev-train --arm`). */
    arm: name.nullable(),
    seed: count.nullable(),
    training_rows: count,
    ...scored_fields,
  }),
).refine((p) => (p.training_rows === 0) === (p.arm === null && p.seed === null), { message: 'only the released checkpoint has no arm, seed or rows' });
export type StudyLearningPoint = z.infer<typeof studyLearningPointSchema>;

/** What one voter costs to run. Null is not measured, never nothing. */
export const studyResourceSchema = z.strictObject({
  name,
  latency: studyLatencySchema.nullable(),
  memory: studyMemorySchema.nullable(),
  cold_start_ms: amount.nullable(),
});
export type StudyResource = z.infer<typeof studyResourceSchema>;

// ── the blocks ──────────────────────────────────────────────────────────────

const SYSTEMS_MAX = 512;

export const studyModelsBlockSchema = z.strictObject({ block: z.literal('models'), ...one_set, systems: z.array(studyModelSchema).min(1).max(64) });
export const studyEnsemblesBlockSchema = z.strictObject({
  block: z.literal('ensembles'),
  ...one_set,
  /** Turns of the set nobody is ranked on, because a ranked voter trained on them. */
  left_out: count,
  /** Whether the turns that share a conversation with a voter's training were left out too. */
  without_near: z.boolean(),
  /** First by the win rule with nothing left ungraded. A shortlist on these turns, not a proof. */
  winner: system_name.nullable(),
  /** In the order of the win rule. */
  systems: z.array(studyEnsembleSchema).min(1).max(SYSTEMS_MAX),
});
export const studyQuestionsBlockSchema = z.strictObject({
  block: z.literal('questions'),
  ...one_set,
  systems: z.array(studyQuestionSchema).min(1).max(SYSTEMS_MAX),
});
export const studyRoutingBlockSchema = z.strictObject({ block: z.literal('routing'), ...one_set, systems: z.array(studyRouteSchema).min(1).max(SYSTEMS_MAX) });
export const studyLearningCurveBlockSchema = z.strictObject({
  block: z.literal('learning_curve'),
  ...one_set,
  systems: z.array(studyLearningPointSchema).min(1).max(SYSTEMS_MAX),
});
export const studyResourcesBlockSchema = z.strictObject({
  block: z.literal('resources'),
  ...one_set,
  systems: z.array(studyResourceSchema).min(1).max(64),
});
export const studyGapBlockSchema = z.strictObject({
  block: z.literal('gap'),
  protocol: studyProtocolSchema,
  datasets: z.strictObject({
    invented: studyDatasetSchema.refine((d) => d.kind === 'invented', { message: 'the invented side is invented' }),
    operator_graded: studyDatasetSchema.refine((d) => d.kind === 'operator_graded', { message: 'the graded side is operator-graded' }),
  }),
  /** `drops`: from the two sides' own intervals, which share no turn (MOVER, Zou and Donner 2008). */
  interval: z.strictObject({ ...interval_fields, drops: z.literal('mover').optional() }),
  systems: z.array(studyGapSchema).min(1).max(64),
});

export const studyBlockSchema = z.discriminatedUnion('block', [
  studyModelsBlockSchema,
  studyEnsemblesBlockSchema,
  studyQuestionsBlockSchema,
  studyRoutingBlockSchema,
  studyGapBlockSchema,
  studyLearningCurveBlockSchema,
  studyResourcesBlockSchema,
]);
export type StudyBlock = z.infer<typeof studyBlockSchema>;
export type StudyBlockName = StudyBlock['block'];
/** Every block a file may hold. */
export const STUDY_BLOCKS = ['models', 'ensembles', 'questions', 'routing', 'gap', 'learning_curve', 'resources'] as const satisfies readonly StudyBlockName[];

/** Who a row of a block is, once: a question is one voter's, any other row is its name. */
function row_name(row: StudyBlock['systems'][number]): string {
  return 'question' in row ? `${row.voter}:${row.question}` : row.name;
}

export const studyResultsSchema = z
  .strictObject({
    v: z.literal(STUDY_RESULTS_VERSION),
    /** Present and true only on invented numbers (`fixture.json`), an `operator_graded` block of it included. */
    fixture: z.literal(true).optional(),
    generated_at: z.iso.datetime(),
    /** The commit the export ran from; null outside a checkout. */
    commit: z.string().regex(/^[0-9a-f]{40}$/).nullable(),
    blocks: z.array(studyBlockSchema).min(1).max(128),
  })
  .superRefine((file, ctx) => {
    const seen = new Set<string>();
    file.blocks.forEach((block, i) => {
      const id = `${block.block} ${block.protocol.study} ${block.protocol.id}`;
      if (seen.has(id)) ctx.addIssue({ code: 'custom', path: ['blocks', i], message: 'a study has one block of a kind per protocol' });
      seen.add(id);
      const names = new Set<string>();
      block.systems.forEach((row, j) => {
        const who = row_name(row);
        if (names.has(who)) ctx.addIssue({ code: 'custom', path: ['blocks', i, 'systems', j], message: 'one row per system' });
        names.add(who);
      });
      if (block.block === 'ensembles' && block.winner !== null && !names.has(block.winner)) {
        ctx.addIssue({ code: 'custom', path: ['blocks', i, 'winner'], message: 'the winner is a system of the block' });
      }
      if (block.block === 'gap') {
        block.systems.forEach((row, j) => {
          if ((row.kind === 'auc') !== (block.interval.drops === undefined)) {
            ctx.addIssue({ code: 'custom', path: ['blocks', i, 'interval', 'drops'], message: 'only a reported drop needs its method' });
          }
          if (row.kind === 'auc' && (row.invented.turns !== block.datasets.invented.turns || row.operator_graded.turns !== block.datasets.operator_graded.turns)) {
            ctx.addIssue({ code: 'custom', path: ['blocks', i, 'systems', j], message: 'AUC must cover the stated turns' });
          }
        });
        return;
      }
      const { open, done } = block.dataset;
      block.systems.forEach((row, j) => {
        const scored = 'question' in row ? row.alone : 'misses' in row ? row : null;
        if (scored && (open === null || done === null || scored.misses.n > open || scored.checked.n > done)) {
          ctx.addIssue({ code: 'custom', path: ['blocks', i, 'systems', j], message: 'more turns than the set has' });
        }
      });
    });
  });
export type StudyResults = z.infer<typeof studyResultsSchema>;

/** The blocks of one kind, in file order. */
export function study_blocks<K extends StudyBlockName>(file: StudyResults, kind: K): Extract<StudyBlock, { block: K }>[] {
  return file.blocks.filter((block): block is Extract<StudyBlock, { block: K }> => block.block === kind);
}
