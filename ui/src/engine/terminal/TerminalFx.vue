<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue';
import { should_animate } from '../../config/fui-motion-flags.ts';
import { MESSAGE_TERMINAL_CONFIG, MESSAGE_TERMINAL_FX, message_is } from '../../events/messages.ts';
import { fx_levels, fx_signal, type TerminalFxOptions } from './terminal-fx.ts';
import { terminal_shader } from './terminal-shader.ts';
import type { RackSession } from './multi-terminal-layout.ts';

const props = defineProps<{ options: TerminalFxOptions; screen: HTMLIFrameElement | HTMLPreElement | null; agent?: RackSession | null }>();

const levels = computed(() => fx_levels(props.options));
const signal = computed(() => fx_signal(props.agent));
const moving = ref(should_animate());
const motion = new MutationObserver(() => {
    moving.value = should_animate();
    if (!moving.value) {
        for (const el of [heat.value, ripple.value, sweep.value]) el?.getAnimations?.().forEach((animation) => animation.cancel());
    }
});
const strength = (value: number) => (value * props.options.intensity) / 10000;
const bloom_id = 'terminal-glow-' + useId();
const bloom = computed(() => strength(levels.value.glow));
const canvas = ref<HTMLCanvasElement>();
let shader: ReturnType<typeof terminal_shader> = null;
let drawing = 0;
let last = -Infinity;
const fallback = ref(false);
const gpu = computed(() => !!(levels.value.scan || levels.value.heartbeat || levels.value.circuit));

function paint(now: number) {
    if (!shader || !gpu.value) return;
    const { scan, heartbeat, circuit } = levels.value;
    const { speed, color } = signal.value;
    const animate = moving.value && (circuit || (heartbeat && speed));
    if (animate) drawing = requestAnimationFrame(paint);
    if (now - last < 33) return;
    last = now;
    shader.draw(animate ? now / 1000 : 0, speed, color, scan, heartbeat, circuit, props.options.intensity);
}
function refresh() {
    cancelAnimationFrame(drawing);
    const el = canvas.value;
    if (!el || !gpu.value) return;
    if (!shader && !fallback.value) {
        shader = terminal_shader(el);
        fallback.value = !shader;
    }
    const w = el.clientWidth,
        h = el.clientHeight;
    if (!w || !h || !shader) return;
    const scale = Math.min(1, Math.sqrt(1500000 / (w * h)));
    const width = Math.round(w * scale),
        height = Math.round(h * scale);
    if (el.width !== width || el.height !== height) {
        el.width = width;
        el.height = height;
    }
    last = -Infinity;
    paint(performance.now());
}
function lost(event: Event) {
    event.preventDefault();
    cancelAnimationFrame(drawing);
    shader = null;
    fallback.value = true;
}
function restored() {
    fallback.value = false;
    refresh();
}
const focus = ref<number | null>(null);
const heat = ref<HTMLElement>();
const ripple = ref<HTMLElement>();
const sweep = ref<HTMLElement>();
function flash(element: HTMLElement | undefined, y: number, opacity: number, duration: number) {
    if (!element || !moving.value || !opacity || !element.animate) return;
    element.style.top = y * 100 + '%';
    for (const animation of element.getAnimations()) animation.cancel();
    element.animate([{ opacity }, { opacity: 0 }], { duration, easing: 'ease-out' });
}
function result(ok: boolean, y: number) {
    if (!ripple.value || !moving.value || !levels.value.ripple || !ripple.value.animate) return;
    const el = ripple.value;
    el.style.top = y * 100 + '%';
    el.style.color = ok ? '#64ffba' : '#ff516e';
    for (const animation of el.getAnimations()) animation.cancel();
    el.animate(
        [
            { transform: 'scale(.03)', opacity: strength(levels.value.ripple) },
            { transform: 'scale(1)', opacity: 0 },
        ],
        { duration: 780, easing: 'ease-out' }
    );
}
function output(y: number) {
    flash(heat.value, y, strength(levels.value.heat), 1150);
}
function transition() {
    flash(sweep.value, 0, strength(levels.value.transition), 340);
}
watch(
    () => props.agent?.session,
    () => {
        focus.value = null;
        transition();
    }
);
watch([() => signal.value.pulse, () => props.agent?.session], ([pulse, session], [previous, old_session]) => {
    if (session && session === old_session && previous !== pulse && (pulse === 'error' || pulse === 'done')) result(pulse === 'done', 0.5);
});
function position(value: unknown): number | null {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1 ? value : null;
}
function receive(event: MessageEvent) {
    const frame = props.screen;
    if (
        !(frame instanceof HTMLIFrameElement) ||
        !frame.contentWindow ||
        event.source !== frame.contentWindow ||
        event.origin !== new URL(frame.src).origin
    )
        return;
    const data = event.data;
    if (!message_is(data, MESSAGE_TERMINAL_FX)) return;
    if ('focus' in data) focus.value = position(data.focus);
    const row = position(data.heat);
    if (row !== null) output(row);
    if (data.result === 'ok' || data.result === 'error') result(data.result === 'ok', position(data.row) ?? 0.5);
}
function configure(frame: HTMLIFrameElement, enabled: boolean) {
    if (!frame.src || frame.src === 'about:blank') return;
    const fx = enabled
        ? { focus: !!levels.value.focus, heat: moving.value && !!levels.value.heat, result: moving.value && !!levels.value.ripple }
        : null;
    frame.contentWindow?.postMessage({ type: MESSAGE_TERMINAL_CONFIG, fx }, new URL(frame.src).origin);
}
watch(
    [() => props.screen, bloom],
    ([el, value], _, cleanup) => {
        if (!el || !value) return;
        const previous = el.style.filter;
        el.style.filter = 'url(#' + bloom_id + ')';
        cleanup(() => {
            el.style.filter = previous;
        });
    },
    { immediate: true }
);
watch(
    [() => props.screen, moving, () => !!levels.value.focus, () => !!levels.value.heat, () => !!levels.value.ripple],
    ([el], _, cleanup) => {
        focus.value = null;
        if (!el) return;
        if (el instanceof HTMLIFrameElement) {
            const push = () => configure(el, true);
            push();
            el.addEventListener('load', push);
            cleanup(() => {
                el.removeEventListener('load', push);
                configure(el, false);
            });
        } else {
            const point = (event: PointerEvent) => {
                focus.value = position((event.clientY - el.getBoundingClientRect().top) / el.clientHeight);
            };
            const leave = () => {
                focus.value = null;
            };
            el.addEventListener('pointermove', point);
            el.addEventListener('pointerleave', leave);
            cleanup(() => {
                el.removeEventListener('pointermove', point);
                el.removeEventListener('pointerleave', leave);
            });
        }
    },
    { immediate: true }
);
let size: ResizeObserver | undefined;
watch([moving, signal, () => props.options], refresh, { flush: 'post' });
onMounted(() => {
    window.addEventListener('message', receive);
    motion.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    size = new ResizeObserver(refresh);
    if (canvas.value) size.observe(canvas.value);
    refresh();
    if (props.screen instanceof HTMLPreElement) output(0.71);
});
onBeforeUnmount(() => {
    motion.disconnect();
    window.removeEventListener('message', receive);
    size?.disconnect();
    cancelAnimationFrame(drawing);
    shader?.dispose();
});
defineExpose({ output, transition, result });
</script>

<template>
    <div class="terminal-fx" aria-hidden="true">
        <svg v-if="bloom" width="0" height="0" style="position: absolute">
            <filter :id="bloom_id" color-interpolation-filters="sRGB">
                <feGaussianBlur stdDeviation="2" result="halo" />
                <feComposite in="SourceGraphic" in2="halo" operator="arithmetic" k2="1" :k3="bloom * 0.82" />
            </filter>
        </svg>
        <canvas ref="canvas" v-show="gpu" @webglcontextlost="lost" @webglcontextrestored="restored" />
        <div
            v-if="fallback && gpu"
            class="fx-edge"
            :style="{ color: signal.color, opacity: strength(levels.heartbeat || levels.circuit) }"
        />
        <div v-if="fallback && levels.scan" class="fx-scan" :style="{ opacity: strength(levels.scan) }" />
        <div
            v-if="levels.context && signal.pressure"
            class="fx-edge"
            :style="{ color: signal.pressure, opacity: strength(levels.context) }"
        />
        <div v-if="levels.focus && focus !== null" class="fx-focus" :style="{ top: focus * 100 + '%', opacity: strength(levels.focus) }" />
        <div ref="heat" class="fx-heat" />
        <div ref="ripple" class="fx-ripple" />
        <div ref="sweep" class="fx-sweep" />
    </div>
</template>
<style scoped>
.terminal-fx,
.terminal-fx canvas,
.fx-edge,
.fx-scan,
.fx-sweep {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
    overflow: hidden;
}
.fx-edge {
    box-shadow:
        inset 0 0 3px 1px currentColor,
        inset 0 0 24px -5px currentColor;
}
.fx-scan {
    background: repeating-linear-gradient(transparent 0 2px, #0005 2px 3px);
}
.fx-focus,
.fx-heat {
    position: absolute;
    left: 0;
    right: 0;
    transform: translateY(-50%);
}
.fx-focus {
    height: 74px;
    background: linear-gradient(transparent, #a5e6ff25, transparent);
    box-shadow: 0 0 0 100vmax #0006;
}
.fx-heat {
    height: 46px;
    background: linear-gradient(transparent, #6cffbc4d, transparent);
    opacity: 0;
}
.fx-ripple {
    position: absolute;
    left: -30%;
    width: 160%;
    aspect-ratio: 1;
    translate: 0 -50%;
    border-radius: 50%;
    box-shadow:
        inset 0 0 60px currentColor,
        0 0 8px currentColor;
    opacity: 0;
}
.fx-sweep {
    background: repeating-linear-gradient(0deg, #53d9ff55 0 2px, transparent 2px 7px, #74ffd125 7px 14px, transparent 14px 31px);
    opacity: 0;
}
</style>
