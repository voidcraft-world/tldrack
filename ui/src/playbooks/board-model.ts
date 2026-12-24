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

export type Progress = Pick<PlaybookRunStep, 'state' | 'needs' | 'line' | 'sub_steps'>;
export interface Book {
    body: PlaybookBody;
    run?: Record<string, Progress>;
}

export interface Editor extends Book {
    previous?: PlaybookBody;
    issued: Set<string>;
}

export function open_book(book: Book): Editor {
    return { ...book, issued: new Set(book.body.steps.map(({ id }) => id)) };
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

function edit(editor: Editor, body: PlaybookBody): Editor {
    return { ...editor, previous: editor.body, body };
}

export function undo(editor: Editor): Editor {
    return editor.previous ? { ...editor, body: editor.previous, previous: undefined } : editor;
}

export function add_step(editor: Editor, directory: string | null, position?: PlaybookPosition): Editor | string {
    const { steps } = editor.body;
    if (steps.length >= PLAYBOOK_STEPS_MAX) return `A playbook can have at most ${PLAYBOOK_STEPS_MAX} steps.`;
    // A deleted or undone step still owns its id and any history that goes with it.
    const issued = new Set(editor.issued);
    let number = issued.size + 1;
    while (issued.has('S' + number)) number++;
    const id = 'S' + number;
    issued.add(id);
    const base = { id, after: [], position: position && place(position) };
    const added =
        directory === null
            ? { ...base, kind: 'you' as const, title: 'Your step ' + number }
            : {
                  ...base,
                  kind: 'agent' as const,
                  title: 'New step ' + number,
                  directory,
                  instruction: '',
                  skills: [],
                  ask_first: false,
                  usual: [],
                  caveats: [],
              };
    const body = { ...editor.body, steps: playbook_laid_out([...steps, added]) };
    return { ...edit(editor, body), issued };
}

export function change_step(editor: Editor, step: PlaybookStep): Editor {
    const steps = editor.body.steps.map((old) => (old.id === step.id ? { ...step, position: place(step.position) } : old));
    return edit(editor, { ...editor.body, steps });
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
