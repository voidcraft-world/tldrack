<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import '../agent-rack/rack-grip.css';
import { read_width, save_width, split_grip } from './split.ts';

const props = defineProps<{ opener?: HTMLButtonElement }>();
const emit = defineEmits<{ close: [] }>();
const width = defineModel<number | null>();
const restored = read_width();
const pane = ref<HTMLElement>();
const separator = ref<HTMLElement>();
const available = ref(window.innerWidth);
const viewport = ref(window.innerWidth);
const wide = computed(() => viewport.value >= 1000);
const drag = shallowRef<{ id: number; offset: number; x: number }>();
const saved = computed(() => split_grip(available.value, width.value === undefined ? restored : width.value));
// Keep the grabbed point under the pointer when the right edge moves.
// A canceled drag discards only the preview, never the last deliberate width.
const grip = computed(() => {
    const pointer = drag.value;
    return pointer ? split_grip(available.value, available.value - pointer.x - pointer.offset) : saved.value;
});

function measure() {
    available.value = pane.value?.parentElement?.clientWidth || window.innerWidth;
    viewport.value = window.innerWidth;
    if (!wide.value) {
        drag.value = undefined;
        if (document.activeElement === separator.value) pane.value?.focus({ preventScroll: true });
    }
}

const observer = new ResizeObserver(measure);
onMounted(() => {
    measure();
    if (pane.value?.parentElement) observer.observe(pane.value.parentElement);
    window.addEventListener('resize', measure);
    if (document.activeElement === props.opener) {
        (wide.value ? separator : pane).value?.focus({ preventScroll: true });
        if (!wide.value) pane.value?.scrollIntoView?.({ block: 'start' });
    }
});
onBeforeUnmount(() => {
    observer.disconnect();
    window.removeEventListener('resize', measure);
});

function resize(wanted: number | null) {
    drag.value = undefined;
    const next = wanted === null ? null : split_grip(available.value, wanted).now;
    width.value = next;
    save_width(next);
}

function begin(event: PointerEvent) {
    if (event.button !== 0 || drag.value) return;
    separator.value?.setPointerCapture(event.pointerId);
    drag.value = { id: event.pointerId, x: event.clientX, offset: available.value - event.clientX - grip.value.now };
}

function move(event: PointerEvent) {
    if (drag.value?.id === event.pointerId) drag.value = { ...drag.value, x: event.clientX };
}

function finish(event: PointerEvent) {
    if (drag.value?.id !== event.pointerId) return;
    if (event.type === 'pointerup' && grip.value.now !== saved.value.now) resize(grip.value.now);
    else drag.value = undefined;
}
</script>

<template>
    <div
        v-if="wide"
        ref="separator"
        class="rack-grip map-grip"
        role="separator"
        tabindex="0"
        aria-label="3D column width"
        aria-orientation="vertical"
        aria-controls="map-scene"
        :aria-valuemin="grip.min"
        :aria-valuemax="grip.max"
        :aria-valuenow="grip.now"
        :aria-valuetext="`${grip.now} pixels`"
        title="Drag or use ← / → to resize · Home / End for limits · double-click or Enter to reset"
        @keydown.left.prevent="resize(grip.now + 16)"
        @keydown.right.prevent="resize(grip.now - 16)"
        @keydown.home.prevent="resize(grip.min)"
        @keydown.end.prevent="resize(grip.max)"
        @keydown.enter.prevent="resize(null)"
        @keydown.esc.stop="emit('close')"
        @dblclick="resize(null)"
        @pointerdown="begin"
        @pointermove="move"
        @pointerup="finish"
        @pointercancel="finish"
        @lostpointercapture="finish"
    ></div>
    <aside
        id="map-scene"
        ref="pane"
        class="map-scene"
        aria-label="Linked 3D view"
        tabindex="-1"
        :style="{ width: wide ? grip.now + 'px' : undefined }"
        @keydown.esc.stop="emit('close')"
    >
        <slot />
    </aside>
</template>

<style scoped>
.map-grip {
    flex: 0 0 12px;
    position: relative;
    outline-offset: -4px;
    box-sizing: border-box;
    border-inline: 1px solid var(--line);
    background: var(--rack-base);
    cursor: col-resize;
    touch-action: pan-y pinch-zoom;
    user-select: none;
}
.map-grip::before {
    content: '';
    position: absolute;
    inset: 0 -6px;
    z-index: 1;
}
.map-grip::after {
    position: sticky;
    top: 140px;
    width: 3px;
    height: 36px;
    margin-top: var(--map-top);
}
.map-scene {
    min-width: 0;
    flex-shrink: 0;
    scroll-margin-top: var(--map-top);
    border-block-start: 1px solid var(--line);
}
@media (max-width: 999px) {
    .map-scene {
        min-height: calc(100dvh - var(--map-top));
    }
}
@media (min-width: 1000px) {
    .map-scene {
        position: sticky;
        align-self: flex-start;
        top: var(--map-top);
        max-height: calc(100dvh - var(--map-top));
        overflow: auto;
    }
}
</style>
