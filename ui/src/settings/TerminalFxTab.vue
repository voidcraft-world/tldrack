<script setup lang="ts">
import { computed, nextTick, ref } from 'vue';
import TerminalFx from '../engine/terminal/TerminalFx.vue';
import {
    fx_active,
    fx_levels,
    parse_fx,
    with_fx_level,
    type FxLevels,
    type FxPreset,
    type TerminalFxOptions,
} from '../engine/terminal/terminal-fx.ts';
import { TERMINAL_THEMES, load_render_options } from '../engine/terminal/terminal-render-options.ts';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { use_terminal_fx } from '../composables/useTerminalFx.ts';
import { useRackPrefs } from '../composables/useRackPrefs.ts';
import { FX_EFFECT_WORDS as effects, FX_PRESET_WORDS as presets } from './browser-settings.ts';

const { options, save } = use_terminal_fx();
const prefs = useRackPrefs();
const levels = computed(() => fx_levels(options.value));
const stored = ref(true);
const screen = ref<HTMLPreElement | null>(null);
const preview = ref<InstanceType<typeof TerminalFx>>();
const render = load_render_options();
const theme = TERMINAL_THEMES[render.theme];
const sample = ref<'running' | 'waiting' | 'done' | 'error'>('running');
const agent = computed<RackSession>(() => ({
    session: 'preview',
    live: true,
    context_left: sample.value === 'waiting' ? 8 : 34,
    state: sample.value === 'waiting' ? 'attention' : sample.value === 'running' ? 'busy' : 'done',
    ...(sample.value === 'error' ? { exited: { code: 1 } } : {}),
    activity: { zone: 'tests', tool: 'test', detail: null },
}));
function apply(patch: Partial<TerminalFxOptions>) {
    stored.value = save({ ...options.value, ...patch });
}
async function choose(preset: FxPreset) {
    apply({ preset });
    await nextTick();
    preview.value?.transition();
    preview.value?.output(0.71);
}
function adjust(key: keyof FxLevels, event: Event) {
    apply(with_fx_level(options.value, key, (event.target as HTMLInputElement).valueAsNumber));
}
function replay() {
    preview.value?.output(0.71);
    preview.value?.transition();
    preview.value?.result(sample.value !== 'error', 0.71);
}
</script>

<template>
    <section class="fui-panel st-card fx-tab" aria-label="Terminal effects">
        <div class="fx-heading">
            <h3>Preset</h3>
            <button type="button" class="board-btn" @click="apply(parse_fx(null))">Reset</button>
        </div>
        <p v-if="!prefs.effects" role="status" class="st-card__about">
            Shader effects are off. You can still preview presets here. Turn on Shader effects in <a href="#features">Features</a> to use
            them in the rack.
        </p>
        <p v-if="!stored" role="status">Browser storage is unavailable. Changes apply to this preview only.</p>
        <select
            class="st-select fx-compact"
            data-setting="browser.terminal_fx"
            aria-label="Terminal FX preset"
            :value="options.preset"
            @change="choose(($event.target as HTMLSelectElement).value as FxPreset)"
        >
            <option v-for="([name], key) in presets" :key="key" :value="key">{{ name }}</option>
        </select>
        <div class="fx-presets" role="group" aria-label="Terminal FX presets">
            <button
                v-for="([name], key) in presets"
                :key="key"
                type="button"
                data-setting="browser.terminal_fx"
                :aria-pressed="options.preset === key"
                @click="choose(key)"
            >
                {{ name }}
            </button>
        </div>
        <p class="st-card__about">{{ presets[options.preset][1] }}</p>
        <div class="fx-demo">
            <div class="fx-heading fx-caption">
                <span>Preview</span>
                <select v-model="sample" class="st-select" aria-label="Preview state">
                    <option value="running">Running tests</option>
                    <option value="waiting">Needs you</option>
                    <option value="done">Done</option>
                    <option value="error">Failed</option>
                </select>
                <button class="board-btn" type="button" :disabled="!fx_active(options)" @click="replay">Replay</button>
            </div>
            <div class="fx-screen">
                <pre
                    ref="screen"
                    :style="{ background: theme.background, color: theme.foreground, fontFamily: render.font_family }"
                ><span :style="{color:theme.green}">$</span> npm test
<span :style="{color:theme.cyan}">  RUN </span>  rack-ui
<span :style="{color:theme.green}">  ✓   </span>  Open a terminal
<span :style="{color:theme.green}">  ✓   </span>  Select a session
<span :style="{color:sample==='error' ? theme.red : sample==='waiting' ? theme.yellow : theme.green}">{{ {running:'  …     Checking the layout',waiting:'  ?     Approve changes?',done:'  ✓     All checks passed',error:'  ✗     Layout check failed'}[sample] }}</span>
<span :style="{color:theme.cursor}">  ▋</span></pre>
                <TerminalFx v-if="fx_active(options)" ref="preview" :screen="screen" :options="options" :agent="agent" />
            </div>
        </div>
        <div class="fx-level">
            <label for="fx-intensity">Intensity</label>
            <input
                id="fx-intensity"
                data-setting="browser.terminal_fx_intensity"
                type="range"
                min="0"
                max="100"
                :value="options.intensity"
                :disabled="options.preset === 'native'"
                @input="apply({ intensity: ($event.target as HTMLInputElement).valueAsNumber })"
            />
            <output for="fx-intensity">{{ options.intensity }}%</output>
        </div>
        <details :open="options.preset === 'custom'">
            <summary>Individual effects</summary>
            <div class="fx-level" v-for="([name, hint], key) in effects" :key="key">
                <label :for="'fx-' + key"
                    >{{ name }}<small>{{ hint }}</small></label
                >
                <input
                    type="range"
                    min="0"
                    max="100"
                    :id="'fx-' + key"
                    :data-setting="`browser.terminal_fx_${key}`"
                    :value="levels[key]"
                    @input="adjust(key, $event)"
                />
                <output :for="'fx-' + key">{{ levels[key] }}%</output>
            </div>
        </details>
        <p class="st-card__about">
            Changes apply to open rack tabs in this browser. Motion settings also apply here. Command results require shell integration or a
            result reported by the rack.
        </p>
    </section>
</template>

<style scoped>
.fx-tab {
    container-type: inline-size;
}
.fx-heading,
.fx-presets {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
}
.fx-heading > button:last-child {
    margin-left: auto;
}
.fx-compact {
    display: none;
}
.fx-heading h3,
.fx-heading span {
    margin: 0 auto 0 0;
}
.fx-presets button {
    font: inherit;
    font-size: 14px;
    font-weight: 550;
    min-height: 36px;
    padding: 6px 12px;
    border: 1px solid var(--lr-rule);
    background: var(--lr-well);
    color: var(--lr-ink-2);
    border-radius: 6px;
    cursor: pointer;
}
.fx-presets button:hover {
    color: var(--lr-ink);
    background: var(--lr-btn);
}
.fx-presets [aria-pressed='true'] {
    background: var(--lr-on-fill);
    border-color: var(--fui-accent);
    color: var(--lr-on-ink);
}
.fx-demo {
    overflow: hidden;
    border: 1px solid var(--lr-rule);
    border-radius: 8px;
}
.fx-caption {
    padding: 8px 12px;
    background: var(--lr-well);
    font-size: 14px;
    font-weight: 600;
}
.fx-screen {
    position: relative;
    overflow: hidden;
}
.fx-screen pre {
    margin: 0;
    padding: 24px;
    font-size: 15px;
    line-height: 1.6;
    overflow: auto;
}
.fx-level {
    display: grid;
    grid-template-columns: minmax(140px, 1fr) minmax(95px, 1fr) 48px;
    align-items: center;
    gap: 12px;
    padding: 10px 0;
}
.fx-level input {
    width: 100%;
    margin: 0;
    accent-color: var(--fui-accent);
}
.fx-level output {
    font: 14px var(--fui-mono);
    text-align: right;
}
.fx-level small {
    display: block;
    color: var(--lr-ink-2);
    line-height: 1.5;
}
.fx-level label,
summary {
    font-size: 15px;
    font-weight: 550;
}
.fx-level small {
    font-weight: 400;
}
summary {
    cursor: pointer;
    padding: 10px 0;
}
details,
.fx-level + .fx-level {
    border-top: 1px solid var(--lr-rule);
}
@container (max-width:470px) {
    .fx-compact {
        display: block;
        width: 100%;
    }
    .fx-presets,
    .fx-caption span {
        display: none;
    }
    .fx-caption {
        padding: 6px 8px;
    }
    .fx-caption select {
        min-width: 0;
        flex: 1;
    }
    .fx-level {
        grid-template-columns: 1fr 46px;
        gap: 4px 10px;
    }
    .fx-level label {
        grid-column: 1/-1;
    }
    .fx-screen pre {
        font-size: 12px;
        padding: 20px 12px;
    }
}
</style>
