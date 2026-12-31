import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { RACK_LAYOUT, type LayoutChoice } from './rack-layout.ts';

/** Only an operator edit writes. A storage event refreshes the local copy without echoing it back. */
export function use_rack_layout() {
    const stored = ref(true);
    const refresh = new Map<string, () => void>();
    function choice<T extends string>({ storage_key: key, parse }: LayoutChoice<T>) {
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
        session_view: choice(RACK_LAYOUT.session_view),
        session_stats: choice(RACK_LAYOUT.session_stats),
        density: choice(RACK_LAYOUT.density),
        canvas_layout: choice(RACK_LAYOUT.canvas_layout),
    };
}
