/**
 * What the PLAYBOOKS page is sent to: one playbook run, or one playbook with a directory marked. An embedded rack without room for a board
 * opens the first, and a terminal's PLAYBOOKS the second, with the directory its pane works in
 * (`bridge/tldrack/index_patch.py` `open_playbooks`, which writes this address and names this window itself). Apart from the
 * board's client, so that the rack loads these lines and not the board.
 *
 *   #run=RUN-…                    one run
 *   #playbook=P-…&directory=/…    one playbook, its steps in that directory marked. Either word may be alone.
 *
 * Every external address uses the one PLAYBOOKS window. When it is open already only the hash changes, so the board stays as it is and
 * hears `hashchange`. What it says leaves the address once it is taken: a reload does not go back to it, and a second press on
 * the same thing is a change again.
 *
 * ANY PAGE CAN WRITE AN ADDRESS. So one only shows and marks. It never opens the RUN sheet, and the directory is compared with
 * those the board has and never read, saved or sent.
 */
import { PLAYBOOK_ID_RE, PLAYBOOK_RUN_RE } from '@tldrack/schemas/playbook-session.ts';
import { PLAYBOOKS_PAGE } from '../config/pages.ts';

export const PLAYBOOKS_WINDOW = 'tldrack-playbooks';

export type BoardAddress = { run: string } | { run: null; playbook: string | null; directory: string | null };

/** The rack pins the selected run even if another run starts or the last session disappears. */
export interface RackBoard {
    playbook: string;
    run?: string;
    step?: string;
}

/** The board of a playbook's sessions: on the run they work for, or on the playbook while they work for none. */
export function open_group_board({ playbook, run }: RackBoard): void {
    const hash = run ? `run=${run}` : `playbook=${playbook}`;
    window.open(new URL(`${PLAYBOOKS_PAGE}#${hash}`, window.location.href).href, PLAYBOOKS_WINDOW)?.focus();
}

/** What a hash asks for. Null for any other hash. */
export function parse_address(hash: string): BoardAddress | null {
    const words = new URLSearchParams(hash.replace(/^#/, ''));
    const run = words.get('run');
    if (run !== null) return PLAYBOOK_RUN_RE.test(run) ? { run } : null;
    const [playbook, directory] = [words.get('playbook'), words.get('directory')];
    if (playbook === null && directory === null) return null;
    if (playbook !== null && !PLAYBOOK_ID_RE.test(playbook)) return null;
    return { run: null, playbook, directory: directory?.startsWith('/') ? directory : null };
}

/** What this page was sent to, once. */
export function take_address(): BoardAddress | null {
    const { hash, pathname, search } = window.location;
    const address = parse_address(hash);
    if (address) window.history.replaceState(window.history.state, '', pathname + search);
    return address;
}

/** Which of `directories` a pane works in: the one it is in, or the nearest one above it. */
export function directory_holding(pane: string | null, directories: readonly string[]): string | null {
    if (pane === null) return null;
    const holds = (path: string): boolean => `${pane}/`.startsWith(path.endsWith('/') ? path : `${path}/`);
    return directories.filter(holds).reduce<string | null>((best, path) => (path.length > (best?.length ?? 0) ? path : best), null);
}
