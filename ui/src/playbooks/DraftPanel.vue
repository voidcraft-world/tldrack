<script setup lang="ts">
/** What a draft would change, and the picked step whole. What is marked, and what is loud: owned by `draft-view.ts` — see the
 *  note there. An agent wrote all of it, so it is drawn as text. */
import { computed } from 'vue';
import type { DraftView, FieldView, StepView } from './draft-view.ts';

const props = defineProps<{ view: DraftView; fresh: boolean; picked?: string }>();
defineEmits<{ select: [id: string] }>();
const MARKS = { added: 'New', changed: 'Changed', removed: 'Removed' };
const touched = computed(() =>
    props.fresh ? props.view.steps.filter(({ loud }) => loud.length) : props.view.steps.filter(({ change }) => change)
);
const own = computed(() => props.view.fields.flatMap(({ label, was }) => (was === null ? [] : label)));
const step = computed(() => props.view.steps.find(({ step: { id } }) => id === props.picked));
const parts = computed(() => {
    const whole: { title: string; change: StepView['change']; fields: FieldView[] }[] = [
        { title: 'The playbook', change: null, fields: props.view.fields },
    ];
    if (step.value)
        whole.unshift({ title: `${step.value.step.kind} step`, change: props.fresh ? null : step.value.change, fields: step.value.fields });
    return whole;
});
</script>

<template>
    <div class="draft">
        <h2>{{ fresh ? 'A new playbook' : 'What it changes' }}</h2>
        <p v-if="fresh">Read each step before you accept it. RUN approves what the steps say.</p>
        <p v-else-if="!touched.length">{{ view.counts }}.</p>
        <p v-if="own.length && !fresh">Of the playbook itself: {{ own.join(', ') }}.</p>
        <p v-for="line in view.loud" :key="line" class="loud">⚠ {{ line }}</p>
        <button
            v-for="one in touched"
            :key="one.step.id"
            class="touched"
            :aria-pressed="one.step.id === picked"
            @click="$emit('select', one.step.id)"
        >
            <span v-if="one.change && !fresh" class="mark" :class="one.change">{{ MARKS[one.change] }}</span>
            <strong>{{ one.step.title }}</strong>
            <span v-for="line in one.loud" :key="line" class="loud">⚠ {{ line }}</span>
        </button>
        <section v-for="part in parts" :key="part.title" :aria-label="part.title">
            <h2>
                {{ part.title }}<span v-if="part.change" class="mark" :class="part.change">{{ MARKS[part.change] }}</span>
            </h2>
            <dl>
                <div v-for="field in part.fields" :key="field.label" :class="{ differs: field.was !== null }">
                    <dt>{{ field.label }}<span v-if="field.was !== null" class="mark changed">Changed</span></dt>
                    <dd v-if="field.loud" class="loud">⚠ {{ field.loud }}</dd>
                    <dd v-if="field.was !== null" class="was"><b>Was</b> <span v-text="field.was" /></dd>
                    <dd><b v-if="field.was !== null">Now</b> <span class="now" v-text="field.now" /></dd>
                </div>
            </dl>
        </section>
    </div>
</template>

<style scoped>
.draft {
    line-height: 1.5;
    overflow-wrap: anywhere;
}
p {
    margin: 8px 0;
    color: var(--muted);
}
.touched {
    display: grid;
    gap: 4px;
    width: 100%;
    margin: 8px 0;
    padding: 10px;
    color: inherit;
    font: inherit;
    text-align: left;
    background: transparent;
    border: 1px solid var(--line);
    border-radius: 5px;
    cursor: pointer;
}
.touched:hover,
.touched[aria-pressed='true'] {
    background: var(--tint);
    border-color: var(--accent);
}
.loud {
    color: var(--warn);
    font-size: 13px;
    font-weight: 600;
}
section {
    margin-top: 22px;
    padding-top: 18px;
    border-top: 1px solid var(--line);
}
.mark {
    justify-self: start;
    color: var(--accent);
    font: 600 11px var(--fui-mono);
    text-transform: uppercase;
    letter-spacing: 0.05em;
}
h2 .mark,
dt .mark {
    margin-left: 8px;
}
.mark.added {
    color: var(--good);
}
.mark.removed {
    color: var(--warn);
}
dl {
    margin: 0;
}
dl > div {
    margin-top: 14px;
    padding-left: 10px;
    border-left: 3px solid transparent;
}
dl > .differs {
    border-color: var(--accent);
}
dt {
    font-weight: 600;
}
dd {
    margin: 2px 0 0;
}
dd span {
    white-space: pre-wrap;
}
dd b {
    margin-right: 6px;
    font: 600 11px var(--fui-mono);
    text-transform: uppercase;
}
.was {
    color: var(--muted);
}
.was span {
    text-decoration: line-through;
}
</style>
