import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { CANVAS_LAYOUT_KEY, parse_canvas_layout } from './agent-canvas.ts';

/** Only an operator edit writes. A storage event refreshes the local copy without echoing it back. */
export function use_rack_layout() {
    const stored = ref(true);
    const refresh = new Map<string, () => void>();
    function choice<T extends string>(key: string, parse: (value: string | null) => T) {
        const current = ref<string>(parse(null));
        function read(): void {
            try {
                current.value = parse(localStorage.getItem(key));
            } catch {
                stored.value = false;
            }
        }
        read();
        refresh.set(key, read);
        return computed({
            get: () => parse(current.value),
            set(value: T) {
                current.value = parse(value);
                try {
                    localStorage.setItem(key, current.value);
                } catch {
                    stored.value = false;
                }
            },
        });
    }
    function sync(event: StorageEvent): void {
        if (event.key === null) refresh.forEach((read) => read());
        else refresh.get(event.key)?.();
    }
    onMounted(() => window.addEventListener('storage', sync));
    onBeforeUnmount(() => window.removeEventListener('storage', sync));
    return {
        stored,
        session_view: choice('tldrack:rack-view', (value) => (value === 'graph' ? 'graph' : 'list')),
        session_stats: choice('tldrack:rack-session-stats', (value) => (value === 'on' ? 'on' : 'off')),
        density: choice('tldrack:rack-density', (value) => (value === 'comfortable' || value === 'compact' ? value : 'dense')),
        canvas_layout: choice(CANVAS_LAYOUT_KEY, parse_canvas_layout),
    };
}
