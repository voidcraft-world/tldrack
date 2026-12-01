<script setup lang="ts">
/**
 * The REPO view's verb bar: the four big buttons, the readout line above them, the plan sheet a
 * first press opens, the walk's progress line, the ARCHIVED fold (DELETE ABSORBED's undo) and the
 * repository chips. What each says and which press it takes: `repo-verbs.ts` — see the note there.
 *
 * Every press leaves as one `repo` event whose value is the JSON request the repo owner parses
 * (`engine/terminal/repo-payload.ts` owns the request); nothing here writes, and the owner
 * re-plans from a fresh read before it does.
 */
import { computed, ref, watch } from 'vue';
import { useArmedAction } from '../composables/useArmedAction.ts';
import type { RepoPayload, RepoPlanVerb, RepoRequest } from '../engine/terminal/repo-payload.ts';
import {
    repo_arm_next,
    repo_arm_start,
    repo_chips,
    repo_progress,
    repo_readout,
    repo_restores,
    repo_sheet_of,
    repo_value,
    repo_verbs,
    type RepoArm,
    type RepoChip,
    type RepoRestoreItem,
    type RepoVerbItem,
} from './repo-verbs.ts';

const props = defineProps<{ view: RepoPayload | null; usable: boolean }>();
const emit = defineEmits<{ (event: 'repo', value: string): void }>();

// No timer: the arm lives while its sheet is open, and `repo_arm_next` drops it (`repo-verbs.ts`).
const arm = useArmedAction(null);
/** What the arm read at its first press, beside the latch's key. */
const hold = ref<RepoArm | null>(null);

/** The verb that reads `RUN …`: armed, and its sheet has been on screen. */
const armed_verb = computed<RepoPlanVerb | null>(() => {
    const current = hold.value;
    return current !== null && current.seen && arm.armed.value === current.verb ? current.verb : null;
});
const waiting = computed(() => hold.value !== null && !hold.value.seen && arm.armed.value === hold.value.verb);

const items = computed(() => repo_verbs(props.view, armed_verb.value, props.usable));
const readout = computed(() => repo_readout(props.view));
const sheet = computed(() => repo_sheet_of(props.view));
const progress = computed(() => repo_progress(props.view));
const restores = computed(() => repo_restores(props.view, props.usable));
const chips = computed(() => repo_chips(props.view, props.usable));
const notice = computed(() => props.view?.notice ?? null);

// Every new view, and every change in whether the rack answers, re-asks whether the arm holds.
watch([() => props.view, () => props.usable], ([view, usable]) => {
    const current = hold.value;
    const next = current === null ? null : repo_arm_next(current, view, usable);
    hold.value = next;
    arm.retain(next === null ? [] : [next.verb]);
});

function send(request: RepoRequest): void {
    emit('repo', repo_value(request));
}

function press(item: RepoVerbItem): void {
    if (item.press === 'none') return;
    if (item.id === 'fetch' || item.id === 'prune') {
        send({ verb: item.id });
        return;
    }
    const verb = item.id;
    // Armed and its sheet not yet drawn: a plan nobody saw is not confirmed, so this press waits.
    if (waiting.value && hold.value?.verb === verb) return;
    const start = repo_arm_start(props.view, verb, props.usable);
    if (start === null) return;
    const result = arm.press(verb, () => send({ verb }));
    if (result === 'armed') {
        hold.value = start;
        send({ verb: 'plan', plan: verb });
    } else {
        hold.value = null;
    }
}

/** The sheet's ✕ and Escape: the plan comes down, and the arm with it. */
function cancel(): void {
    arm.disarm();
    hold.value = null;
    send({ verb: 'plan', plan: null });
}

function on_escape(event: KeyboardEvent): void {
    if (sheet.value === null) return;
    event.stopPropagation();
    cancel();
}

function restore(item: RepoRestoreItem): void {
    if (item.press === 'send') send({ verb: 'restore', branch: item.branch });
}

function pick(chip: RepoChip): void {
    if (chip.press === 'send') send({ verb: 'repo', repo: chip.key });
}
</script>

<template>
    <!-- Escape closes the sheet from anywhere in the bar: focus is usually still on the button that opened it. -->
    <div class="repo-bar" @keydown.esc="on_escape">
        <nav v-if="chips.length" class="repo-bar__chips" aria-label="Repository">
            <button v-for="chip in chips" :key="chip.key" type="button"
                :class="['fui-tag', 'repo-bar__chip', { 'repo-bar__chip--current': chip.current }]"
                :aria-pressed="chip.current" :aria-disabled="chip.press === 'none'"
                @click="pick(chip)">{{ chip.label }}</button>
        </nav>

        <section v-if="sheet" class="fui-panel repo-bar__sheet" :aria-label="`${sheet.title} plan`">
            <header class="repo-bar__sheet-head">
                <span class="fui-techtext">{{ sheet.title }}</span>
                <span v-if="armed_verb === sheet.verb" class="fui-techtext repo-bar__hint">PRESS AGAIN TO RUN</span>
                <button class="repo-bar__close" type="button" aria-label="Close the plan" @click="cancel">✕</button>
            </header>
            <div class="repo-bar__sheet-body">
                <div v-for="section in sheet.sections" :key="section.key" class="repo-bar__group">
                    <p class="fui-techtext repo-bar__group-head">{{ section.title }} <span class="fui-count">{{ section.count }}</span></p>
                    <ul class="repo-bar__lines">
                        <li v-for="(line, index) in section.lines" :key="index">{{ line }}</li>
                    </ul>
                </div>
                <div v-if="sheet.not_touched.length" class="repo-bar__group repo-bar__group--kept">
                    <p class="fui-techtext repo-bar__group-head">NOT TOUCHED</p>
                    <ul class="repo-bar__lines">
                        <li v-for="group in sheet.not_touched" :key="group.reason">
                            <span class="repo-bar__reason">{{ group.reason }}</span> <span class="fui-count">{{ group.count }}</span>
                            <span class="repo-bar__sample">{{ group.sample.join(' · ') }}<template v-if="group.more"> +{{ group.more }}</template></span>
                        </li>
                    </ul>
                </div>
                <p v-if="sheet.truncated" class="fui-techtext repo-bar__dim">LIST CUT · THE COUNT IS WHOLE</p>
            </div>
        </section>

        <section v-if="progress" class="repo-bar__progress" :aria-label="`${progress.verb} progress`">
            <p class="fui-techtext repo-bar__progress-line">{{ progress.verb }} <span class="repo-bar__figure">{{ progress.text }}</span></p>
            <div v-if="progress.running" class="fui-meter" role="progressbar"
                aria-valuemin="0" aria-valuemax="100" :aria-valuenow="Math.round(progress.ratio * 100)">
                <i class="fui-meter__fill" :style="{ width: `${(progress.ratio * 100).toFixed(1)}%` }"></i>
            </div>
            <ul v-if="progress.failures.length" class="repo-bar__lines repo-bar__failures">
                <li v-for="(line, index) in progress.failures" :key="index">{{ line }}</li>
            </ul>
        </section>

        <details v-if="restores.length" class="fui-panel repo-bar__archived">
            <summary class="fui-techtext">ARCHIVED {{ restores.length }}</summary>
            <ul class="repo-bar__lines">
                <li v-for="item in restores" :key="item.branch" class="repo-bar__tip">
                    <span class="repo-bar__tip-name">{{ item.branch }}</span>
                    <span class="repo-bar__dim">{{ item.detail }}</span>
                    <button class="fui-btn repo-bar__restore" type="button" :title="item.title"
                        :aria-disabled="item.press === 'none'" @click="restore(item)">RESTORE</button>
                </li>
            </ul>
        </details>

        <p v-if="notice" class="repo-bar__notice" role="status">{{ notice }}</p>
        <p v-if="readout.length" class="fui-techtext repo-bar__readout">
            <template v-for="(part, index) in readout" :key="part.band"><template v-if="index"> · </template>{{ part.text }}</template>
        </p>

        <div class="repo-bar__verbs">
            <button v-for="item in items" :key="item.id" type="button"
                :class="['fui-btn', 'repo-bar__verb', {
                    'repo-bar__verb--dim': item.press === 'none',
                    'repo-bar__verb--armed': item.armed,
                }]"
                :title="item.title" :aria-disabled="item.press === 'none'"
                :aria-busy="item.running || (waiting && hold?.verb === item.id)"
                @click="press(item)">{{ item.label }}</button>
        </div>
    </div>
</template>

<style scoped>
.repo-bar {
    display: flex;
    flex-direction: column;
    gap: 8px;
    width: min(760px, calc(100% - 24px));
    pointer-events: auto;
    color: var(--color-text-primary, #e4edf2);
}
.repo-bar__chips { display: flex; flex-wrap: wrap; gap: 6px; justify-content: center; }
.repo-bar__chip { background: transparent; color: inherit; cursor: pointer; border-color: color-mix(in srgb, currentColor 35%, transparent); }
.repo-bar__chip--current { border-color: var(--fui-accent); color: var(--fui-accent); cursor: default; }

/* The sheet is read before the second press, so it scrolls rather than growing past the office. */
.repo-bar__sheet { display: flex; flex-direction: column; max-height: min(50vh, 420px); padding: 10px 12px; }
.repo-bar__sheet-head { display: flex; align-items: center; gap: 10px; margin-bottom: 6px; }
.repo-bar__hint { font-size: 0.72rem; color: var(--fui-warn); }
.repo-bar__close { margin-left: auto; min-width: 32px; min-height: 32px; border: 0; background: transparent; color: inherit; cursor: pointer; font: inherit; }
.repo-bar__sheet-body { overflow-y: auto; display: flex; flex-direction: column; gap: 10px; }
.repo-bar__group-head { margin: 0 0 4px; font-size: 0.72rem; }
.repo-bar__group--kept { opacity: 0.8; }
.repo-bar__lines {
    margin: 0;
    padding: 0;
    list-style: none;
    font-family: var(--fui-mono);
    font-size: 0.8rem;
    line-height: 1.5;
    overflow-wrap: anywhere;
}
.repo-bar__reason { font-weight: 600; }
.repo-bar__sample, .repo-bar__dim { color: var(--fui-text-dim); }
.repo-bar__sample { display: block; }

.repo-bar__progress { display: flex; flex-direction: column; gap: 4px; }
.repo-bar__progress-line { margin: 0; font-size: 0.8rem; }
.repo-bar__figure { font-variant-numeric: tabular-nums; }
.repo-bar__failures { color: var(--fui-text-dim); max-height: 8rem; overflow-y: auto; }

.repo-bar__archived { padding: 6px 12px; }
.repo-bar__archived summary { cursor: pointer; font-size: 0.78rem; }
.repo-bar__archived .repo-bar__lines { max-height: 10rem; overflow-y: auto; margin-top: 6px; }
.repo-bar__tip { display: flex; align-items: center; gap: 8px; padding: 2px 0; }
.repo-bar__tip-name { font-weight: 600; }
.repo-bar__restore {
    margin-left: auto;
    min-height: 32px;
    padding: 2px 10px;
    border: 1px solid color-mix(in srgb, currentColor 32%, transparent);
    border-radius: 4px;
    background: transparent;
    color: inherit;
    font: 600 0.75rem var(--fui-mono);
    letter-spacing: 0.08em;
    cursor: pointer;
}

.repo-bar__notice { margin: 0; text-align: center; font-size: 0.8rem; color: var(--fui-text-dim); }
.repo-bar__readout { margin: 0; text-align: center; font-size: 0.82rem; font-variant-numeric: tabular-nums; }

/* Fewer and bigger: four buttons a thumb can find, the count inside each label. */
.repo-bar__verbs { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px; }
.repo-bar__verb {
    min-height: 56px;
    padding: 8px 12px;
    border: 1px solid color-mix(in srgb, currentColor 35%, transparent);
    border-radius: 6px;
    background: rgba(11, 15, 14, 0.82);
    color: inherit;
    font: 600 1rem var(--fui-mono);
    letter-spacing: 0.06em;
    font-variant-numeric: tabular-nums;
    cursor: pointer;
}
.repo-bar__verb:hover:not(.repo-bar__verb--dim) { background: color-mix(in srgb, var(--fui-accent) 14%, rgba(11, 15, 14, 0.82)); }
.repo-bar__verb:focus-visible, .repo-bar__restore:focus-visible, .repo-bar__chip:focus-visible { outline: 2px solid var(--fui-accent); outline-offset: 2px; }
/* Dim, not `disabled`: a disabled button swallows the hover that shows its `why`. */
.repo-bar__verb--dim, .repo-bar__restore[aria-disabled='true'], .repo-bar__chip[aria-disabled='true']:not(.repo-bar__chip--current) {
    opacity: 0.4;
    cursor: not-allowed;
}
/* Armed: the rack row's amber (`.row__btn--armed`), owned by agent-rack/AgentRackComponent.vue — see the note there. */
.repo-bar__verb--armed,
.repo-bar__verb--armed:hover:not(.repo-bar__verb--dim) {
    color: var(--fui-warn);
    border-color: color-mix(in srgb, var(--fui-warn) 55%, transparent);
    background: color-mix(in srgb, var(--fui-warn) 14%, rgba(11, 15, 14, 0.82));
}
</style>
