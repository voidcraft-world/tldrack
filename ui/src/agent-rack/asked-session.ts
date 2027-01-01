/**
 * The session that the rack's address asks for (`rack-focus.ts` owns the address), from the moment it is read until the rack shows
 * a session.
 *
 * NOTHING ELSE IS OPENED IN ITS PLACE. Until 2027-01-01 a link to a session that had ended opened whichever one the rack would have
 * shown anyway, and its reader took another worker's terminal for the one they asked for. So while this holds a session, the rack
 * (`rack-http-transport.ts`) adopts no other, and the page says in the terminal's place what is known of it (`AskedSession.vue`). A press
 * on any row, or anything else the operator opens, ends it.
 *
 * ENDED IS SAID AFTER TWO LISTS WITHOUT IT, the second asked for at once. A bridge that does not answer has no list, so it says nothing.
 * One that does can miss every session for a moment: one failed `tmux ls` reads as an empty rack (`rack-ingestor.ts` § absences).
 *
 * A NAME CAN BE ANOTHER SESSION'S BY NOW. With a lineage in the address, only the session of that lineage is the one, under whatever
 * name it has. With a name alone nothing tells the two apart, so the first session found under it is taken for it. But once the page has
 * said that it is not running, one that then starts under that name is offered (`later`), never opened by itself.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { AskedAddress } from './rack-focus.ts';

/** `looking`: no list has settled it. `starting`: its row is there and tmux has no such session yet. `ended`: nothing has its name.
 *  `later`: something has, and it is another session, or can be. */
export interface AskedView {
    session: string;
    state: 'looking' | 'starting' | 'ended' | 'later';
}

interface Row {
    session: string;
    lineage?: { id: string };
}

export interface AskedLists {
    /** The sessions that run, and that nothing is about to close. */
    running: readonly Row[];
    /** The rows drawn for sessions that are still being made. */
    starting: readonly string[];
}

const LISTS_WITHOUT_IT = 2;

export interface AskedSession {
    ask: (asked: AskedAddress) => void;
    /** The bridge's list. Returns the name to open when the session is in it. */
    observe: (lists: AskedLists) => string | null;
    /** One list was without it: read it again, and do not wait for the next poll. */
    unsettled: () => boolean;
    drop: () => void;
    view: () => AskedView | undefined;
}

export function create_asked_session(): AskedSession {
    let asked: AskedAddress | null = null;
    let state: AskedView['state'] = 'looking';
    let missed = 0;

    return {
        ask: (next) => {
            asked = next;
            state = 'looking';
            missed = 0;
        },
        observe: ({ running, starting }) => {
            if (!asked) return null;
            const { session, lineage } = asked;
            const named = running.find((row) => row.session === session);
            const found = lineage ? running.find((row) => row.lineage?.id === lineage) : missed < LISTS_WITHOUT_IT ? named : undefined;
            if (found) return found.session;
            if (!named && missed < LISTS_WITHOUT_IT && starting.includes(session)) {
                state = 'starting';
                missed = 0;
                return null;
            }
            missed += 1;
            if (missed >= LISTS_WITHOUT_IT) state = named ? 'later' : 'ended';
            return null;
        },
        unsettled: () => asked !== null && missed > 0 && missed < LISTS_WITHOUT_IT,
        drop: () => void (asked = null),
        view: () => (asked ? { session: asked.session, state } : undefined),
    };
}
