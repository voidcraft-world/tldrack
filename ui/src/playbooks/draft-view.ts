/**
 * A draft as the operator reads it before ACCEPT: each field with what it was, and what they must not miss.
 *
 * ACCEPT IS THE ONLY GATE BEFORE RUN, and a draft is an agent's text. So every field that a step has is shown, every one that
 * changed is marked, and `loud` says in words what lets a run do more, or lets it wait for less: ASK FIRST taken off, UPDATE
 * ITSELF put on, another instruction, directory or skill, a step of the operator's that is gone or that an agent does now, and
 * a step that no longer waits for another. What counts as changed: owned by `playbook_changes` in `schemas/src/playbooks.ts`.
 *
 * Every value here is drawn as text. Free of the DOM.
 */
import { playbook_changes, playbook_clear_place, type PlaybookBody, type PlaybookStep } from '@tldrack/schemas/playbooks';

export interface FieldView {
    label: string;
    now: string;
    /** What it was. Null: it is the same, or the step is new. */
    was: string | null;
    loud: string | null;
}
export interface StepView {
    step: PlaybookStep;
    /** Null: the draft leaves it as it is. */
    change: 'added' | 'changed' | 'removed' | null;
    fields: FieldView[];
    /** All that is loud about it. */
    loud: string[];
}
export interface DraftView {
    /** Of the playbook itself. */
    fields: FieldView[];
    loud: string[];
    /** In the draft's order, and then those that it removes. */
    steps: StepView[];
    /** In a word for the bar: `1 added, 2 changed`. */
    counts: string;
}

const LABELS = {
    kind: 'Done by',
    title: 'Title',
    after: 'Runs after',
    position: 'Place on the board',
    directory: 'Directory',
    instruction: 'Instruction',
    skills: 'Skills',
    ask_first: 'ASK FIRST',
    caveats: 'Known caveats',
    usual: 'Usual sub-steps',
    artifact: 'Artifact',
    again: 'Repeats',
    summary: 'Summary',
    learn: 'After a run',
} as const;
type StepField = Exclude<keyof typeof LABELS, 'summary' | 'learn'>;
const STEP_FIELDS = Object.keys(LABELS).slice(0, -2) as StepField[];
const NOTHING = '—';
const LEARN = { ask: 'I CHOOSE', auto: 'UPDATE ITSELF' };

const listed = (lines: readonly string[]): string => lines.join('\n');

function value(step: PlaybookStep, field: StepField, titles: ReadonlyMap<string, string>): string | null {
    if (field === 'kind') return step.kind === 'you' ? 'You' : 'An agent';
    if (field === 'title') return step.title;
    if (field === 'after') return listed(step.after.map((id) => titles.get(id) ?? id));
    if (field === 'position') return `${step.position.x}, ${step.position.y}`;
    if (step.kind === 'you') return null;
    if (field === 'artifact') return step.artifact ?? null;
    if (field === 'again') {
        if (!step.again) return null;
        const { from, rounds } = step.again;
        return `From ${from === step.id ? 'this step' : (titles.get(from) ?? from)}, up to ${rounds} rounds`;
    }
    if (field === 'ask_first') return step.ask_first ? 'On' : 'Off';
    if (field === 'skills') return listed(step.skills.map((skill) => `/${skill}`));
    return field === 'caveats' || field === 'usual' ? listed(step[field]) : step[field];
}

const titles_of = ({ steps }: PlaybookBody) => new Map(steps.map(({ id, title }) => [id, title]));

function step_loud(field: StepField, old: PlaybookStep, step: PlaybookStep, before: ReadonlyMap<string, string>): string | null {
    if (field === 'kind') return step.kind === 'agent' ? 'An agent does this now. It was your step.' : null;
    if (field === 'after') {
        const gone = old.after.filter((id) => !step.after.includes(id)).map((id) => before.get(id) ?? id);
        return gone.length ? `No longer waits for ${gone.join(', ')}.` : null;
    }
    // A step that was the operator's own had none of these to compare with, and its `kind` says so.
    if (step.kind !== 'agent' || old.kind !== 'agent') return null;
    if (field === 'ask_first') return step.ask_first ? null : 'ASK FIRST is taken off.';
    if (field === 'instruction') return 'The instruction is changed.';
    if (field === 'artifact') return step.artifact ? 'Completion requires this file.' : 'The file is no longer required.';
    if (field === 'again') {
        const { again } = step;
        if (!again) return null;
        const more = again.from !== old.again?.from || again.rounds > old.again.rounds;
        return more ? `It can repeat, up to ${again.rounds} rounds.` : null;
    }
    if (field === 'directory') return 'It works in another directory.';
    return field === 'skills' ? 'The skills are changed.' : null;
}

/** `from`: what the draft changes, null for a new playbook. */
export function draft_view(from: PlaybookBody | null, to: PlaybookBody): DraftView {
    const changes = playbook_changes(from, to);
    const changed = new Map(changes.steps.map((one) => [one.step, one]));
    const [before, now] = [from ? titles_of(from) : new Map<string, string>(), titles_of(to)];
    const old_steps = new Map(from?.steps.map((step) => [step.id, step]));

    const steps = to.steps.map((step): StepView => {
        const { change = null, fields: names = [] } = changed.get(step.id) ?? {};
        const old = old_steps.get(step.id);
        const fields = STEP_FIELDS.flatMap((field): FieldView[] => {
            const differs = old !== undefined && names.includes(field);
            const was = differs ? value(old, field, before) : null;
            const is = value(step, field, now);
            // A place says something only when it moved. One that a change of `kind` took away still says what it was.
            if ((field === 'position' && !differs) || (is === null && !was)) return [];
            // `kind` alone gave it this field, and nothing is in it.
            if (was === null && differs && !is) return [];
            const loud = differs ? step_loud(field, old, step, before) : null;
            return [{ label: LABELS[field], now: is || NOTHING, was: differs ? was || NOTHING : null, loud }];
        });
        return { step, change, fields, loud: fields.flatMap(({ loud }) => loud ?? []) };
    });
    for (const { step: id, change } of changes.steps) {
        const step = old_steps.get(id);
        if (change !== 'removed' || !step) continue;
        const fields = STEP_FIELDS.flatMap((field): FieldView[] => {
            const now = field === 'position' ? null : value(step, field, before);
            return now === null ? [] : [{ label: LABELS[field], now: now || NOTHING, was: null, loud: null }];
        });
        steps.push({ step, change, fields, loud: step.kind === 'you' ? ['Your own step is removed.'] : [] });
    }

    const fields: FieldView[] = [];
    for (const field of ['title', 'summary', 'learn'] as const) {
        const said = (body: PlaybookBody): string => (field === 'learn' ? LEARN[body.learn] : body[field] || NOTHING);
        const was = from && changes.fields.includes(field) ? said(from) : null;
        const loud = field === 'learn' && to.learn === 'auto' && from?.learn !== 'auto' ? 'UPDATE ITSELF is switched on.' : null;
        fields.push({ label: LABELS[field], now: said(to), was, loud });
    }
    if (from?.parallel || to.parallel) {
        const mode = (body: PlaybookBody) => (body.parallel ? 'Parallel' : 'One at a time');
        fields.push({
            label: 'Runs',
            now: mode(to),
            was: from && changes.fields.includes('parallel') ? mode(from) : null,
            loud: to.parallel && !from?.parallel ? 'Parallel runs can work in the same directories.' : null,
        });
    }
    const kept = to.steps.filter(({ id }) => old_steps.has(id)).map(({ id }) => id);
    if (from && from.steps.filter(({ id }) => kept.includes(id)).some(({ id }, at) => id !== kept[at])) {
        const order = (body: PlaybookBody): string => body.steps.map(({ title }) => title).join('\n');
        fields.push({ label: 'Order of the steps', now: order(to), was: order(from), loud: null });
    }

    const words = (['added', 'changed', 'removed'] as const).flatMap((kind) => {
        const count = steps.filter(({ change }) => change === kind).length;
        return count ? [`${count} ${kind}`] : [];
    });
    const alone = !words.length && fields.some(({ was }) => was !== null) ? 'No step changed' : 'It changes nothing';
    return { fields, loud: fields.flatMap(({ loud }) => loud ?? []), steps, counts: words.join(', ') || alone };
}

/** A card of a removed step is drawn where it was, or below the others when another step has that place now. */
export function removed_steps(view: DraftView): PlaybookStep[] {
    const there = view.steps.filter(({ change }) => change !== 'removed').map(({ step }) => step.position);
    return view.steps.flatMap(({ step, change }) =>
        change === 'removed' ? [{ ...step, position: playbook_clear_place(step.position, there) }] : []
    );
}
