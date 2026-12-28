/**
 * One of the rack's sections for as long as its tab is shown. The client is the rack's own: when it reads, what a late
 * answer is worth and how a press is sent stay its business. It starts when the tab is drawn and is disposed with it, so a
 * tab that is not shown asks nothing and holds nothing.
 */
import { onBeforeUnmount, onMounted, ref, shallowRef, watch, type Ref, type ShallowRef } from 'vue';

import { create_plugin_poller, fetch_plugin_state, type PluginPoller } from '../agent-rack/plugin-poller.ts';
import type { SectionOwner } from '../agent-rack/switched-section.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { is_live } from '../engine/terminal/terminal-status-logic.ts';
import { snapshot_sessions } from '../utils/snapshot-sessions.ts';
import { poll_while_mounted } from './poll-while-mounted.ts';

export const base_url = (path: string): string => `${bridge_origin()}${path}`;
const visible = (): boolean => !document.hidden;

/** What every client is started with here. */
export interface SectionIo {
    base_url: typeof base_url;
    on_change: () => void;
    visible: () => boolean;
}

export interface Section<View> {
    /** Undefined until the bridge says that it serves the section, and again once it says that it does not. */
    view: Readonly<ShallowRef<View | undefined>>;
    act: (value: unknown) => void;
}

/** `on_gone`: it was drawn, and the bridge does not serve it any more. */
export function use_section<View>(create: (io: SectionIo) => SectionOwner<View>, on_gone: () => void): Section<View> {
    const view = shallowRef<View>();
    let owner: SectionOwner<View> | null = null;
    const on_change = (): void => {
        const next = owner?.view();
        const gone = view.value !== undefined && next === undefined;
        view.value = next;
        if (gone) on_gone();
    };
    owner = create({ base_url, on_change, visible });
    onBeforeUnmount(() => owner.dispose());
    return { view, act: owner.act };
}

/**
 * One press of a section as something to wait for: its outcome once it is settled, or null when it was not sent, because another
 * is out or the page is hidden. A section draws a press as out at once, and takes one at a time.
 */
export function settled_send<Command, Outcome>(
    act: (command: Command) => void,
    is_out: () => boolean,
    outcome: () => Outcome | null
): (command: Command) => Promise<Outcome | null> {
    return async (command) => {
        if (is_out()) return null;
        act(command);
        if (!is_out()) return null;
        return new Promise((resolve) => {
            const stop = watch(
                is_out,
                (out) => {
                    if (out) return;
                    stop();
                    resolve(outcome());
                },
                { flush: 'sync' }
            );
        });
    };
}

/** How long the bridge has before the page says that it may never answer. */
const LATE_MS = 3_000;

/** It has had that long since the tab was drawn. */
export function use_late(): Readonly<Ref<boolean>> {
    const late = ref(false);
    let timer: ReturnType<typeof setTimeout> | undefined;
    onMounted(() => (timer = setTimeout(() => (late.value = true), LATE_MS)));
    onBeforeUnmount(() => clearTimeout(timer));
    return late;
}

/** A live row of the rack, under the name that it wears there. */
export interface LiveRow {
    session: string;
    label: string;
    lineage: string | null;
}

const ROWS_POLL_MS = 4_000;

/** The rack's live rows, which name a session and say whether the rack can show it. Null until they were read. */
export function use_live_rows(): Ref<readonly LiveRow[] | null> {
    const rows = ref<readonly LiveRow[] | null>(null);
    const poller: PluginPoller<LiveRow[]> = create_plugin_poller<LiveRow[]>({
        fetch: async (do_fetch) => {
            const sessions = await fetch_plugin_state(base_url, '/snapshot', snapshot_sessions, do_fetch);
            if (sessions === null) return poller.state(); // no answer: the last one holds
            return sessions.filter(is_live).map(({ session, auto_name, lineage, playbook }) => ({
                session,
                label: auto_name ? (playbook?.step_title ?? auto_name) : session,
                lineage: lineage?.id ?? null,
            }));
        },
        signature: (state) => JSON.stringify(state),
        on_change: () => (rows.value = poller.state()),
        wanted: visible,
        poll_interval_ms: ROWS_POLL_MS,
    });
    poll_while_mounted(poller);
    return rows;
}
