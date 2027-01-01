<script setup lang="ts">
/** Every closed branch that something came against, on a press. Nothing here takes a slot of the day: owned by
 *  bridge/tldrack/project_map/revisit.py, see the note there. */
import { onUnmounted, ref, shallowRef } from 'vue';
import type { MapRevisitsReply } from '@tldrack/schemas/map-revisit.ts';
import { is_map_lost } from './case-client.ts';
import RevisitNotice from './RevisitNotice.vue';
import { read_revisits } from './revisit-client.ts';

/** `shown` are those that the page has in sight already. */
const props = defineProps<{ project: string; count: number; shown: readonly string[] }>();
const emit = defineEmits<{ open: [id: string, event: MouseEvent]; failed: [error: unknown] }>();
const open = ref(false);
const reply = shallowRef<MapRevisitsReply>();
const message = ref('');
const controller = new AbortController();
const { signal } = controller;
const others = () => reply.value?.notices.filter(({ branch }) => !props.shown.includes(branch.id)) ?? [];

async function toggle() {
    open.value = !open.value;
    if (!open.value) return;
    reply.value = undefined;
    message.value = 'Reading the closed choices…';
    try {
        const found = await read_revisits(props.project, signal);
        if (signal.aborted) return;
        reply.value = found;
        message.value = others().length ? '' : 'Nothing else came against a closed choice.';
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        message.value = 'Could not read the closed choices. Close this and open it again.';
    }
}
onUnmounted(() => controller.abort());
</script>

<template>
    <div class="revisits">
        <button :aria-expanded="open" aria-controls="map-revisits" @click="toggle">
            {{ open ? '−' : '+' }} Closed choices with newer evidence against them · {{ count }}
        </button>
        <div v-if="open" id="map-revisits">
            <p role="status">{{ message }}</p>
            <article v-for="notice in others()" :key="notice.key">
                <small v-if="notice.dismissed">You dismissed this</small>
                <h3>{{ notice.branch.title }}</h3>
                <RevisitNotice
                    :project="project"
                    :notice="notice"
                    @open="(id, event) => emit('open', id, event)"
                    @failed="emit('failed', $event)"
                />
            </article>
            <p v-if="reply?.more">{{ reply.more }} more are not listed.</p>
        </div>
    </div>
</template>

<style scoped>
button {
    min-height: 44px;
    text-align: left;
}
article {
    border-top: 1px solid var(--rack-muted);
    padding-block: 12px;
}
h3 {
    margin: 0;
    font-size: 16px;
}
</style>
