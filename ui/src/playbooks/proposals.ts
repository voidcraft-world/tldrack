/**
 * The drafts of a change to the playbook on the board, as that board draws them: its new steps as GHOSTS, beside the steps that
 * are there and joined to them, until the operator approves or dismisses the draft.
 *
 * ON THE PLAYBOOK'S OWN BOARD a ghost is a step the draft adds, and a card says when a draft changes or removes it. ON AN OPEN
 * RUN it is a step that would join that run, under the id it would have there: owned by `playbook_joined` in
 * `schemas/src/playbooks.ts` — see the note there. A draft with no such step can still be approved for later runs.
 *
 * A DRAFT THAT CAN NO LONGER BE APPROVED, because its playbook has moved on, has a line and no ghost: a ghost is something to
 * say yes to. So does one on the board of a run that is over.
 *
 * Every text here is an agent's: it is drawn as text. Free of the DOM.
 */
import {
    playbook_clear_place,
    playbook_joined,
    playbook_loops,
    type PlaybookBody,
    type PlaybookJoined,
    type PlaybookStep,
} from '@tldrack/schemas/playbooks';
import { loop_arrows, loop_readout, type LoopReadout } from './board-model.ts';
import { draft_view, type DraftView } from './draft-view.ts';
import type { Book, BookDraft } from './playbooks-client.ts';

export interface Ghost {
    /** Of its card on the board. No step has such an id. */
    id: string;
    /** As it would be, where there is room for its card. */
    step: PlaybookStep;
    /** Its id in the draft. */
    of: string;
    /** It repeats itself. */
    loop?: LoopReadout;
}
export interface Proposal {
    key: string;
    draft: BookDraft;
    view: DraftView;
    acting: Book['acting'];
    problem: string | null;
    /** A run is open: approving is for that run, for later ones, or for both. */
    running: boolean;
    /** What it does to that run. Null: it can add nothing to it. */
    joined: PlaybookJoined | null;
    ghosts: Ghost[];
    /** From a ghost, to one, or between two. */
    edges: { id: string; source: string; target: string }[];
    /** The arrow of each loop that starts or ends at a ghost, with every card of it. */
    loops: { id: string; source: string; target: string; cards: string[]; readout: LoopReadout }[];
    /** How many things it says to check. */
    loud: number;
}

function drawn(key: string, to: PlaybookBody, fresh: readonly { id: string; of: string }[], there: PlaybookStep['position'][]) {
    const card_id = (id: string) => `ghost/${key}/${id}`;
    const card = new Map(fresh.map(({ id }) => [id, card_id(id)]));
    const ghosts = fresh.flatMap(({ id, of }): Ghost[] => {
        const step = to.steps.find((one) => one.id === id);
        const own = playbook_loops(to.steps).find((loop) => loop.step === id && loop.from === id);
        const placed = step && { ...step, position: playbook_clear_place(step.position, there) };
        return placed ? [{ id: card_id(id), step: placed, of, ...(own && { loop: loop_readout(own) }) }] : [];
    });
    const loops = loop_arrows(to.steps).flatMap(({ source, target, loop }) => {
        if (!card.has(source) && !card.has(target)) return [];
        const drawn_at = (id: string) => card.get(id) ?? id;
        const ends = { source: drawn_at(source), target: drawn_at(target) };
        return [{ id: `ghost/${key}/again/${source}`, ...ends, cards: loop.steps.map(drawn_at), readout: loop_readout(loop) }];
    });
    const edges = to.steps.flatMap(({ id, after }) =>
        after.flatMap((source) => {
            if (!card.has(id) && !card.has(source)) return [];
            const ends = { source: card.get(source) ?? source, target: card.get(id) ?? id };
            return [{ id: `ghost/${key}/${source}/${id}`, ...ends }];
        })
    );
    return { ghosts, edges, loops };
}

/** The drafts of a change to `book` that were read, the oldest first. */
export function proposals(book: Book, drafts: readonly Book[]): Proposal[] {
    if (book.id === null || book.historical) return [];
    const { run } = book;
    const running = run?.state === 'open';
    const body = run?.body ?? book.editor?.body;
    const there = body?.steps.map(({ position }) => position) ?? [];
    const states = new Map(run?.steps.map(({ step, state }) => [step, state]));
    return drafts
        .filter(({ draft }) => draft?.playbook === book.id && !draft.gone)
        .reverse()
        .flatMap(({ key, draft, editor, acting, problem }): Proposal[] => {
            if (!draft?.base || !editor) return [];
            const view = draft_view(draft.base, editor.body);
            const loud = view.loud.length + view.steps.flatMap((step) => step.loud).length;
            const added = view.steps.filter(({ change }) => change === 'added').map(({ step }) => step.id);
            const open = draft.moved_to === null;
            const joined = open && running && run ? playbook_joined(run, states, draft.base, editor.body) : null;
            const news = new Set(joined?.added);
            const fresh = added.map((of) => ({ id: joined?.ids.get(of) ?? of, of })).filter(({ id }) => !joined || news.has(id));
            const shown = joined ? joined.body : open && !run ? editor.body : null;
            const board = shown ? drawn(key, shown, fresh, there) : { ghosts: [], edges: [], loops: [] };
            return [{ key, draft, view, acting, problem, running, joined, loud, ...board }];
        });
}

/** By step, what the drafts do to one that is there. */
export function touched(list: readonly Proposal[]): Map<string, 'changed' | 'removed'> {
    const open = list.filter(({ draft }) => draft.moved_to === null).flatMap(({ view }) => view.steps);
    return new Map(open.flatMap(({ step, change }) => (change === 'changed' || change === 'removed' ? [[step.id, change] as const] : [])));
}
