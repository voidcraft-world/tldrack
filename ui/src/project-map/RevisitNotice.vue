<script setup lang="ts">
/** One closed branch that something came against since. An invitation: what closes or opens a branch is not here (IdeaActions.vue). */
import { onUnmounted, ref } from 'vue';
import type { MapRevisitFact, MapRevisitNotice } from '@tldrack/schemas/map-revisit.ts';
import { case_words, is_map_lost, owner_page, STALE_WORDS, STATE_WORDS } from './case-client.ts';
import { MapFailure } from './client.ts';
import { CHECK_WORDS, CLOSED_WORDS, dismissal_sender, path_words, RELEVANCE_WORDS, repeats_words, TURN_WORDS } from './revisit-client.ts';

const props = defineProps<{ project: string; notice: MapRevisitNotice }>();
const emit = defineEmits<{ open: [id: string, event: MouseEvent]; failed: [error: unknown] }>();

const controller = new AbortController();
const { signal } = controller;
const send = dismissal_sender();
const dismissed = ref(props.notice.dismissed);
const busy = ref(false);
const message = ref('');
const date = (at: number) => new Date(at * 1000).toLocaleDateString();
const revision = (fact: MapRevisitFact) => (fact.revision ? 'at ' + fact.revision.slice(0, 12) : 'no revision recorded');
/** What the check is read from when that is the first fact, which may be a bug or a review on a page of its own. */
const page_of_check = () => {
    const fact = props.notice.facts.find(({ ref: id }) => id === props.notice.check.ref);
    return fact ? owner_page(fact) : null;
};

/** The notice stays where it is, so that the same button takes the press back. */
async function toggle() {
    if (busy.value) return;
    busy.value = true;
    message.value = '';
    try {
        await send(props.project, props.notice, !dismissed.value, signal);
        if (signal.aborted) return;
        dismissed.value = !dismissed.value;
        message.value = dismissed.value
            ? 'Dismissed. This evidence does not come up again. A different test would.'
            : 'Brought back. It can come up again.';
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        const code = error instanceof MapFailure ? error.code : 'fault';
        if (code === 'bad_transition' || code === 'unknown_ref') message.value = 'The evidence changed since. Refresh, then look again.';
        else if (code === 'full') message.value = 'This project has all the dismissals that it may have.';
        else message.value = 'Unconfirmed. Press again to repeat the same press.';
    } finally {
        busy.value = false;
    }
}
onUnmounted(() => controller.abort());
</script>

<template>
    <div class="notice" :data-branch="notice.branch.id" :data-dismissed="dismissed">
        <div class="part">
            <h4>{{ CLOSED_WORDS[notice.branch.state] }} {{ date(notice.branch.at) }} · still so</h4>
            <p v-if="notice.branch.answer" class="said">{{ notice.branch.answer }}</p>
            <p v-if="notice.branch.reason" class="said"><b>Because</b> · {{ notice.branch.reason }}</p>
            <p v-else-if="!notice.branch.answer">No reason was written down.</p>
            <p v-if="notice.branch.revisit" class="said"><b>You wanted to look again</b> · {{ notice.branch.revisit }}</p>
            <p class="quiet">
                For {{ notice.goals.map(({ title }) => title).join(', ')
                }}<template v-if="notice.also.length">
                    · the same evidence is against {{ notice.also.map(({ title }) => title).join(', ')
                    }}<template v-if="notice.more.also"> and {{ notice.more.also }} more</template></template
                >
            </p>
        </div>
        <div class="part new">
            <h4>Came after that</h4>
            <div v-for="fact in notice.facts" :key="fact.ref" :data-fact="fact.ref" :class="{ quiet: fact.known && !dismissed }">
                <p class="said">
                    <b>{{ fact.said ?? fact.title }}</b>
                </p>
                <p>
                    <template v-if="fact.said">{{ fact.title }} · </template>{{ fact.conditions ?? 'no conditions recorded' }} ·
                    {{ revision(fact) }} · {{ date(fact.at) }}
                </p>
                <p v-if="fact.known && !dismissed">You dismissed this one before.</p>
                <p v-for="why in fact.stale" :key="why"><b>Stale</b> · {{ STALE_WORDS[why] }}</p>
                <p v-for="path in fact.paths" :key="path.by + path.case">{{ path_words(path) }}</p>
                <p v-if="repeats_words(fact)">{{ repeats_words(fact) }}</p>
                <a v-if="owner_page(fact)" :href="owner_page(fact)!">Open {{ fact.kind }}</a>
                <button v-else :data-shown="fact.ref" @click="emit('open', fact.ref, $event)">Open {{ fact.kind }} →</button>
            </div>
            <p v-if="notice.more.facts">{{ notice.more.facts }} more are not shown.</p>
            <p class="quiet">{{ RELEVANCE_WORDS[notice.order.relevance] }}</p>
        </div>
        <div v-if="notice.missing.length" class="part">
            <h4>Still not shown</h4>
            <ul>
                <li v-for="each in notice.missing" :key="each.case">
                    {{ case_words(each) }} · {{ STATE_WORDS[each.state].toLowerCase()
                    }}<template v-if="each.stale"> · {{ each.stale }} stale</template>
                </li>
            </ul>
            <p v-if="notice.more.missing">{{ notice.more.missing }} more are not listed.</p>
        </div>
        <div class="part">
            <h4>Next check</h4>
            <p class="said">{{ CHECK_WORDS[notice.check.kind] }} · {{ notice.check.text ?? 'Not specified' }}</p>
            <p>If it goes against this choice, {{ TURN_WORDS[notice.turn] }}. If not, keep it as it is.</p>
            <div class="controls">
                <a v-if="page_of_check()" class="check" :href="page_of_check()!">Inspect check →</a>
                <button v-else class="check" :data-shown="notice.check.ref" @click="emit('open', notice.check.ref, $event)">
                    Inspect check →
                </button>
                <button class="dismiss" :aria-disabled="busy" @click="toggle">
                    {{ dismissed ? 'Bring it back' : 'Dismiss this evidence' }}
                </button>
            </div>
        </div>
        <p role="status">{{ message }}</p>
    </div>
</template>

<style scoped>
.part {
    margin-block: 10px;
    border-inline-start: 3px solid var(--rack-muted);
    padding-inline-start: 12px;
}
.new {
    border-color: var(--fui-accent);
}
.new > div + div {
    margin-top: 12px;
}
h4 {
    margin: 0 0 4px;
    font: 700 14px var(--fui-mono);
}
p {
    margin: 4px 0;
}
.said,
li {
    overflow-wrap: anywhere;
}
.said {
    white-space: pre-wrap;
}
.quiet {
    color: var(--rack-muted);
}
ul {
    margin: 4px 0;
    padding-inline-start: 20px;
}
.controls {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}
button,
a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
    text-align: left;
}
a,
.check {
    color: var(--fui-accent);
}
.check {
    border-color: currentColor;
}
</style>
