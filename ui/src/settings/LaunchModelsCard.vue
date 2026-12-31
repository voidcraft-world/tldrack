<template>
    <section class="fui-panel st-card" aria-labelledby="st-models-title">
        <div class="st-card__head">
            <h2 id="st-models-title" class="fui-techtext st-card__title">Launch defaults</h2>
            <span class="lr-grow"></span>
            <button type="button" class="board-btn" :disabled="loading || saving !== null" @click="load">Refresh</button>
        </div>
        <p class="st-card__about">
            Choose a model and effort for each profile. Changes apply to new sessions. Running sessions keep their settings.
        </p>
        <p v-if="problem" class="fui-callout fui-callout--warn" role="alert">{{ problem }}</p>
        <p v-if="note" class="lr-status" role="status">{{ note }}</p>
        <p v-if="loading && !settings" class="lr-loading">Reading launch defaults…</p>
        <p v-if="settings?.error" class="fui-callout fui-callout--warn" role="alert">{{ settings.error }}</p>
        <p v-if="settings && rows.length === 0" class="lr-loading">No Claude or Codex profiles are configured.</p>
        <p v-if="rows.some((row) => !row.profile.models)" class="fui-callout fui-callout--warn">
            Update the bridge to see model lists and Claude effort controls.
        </p>
        <div class="st-picks">
            <button
                v-for="row in rows"
                :key="row.profile.id"
                type="button"
                class="board-btn"
                :aria-pressed="selected === row.profile.id"
                @click="selected = row.profile.id"
            >
                {{ row.profile.label }} · {{ row.profile.kind }}{{ dirty(row) ? ' •' : '' }}
            </button>
        </div>
        <form
            v-for="row in rows"
            v-show="row.profile.id === selected"
            :key="row.profile.id"
            class="st-model-form"
            @submit.prevent="save(row)"
            @input="note = null"
        >
            <fieldset :disabled="saving !== null || !!settings?.error">
                <legend>
                    {{ row.profile.label }} <span class="st-model-kind">{{ row.profile.kind }}</span>
                </legend>
                <p v-if="!row.profile.default_model && row.profile.profile_model_label" class="st-row__text">
                    Profile default · {{ row.profile.profile_model_label }}
                </p>
                <div class="st-model-fields">
                    <label>
                        Model
                        <select
                            :data-setting="`profile.${row.profile.id}.model`"
                            :value="row.custom ? '@custom' : row.model"
                            @change="choose_model(row, ($event.target as HTMLSelectElement).value)"
                        >
                            <option value="">
                                Profile default{{ row.profile.default_model ? ' · ' + row.profile.default_model : '' }}
                            </option>
                            <option v-for="model in row.profile.models" :key="model.id" :value="model.id">{{ model.id }}</option>
                            <option value="@custom">Custom model…</option>
                        </select>
                    </label>
                    <label v-if="row.custom">
                        Model ID
                        <input
                            v-model="row.model"
                            :data-setting="`profile.${row.profile.id}.model`"
                            type="text"
                            required
                            maxlength="128"
                            autocomplete="off"
                            spellcheck="false"
                        />
                    </label>
                    <label v-if="efforts(row).length">
                        {{ row.profile.kind === 'codex' ? 'Reasoning effort' : 'Effort' }}
                        <select v-model="row.effort" :data-setting="`profile.${row.profile.id}.effort`">
                            <option value="">
                                Profile default{{ row.profile.default_effort ? ' · ' + row.profile.default_effort : '' }}
                            </option>
                            <option v-if="row.effort && unsupported(row)" :value="row.effort" disabled>
                                {{ row.effort }} (unavailable)
                            </option>
                            <option v-for="effort in efforts(row)" :key="effort" :value="effort">{{ effort }}</option>
                        </select>
                    </label>
                    <button type="submit" class="board-btn st-primary" :disabled="!can_save(row)">
                        {{ saving === row.profile.id ? 'Saving…' : 'Save defaults' }}
                    </button>
                    <button type="button" class="board-btn" :disabled="!row.custom && !row.model && !row.effort" @click="reset(row)">
                        Use profile defaults
                    </button>
                </div>
                <p v-if="row.profile.kind === 'codex' && row.profile.models?.length === 0" class="st-row__text">
                    No saved model list yet. Open Codex with this account, then choose Refresh.
                </p>
                <p v-if="unsupported(row)" class="st-row__text" role="alert">Choose an effort available for this model.</p>
                <p v-else-if="dirty(row)" class="st-row__text">Unsaved changes</p>
            </fieldset>
            <div class="st-sample" aria-live="polite">
                <small>Next {{ row.profile.label }} launch{{ dirty(row) ? ' after saving' : '' }}</small>
                <strong
                    >{{ row.model.trim() || row.profile.default_model || row.profile.profile_model_label || 'Profile default' }}
                    <template v-if="row.effort || row.profile.default_effort"> · {{ row.effort || row.profile.default_effort }}</template>
                </strong>
            </div>
        </form>
        <p v-if="rows.length" class="st-card__about">
            Codex choices come from each account’s local model list. Claude uses family aliases. Availability depends on your CLI and
            account.
        </p>
    </section>
</template>

<script setup lang="ts">
import { ref } from 'vue';

import { use_reload } from './page-bridge.ts';
import {
    effort_choices,
    fetch_launch_settings,
    save_launch_settings,
    type LaunchSettings,
    type ProfileLaunch,
} from './profile-launch-client.ts';

interface Draft {
    profile: ProfileLaunch;
    custom: boolean;
    model: string;
    effort: string;
}
const props = defineProps<{ profile_id?: string }>();
const selected = ref(props.profile_id ?? '');
const settings = ref<LaunchSettings | null>(null);
const rows = ref<Draft[]>([]);
const loading = ref(false);
const saving = ref<string | null>(null);
const problem = ref<string | null>(null);
const note = ref<string | null>(null);
let generation = 0;

function efforts(row: Draft): string[] {
    return effort_choices(row.profile, row.model.trim(), settings.value?.reasoning_efforts ?? []);
}

function unsupported(row: Draft): boolean {
    const effort = row.effort || (row.model.trim() && row.profile.default_effort);
    return !!effort && !efforts(row).includes(effort);
}

function choose_model(row: Draft, choice: string): void {
    row.custom = choice === '@custom';
    row.model = row.custom ? '' : choice;
}

function can_save(row: Draft): boolean {
    return dirty(row) && (!row.custom || !!row.model.trim()) && !unsupported(row);
}

function dirty(row: Draft): boolean {
    return row.model.trim() !== (row.profile.model ?? '') || row.effort !== (row.profile.reasoning_effort ?? '');
}

function accept(data: LaunchSettings, saved?: string): void {
    settings.value = data;
    if (!data.profiles.some((profile) => profile.id === selected.value)) selected.value = data.profiles[0]?.id ?? '';
    rows.value = data.profiles.map((profile) => {
        const old = rows.value.find((row) => row.profile.id === profile.id);
        if (old && profile.id !== saved && (dirty(old) || (old.custom && !old.model))) {
            const unlisted = !!old.model && !profile.models?.some((choice) => choice.id === old.model);
            return { ...old, profile, custom: old.custom || unlisted };
        }
        const model = profile.model ?? '';
        const custom = !!model && !profile.models?.some((choice) => choice.id === model);
        return { profile, custom, model, effort: profile.reasoning_effort ?? '' };
    });
}

async function load(): Promise<void> {
    if (saving.value !== null) return;
    const mine = ++generation;
    loading.value = true;
    const result = bridge.note(await fetch_launch_settings());
    if (mine !== generation) return;
    loading.value = false;
    if (result.ok) {
        accept(result.data);
        problem.value = null;
    } else {
        problem.value =
            result.kind === 'missing'
                ? 'This bridge does not support launch defaults yet. Update the bridge to use these controls.'
                : result.error;
    }
}
const bridge = use_reload(() => void load());

function reset(row: Draft): void {
    choose_model(row, '');
    row.effort = '';
    note.value = null;
}

async function save(row: Draft): Promise<void> {
    if (saving.value !== null || !can_save(row)) return;
    ++generation;
    loading.value = false;
    saving.value = row.profile.id;
    note.value = null;
    problem.value = null;
    const result = bridge.note(await save_launch_settings(row.profile.id, row.model.trim() || null, row.effort || null));
    saving.value = null;
    if (result.ok) {
        accept(result.data, row.profile.id);
        note.value = `${row.profile.label}: saved. New launches use these defaults now.`;
    } else {
        problem.value = result.error;
    }
}
</script>

<style scoped>
.st-model-form {
    min-width: 0;
}
.st-model-form fieldset {
    border: 1px solid var(--lr-rule);
    border-radius: 10px;
    padding: 16px;
    min-width: 0;
}
.st-model-form .st-sample {
    margin-top: 16px;
}
.st-model-form legend {
    padding: 0 6px;
    font-weight: 600;
}
.st-model-kind {
    font-weight: 400;
    opacity: 0.7;
    margin-left: 6px;
}
.st-model-fields {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: end;
    margin-top: 10px;
}
.st-model-fields label {
    display: grid;
    gap: 6px;
    flex: 1 1 180px;
    min-width: 0;
}
.st-model-fields input,
.st-model-fields select {
    min-width: 0;
    font: inherit;
    color: inherit;
    background: var(--lr-well);
    border: 1px solid var(--lr-rule);
    padding: 8px;
    width: 100%;
    box-sizing: border-box;
}
.st-model-fields input:focus-visible,
.st-model-fields select:focus-visible {
    outline: 2px solid currentColor;
    outline-offset: 2px;
}
.st-model-fields button {
    min-height: 36px;
}
</style>
