<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import { MAP_DIGEST_MAX, type MapDigestReply, type MapWorthKind } from '@tldrack/schemas/map-digest.ts';
import type { Result } from '@tldrack/schemas/project-map.ts';
import { digest_call, mark_seen } from './card-client.ts';

const props = defineProps<{
    project: string;
    selected: string | null;
    /** A session or run supplies its own results, including those outside today's list. */
    results?: Result[];
    run_rev?: number;
    opening?: Promise<MapDigestReply | null>;
}>();
const emit = defineEmits<{ loaded: [rev: number]; select: [id: string, rev: number]; failed: [error: unknown] }>();
const reasons: Record<MapWorthKind, string> = {
    assumption: 'Challenges an assumption',
    criterion: 'The criterion changed',
    trade_off: 'What could change',
};
const digest = shallowRef<MapDigestReply>();
const limit = ref(0);
const busy = ref(false);
const seen = ref(new Set<string>());
const pending = new AbortController();
const { signal } = pending;

async function read(change?: number): Promise<void> {
    busy.value = true;
    try {
        const increase = change !== undefined && digest.value && change > digest.value.limit;
        if (change !== undefined) await digest_call({ op: 'digest_limit', limit: change }, signal);
        const reply = await (change === undefined && props.opening
            ? props.opening
            : digest_call({ op: increase ? 'allocate_slots' : 'digest', project: props.project }, signal));
        if (!reply || signal.aborted) return;
        digest.value = props.run_rev !== undefined && props.run_rev !== reply.rev ? { ...reply, entries: [] } : reply;
        limit.value = reply.limit;
        emit('loaded', reply.rev);
        seen.value = new Set(digest.value.entries.filter((item) => item.seen_at !== null).map(({ card }) => card.id));
    } catch (error) {
        if (!signal.aborted) emit('failed', error);
    } finally {
        busy.value = false;
    }
}

const rows = computed(() => {
    const entries = digest.value?.entries ?? [];
    return (props.results ?? entries.map((item) => item.card)).map((card) => {
        const match = entries.find((item) => item.card.id === card.id && item.card.rev === card.rev);
        const why = match?.why;
        return {
            card,
            label: why ? reasons[why.kind] : card.card?.next?.changes ? reasons.trade_off : 'Result',
            reason: why?.text ?? card.card?.next?.changes ?? card.reason,
        };
    });
});

function seen_card(id: string, rev: number): void {
    if ((props.run_rev ?? digest.value?.rev) === rev) seen.value.add(id);
}
defineExpose({ seen_card });

async function open(card: Result): Promise<void> {
    const reply = digest.value;
    if (!reply || busy.value) return;
    const closing = props.selected === card.id;
    const rev = props.run_rev ?? reply.rev;
    emit('select', card.id, rev);
    if (!props.results || closing || !card.card || seen.value.has(card.id)) return;
    try {
        if ((await mark_seen(props.project, card.id, rev, signal)) && !signal.aborted) seen_card(card.id, rev);
    } catch (error) {
        if (!signal.aborted) emit('failed', error);
    }
}

onMounted(() => read());
onBeforeUnmount(() => pending.abort());
</script>

<template>
    <div class="digest" :aria-busy="busy">
        <p v-if="!digest" role="status">Reading results…</p>
        <template v-else>
            <form v-if="!results" @submit.prevent="read(limit)">
                <strong>{{ digest.day }}</strong>
                <label>
                    Daily limit across all projects
                    <select v-model="limit" :disabled="busy">
                        <option v-for="n in MAP_DIGEST_MAX + 1" :key="n" :value="n - 1">{{ n - 1 }}</option>
                    </select>
                </label>
                <button type="submit" :disabled="busy || limit === digest.limit">Save limit</button>
            </form>
            <p v-if="!rows.length && !results" role="status">
                {{ digest.limit === 0 ? 'The daily limit is 0.' : 'No card surfaced here today.' }} All results are under TURN CARDS.
            </p>
            <div v-for="{ card, label, reason } in rows" :key="card.id">
                <button
                    class="summary"
                    :data-shown="card.id"
                    :disabled="busy"
                    :aria-current="selected === card.id"
                    :aria-expanded="results ? selected === card.id : undefined"
                    @click="open(card)"
                >
                    <span class="reason">{{ label }}<template v-if="seen.has(card.id)"> · Seen</template></span>
                    <span v-if="reason">{{ reason }}</span>
                    <strong>{{ card.outcome ?? 'No outcome recorded' }}</strong>
                    <span class="title"
                        >{{ card.title }} · {{ card.card?.standing ?? card.proof.kind }} ·
                        {{ results && selected === card.id ? 'Hide details ↑' : 'Details and evidence ↓' }}</span
                    >
                </button>
                <slot v-if="selected === card.id" :card="card" />
            </div>
        </template>
    </div>
</template>

<style scoped>
.digest {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
    padding: 0 14px 10px;
    overflow-wrap: anywhere;
}
form,
label {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
}
.digest .summary {
    display: grid;
    gap: 4px;
    width: 100%;
    padding: 12px;
    background: var(--rack-base);
    color: var(--rack-text);
    border: 1px solid var(--rack-muted);
    border-radius: 5px;
    text-align: left;
    cursor: pointer;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font:
        16px/1.4 system-ui,
        sans-serif;
}
.summary[aria-current='true'] {
    border-inline-start: 4px solid var(--fui-accent);
    padding-inline-start: 9px;
}
.reason {
    color: var(--fui-accent);
    font-weight: 700;
}
.title {
    font-size: 14px;
    color: var(--rack-muted);
}
</style>
