<template>
    <div class="quick-terminal">
        <div class="size">
            <span>Font size</span>
            <button type="button" aria-label="Smaller font" @click="step(-1)">A−</button>
            <input
                type="range"
                aria-label="Terminal font size"
                :min="MIN_TERMINAL_FONT_SIZE"
                :max="MAX_TERMINAL_FONT_SIZE"
                :value="options.font_size"
                @input="change('font_size', $event)"
            />
            <button type="button" aria-label="Larger font" @click="step(1)">A+</button>
            <output>{{ options.font_size }}px</output>
        </div>
        <label
            >Theme
            <select :value="options.theme" @change="change('theme', $event)">
                <option v-for="theme in TERMINAL_THEME_IDS" :key="theme" :value="theme">{{ theme }}</option>
            </select>
        </label>
        <template v-if="embedded">
            <label
                >Renderer
                <select :value="options.renderer" @change="change('renderer', $event)">
                    <option v-for="renderer in TERMINAL_RENDERERS" :key="renderer" :value="renderer">{{ renderer }}</option>
                </select>
            </label>
            <label
                >Typeface
                <select :value="options.font_family" @change="change('font_family', $event)">
                    <option v-for="font in font_families" :key="font.stack" :value="font.stack" :disabled="font.disabled">
                        {{ font.label }}
                    </option>
                </select>
            </label>
        </template>
        <small>Changing theme, renderer or typeface reattaches the pane.</small>
    </div>
</template>

<script setup lang="ts">
import {
    MAX_TERMINAL_FONT_SIZE,
    MIN_TERMINAL_FONT_SIZE,
    TERMINAL_FONT_STEP_PX,
    TERMINAL_RENDERERS,
    TERMINAL_THEME_IDS,
    clamp_render_options,
    offered_font_families,
    type TerminalRenderOptions,
} from '../engine/terminal/terminal-render-options.ts';
import { is_proportional_font_installed } from '../engine/terminal/terminal-fonts.ts';

// Each mount owns its terminal, even while transport actions are frozen.
const props = defineProps<{ options: TerminalRenderOptions; embedded: boolean }>();
const emit = defineEmits<{ change: [TerminalRenderOptions] }>();
const font_families = offered_font_families(is_proportional_font_installed);
function change(key: keyof TerminalRenderOptions, event: Event): void {
    emit('change', clamp_render_options({ ...props.options, [key]: (event.target as HTMLInputElement).value }));
}
function step(direction: number): void {
    emit('change', clamp_render_options({ ...props.options, font_size: props.options.font_size + direction * TERMINAL_FONT_STEP_PX }));
}
</script>

<style scoped>
.quick-terminal {
    display: grid;
    gap: 10px;
    min-width: 0;
}
label,
.size {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    justify-content: space-between;
}
input {
    flex: 1 1 60px;
    min-width: 0;
    accent-color: #94e9cc;
}
button,
select {
    border: 1px solid #ffffff42;
    color: inherit;
    background: var(--rack-raised);
    font: inherit;
    padding: 6px 10px;
    cursor: pointer;
    border-radius: 6px;
}
small {
    font-size: 13px;
    color: var(--rack-muted);
}
</style>
