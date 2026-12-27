<script setup lang="ts">
/**
 * The head of a section under the rack's session list: its name, what it says at a glance, and the press that opens and
 * folds it. `LessonsBar.vue`, `ReviewPanel.vue`, `SharedMemoryBar.vue`, `TrialArmsBar.vue` and `ScriptRunsBar.vue` draw it.
 *
 * ON A PAGE OF ITS OWN A SECTION IS ALWAYS OPEN (`findings-page/SectionTab.vue`). There the head presses itself, once, when
 * nothing it waits for is still out, and is a line of text from then on. Once and no more: a section that was folded all the
 * same (its route refused) is a button again, so it neither asks in a loop nor leaves the operator without a way in.
 */
import { ref, watchPostEffect } from 'vue';

const props = defineProps<{
    name: string;
    /** What stands after the name, and alone on a page, which has named the section above. */
    facts?: string;
    open: boolean;
    /** What a press does. */
    title: string;
    disabled?: boolean;
    /** On a page of its own (see above). Vue takes a name that starts with `on_` for a listener, so it is not `on_page`. */
    always_open?: boolean;
    /** What it opens on is not known yet. */
    waits?: boolean;
}>();
const emit = defineEmits<{ toggle: [] }>();

const pressed = ref(false);
watchPostEffect(() => {
    if (!props.always_open || props.open || props.waits || pressed.value) return;
    pressed.value = true;
    emit('toggle');
});
</script>

<template>
    <button
        v-if="!always_open || (pressed && !open)"
        type="button"
        :aria-expanded="open"
        :disabled="disabled"
        :title="title"
        @click="emit('toggle')"
    >
        <slot
            ><span
                >{{ name }}<template v-if="facts"> · {{ facts }}</template></span
            ></slot
        >
        <span aria-hidden="true">{{ open ? '▾' : '▸' }}</span>
    </button>
    <!-- Focusable for `section-focus.ts`, whose last resort is the head. -->
    <p v-else-if="facts || $slots.default" class="section-head--page" tabindex="-1">
        <slot>{{ facts }}</slot>
    </p>
</template>
