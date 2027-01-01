import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { MAP_PAGE } from '../config/pages.ts';

export const MAP_BLOCKED = 'Could not open PROJECT MAP. Allow popups and site storage, then try again.';

// The named window gets a one-use hint, never a run name, path or locator in its address.
// Only the map page can turn it into a selection, after checking project access.
const RUN_KEY = 'tldrack:project-map-run';
const RUN_ID = /^R\d{4}-[0-9a-f]{4}$/;

/** The run a press on this row opens: the one it is in, else the one it led last. */
export function session_run(row?: Pick<RackSession, 'lead' | 'worker'> | null): string | null {
    const lead = row?.lead?.run ?? row?.lead?.last_run;
    const worker = row?.worker?.run;
    return lead && worker && lead !== worker ? null : (lead ?? worker ?? null);
}

/** Call during the press. On failure the launcher keeps focus and can offer a retry. */
export function open_map_window(hash: () => string, run?: string | null): boolean {
    try {
        const url = new URL(MAP_PAGE, window.location.href);
        url.hash = hash();
        const target = window.open(url.href, 'tldrack-project-map');
        if (!target || target.closed) return false;
        // A reused window may have left this origin. Reading its location then throws.
        if (target.location.href !== 'about:blank' && target.location.origin !== url.origin) return false;
        if (run && RUN_ID.test(run)) target.sessionStorage.setItem(RUN_KEY, run);
        else target.sessionStorage?.removeItem(RUN_KEY);
        target.focus();
        return true;
    } catch {
        return false;
    }
}

export function open_project_map(event: MouseEvent, run?: string | null): boolean {
    const opened = open_map_window(() => '', run);
    if (!opened) (event.currentTarget as HTMLElement | null)?.focus();
    return opened;
}

export function take_map_run(): string | null {
    try {
        const run = sessionStorage.getItem(RUN_KEY);
        sessionStorage.removeItem(RUN_KEY);
        return run && RUN_ID.test(run) ? run : null;
    } catch {
        return null;
    }
}
