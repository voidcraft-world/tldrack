/**
 * Where the keyboard goes in a section that lists rows and reads one of them whole (`FindingsBar.vue`, `LessonsBar.vue`).
 *
 * A press there replaces what was pressed, so the focus is moved to what replaced it: into the row's title, and back to the
 * row on the way out. Only a press moves it. A poll, or a press made in another window, never does.
 */
import { nextTick, watch, type Ref } from 'vue';

export interface SectionFocus {
    /** Focus the first match in the section once it is drawn, else `fallback`: the section's head. */
    focus_on: (selector: string, fallback?: string) => Promise<void>;
    /** A press opened a row: its title takes the focus when it is there. */
    entering: () => void;
    /** A press went back to the list: the row it came from takes the focus. */
    leaving: (id: string) => void;
}

export function use_section_focus(
    root: Ref<HTMLElement | null>,
    /** The row being read, and the selectors of the section's head, of that row's title and of a row in the list. */
    { reading, head, title, row }: { reading: () => string | undefined; head: string; title: string; row: (id: string) => string }
): SectionFocus {
    let wanted: string | null = null;

    async function focus_on(selector: string, fallback = head): Promise<void> {
        await nextTick();
        const target = root.value?.querySelector<HTMLElement>(selector) ?? root.value?.querySelector<HTMLElement>(fallback);
        target?.focus();
    }
    watch(reading, () => {
        const selector = wanted;
        wanted = null;
        if (selector !== null) void focus_on(selector);
    });
    return {
        focus_on,
        entering: () => {
            wanted = title;
        },
        leaving: (id) => {
            wanted = row(id);
        },
    };
}
