<script setup lang="ts">
/**
 * The drawing: one canvas, since a large repository is thousands of files and that many elements would not scroll.
 * It is for the eye and the mouse. The CONTENTS list beside it opens the same things from the keyboard.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
    box_at,
    fmt_files,
    fmt_lines,
    HEADER_PX,
    lang_fill,
    lang_name,
    layout,
    SURFACE,
    type Box,
    type CodeDir,
    type CodeLeaf,
    type CodeNode,
} from './code-map-model.ts';

const props = defineProps<{ dir: CodeDir; lit: (leaf: CodeLeaf) => boolean }>();
const emit = defineEmits<{ open: [node: CodeNode] }>();

const INK = '#f2f4f8';
const CHANGED = '#ffb454';
const TEXT_PX = 12;
/** By depth, and opaque: a see-through tint adds up to a glow where directories nest. */
const DIR_FILLS = ['#151b24', '#1b2430', '#222d3b', '#293646'];

const frame = ref<HTMLElement | null>(null);
const canvas = ref<HTMLCanvasElement | null>(null);
const size = ref({ w: 0, h: 0 });
const pointer = ref<{ x: number; y: number } | null>(null);
const boxes = computed(() => layout(props.dir, { x: 0, y: 0, ...size.value }));
const over = computed(() => (pointer.value ? box_at(boxes.value, pointer.value.x, pointer.value.y) : null));

function draw_name(pen: CanvasRenderingContext2D, name: string, box: Box, top: number): void {
    const room = box.rect.w - 8;
    const fits = Math.floor(room / pen.measureText('m').width);
    if (fits < 3) return;
    pen.fillText(name.length > fits ? `${name.slice(0, fits - 1)}…` : name, box.rect.x + 4, top);
}

function draw(): void {
    const pen = canvas.value?.getContext('2d');
    if (!canvas.value || !pen) return;
    const { w, h } = size.value;
    const ratio = window.devicePixelRatio || 1;
    canvas.value.width = Math.round(w * ratio);
    canvas.value.height = Math.round(h * ratio);
    pen.setTransform(ratio, 0, 0, ratio, 0, 0);
    pen.fillStyle = SURFACE;
    pen.fillRect(0, 0, w, h);
    pen.font = `${TEXT_PX}px 'JetBrains Mono', Menlo, Consolas, monospace`;
    pen.textBaseline = 'middle';
    for (const box of boxes.value) {
        const { node, rect } = box;
        // A hairline of the surface between neighbours, unless the box is no wider than the line.
        const width = Math.max(rect.w - 1, 0.5);
        const height = Math.max(rect.h - 1, 0.5);
        if (node.kind === 'dir') {
            pen.fillStyle = box.closed ? '#3a4552' : DIR_FILLS[Math.min(box.depth, DIR_FILLS.length - 1)];
            pen.fillRect(rect.x, rect.y, width, height);
            if (box.named) {
                pen.fillStyle = INK;
                draw_name(pen, `${node.name}/`, box, rect.y + HEADER_PX / 2);
            }
            continue;
        }
        const lit = props.lit(node);
        pen.globalAlpha = lit ? 1 : 0.12;
        pen.fillStyle = lang_fill(node.file.lang);
        pen.fillRect(rect.x, rect.y, width, height);
        if (rect.w > 40 && rect.h > 18) {
            pen.fillStyle = INK;
            draw_name(pen, node.name, box, rect.y + 10);
        }
        if (node.file.modified && rect.w > 5 && rect.h > 5) {
            pen.strokeStyle = CHANGED;
            pen.lineWidth = 1.5;
            pen.strokeRect(rect.x + 1, rect.y + 1, width - 2, height - 2);
        }
        pen.globalAlpha = 1;
    }
    if (over.value) {
        const { rect } = over.value;
        pen.strokeStyle = INK;
        pen.lineWidth = 2;
        pen.strokeRect(rect.x + 1, rect.y + 1, Math.max(rect.w - 3, 1), Math.max(rect.h - 3, 1));
    }
}

let queued = 0;
function redraw(): void {
    cancelAnimationFrame(queued);
    queued = requestAnimationFrame(draw);
}
watch([boxes, over, () => props.lit], redraw);

let sizes: ResizeObserver | null = null;
onMounted(() => {
    sizes = new ResizeObserver(([entry]) => {
        size.value = { w: Math.floor(entry.contentRect.width), h: Math.floor(entry.contentRect.height) };
    });
    if (frame.value) sizes.observe(frame.value);
    // The first drawing can come before the typeface does.
    void document.fonts?.ready.then(redraw);
});
onBeforeUnmount(() => {
    sizes?.disconnect();
    cancelAnimationFrame(queued);
});

function track(event: MouseEvent): void {
    pointer.value = { x: event.offsetX, y: event.offsetY };
}
function press(event: MouseEvent): void {
    const box = box_at(boxes.value, event.offsetX, event.offsetY);
    if (box) emit('open', box.node);
}

/** Beside the pointer, on the side with room. */
const tip_place = computed(() => {
    if (!pointer.value) return {};
    const { x, y } = pointer.value;
    return {
        ...(x > size.value.w / 2 ? { right: `${size.value.w - x + 14}px` } : { left: `${x + 14}px` }),
        ...(y > size.value.h / 2 ? { bottom: `${size.value.h - y + 14}px` } : { top: `${y + 14}px` }),
    };
});
</script>

<template>
    <div ref="frame" class="cm-map">
        <canvas ref="canvas" aria-hidden="true" @mousemove="track" @mouseleave="pointer = null" @click="press"></canvas>
        <div v-if="over" class="cm-tip" :style="tip_place" aria-hidden="true">
            <b>{{ over.node.path }}</b>
            <span v-if="over.node.kind === 'file'"
                >{{ fmt_lines(over.node.lines) }} · {{ lang_name(over.node.file.lang)
                }}<em v-if="over.node.file.modified"> · changed</em></span
            >
            <span v-else>{{ fmt_lines(over.node.lines) }} in {{ fmt_files(over.node.files) }}</span>
        </div>
    </div>
</template>
