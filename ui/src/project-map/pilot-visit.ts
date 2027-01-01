import { inject, onMounted, onUnmounted, provide, reactive, type InjectionKey } from 'vue';
import { MAP_RECORD_ID_RE } from '@tldrack/schemas/project-map-ids.ts';
import type { MapTrialReply } from '@tldrack/schemas/map-trial.ts';

// What this browser may have given away of a pilot. A courtesy to its reader, and no pilot request on a normal map visit.
// The recap, the index and the full map each show how other cases ended, and a turn card can repeat a report's finding
// under an id of its own. So once one was open, every case without a saved reading is marked, whatever its id.
// Every tab shares it, for a card and the full map open in tabs of their own. Only ids are kept.
interface Seen {
    /** The start count and the revision of the fixed batch. Empty until the pilot was opened here with one. */
    batch: string;
    choice: string;
    /** ALL, or the one case whose own assigned recap is all that was open. That reading does not give the case itself away. */
    opened: string;
    marked: string[];
    /** Read while it had no mark. Nothing that is opened later marks it. */
    read: string[];
}
const ALL = 'all';
const NOTHING: Seen = { batch: '', choice: '', opened: '', marked: [], read: [] };

function is_id(value: unknown): value is string {
    return typeof value === 'string' && MAP_RECORD_ID_RE.test(value);
}
function parse_seen(text: string | null): Seen {
    const { batch, choice, opened, marked, read } = JSON.parse(text ?? '{}');
    return {
        batch: /^\d+:\d+$/.test(batch) ? batch : '',
        choice: is_id(choice) ? choice : '',
        opened: opened === ALL || is_id(opened) ? opened : '',
        marked: Array.isArray(marked) ? marked.filter(is_id) : [],
        read: Array.isArray(read) ? read.filter(is_id) : [],
    };
}

function visit(project: string) {
    const key = 'tldrack:pilot:' + project;
    const seen = reactive({ ...NOTHING });
    function sync() {
        try {
            Object.assign(seen, parse_seen(localStorage.getItem(key)));
        } catch {
            // Storage can be disabled. Still remember this page.
        }
    }
    // Another tab may have written since.
    function change(next: () => Partial<Seen>) {
        sync();
        Object.assign(seen, next());
        try {
            localStorage.setItem(key, JSON.stringify(seen));
        } catch {
            // The same.
        }
    }
    function may_know(id: string) {
        return seen.marked.includes(id) || (!!seen.opened && seen.opened !== id && !seen.read.includes(id));
    }
    sync();
    return {
        sync,
        may_know,
        /** `own`: the case whose assigned recap this is. */
        open(own?: string) {
            const opened = () => (own && ['', own].includes(seen.opened) ? own : ALL);
            if (seen.opened !== opened()) change(() => ({ opened: opened() }));
        },
        mark(ids: string[]) {
            change(() => ({ marked: [...new Set([...seen.marked, ...ids.filter((id) => !seen.read.includes(id))])] }));
        },
        finish(id: string) {
            change(() => (may_know(id) ? { marked: [...new Set([...seen.marked, id])] } : { read: [...new Set([...seen.read, id])] }));
        },
        restore(state: MapTrialReply) {
            const batch = state.batch?.reading.length ? state.begun + ':' + state.batch.rev : '';
            change(() => (!batch || (seen.batch && seen.batch !== batch) ? { ...NOTHING, batch } : { batch }));
            return Math.max(0, state.batch?.reading.findIndex((item) => item.case === seen.choice) ?? 0);
        },
        choose(choice: string) {
            change(() => ({ choice }));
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
    function sync() {
        for (const page of projects.values()) page.sync();
    }
    onMounted(() => window.addEventListener('storage', sync));
    onUnmounted(() => window.removeEventListener('storage', sync));
    return (root: HTMLElement, project: string, assigned: () => string | undefined) => {
        const page = current(project);
        function is_drawn(el: HTMLElement) {
            if (el.checkVisibility?.() === false) return false;
            // A summary can itself be inside a closed group. Vue also keeps folded rows mounted.
            const content = el.matches('summary') ? el.parentElement?.parentElement : el;
            return !content?.closest('details:not([open]), [style*="display: none"]');
        }
        function collect() {
            if (!document.hidden && [...root.querySelectorAll<HTMLElement>('[data-shown]')].some(is_drawn)) page.open(assigned());
        }
        const observer = new MutationObserver(collect);
        observer.observe(root, { subtree: true, childList: true, attributeFilter: ['data-shown', 'open', 'style'] });
        collect();
        return () => observer.disconnect();
    };
}
