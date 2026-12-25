<script setup lang="ts">
/**
 * The band of sections under the agent list: one grip that says how much of the rack it may take, and one line that folds
 * all of it. Why one limit, and what folding keeps: owned by `section-band.ts` — see the note there.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import {
    DEFAULT_BAND_SHARE,
    MAX_BAND_SHARE,
    MIN_BAND_SHARE,
    band_folded,
    band_share,
    clamp_band_share,
    fold_band,
    read_band,
    reveal_scroll,
    save_band_share,
} from './section-band.ts';
import { use_canvas_pointer_drag } from './useCanvasPointerDrag.ts';

const props = defineProps<{
    /** The sections drawn now, by name. One alone has its own head and needs no second one over it. */
    names: readonly string[];
    /** An alarm of a section, said on the folded line, because its own head is hidden. */
    flag?: { text: string; title: string; bad?: boolean } | null;
}>();
/** How long an opened section is followed while its first rows arrive. */
const FOLLOW_MS = 2_000;
const root = ref<HTMLElement | null>(null);
const body = ref<HTMLElement | null>(null);
const foldable = computed(() => props.names.length > 1);
const folded = computed(() => foldable.value && band_folded.value);
onMounted(read_band);

/** What the limit's percentage is of: the rack inside its padding. */
function rack_height(): number {
    const rack = root.value?.parentElement;
    if (!rack) return 0;
    const { paddingTop, paddingBottom } = getComputedStyle(rack);
    return rack.clientHeight - (parseFloat(paddingTop) || 0) - (parseFloat(paddingBottom) || 0);
}
function resize(value: number): void {
    band_share.value = clamp_band_share(value);
}
const { begin, move, end } = use_canvas_pointer_drag(
    'y',
    () => {
        const rack = rack_height();
        // From the height on screen, which can be under the limit. Up is more.
        return rack > 0 ? { value: (root.value!.getBoundingClientRect().height / rack) * 100, scale: -100 / rack } : null;
    },
    resize,
    save_band_share,
    () => undefined
);
function nudge(delta: number): void {
    resize(band_share.value + delta);
    save_band_share();
}
function reset(): void {
    resize(DEFAULT_BAND_SHARE);
    save_band_share();
}

// A section opened near the band's end grows out of sight, so the band follows it until its first rows are drawn.
let follower: ResizeObserver | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;
function unfollow(): void {
    follower?.disconnect();
    follower = null;
    clearTimeout(timer);
}
function on_press(event: MouseEvent): void {
    unfollow();
    const head = (event.target as Element).closest('[aria-expanded="false"]');
    const section = head?.parentElement;
    if (!body.value || !section || section.parentElement !== body.value) return;
    follower = new ResizeObserver(() => {
        if (body.value) body.value.scrollTop += reveal_scroll(section.getBoundingClientRect(), body.value.getBoundingClientRect());
    });
    follower.observe(section);
    timer = setTimeout(unfollow, FOLLOW_MS);
}
onBeforeUnmount(unfollow);
</script>

<template>
    <div
        v-show="names.length"
        ref="root"
        class="section-band"
        :style="{ maxHeight: folded ? undefined : `${band_share}%` }"
        @click.stop
        @contextmenu.stop
    >
        <button
            v-if="!folded"
            class="section-band__grip"
            type="button"
            role="separator"
            aria-orientation="horizontal"
            aria-label="Resize the sections under the agent list"
            :aria-valuenow="Math.round(band_share)"
            :aria-valuemin="MIN_BAND_SHARE"
            :aria-valuemax="MAX_BAND_SHARE"
            :aria-valuetext="`At most ${Math.round(band_share)} percent of the rack`"
            title="Drag to resize · arrow keys to adjust · double-click or Home to reset"
            @pointerdown="begin"
            @pointermove="move"
            @pointerup="end"
            @pointercancel="end"
            @lostpointercapture="end"
            @dblclick="reset"
            @keydown.up.prevent="nudge(5)"
            @keydown.down.prevent="nudge(-5)"
            @keydown.home.prevent="reset"
        />
        <button
            v-if="foldable"
            type="button"
            class="section-band__head"
            :aria-expanded="!folded"
            :title="`${folded ? 'Show' : 'Hide'} ${names.join(', ')}`"
            @click="fold_band(!folded)"
        >
            <span>SECTIONS · {{ names.length }}</span>
            <span v-if="folded && flag" :class="['section-band__flag', { 'section-band__flag--bad': flag.bad }]" :title="flag.title">{{
                flag.text
            }}</span>
            <span aria-hidden="true">{{ folded ? '▸' : '▾' }}</span>
        </button>
        <div v-show="!folded" ref="body" class="section-band__body" @click.capture="on_press" @wheel.passive="unfollow"><slot /></div>
    </div>
</template>

<style scoped>
.section-band {
    /* It gives way only when the list is at its least: `.rack__body` starts from that and takes all that is left. */
    flex: 0 1 auto;
    min-height: 0;
    display: flex;
    flex-direction: column;
}
.section-band__body {
    display: flex;
    flex-direction: column;
    gap: 10px;
    min-height: 0;
    overflow-x: hidden;
    overflow-y: auto;
}
/* The band scrolls, so a section is as tall as it is: never its own scroll inside this one. */
.section-band__body > :deep(*) {
    flex: 0 0 auto;
}
.section-band__grip {
    flex: 0 0 12px;
    display: block;
    width: 100%;
    padding: 0;
    border: 0;
    background: transparent;
    cursor: row-resize;
    touch-action: none;
}
.section-band__grip::after {
    content: '';
    display: block;
    width: 36px;
    height: 3px;
    margin: auto;
    border-radius: 2px;
    background: var(--rack-muted);
    opacity: 0.6;
}
.section-band__grip:hover::after,
.section-band__grip:focus-visible::after {
    opacity: 1;
    background: var(--color-accent-green, #93ffd4);
}
.section-band__grip:focus-visible,
.section-band__head:focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: -1px;
}
.section-band__head {
    flex: 0 0 auto;
    display: flex;
    justify-content: space-between;
    align-items: center;
    width: 100%;
    padding: 2px 6px 6px;
    background: transparent;
    border: 0;
    color: var(--rack-muted);
    font: inherit;
    font-size: 11.5px;
    letter-spacing: 0.08em;
    cursor: pointer;
}
.section-band__flag {
    flex: 0 1 auto;
    min-width: 0;
    margin-left: auto;
    margin-right: 10px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--fui-warn, #f8c146);
}
.section-band__flag--bad {
    color: var(--fui-bad, #ff7b72);
}
@media (pointer: coarse) {
    .section-band__grip {
        flex-basis: 28px;
    }
    .section-band__head {
        min-height: 44px;
    }
}
</style>
