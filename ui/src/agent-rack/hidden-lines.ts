/**
 * How many lines of a text are past a cap of `lines`, for the words that say so and the press that shows them.
 *
 * MEASURED, never guessed from the text's length: a pane dragged wider re-flows the same words into fewer lines, and the press
 * goes once they fit. The element is measured whether it is cut or not, and its line height is `LINE` times its font size.
 */
import { onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue';

/** The line height of a text that is measured here, as a multiple of its font size. Its stylesheet says the same. */
export const LINE = 1.5;

/** Lines of `body` past `lines()`, as it is laid out now; 0 when it fits, or when `lines()` is 0: no cap. `text`: what it says. */
export function use_hidden_lines(body: Ref<HTMLElement | null>, lines: () => number, text: () => string): Ref<number> {
    const hidden = ref(0);
    let observer: ResizeObserver | null = null;

    function measure(): void {
        const el = body.value;
        if (!el || lines() <= 0) {
            hidden.value = 0;
            return;
        }
        const line = parseFloat(getComputedStyle(el).fontSize) * LINE;
        // `scrollHeight` is the whole text whether it is cut or not. Half a line of slack: a fractional
        // line box must not offer a button that reveals nothing.
        const over = Number.isFinite(line) && line > 0 ? (el.scrollHeight - line * lines()) / line : 0;
        hidden.value = over > 0.5 ? Math.ceil(over - 0.01) : 0;
    }

    onMounted(() => {
        measure();
        if (typeof ResizeObserver === 'undefined' || !body.value) return;
        observer = new ResizeObserver(measure);
        observer.observe(body.value);
    });
    onBeforeUnmount(() => observer?.disconnect());
    watch([text, lines], measure, { flush: 'post' });
    return hidden;
}
