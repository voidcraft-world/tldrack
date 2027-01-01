import { inject, onUnmounted, provide, reactive, type InjectionKey } from 'vue';
import { MAP_RECORD_ID_RE } from '@tldrack/schemas/project-map-ids.ts';
import type { MapTrialReply } from '@tldrack/schemas/map-trial.ts';

// A courtesy local to the reader. No pilot request on a normal map visit.
// Keep only ids, and only carry them across reloads once we know the fixed batch.
function visit(project: string) {
    const key = 'tldrack:pilot:' + project;
    const shown = reactive(new Set<string>());
    let batch = '';
    let choice = '';
    try {
        const [stamp, selected, ...ids] = (sessionStorage.getItem(key) ?? '').split(' ');
        if (/^\d+:\d+$/.test(stamp)) batch = stamp;
        if (MAP_RECORD_ID_RE.test(selected)) choice = selected;
        if (batch) for (const id of ids) if (MAP_RECORD_ID_RE.test(id)) shown.add(id);
    } catch {
        // Storage can be disabled.
    }
    function save() {
        try {
            if (batch) sessionStorage.setItem(key, [batch, choice, ...shown].join(' '));
            else sessionStorage.removeItem(key);
        } catch {
            // Still remember this page.
        }
    }
    function remember(ids: string[]) {
        for (const id of ids) shown.add(id);
        if (batch) save();
    }
    return {
        shown,
        remember,
        restore(state: MapTrialReply) {
            const next = state.batch?.reading.length ? state.begun + ':' + state.batch.rev : '';
            if (!next || (batch && batch !== next)) {
                choice = '';
                shown.clear();
            }
            batch = next;
            save();
            return Math.max(0, state.batch?.reading.findIndex((item) => item.case === choice) ?? 0);
        },
        choose(id: string) {
            choice = id;
            save();
        },
    };
}

const visits: InjectionKey<(project: string) => ReturnType<typeof visit>> = Symbol('pilot visits');
export function use_visit(project: string) {
    return inject(visits, visit)(project);
}

export function track_visits() {
    const projects = new Map<string, ReturnType<typeof visit>>();
    function current(project: string) {
        let active = projects.get(project);
        if (!active) {
            active = visit(project);
            projects.set(project, active);
        }
        return active;
    }
    provide(visits, current);
    // A comparison card opens with noopener. Its full-map exit can expose other cases in that tab.
    let channel: BroadcastChannel | undefined;
    try {
        if (typeof BroadcastChannel === 'function') channel = new BroadcastChannel('tldrack:map-shown');
    } catch {
        // A browser blocking storage can also block the channel.
    }
    if (channel)
        channel.onmessage = ({ data }) => {
            if (Array.isArray(data?.ids) && data.ids.every((id: unknown) => typeof id === 'string' && MAP_RECORD_ID_RE.test(id)))
                projects.get(data.project)?.remember(data.ids);
        };
    onUnmounted(() => channel?.close());
    return (root: HTMLElement, project: string, assigned: () => Set<string> | undefined) => {
        const page = current(project);
        function collect() {
            if (document.hidden) return;
            const ids = new Set<string>();
            for (const el of root.querySelectorAll<HTMLElement>('[data-shown]')) {
                const id = el.dataset.shown ?? '';
                if (!MAP_RECORD_ID_RE.test(id) || page.shown.has(id) || assigned()?.has(id) || el.checkVisibility?.() === false) continue;
                // A summary can itself be inside a closed group. Vue also keeps folded rows mounted.
                const content = el.matches('summary') ? el.parentElement?.parentElement : el;
                if (content?.closest('details:not([open]), [style*="display: none"]')) continue;
                ids.add(id);
            }
            if (!ids.size) return;
            page.remember([...ids]);
            channel?.postMessage({ project, ids: [...ids] });
        }
        const observer = new MutationObserver(collect);
        observer.observe(root, { subtree: true, childList: true, attributeFilter: ['data-shown', 'open', 'style'] });
        collect();
        return () => observer.disconnect();
    };
}
