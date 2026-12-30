import {
    PLAYBOOK_NEEDS_OPERATOR,
    playbook_next_state,
    type PlaybookRunStep,
    type PlaybookStep,
    type PlaybookWriter,
} from '@tldrack/schemas/playbooks';

export type StepPress = 'done' | 'skip' | 'retry' | 'close';
export const ARM_MS = 4000;
/** What a session that DESCRIBE IT or ASK started does now, by the `state` of its line. */
export const WRITER_WORDS = { asks: 'waits for your answers', writing: 'is writing', idle: 'has no draft yet' } as const;
export const DELETE_WARNING = 'Its versions, runs and drafts go with it, for good.';

export function needs_operator({ needs }: Pick<PlaybookRunStep, 'needs'>): boolean {
    return PLAYBOOK_NEEDS_OPERATOR.some((need) => need === needs);
}

/** Follow the run's order even when the selected step just stopped needing the operator. */
export function attention(steps: PlaybookRunStep[], picked?: string) {
    const start = steps.findIndex(({ step }) => step === picked) + 1;
    const waiting = [...steps.slice(start), ...steps.slice(0, start)].filter(needs_operator);
    return { count: waiting.length, next: waiting[0]?.step };
}

export function controls({ state, needs, session }: PlaybookRunStep, work?: PlaybookStep): StepPress[] {
    const buttons: StepPress[] = [];
    if (playbook_next_state(state, 'done') && !(work?.kind === 'agent' && work.artifact)) buttons.push('done');
    if (playbook_next_state(state, 'skip')) buttons.push('skip');
    if (needs === 'gone' || needs === 'stopped') buttons.push('retry');
    if (needs === 'stopped' && session?.name) buttons.push('close');
    return buttons;
}

/** Leave the cards where they were placed. Show the newest small nodes that fit above the card below.
 * The panel always has the whole list. */
export function room_below(work: PlaybookStep, steps: PlaybookStep[]): number {
    const { position } = work;
    let room = Infinity;
    for (const {
        position: { x, y },
    } of steps) {
        if (y > position.y && Math.abs(x - position.x) < 240) room = Math.min(room, y - position.y);
    }
    if (work.kind === 'agent' && work.artifact) room -= 32;
    // The round it is in has a line of its own on the card.
    if (work.kind === 'agent' && work.again) room -= 32;
    return Math.max(0, Math.min(4, Math.floor((room - 120) / 32)));
}

/** What a chat waits for, in the strip over its terminal: an answer there, or a decision on the board. */
export function chat_waits(state: PlaybookWriter['state'], proposals: number): string {
    const said = [
        ...(state === 'asks' ? ['Your turn: it waits for an answer in the terminal.'] : []),
        ...(state === 'writing' ? ['It is working.'] : []),
        ...(proposals ? [proposals === 1 ? '1 proposal waits on the board.' : `${proposals} proposals wait on the board.`] : []),
    ];
    return state === 'asks' || proposals ? said.join(' ') : [...said, 'Nothing waits for you.'].join(' ');
}

/** The session of a step that is done is closed once it is idle: owned by `bridge/tldrack/playbooks/engine.py` — see the note there. */
export function session_closed({ state, session }: PlaybookRunStep): boolean {
    return state === 'done' && session !== null && session.name === null;
}
