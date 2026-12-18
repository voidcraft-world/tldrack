import { onBeforeUnmount, onMounted, shallowRef } from 'vue';
import { FX_KEY, load_fx, parse_fx, type TerminalFxOptions } from '../engine/terminal/terminal-fx.ts';

export function use_terminal_fx() {
    const options = shallowRef(load_fx());
    function sync(event: StorageEvent) {
        if (event.key === null || event.key === FX_KEY) options.value = parse_fx(event.newValue);
    }
    function save(next: TerminalFxOptions) {
        options.value = next;
        try {
            localStorage.setItem(FX_KEY, JSON.stringify(next));
            return true;
        } catch {
            return false;
        }
    }
    onMounted(() => window.addEventListener('storage', sync));
    onBeforeUnmount(() => window.removeEventListener('storage', sync));
    return { options, save };
}
