<script setup lang="ts">
/** The starters, where there is no step yet: pick one, then the saved directories it covers. What each makes: owned by
 *  `starters.ts` — see the note there. */
import { nextTick, ref, shallowRef, useId } from 'vue';
import { PLAYBOOK_STEPS_MAX, type PlaybookStep } from '@tldrack/schemas/playbooks';
import { SETTINGS_PAGE } from '../config/pages.ts';
import { tab_hash } from '../settings/settings-tabs.ts';
import type { Skills } from './playbooks-client.ts';
import { MAP_REVIEW, STARTERS, starter_steps, type Starter } from './starters.ts';

const props = defineProps<{
    directories: readonly string[];
    /** The one that the pane works in which sent the page here: it is picked from the start. */
    marked: string | null;
    look_up: (directory: string) => Promise<Skills>;
}>();
const emit = defineEmits<{ make: [starter: Starter, steps: PlaybookStep[]] }>();
const settings = new URL(SETTINGS_PAGE + tab_hash('directories'), window.location.href).href;
const mode = new URLSearchParams(window.location.search);
const offers = mode.get('reading') === '1' || mode.get('pilot') === '1' ? STARTERS : [...STARTERS, MAP_REVIEW];
const id = useId();
const root = ref<HTMLElement>();
const starter = shallowRef<Starter | null>(null);
const picked = ref<string[]>([]);
const project = ref<string | null>(null);
const making = ref(false);

/** The button that was pressed goes away, so the keyboard goes on at what takes its place. */
async function turn_to(next: Starter | null) {
    starter.value = next;
    picked.value = props.directories.filter((path) => path === props.marked);
    project.value = picked.value[0] ?? null;
    await nextTick();
    root.value?.querySelector<HTMLElement>('input, button')?.focus();
}

async function make(chosen: Starter) {
    // As they are saved, whatever the order of the presses. One may have been removed since.
    const directories = props.directories.filter((path) => (chosen.single_project ? path === project.value : picked.value.includes(path)));
    if (making.value || !directories.length) return;
    making.value = true;
    const skills = !chosen.skill ? [] : await Promise.all(directories.map(async (path) => [path, await props.look_up(path)] as const));
    making.value = false;
    // Nothing is sent once this is off the board: another playbook was opened, or a step added by hand.
    emit('make', chosen, starter_steps(chosen, directories, new Map(skills)));
}
</script>

<template>
    <div ref="root" class="offer">
        <form v-if="starter" :aria-label="starter.title" @submit.prevent="make(starter)">
            <fieldset :disabled="making">
                <legend v-if="starter.single_project">MAP REVIEW · Choose one directory in an enabled project.</legend>
                <legend v-else>{{ starter.title }}: which directories does it cover?</legend>
                <div v-for="(path, at) in directories" :key="path" class="pick">
                    <input v-if="starter.single_project" :id="`${id}-${at}`" v-model="project" type="radio" :name="id" :value="path" />
                    <input
                        v-else
                        :id="`${id}-${at}`"
                        v-model="picked"
                        type="checkbox"
                        :value="path"
                        :disabled="picked.length >= PLAYBOOK_STEPS_MAX && !picked.includes(path)"
                    />
                    <label :for="`${id}-${at}`">{{ path }}</label>
                    <span v-if="path === marked" class="your-pane">Your pane</span>
                </div>
                <button class="board-btn" type="submit" :disabled="starter.single_project ? !project : !picked.length">
                    {{ making ? 'Making…' : 'Make the playbook' }}
                </button>
                <button class="board-btn" type="button" @click="turn_to(null)">Back</button>
            </fieldset>
        </form>
        <template v-else>
            <p><slot /></p>
            <button v-for="one in offers" :key="one.title" class="starter" :disabled="!directories.length" @click="turn_to(one)">
                <strong>{{ one.title }}</strong>
                <span>{{ one.about }}</span>
            </button>
            <p v-if="!directories.length">They need a saved directory. Add one in <a :href="settings">Settings → Directories</a>.</p>
        </template>
    </div>
</template>

<style scoped>
.offer {
    position: absolute;
    inset: 0;
    margin: auto;
    box-sizing: border-box;
    width: min(440px, 100%);
    height: fit-content;
    max-height: 100%;
    padding: 16px;
    overflow: auto;
}
p {
    margin: 0 0 14px;
    background: var(--ground);
    color: var(--muted);
    line-height: 1.5;
    text-align: center;
}
a {
    color: var(--accent);
}
.starter,
form {
    box-sizing: border-box;
    width: 100%;
    margin: 0 0 10px;
    padding: 14px;
    background: var(--paper);
    border: 1px solid var(--line);
    border-radius: 5px;
    color: inherit;
    font: inherit;
    text-align: left;
}
.starter {
    display: block;
    cursor: pointer;
}
.starter:disabled {
    cursor: not-allowed;
    opacity: 0.6;
}
.starter:hover:not(:disabled) {
    background: var(--tint);
    border-color: var(--accent);
}
.starter span {
    display: block;
    margin-top: 5px;
    color: var(--muted);
    line-height: 1.5;
}
fieldset {
    min-width: 0;
    margin: 0;
    padding: 0;
    border: none;
}
legend {
    padding: 0;
    margin-bottom: 10px;
    font-weight: 600;
}
.pick {
    display: flex;
    align-items: center;
    gap: 8px;
}
.pick input {
    flex: none;
    width: 16px;
    height: 16px;
    margin: 0;
    accent-color: var(--accent);
}
.pick label {
    flex: 1;
    min-width: 0;
    padding: 13px 0;
    overflow-wrap: anywhere;
    cursor: pointer;
}
.board-btn {
    min-height: 44px;
    margin: 12px 8px 0 0;
    padding: 7px 10px;
}
</style>
