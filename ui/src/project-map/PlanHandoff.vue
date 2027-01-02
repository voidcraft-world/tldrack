<script setup lang="ts">
/**
 * One approved text, and what the operator does to carry it on. For a plan step that is a command that they run in a session of theirs, and
 * this page never runs it. For a plan that is not there yet it is NEW PLAN's box. Opening this reads and starts nothing. What has to hold when
 * the command writes: owned by `bridge/tldrack/project_map/handoff.py`, see the note there.
 */
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import { map_error_reply_schema } from '@tldrack/schemas/project-map.ts';
import {
    MAP_HANDOFF_OPS,
    map_show_note_reply_schema,
    map_show_note_request_schema,
    type MapShowNoteReply,
} from '@tldrack/schemas/map-handoff.ts';
import type { MapProposal } from '@tldrack/schemas/map-proposals.ts';
import { PLANS_PAGE } from '../config/pages.ts';
import { leave_brief } from '../plans/brief-door.ts';
import { write_clipboard } from '../utils/clipboard-write.ts';
import { is_map_lost, STALE_WORDS } from './case-client.ts';
import { MapFailure, send_map } from './client.ts';
import { holds_words } from './proposal-client.ts';

const props = defineProps<{ project: string; proposal: string }>();
const emit = defineEmits<{ failed: [error: unknown]; seen: [now: MapProposal] }>();

const reply = shallowRef<MapShowNoteReply>();
const message = ref('');
const status = ref<HTMLElement>();
const controller = new AbortController();
const { signal } = controller;

const now = computed(() => reply.value?.proposal);
const text = computed(() => now.value?.says?.text);
const holds = computed(() => now.value?.broken.length === 0);
const against = computed(() => reply.value?.evidence.filter(({ side }) => side === 'against') ?? []);
/** The reference is a digest (`MAP_DIGEST_RE`), so there is nothing in this to quote. */
const command = computed(() => `tldrack plan note --handoff ${now.value?.key}`);

async function look(note = '') {
    message.value = 'Reading it again…';
    try {
        const request = map_show_note_request_schema.parse({ op: 'show_note', project: props.project, proposal: props.proposal });
        const body = await send_map(request, MAP_HANDOFF_OPS.show_note === 'operator', signal, map_error_reply_schema);
        const found = map_show_note_reply_schema.safeParse(body);
        if (signal.aborted) return;
        if (!found.success || found.data.project.id !== props.project || found.data.proposal.proposal !== props.proposal)
            throw new MapFailure('fault');
        reply.value = found.data;
        message.value = note;
        emit('seen', found.data.proposal);
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        reply.value = undefined;
        message.value = 'Could not check this, so there is nothing to carry on yet.';
    }
}

async function check_again() {
    await look('Checked just now.');
    await nextTick();
    if (!signal.aborted) status.value?.focus();
}
async function copy(words: string, done: string) {
    message.value = (await write_clipboard(words)) ? done : 'The browser would not copy it. Select it and copy it by hand.';
    await nextTick();
    status.value?.focus();
}
async function open_new_plan() {
    await look();
    if (signal.aborted || !holds.value || text.value === undefined) return;
    if (leave_brief(text.value)) window.location.assign(new URL(PLANS_PAGE, window.location.href));
    else message.value = 'This browser keeps nothing for the next page. Copy the text, and paste it under NEW PLAN.';
}

onMounted(() => look());
onUnmounted(() => controller.abort());
</script>

<template>
    <section class="handoff" aria-label="Hand this text on">
        <p ref="status" role="status" tabindex="-1">{{ message }}</p>
        <template v-if="now">
            <p v-if="now.there" class="note">
                <b>Step {{ now.target?.step }} has this note.</b> Whoever reads its brief from now on sees it. Running the command again
                adds nothing.
            </p>
            <p v-else-if="!holds" class="note">
                <b>Not to be carried on.</b> {{ holds_words(now) }} Prepare the handoff again under Compare next checks.
            </p>
            <template v-else>
                <h5>Against it</h5>
                <article v-for="row in against" :key="row.ref">
                    <p>
                        <b>{{ row.title ?? 'Cannot be read now' }}</b>{{ row.said ? ' · ' + row.said : '' }}
                    </p>
                    <p v-if="row.reason">You read it so · {{ row.reason }}</p>
                    <small v-if="row.stale.length">Stale · {{ row.stale.map((why) => STALE_WORDS[why]).join(', ') }}</small>
                </article>
                <p v-if="!against.length">Nothing that you read is against it.</p>
                <p v-else>The text does not say this by itself.</p>

                <template v-if="now.target">
                    <h5>Add it to step {{ now.target.step }}</h5>
                    <p v-if="reply?.step">{{ reply.step.title }} · {{ reply.step.plan_title }} · {{ reply.step.state }}</p>
                    <pre aria-label="Exact text">{{ text }}</pre>
                    <p>
                        Run this in a session that works in this repository. It checks the approval and the step again, then adds the text
                        as one note, once. It starts nothing.
                    </p>
                    <code>{{ command }}</code>
                    <div class="map-bar">
                        <button class="go" @click="copy(command, 'Copied. Nothing was added yet: run it in a session.')">
                            Copy command
                        </button>
                        <button @click="check_again">Check again</button>
                    </div>
                </template>
                <template v-else>
                    <h5>Start a plan with it</h5>
                    <pre aria-label="Exact text">{{ text }}</pre>
                    <p>
                        NEW PLAN opens with this text, and you can change it there. Nothing is sent until you press there. The session that
                        gets it asks you its questions before it writes a step.
                    </p>
                    <div class="map-bar">
                        <button class="go" @click="open_new_plan">Open in NEW PLAN</button>
                        <button @click="copy(text ?? '', 'Copied the text.')">Copy text</button>
                    </div>
                </template>
            </template>
        </template>
        <button v-else-if="message && !message.startsWith('Reading')" @click="check_again">Try again</button>
    </section>
</template>

<style scoped>
.handoff {
    min-width: 0;
    margin-block: 8px;
    padding: 12px;
    border: 2px solid var(--fui-accent);
    overflow-wrap: anywhere;
}
h5 {
    margin: 12px 0 4px;
    font-size: 16px;
}
p {
    margin: 6px 0;
}
.note {
    border-inline-start: 4px solid currentColor;
    padding-inline-start: 8px;
}
article {
    border-inline-start: 6px double var(--rack-muted);
    margin-block: 8px;
    padding-inline-start: 10px;
}
pre,
code {
    display: block;
    margin: 6px 0;
    padding: 8px;
    background: var(--rack-base);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
button {
    min-height: 44px;
}
.go {
    border-color: var(--fui-accent);
    color: var(--fui-accent);
}
</style>
