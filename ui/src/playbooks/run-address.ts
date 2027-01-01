/** Targets sent to PLAYBOOKS. Reading addresses is owned by board-address.ts. */
import { PLAYBOOKS_PAGE } from '../config/pages.ts';

export const PLAYBOOKS_WINDOW = 'tldrack-playbooks';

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
