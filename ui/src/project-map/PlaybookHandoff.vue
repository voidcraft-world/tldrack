<script setup lang="ts">
/** Release only a command. The pane submits, and PLAYBOOKS owns every later edit and decision. */
import { computed, nextTick, onUnmounted, ref, shallowRef } from 'vue';
import type { MapProposal } from '@tldrack/schemas/map-proposals.ts';
import {
    type BookChoice,
    choices_request,
    choices_reply,
    prepare_request,
    prepared,
    delivery_request,
    receipt,
} from '@tldrack/schemas/map-playbook.ts';
import { PLAYBOOKS_PAGE } from '../config/pages.ts';
import { PLAYBOOKS_WINDOW } from '../playbooks/run-address.ts';
import { is_map_lost } from './case-client.ts';
import { send_map } from './client.ts';
import { refused_as } from './proposal-client.ts';

const props = defineProps<{ project: string; approval: MapProposal }>();
const emit = defineEmits<{ failed: [error: unknown] }>();
const controller = new AbortController();
const { signal } = controller;
onUnmounted(() => controller.abort());
const choices = shallowRef<BookChoice[]>([]);
const selection = ref('');
const selected = computed(() => choices.value.find((row) => row.choice === selection.value));
const handle = ref('');
const draft = ref('');
const message = ref('');
const busy = ref(false);
const destination = ref<HTMLSelectElement>();
const line = ref<HTMLTextAreaElement>();
const review = ref<HTMLAnchorElement>();
const status = ref<HTMLElement>();
const command = computed(() => `tldrack map playbook-draft ${props.project} ${handle.value}`);

async function request(action: 'choose' | 'release' | 'receipt') {
    if (busy.value) return;
    busy.value = true;
    const { project, approval } = props;
    const send = (body: object) => send_map(body, true, signal);
    message.value = 'Checking…';
    try {
        if (action === 'choose') {
            const asked = choices_request.parse({ op: 'playbook_choices', project });
            choices.value = choices_reply.parse(await send(asked)).choices;
            message.value = choices.value.length ? '' : 'No active playbook uses only saved directories in this project.';
        } else if (action === 'release') {
            const asked = prepare_request.parse({
                op: 'prepare_playbook_draft',
                project,
                proposal: approval.proposal,
                version: approval.version,
                choice: selection.value,
            });
            handle.value = prepared.parse(await send(asked)).handle;
            message.value = 'Command ready. Nothing has been submitted.';
        } else {
            const asked = delivery_request.parse({ op: 'playbook_receipt', project, handle: handle.value });
            draft.value = receipt.parse(await send(asked)).draft ?? '';
            message.value = draft.value ? 'Draft submitted. The saved procedure and any open run are unchanged.' : 'No receipt yet.';
        }
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        const code = refused_as(error);
        if (code === 'stale_rev') message.value = 'The text, playbook or directory changed. Reopen the texts and check again.';
        else if (code === 'bad_transition') message.value = 'PLAYBOOKS is off.';
        else if (code === 'unknown_ref') message.value = 'Command expired. Check PLAYBOOKS before preparing another.';
        else if (code === 'full') message.value = 'Too many pending commands. Try again in ten minutes.';
        else if (code === 'invalid')
            message.value = 'The check does not fit. Shorten the text and approve it again, or choose another playbook.';
        else message.value = 'Could not confirm. Try again.';
    } finally {
        busy.value = false;
        await nextTick();
        const target = action === 'choose' ? destination.value : action === 'release' ? line.value : review.value;
        (target ?? status.value)?.focus();
    }
}
</script>

<template>
    <div class="handoff" role="group" aria-label="Playbook draft">
        <button v-if="!choices.length" :disabled="busy" @click="request('choose')">Choose a playbook</button>
        <template v-else>
            <label
                >Playbook and saved directory
                <select ref="destination" v-model="selection" :disabled="busy || !!handle">
                    <option value="" disabled>Choose…</option>
                    <option v-for="row in choices" :key="row.choice" :value="row.choice">
                        {{ row.title }} · v{{ row.rev }} · {{ row.directory }}
                    </option>
                </select>
            </label>
            <template v-if="selected">
                <p>
                    <b>{{ selected.title }}</b> · {{ selected.book }} · version {{ selected.rev }}<br />{{ selected.directory }}
                </p>
                <p>
                    Add “Check the result” after all steps, using the approved text above. The step tells the agent to ask first. You can
                    edit the draft in PLAYBOOKS before accepting it.
                </p>
                <button v-if="!handle" :disabled="busy" @click="request('release')">Prepare command</button>
            </template>
        </template>
        <p ref="status" tabindex="-1" role="status">{{ message }}</p>
        <a v-if="draft" ref="review" :href="PLAYBOOKS_PAGE + '#draft=' + draft" :target="PLAYBOOKS_WINDOW"
            >Review {{ draft }} in PLAYBOOKS</a
        >
        <template v-else-if="handle">
            <p>Run this within ten minutes in a rack pane for this project. That session will be the author. Retry in the same pane.</p>
            <textarea
                ref="line"
                class="map-field"
                aria-label="Submission command"
                :value="command"
                rows="4"
                readonly
                @focus="line?.select()"
            />
            <button :disabled="busy" @click="request('receipt')">Check receipt</button>
        </template>
    </div>
</template>

<style scoped>
.handoff {
    margin-block: 10px;
    padding-inline-start: 10px;
    border-inline-start: 2px solid var(--rack-muted);
    overflow-wrap: anywhere;
}
.handoff :is(button, select, a) {
    min-height: 44px;
}
select,
textarea {
    display: block;
    width: 100%;
    box-sizing: border-box;
    margin-block: 6px;
}
textarea {
    font: 14px/1.4 var(--fui-mono);
    resize: vertical;
}
a {
    display: flex;
    align-items: center;
    color: var(--fui-accent);
}
p:empty {
    margin: 0;
}
</style>
