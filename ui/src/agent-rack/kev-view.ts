/**
 * What the rack's Kev button says (`KevSwitch.vue`), from what its owner holds (`kev-client.ts`). Pure, so it runs under bare
 * `node --test`. The state is always a word beside the colour, and the tooltip carries the reason and the memory.
 */
import type { KevLiveState } from '@tldrack/schemas/laya-review.ts';

import { format_bytes } from '../utils/format-bytes.ts';
import type { KevView } from './kev-client.ts';

export interface KevButton {
    /** The switch is on, whatever Kev is doing with it. */
    on: boolean;
    word: string;
    /** `held`: on, and not answering now. `bad`: it gave up. */
    tone: 'off' | 'on' | 'moving' | 'held' | 'bad';
    title: string;
    /** The differing turns to grade, when there are any. */
    count: { text: string; title: string } | null;
}

const WHAT = 'Kev is a second model that silently votes beside Laya on each agent turn that finishes. Laya keeps every mark.';

type Shown = Exclude<KevLiveState, 'unavailable'>;
/** Each state's word, colour and sentence. The bridge's own `why` follows the sentence when it sends one. */
const STATES: Readonly<Record<Shown, { word: string; tone: KevButton['tone']; says: string }>> = {
    off: { word: 'off', tone: 'off', says: 'It is off.' },
    starting: { word: 'starting', tone: 'moving', says: 'It is loading.' },
    on: { word: 'on', tone: 'on', says: 'It is on.' },
    asleep: { word: 'asleep', tone: 'on', says: 'It is on, and unloaded until the next turn finishes.' },
    paused: { word: 'paused', tone: 'held', says: 'It is on, and paused while a lab job has the GPU.' },
    short_of_memory: { word: 'paused', tone: 'held', says: 'It is on, and there is too little free memory to load it now.' },
    failed: { word: 'failed', tone: 'bad', says: 'It stopped and is not tried again: turn it off and on to try once more.' },
};

function sentence(text: string): string {
    const trimmed = text.trim();
    return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/** Past this the number says no more, and the header has little room. */
const COUNT_MAX = 99;

function count_of(ungraded: number | null): KevButton['count'] {
    if (!ungraded) return null;
    const turns = ungraded === 1 ? '1 turn where Kev and Laya differ waits' : `${ungraded} turns where Kev and Laya differ wait`;
    return { text: ungraded > COUNT_MAX ? `${COUNT_MAX}+` : `${ungraded}`, title: `${turns} for your grade: open them in Laya Review` };
}

/** Null where Kev cannot run: no button. */
export function kev_button({ status, ungraded, pressing }: KevView): KevButton | null {
    if (status.state === 'unavailable') return null;
    const count = count_of(ungraded);
    if (pressing !== null) {
        const says = pressing ? 'Turning it on.' : 'Turning it off: this waits until its memory is free.';
        return { on: pressing, word: pressing ? 'starting' : 'stopping', tone: 'moving', title: `${WHAT} ${says}`, count };
    }
    const { word, tone, says } = STATES[status.state];
    const on = status.state !== 'off';
    const memory = status.memory_bytes ? `It holds ${format_bytes(status.memory_bytes)} of memory.` : '';
    const press = on ? 'Press to turn it off and free its memory.' : 'Press to turn it on.';
    return { on, word, tone, title: [WHAT, says, status.why && sentence(status.why), memory, press].filter(Boolean).join(' '), count };
}
