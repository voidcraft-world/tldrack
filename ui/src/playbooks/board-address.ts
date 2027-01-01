/**
 * The PLAYBOOKS board receives addresses from the rack, a terminal or the project map. The rack sends links
 * through run-address.ts, so only the board loads the parser.
 *
 *   #draft=DRAFT-…                a proposal to review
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
import { PLAYBOOK_DRAFT_RE, PLAYBOOK_ID_RE, PLAYBOOK_RUN_RE } from '@tldrack/schemas/playbooks.ts';

export type BoardAddress = { run: string } | { run: null; playbook: string | null; directory: string | null };

/** What a hash asks for. Null for any other hash. */
export function parse_address(hash: string): BoardAddress | null {
    const words = new URLSearchParams(hash.replace(/^#/, ''));
    const run = words.get('run');
    if (run !== null) return PLAYBOOK_RUN_RE.test(run) ? { run } : null;
    const draft = words.get('draft');
    if (draft !== null) return PLAYBOOK_DRAFT_RE.test(draft) ? { run: null, playbook: draft, directory: null } : null;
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
