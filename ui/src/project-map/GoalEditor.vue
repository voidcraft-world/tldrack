<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import { MAP_LINE_MAX, type Idea } from '@tldrack/schemas/project-map.ts';
import { map_create_goal_request_schema, map_goal_receipt_schema, MAP_GOALS_OPEN } from '@tldrack/schemas/map-goals.ts';
import {
    map_idea_links_schema,
    map_idea_links_request_schema,
    map_attach_finding_schema,
    map_link_idea_schema,
    map_link_receipt_schema,
    type MapIdeaLinks,
} from '@tldrack/schemas/map-idea-links.ts';
import { new_press } from '../utils/new-press.ts';
import SafeLink from '../findings-page/SafeLink.vue';
import { idea_hash } from './address.ts';
import { send_map, MapFailure } from './client.ts';
import { idea_word } from './record-words.ts';

const props = defineProps<{ idea: Idea; has_memory: boolean }>();
const emit = defineEmits<{ refresh: []; failed: [error: unknown] }>();
const controller = new AbortController();
const { signal } = controller;
const page = shallowRef<MapIdeaLinks>();
const busy = ref(false);
const notice = ref('');
const status = ref<HTMLElement>();
const goal = ref('');
const title = ref('');
const finding = ref('');
const selected = computed(() => page.value?.questions[0]);
const available = computed(() =>
    page.value?.goals.filter((item) => MAP_GOALS_OPEN.some((state) => state === item.state) && !selected.value?.goals.includes(item.id))
);
const linked = computed(() => page.value?.goals.filter(({ id }) => selected.value?.goals.includes(id)));
const target = { project: props.idea.project, idea: props.idea.id };
const stale = ref(false);
type Action = 'create_goal' | 'link_idea' | 'attach_finding';
type Press = { op: Action; press: string };
const retry = shallowRef<Press>();

function request(op: Action): Press | undefined {
    const press = new_press();
    const change = { ...target, if_rev: props.idea.rev, press, op };
    const result =
        op === 'create_goal'
            ? map_create_goal_request_schema.safeParse({
                  op,
                  project: target.project,
                  press,
                  state: 'draft',
                  reason: null,
                  says: {
                      title: title.value.trim(),
                      owner: null,
                      intent: null,
                      cases: [],
                      exclusions: [],
                      revisit: null,
                      features: [],
                      plans: [],
                      decisions: [],
                  },
              })
            : op === 'link_idea'
              ? map_link_idea_schema.safeParse({
                    ...change,
                    goal: goal.value,
                    goal_rev: available.value?.find((item) => item.id === goal.value)?.rev,
                })
              : map_attach_finding_schema.safeParse({ ...change, finding: finding.value.trim() });
    return result.data;
}

async function load(action?: Action) {
    if (busy.value || signal.aborted) return;
    busy.value = true;
    notice.value = '';
    try {
        if (action) {
            const body = retry.value ?? request(action);
            if (!body) {
                notice.value = action === 'attach_finding' ? 'Enter a finding ID like f-0123456789ab.' : 'Check the goal and try again.';
                return;
            }
            retry.value = body;
            const answer = await send_map(body, true, signal);
            if (body.op === 'create_goal') {
                const saved = map_goal_receipt_schema.safeParse(answer);
                if (!saved.success || saved.data.goals.length !== 1) throw new MapFailure('fault');
                goal.value = saved.data.goals[0].id;
                title.value = '';
                notice.value = 'Draft saved. Link this question when ready.';
            } else {
                if (!map_link_receipt_schema.safeParse(answer).success) throw new MapFailure('fault');
                if (body.op === 'link_idea') goal.value = '';
                else finding.value = '';
                notice.value = 'Link saved. The question still has its own decision.';
            }
            retry.value = undefined;
        }
        const asked = map_idea_links_request_schema.parse({ op: 'idea_links', ...target });
        const reply = map_idea_links_schema.safeParse(await send_map(asked, true, signal));
        if (!reply.success || reply.data.project !== target.project || reply.data.idea !== target.idea) throw new MapFailure('fault');
        if (reply.data.questions[0].idea.rev !== props.idea.rev) throw new MapFailure('stale_rev');
        if (!signal.aborted) page.value = reply.data;
    } catch (error) {
        if (signal.aborted) return;
        page.value = undefined;
        const code = error instanceof MapFailure ? error.code : 'fault';
        if (code !== 'fault') retry.value = undefined;
        if (['off', 'unknown_project', 'unplaced', 'not_operator'].includes(code)) {
            emit('failed', error);
            return;
        }
        stale.value = code === 'stale_rev' || code === 'bad_transition';
        if (stale.value) notice.value = 'Changed elsewhere. Refresh and review before linking.';
        else if (retry.value) notice.value = 'Save unconfirmed. Retry checks the same press.';
        else if (code === 'unknown_ref') notice.value = 'That link is unavailable in this project.';
        else notice.value = 'Could not verify links. Reload to check the current state.';
    } finally {
        busy.value = false;
        if (action) await nextTick(() => status.value?.focus());
    }
}

onMounted(() => load());
onUnmounted(() => controller.abort());
</script>

<template>
    <div class="links">
        <p ref="status" tabindex="-1" role="status">{{ busy ? 'Checking links…' : notice }}</p>
        <button v-if="stale" @click="emit('refresh')">Refresh idea</button>
        <button v-else-if="retry" :disabled="busy" @click="load(retry.op)">Retry save</button>
        <button v-else-if="!page && !busy" @click="load()">Reload links</button>
        <template v-if="page">
            <section v-for="item in linked" :key="item.id">
                <h4>{{ item.title }}</h4>
                <p>Goal · {{ item.state }} · operator · r{{ item.rev }}</p>
                <p v-if="item.reason">{{ item.reason }}</p>
                <p v-if="item.owner">Owner · <SafeLink :text="item.owner" /></p>
                <div v-for="row in page.questions.filter((q) => q.goals.includes(item.id))" :key="row.idea.id" class="question">
                    <b
                        >Question · {{ idea_word(row.idea.state) }} ·
                        {{ row.idea.actor.kind === 'session' ? row.idea.actor.name : row.idea.actor.kind }}</b
                    >
                    <p v-if="row.idea.id === idea.id">{{ row.idea.title }}</p>
                    <a v-else :href="idea_hash(idea.project, row.idea.id)">{{ row.idea.title }} →</a>
                    <p v-if="row.idea.reason">{{ row.idea.reason }}</p>
                    <p v-if="row.idea.revisit">Revisit when · {{ row.idea.revisit }}</p>
                    <template v-if="has_memory">
                        <div v-for="bug in row.findings" :key="bug.id" class="defect">
                            <b>Defect · {{ bug.state }} · {{ bug.actor }}</b>
                            <p>{{ bug.title }}</p>
                            <p v-if="bug.reason">{{ bug.reason }}</p>
                            <a :href="'#finding=' + bug.id">Finding history · {{ bug.id }} →</a>
                        </div>
                    </template>
                </div>
            </section>
            <template v-if="!linked?.length">
                <p>This question has no goal yet.</p>
                <template v-if="has_memory">
                    <a v-for="bug in selected?.findings" :key="bug.id" :href="'#finding=' + bug.id"
                        >Defect · {{ bug.state }} · {{ bug.title }} →</a
                    >
                </template>
            </template>
            <form v-if="available?.length" @submit.prevent="load('link_idea')">
                <label
                    >Goal
                    <select v-model="goal" required :disabled="busy">
                        <option value="">Choose a goal</option>
                        <option v-for="choice in available" :key="choice.id" :value="choice.id">
                            {{ choice.title }} · {{ choice.state }} · {{ choice.id.slice(-6) }}
                        </option>
                    </select>
                </label>
                <button :disabled="busy || !goal">Link question</button>
            </form>
            <form @submit.prevent="load('create_goal')">
                <label>New goal title<input v-model="title" required :maxlength="MAP_LINE_MAX" :disabled="busy" /></label>
                <button :disabled="busy || !title.trim()">Save draft goal</button>
            </form>
            <form v-if="has_memory && page.findings_on" @submit.prevent="load('attach_finding')">
                <p>Only link a defect already reported in this project's runs. Its decisions stay in FINDINGS.</p>
                <label
                    >Existing finding ID<input
                        v-model="finding"
                        placeholder="f-0123456789ab"
                        required
                        :disabled="busy"
                        autocapitalize="none"
                /></label>
                <button :disabled="busy || !finding.trim()">Link finding</button>
            </form>
            <button :disabled="busy" @click="load()">Reload links</button>
        </template>
    </div>
</template>

<style scoped>
.links {
    overflow-wrap: anywhere;
}
section,
form {
    margin-bottom: 14px;
    padding: 12px;
    background: var(--rack-base);
    border-radius: 6px;
}
h4,
p {
    margin: 0 0 6px;
}
.question,
.defect {
    border-left: 3px solid var(--fui-accent);
    padding-left: 10px;
    margin-top: 12px;
}
.defect {
    border-color: var(--rack-muted);
}
form {
    display: flex;
    align-items: end;
    flex-wrap: wrap;
    gap: 8px;
}
label {
    display: grid;
    flex: 1 1 180px;
    min-width: 0;
    gap: 4px;
}
select,
input,
button {
    min-width: 0;
    min-height: 44px;
    box-sizing: border-box;
    font: inherit;
    color: inherit;
    background: var(--rack-surface);
    border: 1px solid var(--rack-muted);
    border-radius: 4px;
    padding: 8px;
}
button,
select {
    cursor: pointer;
}
a {
    display: block;
    padding: 10px 0;
    color: var(--fui-accent);
}
</style>
