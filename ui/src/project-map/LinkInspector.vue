<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapCorrection, MapLink, MapLinksReply } from '@tldrack/schemas/map-links.ts';
import { MapFailure } from './client.ts';
import { correct_link, inspect_links } from './link-client.ts';

const props = defineProps<{ project: string; record: string }>();
const emit = defineEmits<{
    inspect: [source: string, event: MouseEvent];
    select: [id: string];
    failed: [error: unknown];
}>();

const labels = { exact: 'Exact', suggested: 'Suggested', confirmed: 'Operator confirmed', rejected: 'Rejected', hidden: 'Hidden' };
const action_words = { confirm: 'Confirmed', reject: 'Rejected', hide: 'Hidden', undo: 'Correction reversed' };
const page = shallowRef<MapLinksReply>();
const dismissed = ref(false);
const busy = ref(false);
const notice = ref('');
const status = ref<HTMLElement>();
const controller = new AbortController();
const { signal } = controller;

function other(row: MapLink) {
    const id = row.to_id === props.record ? row.from_id : row.to_id;
    return id.startsWith('src-') ? null : id;
}

async function load(change?: { row: MapLink; action: MapCorrection['action'] }) {
    if (busy.value) return;
    busy.value = true;
    notice.value = '';
    page.value = undefined;
    try {
        if (change) {
            const event = await correct_link(props.project, props.record, change.row, change.action, signal);
            notice.value = action_words[change.action] + ' · event ' + event;
        }
        const reply = await inspect_links(props.project, props.record, dismissed.value, signal);
        if (!signal.aborted) page.value = reply;
    } catch (error) {
        if (signal.aborted) return;
        if (error instanceof MapFailure && ['off', 'unplaced', 'unknown_project', 'not_operator'].includes(error.code)) {
            emit('failed', error);
            return;
        }
        notice.value =
            error instanceof MapFailure && ['unknown_ref', 'bad_transition'].includes(error.code)
                ? 'Evidence or corrections changed. Reload to see available links.'
                : 'Could not verify links. Reload before trying again.';
    } finally {
        busy.value = false;
        if (change) await nextTick(() => status.value?.focus());
    }
}

function toggle() {
    dismissed.value = !dismissed.value;
    void load();
}

onMounted(() => load());
onUnmounted(() => controller.abort());
</script>

<template>
    <div class="inspector">
        <div class="controls">
            <button :disabled="busy" :aria-pressed="dismissed" @click="toggle">Dismissed</button>
            <button :disabled="busy" @click="load()">Reload links</button>
        </div>
        <p ref="status" role="status" tabindex="-1">
            {{ busy ? 'Checking links…' : notice }}
            <template v-if="page"> Map revision {{ page.rev }} · {{ page.links.length }}{{ page.more ? '+' : '' }} links</template>
        </p>
        <template v-if="page">
            <p v-if="!page.links.length">{{ dismissed ? 'No dismissed links for this evidence.' : 'No links found.' }}</p>
            <p v-else-if="dismissed">Undo restores a suggestion. Changed evidence can bring a match back.</p>
            <p v-else>Suggestions may be wrong. Confirming a link leaves the records and their outcomes unchanged.</p>
            <article v-for="row in page.links" :key="row.link" :class="row.standing">
                <strong>{{ labels[row.standing] }}</strong>
                <span v-if="row.event"> · event {{ row.event }}</span>
                <h4>{{ row.title }}</h4>
                <p>{{ row.why }}</p>
                <p v-if="row.terms.length">Shared words · {{ row.terms.join(', ') }}</p>
                <button v-if="other(row)" @click="emit('select', other(row)!)">Open record</button>
                <details>
                    <summary>Sources · {{ row.sources.length }}</summary>
                    <button v-for="source in row.sources" :key="source" @click="emit('inspect', source, $event)">{{ source }}</button>
                </details>
                <div v-if="row.standing === 'suggested'" class="controls">
                    <button @click="load({ row, action: 'confirm' })">Confirm</button>
                    <button @click="load({ row, action: 'reject' })">Reject</button>
                    <button @click="load({ row, action: 'hide' })">Hide match</button>
                </div>
                <button v-else-if="row.event && row.standing !== 'exact'" @click="load({ row, action: 'undo' })">Undo correction</button>
            </article>
            <p v-if="page.more">Only the first {{ page.links.length }} links are shown.</p>
        </template>
    </div>
</template>

<style scoped>
.inspector {
    color: var(--rack-text);
    padding-block: 8px;
}
article {
    margin-block: 14px;
    border-inline-start: 3px solid var(--rack-muted);
    padding: 6px 12px;
}
.exact {
    border-color: var(--fui-accent);
}
.suggested {
    border-inline-start-style: dashed;
}
.confirmed {
    border-inline-start: 5px double var(--color-accent-green);
}
h4 {
    margin: 6px 0;
}
.controls {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}
.inspector button,
summary {
    min-height: 44px;
    overflow-wrap: anywhere;
}
summary {
    line-height: 44px;
    cursor: pointer;
}
details button {
    display: block;
    margin-bottom: 6px;
}
button[aria-pressed='true'] {
    border-color: currentColor;
    background: var(--lit);
}
</style>
