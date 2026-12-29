<script setup lang="ts">
/**
 * The REPO view's verb bar: the four big buttons, the readout line above them, the plan sheet a
 * first press opens, the walk's progress line, the ARCHIVED fold (DELETE ABSORBED's undo) and the
 * repository chips, and the KEY fold. What each says, which press it takes and every sentence
 * behind a word: `repo-verbs.ts` — see the note there.
 *
 * Two folds, both closed on every mount: ARCHIVED, and the KEY (the `?` at the end of the readout
 * line), which opens above everything else on the bar. A second press, its ✕ or Escape closes the
 * KEY. Closed, neither adds a line to the bar. ARCHIVED opens to a table (BRANCH, LAST COMMIT, AGE,
 * RESTORE) whose head stays while its rows scroll; the small `?` on its header opens four lines on
 * what a pin is and where it lives (`repo-verbs.ts` `ARCHIVED_HELP`), opening the fold with them.
 *
 * The look is the house control's (`styles/fui-panel.css` `.fui-control` — see the note there):
 * flat, compact, a 3px left edge in the hue of the state. This file only sizes it.
 *
 * The room: the bar stands at the foot of the office and grows upward, and the office can be
 * shorter than any fixed cap (an embedded office is a few hundred pixels). So the bar measures the
 * box that clips it, caps its own height to what that box leaves above its foot, and only the two
 * folds (the KEY and the plan sheet) shrink and scroll inside it; the buttons never do. A
 * `ResizeObserver` keeps the number, never a timer.
 *
 * Every press leaves as one `repo` event whose value is the JSON request the repo owner parses
 * (`engine/terminal/repo-payload.ts` owns the request); nothing here writes, and the owner
 * re-plans from a fresh read before it does.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useArmedAction } from '../composables/useArmedAction.ts';
import type { RepoPayload, RepoPlanVerb, RepoRequest } from '../engine/terminal/repo-payload.ts';
import {
    ARCHIVED_COLUMNS,
    ARCHIVED_HELP,
    ARCHIVED_MEANING,
    repo_archived_label,
    repo_arm_next,
    repo_arm_start,
    repo_chips,
    repo_key,
    repo_progress,
    repo_readout,
    repo_restores,
    repo_result_key,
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
/** The result line the operator dropped (✕, or a press of any verb), by its key; never on a clock. */
const dismissed = ref<string | null>(null);
const result_key = computed(() => repo_result_key(props.view));
const progress = computed(() => {
    const line = repo_progress(props.view);
    return line !== null && result_key.value !== null && result_key.value === dismissed.value ? null : line;
});
// A walk running, or none: the next result is a new one, never pre-dismissed.
watch(result_key, (key) => {
    if (key === null) dismissed.value = null;
});
const key_open = ref(false);
/** ARCHIVED's fold and its `?` lines: both closed on every mount. */
const archived_open = ref(false);
const archived_help = ref(false);

function toggle_archived_help(): void {
    archived_help.value = !archived_help.value;
    if (archived_help.value) archived_open.value = true;
}
const key = computed(() => repo_key(props.view));
const archived_label = computed(() => repo_archived_label(props.view));
const restores = computed(() => repo_restores(props.view, props.usable));
const chips = computed(() => repo_chips(props.view, props.usable));
const notice = computed(() => props.view?.notice ?? null);

// ── the room ── (the header's last paragraph)
const root = ref<HTMLElement | null>(null);
const room = ref<number | null>(null);
let watching: ResizeObserver | null = null;
/** The office's top-row controls plus a margin: the bar stops below them. */
const TOP_ROW_PX = 52;

/** The nearest ancestor that clips: the bar may not grow past its top. */
function clip_of(element: HTMLElement): HTMLElement | null {
    for (let node = element.parentElement; node !== null; node = node.parentElement) {
        if (getComputedStyle(node).overflowY !== 'visible') return node;
    }
    return null;
}

function measure(): void {
    const element = root.value;
    const clip = element === null ? null : clip_of(element);
    if (element === null || clip === null) {
        room.value = null;
        return;
    }
    // Short of the clip's top by the office's own top row (MAP … FIT, a 44px touch target), so a
    // fold's ✕ is never under those buttons or the edge.
    room.value = Math.max(0, Math.floor(element.getBoundingClientRect().bottom - clip.getBoundingClientRect().top - TOP_ROW_PX));
}

onMounted(() => {
    const element = root.value;
    const clip = element === null ? null : clip_of(element);
    measure();
    if (clip === null || typeof ResizeObserver === 'undefined') return;
    watching = new ResizeObserver(() => measure());
    watching.observe(clip);
});
onBeforeUnmount(() => {
    watching?.disconnect();
    watching = null;
});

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

/** The result line's ✕, and the first thing any verb press does: the last walk's result goes. */
function dismiss(): void {
    dismissed.value = result_key.value;
}

function press(item: RepoVerbItem): void {
    if (item.press === 'none') return;
    dismiss();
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

/** Escape closes the topmost fold: the KEY (drawn above everything), ARCHIVED's `?` lines, then the plan sheet. */
function on_escape(event: KeyboardEvent): void {
    if (key_open.value) {
        event.stopPropagation();
        key_open.value = false;
        return;
    }
    if (archived_help.value) {
        event.stopPropagation();
        archived_help.value = false;
        return;
    }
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
    <!-- Escape closes the topmost fold from anywhere in the bar: focus is usually still on the button that opened it. -->
    <div ref="root" class="repo-bar" :style="room === null ? undefined : { maxHeight: `${room}px` }" @keydown.esc="on_escape">
        <section v-if="key_open" id="repo-bar-key" class="repo-bar__panel repo-bar__key" aria-label="Key">
            <header class="repo-bar__head">
                <span class="repo-bar__label">KEY</span>
                <button class="repo-bar__close" type="button" aria-label="Close the key" @click="key_open = false">✕</button>
            </header>
            <ul class="repo-bar__key-rows">
                <li v-for="row in key.bands" :key="row.band" class="repo-bar__key-row">
                    <span class="repo-bar__label"
                        ><i class="repo-bar__swatch" :style="{ background: row.hue }"></i>{{ row.label }}
                        <span class="repo-bar__figure">{{ row.count }}</span></span
                    >
                    <span class="repo-bar__sentence">{{ row.meaning }}</span>
                </li>
                <li v-for="row in key.verbs" :key="row.id" class="repo-bar__key-row">
                    <span class="repo-bar__label"
                        >{{ row.label }} <span class="repo-bar__dim">{{ row.presses }}</span></span
                    >
                    <span class="repo-bar__sentence">{{ row.meaning }}</span>
                </li>
                <li class="repo-bar__key-row">
                    <span class="repo-bar__label">{{ key.archived.label }}</span>
                    <span class="repo-bar__sentence">{{ key.archived.meaning }}</span>
                </li>
            </ul>
        </section>

        <nav v-if="chips.length" class="repo-bar__chips" aria-label="Repository">
            <button
                v-for="chip in chips"
                :key="chip.key"
                type="button"
                class="fui-control repo-bar__chip"
                :style="chip.current ? { '--fui-edge': 'var(--fui-accent)' } : undefined"
                :aria-pressed="chip.current"
                :aria-disabled="chip.press === 'none' && !chip.current"
                @click="pick(chip)"
            >
                {{ chip.label }}
            </button>
        </nav>

        <section v-if="sheet" class="repo-bar__panel repo-bar__sheet" :aria-label="`${sheet.title} plan`">
            <header class="repo-bar__head">
                <span class="repo-bar__label">{{ sheet.title }}</span>
                <span v-if="armed_verb === sheet.verb" class="repo-bar__label repo-bar__hint">PRESS AGAIN TO RUN</span>
                <button class="repo-bar__close" type="button" aria-label="Close the plan" @click="cancel">✕</button>
            </header>
            <div class="repo-bar__sheet-body">
                <div v-for="section in sheet.sections" :key="section.key" class="repo-bar__group">
                    <p class="repo-bar__label repo-bar__group-head">
                        {{ section.title }} <span class="repo-bar__figure">{{ section.count }}</span>
                    </p>
                    <ul class="repo-bar__lines">
                        <li v-for="(line, index) in section.lines" :key="index">{{ line }}</li>
                    </ul>
                </div>
                <div v-if="sheet.not_touched.length" class="repo-bar__group repo-bar__group--kept">
                    <p class="repo-bar__label repo-bar__group-head">NOT TOUCHED</p>
                    <ul class="repo-bar__lines">
                        <li v-for="group in sheet.not_touched" :key="group.reason">
                            <span class="repo-bar__reason">{{ group.reason }}</span> <span class="repo-bar__figure">{{ group.count }}</span>
                            <span class="repo-bar__sample"
                                >{{ group.sample.join(' · ') }}<template v-if="group.more"> +{{ group.more }}</template></span
                            >
                        </li>
                    </ul>
                </div>
                <p v-if="sheet.truncated" class="repo-bar__label repo-bar__dim">LIST CUT · THE COUNT IS WHOLE</p>
            </div>
        </section>

        <section v-if="progress" class="repo-bar__progress" :aria-label="`${progress.verb} progress`">
            <p class="repo-bar__label repo-bar__progress-line">
                <span class="repo-bar__progress-text"
                    >{{ progress.verb }} <span class="repo-bar__figure">{{ progress.text }}</span><span
                        v-if="progress.failed"
                        class="repo-bar__failed"
                    >
                        · {{ progress.failed }}</span
                    ></span
                >
                <button
                    v-if="!progress.running"
                    class="repo-bar__close repo-bar__close--line"
                    type="button"
                    aria-label="Dismiss the result"
                    title="Dismiss"
                    @click="dismiss"
                >
                    ✕
                </button>
            </p>
            <div
                v-if="progress.running"
                class="fui-meter"
                role="progressbar"
                aria-valuemin="0"
                aria-valuemax="100"
                :aria-valuenow="Math.round(progress.ratio * 100)"
            >
                <i class="fui-meter__fill" :style="{ width: `${(progress.ratio * 100).toFixed(1)}%` }"></i>
            </div>
            <ul v-if="progress.failures.length" class="repo-bar__lines repo-bar__failures">
                <li v-for="(line, index) in progress.failures" :key="index">{{ line }}</li>
            </ul>
        </section>

        <details
            v-if="restores.length"
            class="repo-bar__panel repo-bar__archived"
            :open="archived_open"
            @toggle="archived_open = ($event.target as HTMLDetailsElement).open"
        >
            <summary class="repo-bar__label repo-bar__archived-head" :title="ARCHIVED_MEANING">
                {{ archived_label }}
                <!-- A button in a summary would toggle the fold too: the press is its own. -->
                <button
                    type="button"
                    class="fui-control repo-bar__help-toggle"
                    title="What is ARCHIVED?"
                    aria-label="What is ARCHIVED?"
                    aria-controls="repo-bar-archived-help"
                    :aria-expanded="archived_help"
                    :style="archived_help ? { '--fui-edge': 'var(--fui-accent)' } : undefined"
                    @click.prevent.stop="toggle_archived_help"
                >
                    ?
                </button>
            </summary>
            <dl v-if="archived_help" id="repo-bar-archived-help" class="repo-bar__help">
                <template v-for="line in ARCHIVED_HELP" :key="line.label">
                    <dt class="repo-bar__label">{{ line.label }}</dt>
                    <dd class="repo-bar__sentence">
                        {{ line.text
                        }}<template v-if="line.code"
                            >{{ ' ' }}<code class="repo-bar__code">{{ line.code }}</code></template
                        ><template v-if="line.after">{{ ' ' }}{{ line.after }}</template>
                    </dd>
                </template>
            </dl>
            <div class="repo-bar__table-wrap">
                <table class="repo-bar__table">
                    <colgroup>
                        <col class="repo-bar__col-branch" />
                        <col />
                        <col class="repo-bar__col-age" />
                        <col class="repo-bar__col-restore" />
                    </colgroup>
                    <thead>
                        <tr>
                            <th
                                v-for="column in ARCHIVED_COLUMNS"
                                :key="column.key"
                                scope="col"
                                :class="`repo-bar__th--${column.key}`"
                                :title="column.title"
                            >
                                {{ column.label }}
                            </th>
                            <th scope="col"><span class="repo-bar__sr">Restore</span></th>
                        </tr>
                    </thead>
                    <tbody>
                        <tr v-for="item in restores" :key="item.branch">
                            <td class="repo-bar__cell" :title="item.branch">{{ item.branch }}</td>
                            <td class="repo-bar__cell repo-bar__dim" :title="item.commit">{{ item.commit }}</td>
                            <td class="repo-bar__cell repo-bar__age">{{ item.age }}</td>
                            <td class="repo-bar__restore-cell">
                                <button
                                    class="fui-control repo-bar__restore"
                                    type="button"
                                    :title="item.title"
                                    :aria-disabled="item.press === 'none'"
                                    @click="restore(item)"
                                >
                                    RESTORE
                                </button>
                            </td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </details>

        <!-- What went by itself and why the rest stayed: owned by engine/terminal/auto-cleanup.ts. Closed on every mount. -->
        <details v-if="view?.auto_cleanup" class="repo-bar__panel repo-bar__archived">
            <summary
                class="repo-bar__label"
                title="The automatic cleanup (Settings → FEATURES): what it removed, and why each other worktree stayed."
            >
                {{ view.auto_cleanup.headline }}
            </summary>
            <p v-if="view.auto_cleanup.stopped" class="repo-bar__notice">LAST PASS STOPPED · {{ view.auto_cleanup.stopped }}</p>
            <div class="repo-bar__table-wrap">
                <table class="repo-bar__table">
                    <colgroup>
                        <col class="repo-bar__col-branch" />
                        <col />
                    </colgroup>
                    <thead>
                        <tr>
                            <th scope="col">BRANCH</th>
                            <th scope="col">WHY</th>
                        </tr>
                    </thead>
                    <tbody>
                        <tr v-for="(row, index) in view.auto_cleanup.removed" :key="`removed-${index}`">
                            <td class="repo-bar__cell" :title="row.branch">{{ row.branch }}</td>
                            <td class="repo-bar__cell repo-bar__dim">REMOVED · {{ row.how }}</td>
                        </tr>
                        <tr v-for="row in view.auto_cleanup.kept" :key="row.branch">
                            <td class="repo-bar__cell" :title="row.branch">{{ row.branch }}</td>
                            <td class="repo-bar__cell repo-bar__dim" :title="row.reason">KEPT · {{ row.reason }}</td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </details>

        <p v-if="notice" class="repo-bar__notice" role="status">{{ notice }}</p>
        <p v-if="readout.length" class="repo-bar__label repo-bar__readout">
            <template v-for="(part, index) in readout" :key="part.band"
                ><template v-if="index"> · </template><span class="repo-bar__band" :title="part.title">{{ part.text }}</span></template
            >
            <button
                type="button"
                class="fui-control repo-bar__key-toggle"
                title="KEY"
                aria-label="Key"
                aria-controls="repo-bar-key"
                :aria-expanded="key_open"
                :style="key_open ? { '--fui-edge': 'var(--fui-accent)' } : undefined"
                @click="key_open = !key_open"
            >
                ?
            </button>
        </p>

        <div class="repo-bar__verbs">
            <button
                v-for="item in items"
                :key="item.id"
                type="button"
                class="fui-control repo-bar__verb"
                :style="item.edge === null ? undefined : { '--fui-edge': item.edge }"
                :title="item.title"
                :aria-disabled="item.press === 'none'"
                :aria-busy="item.running || (waiting && hold?.verb === item.id)"
                @click="press(item)"
            >
                <span :class="{ 'repo-bar__armed': item.armed }">{{ item.label }}</span>
            </button>
        </div>
    </div>
</template>

<style scoped>
/* As wide as text needs and the office allows; it grows upward from the office's foot. */
.repo-bar {
    display: flex;
    flex-direction: column;
    gap: 6px;
    width: min(960px, calc(100% - 24px));
    min-height: 0;
    pointer-events: auto;
    color: var(--fui-text);
}
/* Only the folds give way when the room is short (the script's header, § The room). */
.repo-bar > * {
    flex-shrink: 0;
}
.repo-bar > .repo-bar__key,
.repo-bar > .repo-bar__sheet {
    flex-shrink: 1;
    min-height: 0;
}

/* A panel is the house control's surface at rest: the fill and the hairline, no glass, no corners. */
.repo-bar__panel {
    display: flex;
    flex-direction: column;
    padding: 6px 10px;
    border: 1px solid var(--fui-control-line);
    border-radius: 2px;
    background: var(--fui-control-fill);
}
/* Every label on the bar: the house control's type. */
.repo-bar__label {
    margin: 0;
    font: 600 12px var(--fui-mono);
    letter-spacing: 0.06em;
    text-transform: uppercase;
}
.repo-bar__figure {
    font-variant-numeric: tabular-nums;
}
.repo-bar__dim,
.repo-bar__sample {
    color: var(--fui-text-dim);
}
.repo-bar__head {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 4px;
}
.repo-bar__hint {
    color: var(--fui-warn);
}
.repo-bar__close {
    margin-left: auto;
    min-width: 24px;
    min-height: 24px;
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--fui-text-dim);
    font: 12px var(--fui-mono);
    cursor: pointer;
}
.repo-bar__close:hover {
    color: var(--fui-text);
}
.repo-bar__close:focus-visible {
    outline: 1px solid var(--fui-accent);
    outline-offset: 1px;
}
/* Sentences are body text at the body floor; labels stay uppercase mono. */
.repo-bar__sentence {
    margin: 0;
    font:
        0.8rem/1.4 system-ui,
        -apple-system,
        'Segoe UI',
        Roboto,
        sans-serif;
    color: var(--fui-text-dim);
}

.repo-bar__chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    justify-content: center;
}

.repo-bar__sheet {
    padding: 8px 10px;
}
.repo-bar__sheet-body {
    min-height: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 8px;
}
.repo-bar__group-head {
    margin-bottom: 2px;
}
.repo-bar__group--kept {
    opacity: 0.8;
}
.repo-bar__lines {
    margin: 0;
    padding: 0;
    list-style: none;
    font: 0.78rem/1.5 var(--fui-mono);
    overflow-wrap: anywhere;
}
.repo-bar__reason {
    font-weight: 600;
}
.repo-bar__sample {
    display: block;
}

.repo-bar__key-rows {
    min-height: 0;
    overflow-y: auto;
    margin: 0;
    padding: 0;
    list-style: none;
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 4px 14px;
    align-items: baseline;
}
.repo-bar__key-row {
    display: contents;
}
.repo-bar__key-row .repo-bar__label {
    white-space: nowrap;
}
.repo-bar__swatch {
    display: inline-block;
    width: 8px;
    height: 8px;
    margin-right: 6px;
    vertical-align: baseline;
}

.repo-bar__progress {
    display: flex;
    flex-direction: column;
    gap: 4px;
}
.repo-bar__progress-line {
    display: flex;
    align-items: baseline;
    gap: 0.6em;
}
.repo-bar__progress-text {
    flex: 1;
    min-width: 0;
}
/* Failures in the armed amber (`.repo-bar__armed` below). */
.repo-bar__failed {
    color: var(--fui-warn);
}
/* The result's ✕ keeps the line's own height; its hit area grows past it instead. */
.repo-bar__close--line {
    position: relative;
    min-width: 0;
    min-height: 0;
    padding: 0 4px;
    line-height: 1;
}
.repo-bar__close--line::after {
    content: '';
    position: absolute;
    inset: -10px;
}
.repo-bar__failures {
    color: var(--fui-text-dim);
    max-height: 8rem;
    overflow-y: auto;
}

/* ── ARCHIVED: a sentence pair, then a table whose head stays while its rows scroll ── */
.repo-bar__archived summary {
    cursor: pointer;
}
.repo-bar__help-toggle {
    margin-left: 8px;
    padding: 0 5px;
    font-size: 11px;
    line-height: 14px;
    vertical-align: middle;
}
.repo-bar__help {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 3px 12px;
    margin: 6px 0 2px;
    align-items: baseline;
}
.repo-bar__help dt {
    color: var(--fui-control-dim);
    white-space: nowrap;
}
.repo-bar__help dd {
    margin: 0;
}
.repo-bar__code {
    font: 0.76rem var(--fui-mono);
    color: var(--fui-text);
    overflow-wrap: anywhere;
}
.repo-bar__table-wrap {
    max-height: 12rem;
    overflow-y: auto;
    margin-top: 6px;
}
.repo-bar__table {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
    font: 0.78rem/1.4 var(--fui-mono);
}
.repo-bar__col-branch {
    width: 32%;
}
.repo-bar__col-age {
    width: 6ch;
}
/* RESTORE's cell fits the word and never less: it never wraps (`.repo-bar__restore`). */
.repo-bar__col-restore {
    width: 96px;
}
.repo-bar__table th {
    position: sticky;
    top: 0;
    z-index: 1;
    padding: 2px 8px 4px 0;
    background: var(--fui-control-fill);
    border-bottom: 1px solid var(--fui-control-line);
    color: var(--fui-control-dim);
    font: 600 11px var(--fui-mono);
    letter-spacing: 0.06em;
    text-align: left;
}
.repo-bar__th--age {
    text-align: right;
}
.repo-bar__table td {
    padding: 3px 8px 3px 0;
    border-bottom: 1px solid color-mix(in srgb, var(--fui-control-line) 45%, transparent);
}
.repo-bar__cell {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.repo-bar__age {
    text-align: right;
    font-variant-numeric: tabular-nums;
    color: var(--fui-text-dim);
}
.repo-bar__restore-cell {
    padding-right: 0;
    text-align: right;
}
.repo-bar__restore {
    min-width: 88px;
    padding: 2px 8px;
    font-size: 11px;
    white-space: nowrap;
}
.repo-bar__sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}

.repo-bar__notice {
    margin: 0;
    text-align: center;
    font-size: 0.8rem;
    color: var(--fui-text-dim);
}
.repo-bar__readout {
    text-align: center;
    font-variant-numeric: tabular-nums;
}
.repo-bar__band {
    cursor: help;
    white-space: nowrap;
}
/* A glyph in the readout's own line height, so the closed bar is no taller. */
.repo-bar__key-toggle {
    margin: -3px 0 -3px 8px;
    padding: 0 5px;
    font-size: 11px;
    line-height: 14px;
    vertical-align: middle;
}
@media (pointer: coarse) {
    /* A thumb's target without a taller line: the hit area grows, the glyph does not. */
    .repo-bar__key-toggle {
        position: relative;
    }
    .repo-bar__key-toggle::after {
        content: '';
        position: absolute;
        inset: -12px;
    }
}

/* Four compact buttons, the count inside each label. */
.repo-bar__verbs {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
    gap: 6px;
}
/* A long label (`DELETE ABSORBED 2`) takes a second line inside the 40px rather than overrunning a narrow cell. */
.repo-bar__verb {
    min-height: 40px;
    padding-block: 3px;
    min-width: 0;
    font-size: 0.85rem;
    line-height: 1.15;
    white-space: normal;
    text-align: center;
    font-variant-numeric: tabular-nums;
}
/* Armed: the rack row's amber (`.row__btn--armed`), owned by agent-rack/AgentRackComponent.vue — see the note there. */
.repo-bar__armed {
    color: var(--fui-warn);
}
</style>
