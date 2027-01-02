import { z } from 'zod';

/**
 * The tldrack plan's wire contract: the JSON block a plan file carries, and `GET /plans`.
 *
 * What a plan is, the rules a checker enforces beyond shape (ids that exist, no cycle, done only after
 * what it follows) and why the file is the one owner: owned by `bridge/tldrack/plan_doc.py` — see the
 * note there. This file only validates what crosses into the browser, so it drops a key it does not
 * know where the Python checker refuses it: an older page must still draw a newer bridge's plan.
 *
 * Both validators read `tests/fixtures/plan-vectors.json`, so neither drifts from the other.
 */

export const PLAN_FORMAT = 'tldrack-plan/1';

/** `doing` is a claimed step; `dropped` is one the plan no longer owes. */
export const PLAN_STEP_STATES = ['todo', 'doing', 'done', 'dropped'] as const;
export type PlanStepState = (typeof PLAN_STEP_STATES)[number];

/**
 * What a chip shows. A `todo` step reads `ready` or `waiting` by what it follows; the bridge works that
 * out (`plan_doc.py` `step_status`) and sends it, so no page redoes the plan's arithmetic.
 */
export const PLAN_STEP_STATUSES = ['done', 'doing', 'ready', 'waiting', 'dropped'] as const;
export type PlanStepStatus = (typeof PLAN_STEP_STATUSES)[number];

/** One session each: a step larger than `L` is split. */
export const PLAN_STEP_SIZES = ['XS', 'S', 'M', 'L'] as const;

/** A step or phase id: `24.2`, `1.A`, `S3`. */
export const PLAN_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,15}$/;
/** A model's id, as a step names it: `fable`, `opus`, `codex`. */
export const PLAN_MODEL_ID = /^[a-z][a-z0-9-]{0,31}$/;
/** A plan's key on the bridge: a hash of its absolute path. */
export const PLAN_KEY = /^[0-9a-f]{16}$/;

/** A plan's `run.base`: a branch name's safe shape. */
export const PLAN_BASE_BRANCH = /^[A-Za-z0-9_][A-Za-z0-9._/+#@-]{0,199}$/;

const plan_id = z.string().regex(PLAN_ID);

export const plan_model_schema = z.object({
    id: z.string().regex(PLAN_MODEL_ID),
    label: z.string().max(40).optional(),
    /** What this model is for, in the plan's own words. */
    use: z.string().max(300).optional(),
});
export type PlanModel = z.infer<typeof plan_model_schema>;

export const plan_phase_schema = z.object({
    id: plan_id,
    title: z.string().min(1).max(160),
    /** What the operator can see once the phase lands. */
    delivers: z.string().max(1200).optional(),
});
export type PlanPhase = z.infer<typeof plan_phase_schema>;

const check_path = z.string().max(300).regex(/^(?!.*(?:^|\/)\.{1,2}(?:\/|$))[A-Za-z0-9_@.+-]+(?:\/[A-Za-z0-9_@.+-]+)*$/);
const check_spec = z.discriminatedUnion('kind', [
    z.strictObject({ kind: z.literal('file'), path: check_path }),
    z.strictObject({ kind: z.literal('contains'), path: check_path, text: z.string().min(1).max(300) }),
    z.strictObject({ kind: z.literal('github'), name: z.string().regex(/^[ -~]{1,120}$/) }),
]);
const evidence = z.object({
    revision: z.string().regex(/^[0-9a-f]{40}$/),
    criteria: z.string().regex(/^[0-9a-f]{64}$/),
    runs: z.array(z.string().regex(/^[1-9][0-9]{0,19}$/)).max(8),
});

export const plan_step_schema = z.object({
    id: plan_id,
    phase: plan_id,
    title: z.string().min(1).max(160),
    model: z.string().regex(PLAN_MODEL_ID),
    /** The steps that must be done first. A step's wave is its depth in this graph; it is never written. */
    after: z.array(plan_id).max(24),
    size: z.enum(PLAN_STEP_SIZES).nullable().optional(),
    /** `operator`: the step waits for the operator, whatever its `after` says. */
    gate: z.enum(['operator']).nullable().optional(),
    risk: z.enum(['high']).nullable().optional(),
    files: z.array(z.string().min(1).max(300)).max(40).optional(),
    change: z.string().max(6000).optional(),
    test: z.string().max(6000).optional(),
    done_when: z.string().max(2000).optional(),
    checks: z.array(check_spec).min(1).max(8).optional(),
    notes: z.string().max(2000).optional(),
    state: z.enum(PLAN_STEP_STATES),
    /** Who holds a `doing` step, and since when. */
    claim: z.object({ by: z.string().min(1).max(120), at: z.string().max(40) }).nullable().optional(),
    /** Present exactly when the step is `done`: the day, and the proof (a PR, a branch). */
    done: z.object({ at: z.string().max(40), note: z.string().max(400), evidence: evidence.optional() }).nullable().optional(),
});
export type PlanStep = z.infer<typeof plan_step_schema>;

/** Background prose the page draws under the steps: what is true today, the decisions. */
export const plan_section_schema = z.object({
    id: z.string().regex(/^[a-z0-9][a-z0-9-]{0,39}$/),
    title: z.string().min(1).max(160),
    markdown: z.string().max(40_000),
});
export type PlanSection = z.infer<typeof plan_section_schema>;

export const plan_schema = z.object({
    format: z.literal(PLAN_FORMAT),
    title: z.string().min(1).max(160),
    summary: z.string().max(1200).optional(),
    /** What a LEAD run of this plan starts with: owned by `bridge/tldrack/lead/base.py` — see the note there. */
    run: z.object({
        /** The branch on origin its steps branch from and its pull requests open against. */
        base: z.string().regex(PLAN_BASE_BRANCH).optional(),
        /** The most workers live at once, under the operator's ceiling. */
        parallel: z.number().int().min(1).max(8).optional(),
    }).optional(),
    /** The only models a step may name, in the order the chart's legend lists them. */
    models: z.array(plan_model_schema).min(1).max(12),
    /** Printed in every step's brief. */
    rules: z.string().max(12_000).optional(),
    phases: z.array(plan_phase_schema).min(1).max(40),
    steps: z.array(plan_step_schema).min(1).max(200),
    sections: z.array(plan_section_schema).max(24).optional(),
    /** The file an import read. A run started on that file follows this plan. */
    imported_from: z.string().max(4096).optional(),
});
export type Plan = z.infer<typeof plan_schema>;

/** A plan's steps by status: `done` out of `owed` (a dropped step is not owed). */
export const plan_counts_schema = z.object({
    done: z.number().int(),
    doing: z.number().int(),
    ready: z.number().int(),
    waiting: z.number().int(),
    dropped: z.number().int(),
    owed: z.number().int(),
});
export type PlanCounts = z.infer<typeof plan_counts_schema>;

/** One plan as the bridge last heard it from the CLI (`bridge/tldrack/plans.py`). */
export const synced_plan_schema = z.object({
    key: z.string().regex(PLAN_KEY),
    /** The plan file, in its repository's main checkout. */
    path: z.string().min(1).max(4096),
    /** The directory it belongs to: its repository's main checkout, else the file's folder. Absent on an older bridge.
     *  Owned by `bridge/tldrack/plans.py` — see the note there. */
    directory: z.string().min(1).max(4096).optional(),
    /** Epoch seconds of the last push. */
    synced_at: z.number(),
    /** The lineage ids of the sessions following this plan outside a LEAD run. */
    followers: z.array(z.string().min(1).max(80)).max(64),
    /** Whether `GET /plan/page?plan=<key>` has the page to show. */
    has_page: z.boolean(),
    /** Epoch seconds of the operator's MARK COMPLETE, whatever the steps say; null while unmarked. Absent on a bridge
     *  that keeps no mark: no button is drawn. Owned by `bridge/tldrack/plans.py` — see the note there. */
    completed_at: z.number().nullable().optional(),
    plan: plan_schema,
    /** Each step's wave and status by step id, and the counts. */
    view: z.object({
        wave: z.record(z.string(), z.number().int().min(1)),
        status: z.record(z.string(), z.enum(PLAN_STEP_STATUSES)),
        progress: plan_counts_schema,
    }),
});
export type SyncedPlan = z.infer<typeof synced_plan_schema>;

/**
 * `POST /plan/ask`: NEW PLAN or IMPORT PLAN. The bridge writes the request itself from these fields, then puts it
 * in `session`'s input with no Enter, or starts a session for it (`new_session`, in a saved launch directory) with
 * the request as its first prompt. Exactly one of the two. `bridge/tldrack/plan_ask.py` owns the words, why a page
 * cannot choose them, and why only the new session's door sends.
 */
export const PLAN_ASK_KINDS = ['new', 'import'] as const;
/** The most NEW PLAN's `about` holds, line breaks included: owned by `bridge/tldrack/plan_ask.py` — see the note there. */
export const PLAN_ASK_ABOUT_MAX = 20_000;
// The browser uses the request types alone. Let its build omit the unused request validators.
function plan_ask_request() {
    const plan_ask_where = {
        session: z.string().min(1).max(64).optional(),
        new_session: z.strictObject({ cwd: z.string().min(1).max(4096).optional() }).optional(),
    };
    return z
        .discriminatedUnion('kind', [
            z.object({ kind: z.literal('new'), about: z.string().min(1).max(PLAN_ASK_ABOUT_MAX), ...plan_ask_where }),
            z.object({ kind: z.literal('import'), path: z.string().min(1).max(512), ...plan_ask_where }),
        ])
        .refine((request) => (request.session === undefined) !== (request.new_session === undefined), {
            message: 'name a session or ask for a new one, not both',
        });
}
export const plan_ask_request_schema = /* @__PURE__ */ plan_ask_request();
export type PlanAskRequest = z.infer<typeof plan_ask_request_schema>;
/**
 * Its answer, at 200 (drafted), 201 (`started`: a new session has it) or a refusal: `text` is the line, so a page
 * can offer it to copy when it could not go anywhere.
 */
export const plan_ask_response_schema = z.object({
    ok: z.boolean(),
    session: z.string().optional(),
    text: z.string().max(4000).optional(),
    error: z.string().max(400).optional(),
    started: z.boolean().optional(),
    /** The account AUTO picked, and the directory it started in. */
    profile: z.string().optional(),
    cwd: z.string().optional(),
});
export type PlanAskResponse = z.infer<typeof plan_ask_response_schema>;

/** `GET /plans`. Absent on an older bridge (404): the surfaces grow nothing. The list has no limit, here or on the bridge: a plan
 *  leaves it only when the operator forgets it. Owned by `bridge/tldrack/plans.py` — see the note there. */
export const plans_state_schema = z.object({
    plans: z.array(synced_plan_schema),
});
export type PlansState = z.infer<typeof plans_state_schema>;

/**
 * The smaller answers of `GET /plans`: `?list=1` and `?key=<key>`, and `&known=<revision>` on any of its three shapes. What
 * each holds, what a revision is and how an older bridge answers: owned by `bridge/tldrack/plans.py` (§ the smaller answers)
 * — see the note there. `tests/fixtures/plan-vectors.json` holds one answer of each kind (`answers`), and the bridge's tests
 * hold its own answers to the same file.
 */
export const PLAN_LIST_FORMAT = 'tldrack-plan-list/1';
export const PLAN_DETAIL_FORMAT = 'tldrack-plan-detail/1';
/** Opaque: compared, never read. */
export const plan_revision_schema = z.string().min(1).max(64);

/** A plan in a list. It has no step: what draws, picks or counts one takes the plan itself (`?key=`). */
export const plan_summary_schema = z.object({
    ...synced_plan_schema.pick({ key: true, path: true, synced_at: true, followers: true, has_page: true }).shape,
    /** Of this row: the same as its detail's. */
    revision: plan_revision_schema,
    directory: z.string().min(1).max(4096),
    completed_at: z.number().nullable(),
    title: plan_schema.shape.title,
    progress: plan_counts_schema,
});
export type PlanSummary = z.infer<typeof plan_summary_schema>;

/** Any shape asked for with `known`, when nothing moved. */
export const plans_unchanged_schema = z.object({ unchanged: z.literal(true), revision: plan_revision_schema });

/** `GET /plans?list=1`. */
export const plan_list_schema = z.object({
    format: z.literal(PLAN_LIST_FORMAT),
    /** Of the whole list: it moves when any row does, and when one comes or goes. */
    revision: plan_revision_schema,
    plans: z.array(plan_summary_schema),
});
export type PlanList = z.infer<typeof plan_list_schema>;

/** `GET /plans?key=<key>`. Both null: the mirror has no such plan. */
export const plan_detail_schema = z.object({
    format: z.literal(PLAN_DETAIL_FORMAT),
    key: z.string().regex(PLAN_KEY),
    revision: plan_revision_schema.nullable(),
    plan: synced_plan_schema.nullable(),
});
export type PlanDetail = z.infer<typeof plan_detail_schema>;

/**
 * A session's own checklist: a Markdown file of `- [ ]` items the CLI parses and syncs, owned by the session's
 * lineage. Why it is not a plan, who may tick it and who wins on a resync: owned by
 * `bridge/tldrack/checklists.py` — see the note there. Both validators read `tests/fixtures/checklist-vectors.json`.
 */
export const CHECKLIST_STATES = ['todo', 'working', 'done'] as const;
export type ChecklistState = (typeof CHECKLIST_STATES)[number];
export const CHECKLIST_MAX_ITEMS = 200;
/** An item's id: a hash of its text, `-2` on a repeat (`checklists.py` `item_id`). */
export const CHECKLIST_ITEM_ID = /^[a-z0-9][a-z0-9-]{0,31}$/;

/** One line: no control character, no outer space. */
const one_line = (longest: number) =>
    z
        .string()
        .min(1)
        .max(longest)
        .refine((value) => !/[\x00-\x1f\x7f]/.test(value) && value === value.trim(), 'one line, trimmed');

export const checklist_item_schema = z.strictObject({
    id: z.string().regex(CHECKLIST_ITEM_ID),
    text: one_line(200),
    state: z.enum(CHECKLIST_STATES),
});
export type ChecklistItem = z.infer<typeof checklist_item_schema>;

/** `POST /checklist/sync`: what the CLI parsed out of the Markdown. Ids are unique. */
function checklist_sync() {
    return z.object({
        title: one_line(120),
        /** The file it came from, for the reader: the bridge never opens it. */
        source: one_line(4096).optional(),
        items: z
            .array(checklist_item_schema)
            .min(1)
            .max(CHECKLIST_MAX_ITEMS)
            .refine((items) => new Set(items.map((item) => item.id)).size === items.length, 'an item id is there twice'),
    });
}
export const checklist_sync_schema = /* @__PURE__ */ checklist_sync();
export type ChecklistSync = z.infer<typeof checklist_sync_schema>;

/** A row's `plan` value on `/snapshot`, from a checklist or a LEAD's run: the chip's wire
 *  (`ui/src/engine/terminal/terminal-status-logic.ts` `parse_progress` validates it where it is drawn). */
export const plan_progress_schema = z.object({
    done: z.number().int().min(0),
    total: z.number().int().min(1),
    current: z.string().nullable(),
    title: z.string().nullable().optional(),
});
export type PlanProgress = z.infer<typeof plan_progress_schema>;

/** The `checklist` in every `/checklist/*` answer. */
export const checklist_view_schema = z.object({
    /** The owner's lineage id. */
    owner: z.string().min(1).max(80),
    /** The owner's session name at its last sync, for the reader. */
    session: z.string().nullable(),
    title: z.string(),
    source: z.string().nullable(),
    synced_at: z.number(),
    updated_at: z.number(),
    items: z.array(
        z.object({
            id: z.string().regex(CHECKLIST_ITEM_ID),
            text: z.string(),
            state: z.enum(CHECKLIST_STATES),
            /** The lineage id that last set this state. */
            updated_by: z.string().nullable(),
        }),
    ),
    progress: plan_progress_schema,
});
export type ChecklistView = z.infer<typeof checklist_view_schema>;
