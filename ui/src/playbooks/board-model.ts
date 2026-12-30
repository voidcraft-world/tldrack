import {
    PLAYBOOK_POSITION_MAX,
    PLAYBOOK_TITLE_MAX,
    PLAYBOOK_ROW,
    PLAYBOOK_COLUMN,
    playbook_written_schema,
    PLAYBOOK_STEPS_MAX,
    playbook_laid_out,
    playbook_loops,
    playbook_waves,
    type PlaybookAgain,
    type PlaybookBody,
    type PlaybookLoop,
    type PlaybookPosition,
    type PlaybookRoundStep,
    type PlaybookRun,
    type PlaybookRunLoop,
    type PlaybookRunStep,
    type PlaybookStep,
} from '@tldrack/schemas/playbooks';
import { format_age } from '../engine/terminal/rack-board-logic.ts';

// The desk serializes its state to compare polls. Keep history out of that comparison.
const history = Symbol('history');

export interface Editor {
    [history]?: { earlier: PlaybookBody[]; later: PlaybookBody[] };
    body: PlaybookBody;
    /** What Undo brings back. */
    previous?: PlaybookBody;
    /** The one text being typed. Its keystrokes are one change, so Undo takes all of it back. */
    typing?: string;
}

export function open_book(body: PlaybookBody): Editor {
    return { body };
}

export function to_board({ steps, ...header }: PlaybookBody) {
    return {
        header,
        nodes: steps.map((step) => ({ id: step.id, type: 'step', position: { ...step.position }, data: step })),
        edges: steps.flatMap(({ id: target, after }) => after.map((source) => ({ id: source + '/' + target, source, target }))),
    };
}

export const STEP_WIDTH = 240;
export const MAX_STEP_WIDTH = 960;

export function step_width(value: number) {
    return Number.isFinite(value) ? Math.max(STEP_WIDTH, Math.min(MAX_STEP_WIDTH, Math.round(value))) : STEP_WIDTH;
}

/** Stretch each occupied horizontal interval once, even when several rows share it.
 * The inverse keeps drops and drag deltas in the saved board's coordinates. */
export function board_axis(steps: PlaybookStep[], widths: ReadonlyMap<string, number>) {
    const wide = steps.flatMap(({ id, position: { x } }) => {
        const width = widths.get(id) ?? STEP_WIDTH;
        return width > STEP_WIDTH ? [{ x, width }] : [];
    });
    const stops = [...new Set(wide.flatMap(({ x }) => [x, x + STEP_WIDTH]))].sort((a, b) => a - b);
    const spans = stops.slice(1).map((end, i) => {
        const start = stops[i];
        const covering = wide.filter(({ x }) => x <= start && x + STEP_WIDTH >= end);
        const scale = Math.max(STEP_WIDTH, ...covering.map(({ width }) => width)) / STEP_WIDTH;
        return { start, length: end - start, scale };
    });
    function convert(x: number, reverse: boolean) {
        let extra = 0;
        for (const { start, length, scale } of spans) {
            const into = reverse ? (x - start - extra) / scale : x - start;
            extra += Math.max(0, Math.min(length, into)) * (scale - 1);
        }
        return reverse ? x - extra : x + extra;
    }
    return { display: (x: number) => convert(x, false), saved: (x: number) => convert(x, true) };
}

type Board = ReturnType<typeof to_board>;

function coordinate(value: number) {
    return Math.max(-PLAYBOOK_POSITION_MAX, Math.min(PLAYBOOK_POSITION_MAX, Math.round(value)));
}

function place({ x, y }: PlaybookPosition) {
    return { x: coordinate(x), y: coordinate(y) };
}

/** Only positions and lines come back from Vue Flow. Keep the wire's order, even between steps in the same wave. */
export function to_body({ header, nodes, edges }: Board): PlaybookBody {
    return {
        ...header,
        steps: nodes.map(({ id, position, data }) => ({
            ...data,
            position: place(position),
            after: edges.filter((edge) => edge.target === id).map(({ source }) => source),
        })),
    };
}

function edit(editor: Editor, body: PlaybookBody, typing?: string, later: PlaybookBody[] = []): Editor {
    if (typing !== undefined && typing === editor.typing) return { ...editor, body };
    const earlier = editor[history]?.earlier ?? [];
    return {
        body,
        typing,
        previous: editor.body,
        [history]: { earlier: editor.previous ? [...earlier, editor.previous] : earlier, later },
    };
}

export function undo(editor: Editor): Editor {
    if (!editor.previous) return editor;
    const { earlier = [], later = [] } = editor[history] ?? {};
    return {
        body: editor.previous,
        previous: earlier.at(-1),
        [history]: { earlier: earlier.slice(0, -1), later: [...later, editor.body] },
    };
}

export function can_redo(editor: Editor) {
    return !!editor[history]?.later.length;
}

export function redo(editor: Editor): Editor {
    const later = editor[history]?.later;
    if (!later?.length) return editor;
    return edit(editor, later[later.length - 1], undefined, later.slice(0, -1));
}

/** A step's id is for good (`schemas/src/playbooks.ts`), and this page cannot know the ids that went with a deleted step.
 *  So a new one is random, never the next number. */
export function new_step_id(): string {
    return 's' + Array.from(crypto.getRandomValues(new Uint8Array(6)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

const full = `A playbook can have at most ${PLAYBOOK_STEPS_MAX} steps.`;

function copy_title(title: string, taken: Set<string>) {
    for (let n = 1; ; n++) {
        const suffix = n === 1 ? ' (copy)' : ` (copy ${n})`;
        const name =
            [...title]
                .slice(0, PLAYBOOK_TITLE_MAX - suffix.length)
                .join('')
                .trimEnd() + suffix;
        if (!taken.has(name)) {
            taken.add(name);
            return name;
        }
    }
}

/** The step with this loop, or with none. The field is absent on a step that ends no loop, never undefined. */
function with_again(step: PlaybookStep, again?: PlaybookAgain): PlaybookStep {
    if (step.kind !== 'agent') return step;
    const { again: _again, ...work } = step;
    return again ? { ...work, again } : work;
}

/** A selection carries only the lines between its own steps, even when pasted in a different playbook. A loop comes along when
 *  those lines still lead from its first step to its last. */
function copies(steps: PlaybookStep[], taken?: Set<string>) {
    const ids = new Map(steps.map(({ id }) => [id, new_step_id()]));
    const whole = new Map(playbook_loops(steps).flatMap((loop) => (loop.steps.length ? [[loop.step, loop] as const] : [])));
    return steps.map((step) => {
        const loop = whole.get(step.id);
        const from = loop && ids.get(loop.from);
        return {
            ...with_again(step, loop && from ? { from, rounds: loop.rounds } : undefined),
            id: ids.get(step.id) ?? step.id,
            title: taken ? copy_title(step.title, taken) : step.title,
            after: step.after.flatMap((id) => ids.get(id) ?? []),
        };
    });
}

type Issue = { path: PropertyKey[]; message: string };
const LOOP_FIELDS: Partial<Record<PropertyKey, string>> = { again: 'Repeat from', after: 'Runs after' };

/** What the contract says of a step's place in the order, with the step and the control it is about. */
function in_words({ path: [, at, field], message }: Issue, { steps }: PlaybookBody): string {
    const step = typeof at === 'number' ? steps[at] : undefined;
    const label = field === undefined ? undefined : LOOP_FIELDS[field];
    return step && label ? `Not applied. ${label}, in “${step.title}”: ${message}.` : message;
}

/** The loop rule that a body breaks, in the contract's words. Null: it breaks none. */
function loop_problem(body: PlaybookBody): string | null {
    const checked = playbook_written_schema.safeParse(body);
    const broken = checked.error?.issues.find(({ path: [, , field] }) => field === 'again' || field === 'after');
    return broken ? in_words(broken, body) : null;
}

/** An edit that can break a loop: it is refused in words, and never repaired in silence. */
function edit_order(editor: Editor, body: PlaybookBody): Editor | string {
    return loop_problem(body) ?? edit(editor, body);
}

export function duplicate(body: PlaybookBody, titles: string[]): Editor {
    return open_book({ ...body, title: copy_title(body.title, new Set(titles)), steps: copies(body.steps) });
}

export function insert(editor: Editor, steps: PlaybookStep[], title = editor.body.title): Editor | string {
    const body = { ...editor.body, title, steps };
    const checked = playbook_written_schema.safeParse(body);
    return checked.success ? edit(editor, body) : in_words(checked.error.issues[0], body);
}

/** Run the same work alongside the original. A later step waiting for it must now wait for both. */
export function for_directory(editor: Editor, id: string, directory: string): Editor | string {
    const { steps } = editor.body;
    const step = steps.find((item) => item.id === id);
    if (step?.kind !== 'agent') return 'Choose an agent step to copy.';
    if (steps.length >= PLAYBOOK_STEPS_MAX) return full;
    const copy = new_step_id();
    const added = {
        ...step,
        // One that repeats only itself does so in its copy too.
        ...(step.again?.from === id && { again: { ...step.again, from: copy } }),
        id: copy,
        title: copy_title(step.title, new Set(steps.map((item) => item.title))),
        directory,
        position: undefined,
    };
    const linked = steps.map((item) => (item.after.includes(id) ? { ...item, after: [...item.after, added.id] } : item));
    return insert(editor, playbook_laid_out([...linked, added]));
}

export function paste(editor: Editor, selection: PlaybookStep[]): Editor | string {
    const { steps } = editor.body;
    if (steps.length + selection.length > PLAYBOOK_STEPS_MAX) return full;
    const added = copies(selection, new Set(steps.map((item) => item.title)));
    const below = Math.max(...steps.map((item) => item.position.y)) + PLAYBOOK_ROW;
    const shift = Math.max(0, below - Math.min(...added.map((item) => item.position.y)));
    return insert(
        editor,
        playbook_laid_out([
            ...steps,
            ...added.map((step) => {
                const { x, y } = step.position;
                return { ...step, position: y + shift <= PLAYBOOK_POSITION_MAX ? { x, y: y + shift } : undefined };
            }),
        ])
    );
}

function wave_columns(steps: PlaybookStep[]) {
    const waves = playbook_waves(steps);
    if (!waves?.size) return [];
    return Array.from({ length: Math.max(...waves.values()) }, (_, i) => steps.filter(({ id }) => waves.get(id) === i + 1));
}

/** Try every row length (at most 40 waves) and keep the one needing the least zoom-out.
 * Alternate direction so each turn connects neighbours instead of crossing the entire board. */
export function wrap_board(
    steps: PlaybookStep[],
    widths: ReadonlyMap<string, number>,
    heights: ReadonlyMap<string, number>,
    viewport: { width: number; height: number }
) {
    const across = 56;
    const down = 36;
    const height = (step: PlaybookStep) => heights.get(step.id) ?? 84;
    const waves = wave_columns(steps);
    const columns = (waves.length === 1 ? steps.map((step) => [step]) : waves).map((items) => ({
        items,
        width: Math.max(...items.map(({ id }) => widths.get(id) ?? STEP_WIDTH)),
        height: items.reduce((sum, item) => sum + height(item) + down, -down),
    }));
    const places = new Map<string, { position: PlaybookPosition; reverse: boolean }>();
    let best = Infinity;
    for (let count = 1; count <= columns.length; count++) {
        const rows = [];
        let width = 0;
        let top = 0;
        for (let i = 0; i < columns.length; i += count) {
            const row = columns.slice(i, i + count);
            const tallest = Math.max(...row.map((column) => column.height));
            width = Math.max(
                width,
                row.reduce((sum, column) => sum + column.width + across, -across)
            );
            rows.push({ row, top, tallest });
            top += tallest + down;
        }
        const score = Math.max(width / viewport.width, (top - down) / viewport.height);
        if (score >= best) continue;
        best = score;
        rows.forEach(({ row, top, tallest }, index) => {
            const reverse = index % 2 === 1;
            let x = reverse ? width : 0;
            for (const column of row) {
                let y = top + (tallest - column.height) / 2;
                for (const step of column.items) {
                    const left = reverse ? x - (widths.get(step.id) ?? STEP_WIDTH) : x;
                    places.set(step.id, { position: { x: left, y }, reverse });
                    y += height(step) + down;
                }
                x += (reverse ? -1 : 1) * (column.width + across);
            }
        });
    }
    return places;
}

/** Keep a wave together. Wrap long chains where the resulting rows best fit the visible board.
 * The extra gap leaves a lane for the return arrows between groups of columns. */
export function tidy(editor: Editor, aspect = 1.5) {
    const original = editor.body.steps;
    const columns = wave_columns(original);
    if (!columns.length) return editor;
    const height = (group: PlaybookStep[][]) => Math.max(...group.map((column) => column.length));
    const gap = PLAYBOOK_ROW / 2;
    const row = PLAYBOOK_ROW + (original.some((step) => step.kind === 'agent' && step.artifact) ? 64 : 0);
    let width = columns.length;
    let best = Infinity;
    for (let count = width; count >= 2 && columns.length > 3; count--) {
        let total = -gap;
        for (let i = 0; i < columns.length; i += count) total += height(columns.slice(i, i + count)) * row + gap;
        const size = Math.max((count * PLAYBOOK_COLUMN) / aspect, total);
        if (size < best) {
            best = size;
            width = count;
        }
    }
    const positions = new Map<string, PlaybookPosition>();
    let top = 0;
    for (let i = 0; i < columns.length; i += width) {
        const group = columns.slice(i, i + width);
        const rows = height(group);
        group.forEach((column, x) => {
            const offset = columns.length > 3 ? (rows - column.length) / 2 : 0;
            column.forEach(({ id }, y) => positions.set(id, { x: x * PLAYBOOK_COLUMN, y: top + (y + offset) * row }));
        });
        top += rows * row + gap;
    }
    const steps = original.map((step) => ({ ...step, position: positions.get(step.id) ?? step.position }));
    const moved = steps.some(({ position }, at) => {
        const old = editor.body.steps[at].position;
        return old.x !== position.x || old.y !== position.y;
    });
    return moved ? edit(editor, { ...editor.body, steps }) : editor;
}

export function move_steps(editor: Editor, ids: string[], delta: PlaybookPosition): Editor {
    const moving = editor.body.steps.filter((step) => ids.includes(step.id));
    // Clamp the translation once for the whole group to preserve distances at the edge.
    function shift(axis: 'x' | 'y') {
        const positions = moving.map((step) => step.position[axis]);
        return Math.max(
            -PLAYBOOK_POSITION_MAX - Math.min(...positions),
            Math.min(PLAYBOOK_POSITION_MAX - Math.max(...positions), Math.round(delta[axis]))
        );
    }
    const dx = shift('x');
    const dy = shift('y');
    if (!dx && !dy) return editor;
    const steps = editor.body.steps.map((step) =>
        moving.includes(step) ? { ...step, position: { x: step.position.x + dx, y: step.position.y + dy } } : step
    );
    return edit(editor, { ...editor.body, steps });
}

export function add_step(editor: Editor, directory: string | null, position?: PlaybookPosition): Editor | string {
    const { steps } = editor.body;
    if (steps.length >= PLAYBOOK_STEPS_MAX) return full;
    const taken = new Set(steps.map(({ title }) => title));
    const words = directory === null ? 'Your step ' : 'New step ';
    let number = steps.length + 1;
    while (taken.has(words + number)) number++;
    const id = new_step_id();
    const base = { id, after: [], position: position && place(position) };
    const added =
        directory === null
            ? { ...base, kind: 'you' as const, title: words + number }
            : {
                  ...base,
                  kind: 'agent' as const,
                  title: words + number,
                  directory,
                  instruction: '',
                  skills: [],
                  ask_first: false,
                  usual: [],
                  caveats: [],
              };
    return edit(editor, { ...editor.body, steps: playbook_laid_out([...steps, added]) });
}

/** `typing` names the field of a keystroke. */
export function change_step(editor: Editor, step: PlaybookStep, typing?: string): Editor {
    const steps = editor.body.steps.map((old) => (old.id === step.id ? { ...step, position: place(step.position) } : old));
    return edit(editor, { ...editor.body, steps }, typing && step.id + '/' + typing);
}

export function parallel_runs(editor: Editor, parallel: boolean): Editor {
    return edit(editor, { ...editor.body, parallel });
}

export function after_run(editor: Editor, learn: PlaybookBody['learn']): Editor {
    return edit(editor, { ...editor.body, learn });
}

export function rename(editor: Editor, title: string): Editor {
    return edit(editor, { ...editor.body, title }, 'title');
}

export function connect(editor: Editor, source: string, target: string): Editor | string {
    const board = to_board(editor.body);
    const id = source + '/' + target;
    if (![source, target].every((key) => board.nodes.some((node) => node.id === key))) return 'Choose two steps on this board.';
    if (board.edges.some((edge) => edge.id === id)) return 'These steps are already connected.';
    board.edges.push({ id, source, target });
    const body = to_body(board);
    return playbook_waves(body.steps)
        ? edit_order(editor, body)
        : 'That line would create a loop. To repeat steps, select the last one and use REPEAT FROM.';
}

/** A slash separates the ends of a line, a colon marks a loop's arrow (`loop_id`), and neither can occur in a step id. */
export function remove(editor: Editor, id: string | string[]): Editor | string {
    const board = to_board(editor.body);
    const ids = new Set(Array.isArray(id) ? id : [id]);
    board.nodes = board.nodes
        .filter((node) => !ids.has(node.id))
        .map((node) => (ids.has(loop_id(node.id)) ? { ...node, data: with_again(node.data) } : node));
    board.edges = board.edges.filter((edge) => !ids.has(edge.id) && !ids.has(edge.source) && !ids.has(edge.target));
    return edit_order(editor, to_body(board));
}

/** The rounds of a new loop, until the operator picks another number. */
export const ROUNDS_AT_FIRST = 4;

/** The arrow of the loop that a step ends, as the board selects it. */
export const loop_id = (step: string) => 'again:' + step;

/** End a loop at a step, change it, or take it off (`again` left out). */
export function repeat_from(editor: Editor, id: string, again?: PlaybookAgain): Editor | string {
    const { steps } = editor.body;
    if (steps.find((step) => step.id === id)?.kind !== 'agent') return 'Only an agent step can repeat steps.';
    return edit_order(editor, { ...editor.body, steps: steps.map((step) => (step.id === id ? with_again(step, again) : step)) });
}

/** The steps that REPEAT FROM offers for one: itself and those that come before it, without the ones that break a rule. */
export function repeat_choices(body: PlaybookBody, id: string): PlaybookStep[] {
    return body.steps.filter(({ id: from }) => {
        const again = { from, rounds: ROUNDS_AT_FIRST };
        const steps = body.steps.map((step) => (step.id === id ? with_again(step, again) : step));
        const loop = playbook_loops(steps).find(({ step }) => step === id);
        return !!loop?.steps.length && loop_problem({ ...body, steps }) === null;
    });
}

/** The loops that are drawn as an arrow. One of a single step has only the mark on its card. */
export function loop_arrows(steps: PlaybookStep[]) {
    return playbook_loops(steps)
        .filter(({ step, from, steps: members }) => members.length && from !== step)
        .map((loop) => ({ id: loop_id(loop.step), source: loop.step, target: loop.from, loop }));
}

export interface Box {
    x: number;
    y: number;
    width: number;
    height: number;
}
/** How far under the lowest card of a loop its arrow runs. Its mark there still fits between two rows of a wrapped board. */
export const LOOP_DEPTH = 24;
/** How far beside the cards it goes up, past the turns of the lines forward. */
export const LOOP_ASIDE = 48;

/** A way along these corners, each of them rounded. */
function rounded(corners: PlaybookPosition[]): string {
    const [start, ...rest] = corners;
    const last = rest.pop();
    if (!start || !last) return '';
    let at = start;
    const turns = rest.map((corner, n) => {
        const next = rest[n + 1] ?? last;
        const [before, after] = [Math.hypot(corner.x - at.x, corner.y - at.y), Math.hypot(next.x - corner.x, next.y - corner.y)];
        const round = Math.min(14, before / 2, after / 2);
        const toward = (to: PlaybookPosition, length: number) =>
            length
                ? `${corner.x + ((to.x - corner.x) * round) / length},${corner.y + ((to.y - corner.y) * round) / length}`
                : `${corner.x},${corner.y}`;
        const turn = `L${toward(at, before)} Q${corner.x},${corner.y} ${toward(next, after)}`;
        at = corner;
        return turn;
    });
    return [`M${start.x},${start.y}`, ...turns, `L${last.x},${last.y}`].join(' ');
}

/** Down from the last step, back under every card of the loop, and up to the first one. Where another card of it stands under the
 *  first, the arrow goes up beside them all instead of behind that card. The dots are for the lines forward. */
export function loop_curve(last: Box, first: Box, cards: Box[]) {
    const all = [last, first, ...cards];
    const bottom = ({ y, height }: Box) => y + height;
    const [start, end] = [last.x + last.width * 0.6, first.x + first.width * 0.4];
    const lane = Math.max(...all.map(bottom)) + LOOP_DEPTH;
    const under = bottom(first);
    const covered = all.some(({ x, y, width }) => y >= under && x <= end && x + width >= end);
    const [left, right] = [Math.min(...all.map(({ x }) => x)), Math.max(...all.map(({ x, width }) => x + width))];
    const side = end - left <= right - end ? left - LOOP_ASIDE : right + LOOP_ASIDE;
    const turn = covered ? side : end;
    const back = covered ? [side, end].map((x) => ({ x, y: under + 18 })) : [];
    return {
        path: rounded([{ x: start, y: bottom(last) }, { x: start, y: lane }, { x: turn, y: lane }, ...back, { x: end, y: under + 8 }]),
        label: { x: (start + turn) / 2, y: lane },
        tip: { x: end, y: under + 1 },
    };
}

/** `planned`: no round of it has begun. The others are the round it is in, and how it ended. */
export interface LoopReadout {
    text: string;
    tone: 'planned' | 'live' | 'green' | 'spent' | 'stopped';
}

/** What a loop says of itself on the board: the most rounds it may take, and in a run which one it is in or how it ended. */
export function loop_readout(loop: PlaybookLoop, run?: Pick<PlaybookRun, 'steps' | 'loops'> | null): LoopReadout {
    const now = run?.loops?.find(({ step }) => step === loop.step);
    const begun = now && (now.round > 1 || run?.steps.some(({ step, state }) => loop.steps.includes(step) && state !== 'waiting'));
    if (!begun) return { text: `up to ${loop.rounds}×`, tone: 'planned' };
    if (now.ended === 'spent') return { text: `${now.rounds} rounds, not green`, tone: 'spent' };
    const round = `ROUND ${now.round} / ${now.rounds}`;
    if (now.ended === null) return { text: round, tone: 'live' };
    return { text: `${now.ended.toUpperCase()} · ${round}`, tone: now.ended };
}

/** One step in each round of its loop, the newest first: this round's from the run, those before it from `past`. */
export function step_rounds({ round, past }: PlaybookRunLoop, now: PlaybookRunStep) {
    const before = past.flatMap(({ round: n, steps }) =>
        steps.flatMap((stood) => (stood.step === now.step ? [{ round: n, now: false, stood }] : []))
    );
    const current: { round: number; now: boolean; stood: PlaybookRunStep | PlaybookRoundStep } = { round, now: true, stood: now };
    return [current, ...before.reverse()];
}

/** The loop that a step of a run is in, with how it stands. */
export function loop_of(step: string, run: PlaybookRun): PlaybookRunLoop | undefined {
    const of_step = playbook_loops(run.body.steps).find(({ steps }) => steps.includes(step));
    return run.loops?.find((loop) => loop.step === of_step?.step);
}

/** A loop in a sentence: which steps it repeats, and the most rounds it may take. */
export function loop_text({ step, from, rounds }: PlaybookLoop, steps: readonly Pick<PlaybookStep, 'id' | 'title'>[]): string {
    const title = (id: string) => `“${steps.find((one) => one.id === id)?.title ?? id}”`;
    return `${from === step ? title(step) : `${title(from)} to ${title(step)}`} can repeat, up to ${rounds} rounds.`;
}

/** What a step of a run waits for, in words. A question and a hold have their own line, but a question can come without one. */
export function needs_text({ needs, line }: Pick<PlaybookRunStep, 'needs' | 'line'>): string | null {
    if (line !== null) return line;
    if (needs === 'asks') return 'It waits for your answer in its session.';
    if (needs === 'stopped') return 'Its turn ended, and it did not say that it is done.';
    if (needs === 'gone') return 'Its session is gone.';
    return needs === 'you' ? 'Your turn.' : null;
}

/** How long a step or a run has been going, or how long it took. Null before it started. `now` is in seconds. */
export function going_for({ started_at, ended_at }: Pick<PlaybookRunStep, 'started_at' | 'ended_at'>, now: number): string | null {
    return started_at === null ? null : format_age(Math.max(0, (ended_at ?? now) - started_at));
}
