import {
    PLAYBOOK_POSITION_MAX,
    PLAYBOOK_STEPS_MAX,
    playbook_laid_out,
    playbook_waves,
    type PlaybookBody,
    type PlaybookPosition,
    type PlaybookRunStep,
    type PlaybookStep,
} from '@tldrack/schemas/playbooks';
import { format_age } from '../engine/terminal/rack-board-logic.ts';

export interface Editor {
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

function edit(editor: Editor, body: PlaybookBody, typing?: string): Editor {
    const goes_on = typing !== undefined && typing === editor.typing;
    return { body, previous: goes_on ? editor.previous : editor.body, typing };
}

export function undo(editor: Editor): Editor {
    return editor.previous ? { body: editor.previous } : editor;
}

/** A step's id is for good (`schemas/src/playbooks.ts`), and this page cannot know the ids that went with a deleted step.
 *  So a new one is random, never the next number. */
export function new_step_id(): string {
    return 's' + Array.from(crypto.getRandomValues(new Uint8Array(6)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export function add_step(editor: Editor, directory: string | null, position?: PlaybookPosition): Editor | string {
    const { steps } = editor.body;
    if (steps.length >= PLAYBOOK_STEPS_MAX) return `A playbook can have at most ${PLAYBOOK_STEPS_MAX} steps.`;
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
    return playbook_waves(body.steps) ? edit(editor, body) : 'That line would create a loop. A step cannot run after itself.';
}

/** A slash separates the ends of a line and cannot occur in a step id. */
export function remove(editor: Editor, id: string): Editor {
    const board = to_board(editor.body);
    board.nodes = board.nodes.filter((node) => node.id !== id);
    board.edges = board.edges.filter((edge) => edge.id !== id && edge.source !== id && edge.target !== id);
    return edit(editor, to_body(board));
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
