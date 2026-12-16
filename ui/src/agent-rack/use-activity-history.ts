import { onBeforeUnmount, provide, shallowReactive, type InjectionKey } from 'vue';
import { restore_histories, sample_rack, type ActivityHistory } from './activity-history.ts';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';

export const ACTIVITY_HISTORIES: InjectionKey<ReadonlyMap<string, ActivityHistory>> = Symbol('activity histories');

/** One owner per rack window, independent of the mounted canvas or hovered robot.
 * Save only on navigation so sampling never writes to synchronous browser storage. */
export function provide_activity_history(scope: string) {
    const key = 'tldrack:activity-history:v1:' + scope;
    let raw = null;
    try {
        raw = sessionStorage.getItem(key);
    } catch {
        /* Storage blocked. */
    }
    const histories = shallowReactive(restore_histories(raw));
    provide(ACTIVITY_HISTORIES, histories);
    function save(): void {
        try {
            sessionStorage.setItem(key, JSON.stringify(Object.fromEntries(histories)));
        } catch {
            /* Storage blocked or full. The live map still works. */
        }
    }
    window.addEventListener('pagehide', save);
    onBeforeUnmount(() => {
        window.removeEventListener('pagehide', save);
        save();
    });
    return (rows: readonly RackSession[]) => sample_rack(histories, rows);
}
