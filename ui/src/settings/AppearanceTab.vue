<template>
    <section class="fui-panel st-card" aria-labelledby="st-terminal-title">
        <figure class="st-preview">
            <figcaption class="st-row__text">Preview, at this size, typeface and theme</figcaption>
            <pre class="st-preview__screen" :style="screen_style"><span :style="{ color: theme.green }">$</span> tldrack up
<span :style="{ color: theme.green }">✓</span> bridge   127.0.0.1:7682
<span :style="{ color: theme.yellow }">!</span> hooks    <span :style="{ color: theme.brightBlack }">out of date for 1 account</span>
<span :style="{ color: theme.red }">✗</span> laya     <span :style="{ color: theme.cyan }">not installed</span>
<span :style="{ color: theme.blue }">agent</span> <span :style="{ color: theme.magenta }">wt-settings</span> is waiting on you<span class="st-preview__cursor" :style="{ background: theme.cursor }"> </span></pre>
        </figure>
        <h3 id="st-terminal-title">Text and color</h3>
        <p class="st-card__about">
            Changes apply in this browser. Changing renderer, typeface or theme reattaches the pane. Your session keeps running.
        </p>
        <ul class="st-rows">
            <li class="st-row">
                <div class="st-row__body">
                    <label class="st-row__title" for="st-font-size">{{ words.terminal_font_size.title }}</label>
                    <p class="st-row__text">{{ browser_does(words.terminal_font_size) }}</p>
                </div>
                <div class="st-font">
                    <button
                        type="button"
                        class="board-btn"
                        data-setting="browser.terminal_font_size"
                        title="Smaller"
                        aria-label="Smaller font"
                        :disabled="options.font_size <= MIN_TERMINAL_FONT_SIZE"
                        @click="step(-1)"
                    >
                        <span class="fui-corner tl"></span><span class="fui-corner br"></span>A−
                    </button>
                    <input
                        id="st-font-size"
                        data-setting="browser.terminal_font_size"
                        class="st-range"
                        type="range"
                        :min="MIN_TERMINAL_FONT_SIZE"
                        :max="MAX_TERMINAL_FONT_SIZE"
                        step="1"
                        :value="options.font_size"
                        @input="apply({ font_size: clamp_font_size(($event.target as HTMLInputElement).value) })"
                    />
                    <button
                        type="button"
                        class="board-btn"
                        data-setting="browser.terminal_font_size"
                        title="Larger"
                        aria-label="Larger font"
                        :disabled="options.font_size >= MAX_TERMINAL_FONT_SIZE"
                        @click="step(1)"
                    >
                        <span class="fui-corner tl"></span><span class="fui-corner br"></span>A+
                    </button>
                    <output class="st-readout" for="st-font-size">{{ options.font_size }}px</output>
                </div>
            </li>
            <li class="st-row">
                <div class="st-row__body">
                    <label class="st-row__title" for="st-renderer">{{ words.terminal_renderer.title }}</label>
                    <p class="st-row__text">{{ browser_does(words.terminal_renderer) }}</p>
                </div>
                <select
                    id="st-renderer"
                    data-setting="browser.terminal_renderer"
                    class="st-select"
                    :value="options.renderer"
                    @change="set_renderer(($event.target as HTMLSelectElement).value)"
                >
                    <option v-for="name in TERMINAL_RENDERERS" :key="name" :value="name">
                        {{ RENDERER_LABELS[name] }}
                    </option>
                </select>
            </li>
            <li class="st-row">
                <div class="st-row__body">
                    <label class="st-row__title" for="st-family">{{ words.terminal_typeface.title }}</label>
                    <p class="st-row__text">{{ browser_does(words.terminal_typeface) }}</p>
                </div>
                <!-- Bound to the STACK, so a stored value the menu does not offer leaves the control blank
                     and never claims to be the default (the rack's FAMILY menu keeps the same rule). -->
                <select
                    id="st-family"
                    data-setting="browser.terminal_typeface"
                    class="st-select"
                    :value="options.font_family"
                    @change="apply({ font_family: ($event.target as HTMLSelectElement).value })"
                >
                    <option v-for="font in font_families" :key="font.stack" :value="font.stack" :disabled="font.disabled">
                        {{ font.label }}
                    </option>
                </select>
            </li>
            <li class="st-row">
                <div class="st-row__body">
                    <label class="st-row__title" for="st-theme">{{ words.terminal_theme.title }}</label>
                    <p class="st-row__text">{{ browser_does(words.terminal_theme) }}</p>
                </div>
                <select
                    id="st-theme"
                    data-setting="browser.terminal_theme"
                    class="st-select"
                    :value="options.theme"
                    @change="set_theme(($event.target as HTMLSelectElement).value)"
                >
                    <option v-for="name in TERMINAL_THEME_IDS" :key="name" :value="name">{{ name.toUpperCase() }}</option>
                </select>
            </li>
        </ul>
    </section>
</template>

<script setup lang="ts">
/**
 * APPEARANCE: the terminal's font size, renderer, typeface and theme.
 *
 * ONE STORE. These are the rack's render options, read and written through the same module the
 * rack's ⚙ tray uses, so there is no second copy to drift: owned by
 * `engine/terminal/terminal-render-options.ts` — see the note there (what is stored, and why
 * only the touched fields). This tab never reaches the bridge: it works with the bridge down.
 *
 * A change made in another tab (the rack's tray, a second settings page) arrives as a `storage`
 * event, and the controls follow it.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';

import {
    MAX_TERMINAL_FONT_SIZE,
    MIN_TERMINAL_FONT_SIZE,
    RENDER_OPTIONS_STORAGE_KEY,
    TERMINAL_FONT_STEP_PX,
    TERMINAL_RENDERERS,
    TERMINAL_THEMES,
    TERMINAL_THEME_IDS,
    clamp_font_size,
    clamp_render_options,
    load_render_options,
    offered_font_families,
    save_render_options,
    type TerminalRenderOptions,
} from '../engine/terminal/terminal-render-options.ts';
import { is_proportional_font_installed } from '../engine/terminal/terminal-fonts.ts';
import { BROWSER_SETTINGS as words, RENDERER_LABELS, browser_does } from './browser-settings.ts';

const options = ref<TerminalRenderOptions>(load_render_options());
const font_families = offered_font_families(is_proportional_font_installed);

/** Every edit goes through the clamp, then the store: a value the terminal could not draw is never saved. */
function apply(patch: Partial<TerminalRenderOptions>): void {
    const next = clamp_render_options({ ...options.value, ...patch });
    options.value = next;
    save_render_options(next);
}

function step(direction: -1 | 1): void {
    apply({ font_size: clamp_font_size(options.value.font_size + direction * TERMINAL_FONT_STEP_PX) });
}

// A `<select>` hands back a string: the clamp is what decides whether it names a renderer or a theme.
function set_renderer(value: string): void {
    apply({ renderer: clamp_render_options({ ...options.value, renderer: value }).renderer });
}
function set_theme(value: string): void {
    apply({ theme: clamp_render_options({ ...options.value, theme: value }).theme });
}

const theme = computed(() => TERMINAL_THEMES[options.value.theme]);
const screen_style = computed(() => ({
    background: theme.value.background,
    color: theme.value.foreground,
    fontFamily: options.value.font_family,
    fontWeight: String(options.value.font_weight),
    fontSize: `${options.value.font_size}px`,
}));

/** `key === null` is a whole-storage clear, which is a change too. */
function on_storage(event: StorageEvent): void {
    if (event.key === RENDER_OPTIONS_STORAGE_KEY || event.key === null) options.value = load_render_options();
}
onMounted(() => window.addEventListener('storage', on_storage));
onBeforeUnmount(() => window.removeEventListener('storage', on_storage));
</script>
