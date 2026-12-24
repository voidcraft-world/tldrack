/**
 * The address of one playbook run on the PLAYBOOKS page. The rack's mark on a step's session opens it, and the board takes it.
 * Apart from the board's client, so that the rack loads these lines and not the board.
 *
 * Every press uses the one PLAYBOOKS window. When it is open already only the hash changes, so the board stays as it is and
 * hears `hashchange`. The run leaves the address once it is taken: a reload does not go back to it, and a second press on the
 * same mark is a change again.
 */
import { PLAYBOOK_RUN_RE } from '@tldrack/schemas/playbook-session.ts';
import { PLAYBOOKS_PAGE } from '../config/pages.ts';

const RUN_HASH = '#run=';
export const PLAYBOOKS_WINDOW = 'tldrack-playbooks';

export function open_run_board(run: string): void {
    window.open(new URL(`${PLAYBOOKS_PAGE}${RUN_HASH}${run}`, window.location.href).href, PLAYBOOKS_WINDOW)?.focus();
}

/** The run this page was sent to, once. Null for any other hash. */
export function take_addressed_run(): string | null {
    const { hash, pathname, search } = window.location;
    const run = hash.startsWith(RUN_HASH) ? hash.slice(RUN_HASH.length) : '';
    if (!PLAYBOOK_RUN_RE.test(run)) return null;
    window.history.replaceState(window.history.state, '', pathname + search);
    return run;
}
