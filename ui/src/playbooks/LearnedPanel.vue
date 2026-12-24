<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { PLAYBOOK_KEEP_MAX, type PlaybookRun } from '@tldrack/schemas/playbooks';
import type { Book, PlaybooksDesk } from './playbooks-client.ts';

const props = defineProps<{ book: Book; run: PlaybookRun; desk: PlaybooksDesk }>();
const hidden = ref(false);
const busy = computed(() => !!props.book.acting || !props.book.offers_ready);
const too_many = computed(() => props.run.learned.length > PLAYBOOK_KEEP_MAX);
const latest = computed(() => props.run.taught[0]);
const added = ref<string[]>([]);
const titles = computed(() => new Map(props.run.body.steps.map(({ id, title }) => [id, title])));

// The offers exclude what was added. Compare the actual versions, since the playbook may have changed during the run.
watch(
    () => latest.value?.rev,
    async (_, __, on_cleanup) => {
        added.value = [];
        const version = latest.value;
        if (!version?.previous) return;
        let stale = false;
        on_cleanup(() => {
            stale = true;
        });
        const { desk, run, book } = props;
        const [before, after] = await Promise.all([
            version.previous === run.playbook_rev ? run.body : desk.version_body(run.playbook, version.previous),
            version.rev === book.rev && book.editor && book.save.status === 'saved'
                ? book.editor.body
                : desk.version_body(run.playbook, version.rev),
        ]);
        if (stale || !before || !after) return;
        for (const step of after.steps) {
            const old = before.steps.find(({ id }) => id === step.id);
            if (step.kind !== 'agent' || old?.kind !== 'agent') continue;
            for (const name of ['caveats', 'usual'] as const) {
                for (const line of step[name]) {
                    if (old[name].includes(line)) continue;
                    added.value.push(`${step.title} · ${name === 'usual' ? 'Sub-step' : 'Caveat'} — ${line}`);
                }
            }
        }
    },
    { immediate: true }
);
</script>

<template>
    <div class="learned">
        <h2>What this run learned</h2>
        <template v-if="latest">
            <div class="actions">
                <strong>{{ latest.by === 'run' ? 'Added automatically' : 'Kept' }} · v{{ latest.rev }}</strong>
                <button
                    v-if="latest.rev === book.rev && latest.previous"
                    class="board-btn"
                    :disabled="busy"
                    @click="desk.bring_back(book.key, latest.previous)"
                >
                    UNDO
                </button>
            </div>
            <p v-for="(line, index) in added" :key="index">{{ line }}</p>
            <p v-if="latest.rev === book.rev && book.editor?.body.learn === 'auto'" class="hint">A later run may add it again.</p>
            <p v-else-if="latest.rev < book.rev" class="hint">The playbook has changed since. See History → Versions.</p>
        </template>
        <template v-if="run.learned.length && !hidden">
            <div v-for="(item, index) in run.learned" :key="index" class="offer">
                <span>{{ titles.get(item.step) }} · {{ item.kind === 'usual' ? 'Sub-step' : 'Caveat' }}</span>
                <div>{{ item.text }}</div>
                <button class="board-btn" :disabled="busy" @click="desk.learn(book.key, [item])">KEEP</button>
            </div>
            <p v-if="too_many" class="hint">Keep individual lines until {{ PLAYBOOK_KEEP_MAX }} or fewer remain.</p>
            <div class="actions">
                <button class="board-btn" :disabled="busy || too_many" @click="desk.learn(book.key, run.learned)">KEEP ALL</button>
                <button class="board-btn" :disabled="!!book.acting" @click="hidden = true">NOT NOW</button>
            </div>
        </template>
        <button v-else-if="hidden && run.learned.length" class="board-btn" @click="hidden = false">Show suggestions</button>
        <p v-else-if="!latest" class="hint">Nothing new to keep.</p>
    </div>
</template>

<style scoped>
.learned {
    border-bottom: 1px solid var(--line);
    padding-bottom: 18px;
    margin-bottom: 20px;
    line-height: 1.5;
    overflow-wrap: anywhere;
}
.actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 12px;
}
strong {
    color: var(--good);
}
.offer {
    background: var(--tint);
    padding: 12px;
    border-radius: 5px;
    margin-top: 10px;
}
.offer div {
    margin: 6px 0;
}
span {
    font-weight: 600;
    color: var(--accent);
}
button {
    min-height: 38px;
}
.hint,
span {
    font-size: 13px;
}
.hint {
    color: var(--muted);
}
p {
    margin: 6px 0;
}
</style>
