<script setup lang="ts">
/**
 * RESOLVE ALL FIXED above the problems (`ProblemsTab.vue`), and MARK ALL FIXED above the lessons (`LessonsTab.vue`): the first
 * press shows every one that waits with a fix, and the second settles the ticked ones. What is ticked and when GitHub is asked:
 * owned by `resolve-fixed.ts` — see the notes there. What is sent is the list's (`settle`).
 *
 * The press is in the list's bar while something has landed, and in its menu while nothing has (`bar`, `more`: owned by
 * `FixDesk.vue` — see the note there).
 *
 * A bridge that cannot say what has landed gets no button, and the rows are as they were.
 *
 * Every text here is from some session: interpolated, never bound as HTML. Only `SafeLink.vue` makes an address.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import { FIXES_LANDED_ROUTE, fix_landed_reply_schema } from '@tldrack/schemas/fixes.ts';

import { watch_page_return } from '../agent-rack/page-return.ts';
import { posting, read_checked } from '../agent-rack/paged-reads.ts';
import { mdiCheck } from '../config/icons.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import type { FixSubject } from './fix-rows.ts';
import type { FixWords } from './fix-words.ts';
import PathIcon from './PathIcon.vue';
import { at_least, counted, fix_text } from './problems-view.ts';
import {
    LANDED_TIMEOUT_MS,
    create_landed_reader,
    fixed_rows,
    fixes_drawn,
    landed_word,
    pick_row,
    read_rows,
    settled_line,
    type FixedPicks,
    type FixedRow,
    type LandedView,
} from './resolve-fixed.ts';
import SafeLink from './SafeLink.vue';
import type { SentInTurn } from './send-in-turn.ts';
import { base_url } from './use-section.ts';

const props = defineProps<{
    words: FixWords;
    subjects: readonly FixSubject[];
    /** Pull requests to ask about beside theirs: those of fix jobs whose session is still open. */
    also: readonly string[];
    /** All of the list was read, so every subject here is whole. */
    whole: boolean;
    /** A press is out, from here or from elsewhere on the page. */
    sending: boolean;
    /** Settle the ticked ones, one after another. `on_row` is told before each, and says whether anyone waits for it still. */
    settle: (rows: readonly FixedRow[], on_row: () => boolean) => Promise<SentInTurn<FixedRow>>;
    bar?: HTMLElement | null;
    more?: HTMLElement | null;
}>();
/** What to say beside each fix in the list, by its `ref`. */
const emit = defineEmits<{
    landed: [words: ReadonlyMap<string, string>];
    /** The box is open, and takes the focus. */
    opened: [];
    /** The list was put away, after `settled` of the ticked ones were settled. */
    closed: [settled: readonly string[]];
}>();

let gone = false;
let stop_return = (): void => {};

// ── what has landed ──────────────────────────────────────────────────────────

const landed = shallowRef<LandedView>({ fixes: new Map(), asking: false, failed: null });
const reader = create_landed_reader({
    ask: (request) =>
        read_checked(
            base_url(FIXES_LANDED_ROUTE),
            fix_landed_reply_schema,
            posting((...args) => local_fetch(...args), request),
            LANDED_TIMEOUT_MS
        ),
    may_ask: () => !gone && !document.hidden,
    on_change: () => {
        if (!gone) landed.value = reader.view();
    },
});
const drawn = computed(() => [...new Set([...fixes_drawn(props.subjects), ...props.also])]);
watch(
    () => drawn.value.join('\n'),
    () => reader.want(drawn.value),
    { immediate: true }
);
watch(
    () => landed.value.fixes,
    (fixes) => {
        const words = [...fixes.values()].flatMap((fix) => {
            const word = landed_word(fix);
            return word ? [[fix.ref, word] as const] : [];
        });
        emit('landed', new Map(words));
    }
);
onMounted(() => {
    stop_return = watch_page_return((how) => {
        if (how === 'visible') reader.refresh();
    });
});
onBeforeUnmount(() => {
    gone = true;
    stop_return();
});

// ── the list ─────────────────────────────────────────────────────────────────

const shown = ref(false);
const picks = shallowRef<FixedPicks>(new Map());
const rows = computed(() => fixed_rows(props.subjects, landed.value.fixes, picks.value));
const ticked = computed(() => rows.value.filter((row) => row.ticked));
/** Some answer came, so the count is one. */
const answered = computed(() => rows.value.some(({ ref: fix }) => landed.value.fixes.has(fix)));
const many = computed(() => rows.value.filter((row) => row.landed).length);
const count = computed(() => at_least(many.value, props.whole && !landed.value.asking));
const place = computed(() => (many.value ? props.bar : props.more));

/** The place of the one being resolved, from 1. */
const at = ref<number | null>(null);
const result = shallowRef<SentInTurn<FixedRow> | null>(null);

// What is drawn in the open list is what the operator reads, so a tick is about that.
watch([shown, () => rows.value.map(({ id }) => id).join()], () => {
    if (shown.value) picks.value = read_rows(rows.value, picks.value);
});

const opener = ref<HTMLButtonElement | null>(null);
const title = ref<HTMLElement | null>(null);
async function open(): Promise<void> {
    picks.value = new Map();
    result.value = null;
    settled.value = [];
    shown.value = true;
    emit('opened');
    reader.refresh();
    // The button that was pressed is gone, and the next press is not to be the one that resolves.
    await nextTick();
    title.value?.focus();
}
async function close(): Promise<void> {
    shown.value = false;
    await nextTick();
    opener.value?.focus();
    emit('closed', settled.value);
}
function pick(row: FixedRow, event: Event): void {
    picks.value = pick_row(row, (event.target as HTMLInputElement).checked, picks.value);
}

const total = ref(0);
/** Every one that was settled since the list was opened. */
const settled = ref<readonly string[]>([]);
async function settle_ticked(): Promise<void> {
    if (at.value !== null || props.sending || !props.whole || !ticked.value.length) return;
    result.value = null;
    total.value = ticked.value.length;
    at.value = 0;
    result.value = await props.settle(ticked.value, () => {
        at.value = (at.value ?? 0) + 1;
        return !gone;
    });
    at.value = null;
    settled.value = [...settled.value, ...result.value.done.map(({ id }) => id)];
    // The button was disabled meanwhile, or went away with the last row.
    await nextTick();
    if (document.activeElement === document.body) title.value?.focus();
}
</script>

<template>
    <div class="fixed">
        <div v-if="!shown" class="problems__acts">
            <Teleport v-if="place !== null" :to="place" :disabled="place === undefined">
                <button
                    v-if="answered"
                    ref="opener"
                    type="button"
                    class="rack-panel-action fixed__go"
                    data-act="show-fixed"
                    :title="words.settle.about"
                    @click="open"
                >
                    <PathIcon v-if="place" :path="mdiCheck" />{{ words.settle.all }} · {{ count }}
                </button>
            </Teleport>
            <span v-if="landed.asking && bar === undefined" class="fixed__note" role="status">asking GitHub which fixes have landed…</span>
        </div>
        <p v-if="landed.failed && !landed.failed.missing" class="fixed__note fixed__note--warn" role="status">
            Could not ask which fixes have landed: {{ landed.failed.error }}.
            <button type="button" class="rack-panel-action" data-act="ask-landed" @click="reader.refresh">ASK AGAIN</button>
        </p>

        <section v-if="shown" class="fixed__panel problems__box" :aria-label="words.settle.all">
            <header class="fixed__head problems__acts">
                <h3 ref="title" class="fixed__title" tabindex="-1">{{ words.settle.all }}</h3>
                <button type="button" class="rack-panel-action" data-act="close-fixed" :disabled="at !== null" @click="close">CLOSE</button>
            </header>
            <div class="problems__acts">
                <button
                    v-if="rows.length || at !== null"
                    type="button"
                    class="rack-panel-action fixed__go"
                    data-act="resolve-fixed"
                    :disabled="sending || at !== null || !whole || !ticked.length"
                    @click="settle_ticked"
                >
                    {{ words.settle.press(at === null ? ticked.length : total) }}
                </button>
                <span class="fixed__note fixed__sum" role="status">
                    <template v-if="at !== null">{{ words.settle.doing }} {{ at }} of {{ total }}…</template>
                    <template v-else-if="!whole">{{ words.settle.unread }}</template>
                    <template v-else-if="landed.asking">asking GitHub which fixes have landed…</template>
                    <template v-else-if="rows.length">
                        {{ ticked.length }} of {{ counted(rows.length, words.kind) }} ticked. {{ words.settle.records }}
                    </template>
                    <template v-else>{{ words.settle.none }}</template>
                </span>
            </div>
            <p v-if="result" class="fixed__note fixed__said" :class="{ 'fixed__note--warn': result.done.length < result.of }" role="status">
                {{ settled_line(result, words) }}
            </p>
            <ul class="fixed__rows">
                <li v-for="row in rows" :key="row.id" class="fixed__row" :data-fixed="row.id">
                    <label class="fixed__line">
                        <input type="checkbox" :checked="row.ticked" :disabled="at !== null" @change="pick(row, $event)" />
                        <span>{{ row.subject.line }}</span>
                    </label>
                    <p class="fixed__meta">
                        {{ row.subject.about }} · fix <SafeLink :text="row.ref" :label="fix_text(row.ref)" /> ·
                        <template v-if="row.landed">landed</template>
                        <template v-else>{{ row.waits }}</template>
                        <span v-if="row.changed" class="fixed__note--warn">
                            Changed since you opened this list: {{ row.changed }}. {{ words.settle.again }}
                        </span>
                    </p>
                </li>
            </ul>
        </section>
    </div>
</template>

<style scoped>
.fixed__head {
    justify-content: space-between;
    margin-bottom: 8px;
}
.fixed__title {
    margin: 0;
    font-size: 1em;
    font-weight: 600;
}
.fixed__go {
    border-color: var(--fui-accent);
    color: var(--rack-text);
}
.fixed__note,
.fixed__meta {
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.fixed__note--warn {
    color: var(--fui-warn);
}
.fixed__rows {
    margin: 6px 0 0;
    padding: 0;
    list-style: none;
}
.fixed__row {
    padding: 8px 0;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.fixed__line {
    display: flex;
    gap: 8px;
    line-height: 1.4;
    overflow-wrap: anywhere;
}
.fixed__line input {
    flex: none;
    width: 16px;
    margin: 3px 0 0;
    align-self: flex-start;
    accent-color: var(--fui-accent);
}
.fixed__meta {
    margin: 2px 0 0 24px;
    font-size: 0.85em;
}
</style>
