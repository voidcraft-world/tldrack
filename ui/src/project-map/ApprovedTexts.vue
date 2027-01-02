<script setup lang="ts">
/** The texts that the operator approved or declined, the last version of each, with what of it does not hold now. */
import { defineAsyncComponent, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapProposal, MapProposalsReply } from '@tldrack/schemas/map-proposals.ts';
import { is_map_lost } from './case-client.ts';
import { decision_sender, holds_words, read_proposals, refused_as } from './proposal-client.ts';
import EraseButton from './EraseButton.vue';

const PlanHandoff = defineAsyncComponent(() => import('./PlanHandoff.vue'));
const PlaybookHandoff = defineAsyncComponent(() => import('./PlaybookHandoff.vue'));

const props = defineProps<{ project: string; goals: ReadonlyMap<string, string> }>();
const emit = defineEmits<{ failed: [error: unknown] }>();
const reply = shallowRef<MapProposalsReply>();
const message = ref('');
const busy = ref(false);
const status = ref<HTMLElement>();
const controller = new AbortController();
const { signal } = controller;
const decide = decision_sender();
/** The text that is being carried on. */
const handing = ref<string>();

/** One of the list as it was just read by itself. */
function seen(now: MapProposal) {
    if (reply.value)
        reply.value = { ...reply.value, proposals: reply.value.proposals.map((each) => (each.proposal === now.proposal ? now : each)) };
}

async function read(note = '') {
    message.value = note || 'Reading the texts…';
    try {
        const found = await read_proposals(props.project, signal);
        if (signal.aborted) return;
        reply.value = found;
        message.value = note || (found.proposals.length ? '' : 'No text was approved or declined yet.');
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        reply.value = undefined;
        message.value = 'Could not read the texts. Hide them and show them again.';
    }
}

async function take_back({ goal, question, target, version }: MapProposal) {
    if (busy.value) return;
    busy.value = true;
    const place = { project: props.project, goal, question, target: target && { plan: target.plan, step: target.step } };
    try {
        await decide(place, { if_version: version }, signal);
        if (!signal.aborted) await read('Taken back. The idea, the goal and the plan stay as they are.');
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        const why = refused_as(error);
        if (why === 'stale_rev') return await read('It changed since. Check what there is now.');
        message.value = why ? 'It cannot be taken back now.' : 'Unconfirmed. Press again to repeat the same press.';
    } finally {
        busy.value = false;
        await nextTick();
        if (!signal.aborted) status.value?.focus();
    }
}
onMounted(() => read());
onUnmounted(() => controller.abort());
</script>

<template>
    <div class="texts">
        <p ref="status" role="status" tabindex="-1">{{ message }}</p>
        <article v-for="each in reply?.proposals" :key="each.proposal">
            <p>
                <b>{{ each.act === 'approve' ? 'Approved · version ' + each.version : 'Declined' }}</b> ·
                {{ new Date(each.at * 1000).toLocaleString() }} · {{ goals.get(each.goal) ?? 'Another goal' }} ·
                {{ each.target ? 'step ' + each.target.step : 'a new plan' }}
            </p>
            <template v-if="each.act === 'approve'">
                <p>{{ holds_words(each) }}</p>
                <pre v-if="each.says">{{ each.says.text }}</pre>
                <details v-if="each.says">
                    <summary>Approval details</summary>
                    <p>{{ each.says.question }}</p>
                    <EraseButton :project="project" :item="{ ...each.says, id: each.proposal, rev: each.rev }" :version="each.version" />
                </details>
                <div class="map-bar">
                    <button
                        v-if="!each.broken.length || handing === each.proposal"
                        :aria-expanded="handing === each.proposal"
                        :disabled="busy"
                        @click="handing = handing === each.proposal ? undefined : each.proposal"
                    >
                        {{ handing === each.proposal ? 'Close' : each.target ? 'Add to the step…' : 'Start a plan…' }}
                    </button>
                    <button :disabled="busy" @click="take_back(each)">Take back</button>
                </div>
                <PlanHandoff
                    v-if="handing === each.proposal"
                    :key="each.version"
                    :project="project"
                    :proposal="each.proposal"
                    @seen="seen"
                    @failed="emit('failed', $event)"
                />
                <PlaybookHandoff
                    v-if="each.says && !each.broken.length"
                    :key="each.version"
                    :project="project"
                    :approval="each"
                    @failed="emit('failed', $event)"
                />
            </template>
            <EraseButton v-if="!each.says" :project="project" :item="{ id: each.proposal, rev: each.rev }" :version="each.version" />
        </article>
        <p v-if="reply?.more">{{ reply.more }} more are not listed.</p>
    </div>
</template>

<style scoped>
article {
    border-top: 1px solid var(--rack-muted);
    padding-block: 8px;
    overflow-wrap: anywhere;
}
p {
    margin: 6px 0;
}
pre {
    margin: 6px 0;
    padding: 8px;
    background: var(--rack-base);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
button {
    min-height: 44px;
}
</style>
