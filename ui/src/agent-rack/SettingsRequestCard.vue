<script setup lang="ts">
/**
 * The requests of agents to change settings, a card each: who asks and why, one row per change, and the operator's press. Drawn
 * on the rack (the canvas pane where one is mounted, the top of the rail anywhere else) and at the top of the Settings page.
 * Its words and its ticks: owned by `settings-requests-view.ts`. What a press sends, and what comes back:
 * `settings-requests-client.ts`. This file owns no transport: it emits a `SettingsPress` as JSON.
 *
 * A PRESS NEVER LANDS ON WHAT CHANGED UNDER THE FINGER. All cards are one component because of that. When anything drawn here
 * changes by itself (a request arrives, goes, is replaced, or a line of it moves), no button and no tick here takes a press for
 * `SETTLE_MS`. A tick is the operator's own change and starts no such hold. The bridge is the second guard: it refuses an id that is
 * not open any more, and leaves alone a line whose value is not the one the card showed.
 *
 * `aria-disabled`, never `disabled`, on what is only held for a moment: a disabled button drops the keyboard's focus.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';

import './rack-card.css';
import BridgeSentence from '../settings/BridgeSentence.vue';
import SettingRow from '../settings/SettingRow.vue';
import { settings_press, type SettingsPress, type SettingsRequestsView } from './settings-requests-client.ts';
import { card_words, first_ticks, request_card, type CardRow, type RequestCard, type SessionName } from './settings-requests-view.ts';

const SETTLE_MS = 700;

const props = defineProps<{
    view: SettingsRequestsView;
    /** Where a restart is pressed: the Settings page's PLUGINS. */
    restart_href: string;
    /** What the live sessions are called now, by the id of their lineage: a name can change, and go to another session. */
    names?: Readonly<Record<string, SessionName>>;
    disabled?: boolean;
}>();
const emit = defineEmits<{ press: [value: string] }>();

const first = new Map<string, Set<string>>();
const touched = ref(new Map<string, Map<string, boolean>>());
const open_row = ref<string | null>(null);
const root = ref<HTMLElement | null>(null);

const cards = computed(() =>
    props.view.requests.map((shown) => {
        const { id } = shown.request;
        let ticks = first.get(id);
        if (!ticks) first.set(id, (ticks = first_ticks(shown, props.view.client)));
        return request_card(shown, props.view.client, ticks, touched.value.get(id), props.names?.[shown.request.lineage]);
    })
);
/** Every word that is drawn, less the ticks: what the operator would have to read again. */
const drawn = computed(() =>
    JSON.stringify(cards.value, (key, value: unknown) => (key === 'accept' || key === 'ticked' ? undefined : value))
);
const words = computed(() => cards.value.map(card_words).join(' '));

const settled = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
function settle(): void {
    settled.value = false;
    clearTimeout(timer);
    timer = setTimeout(() => (settled.value = true), SETTLE_MS);
}
// `sync`: held before the change is drawn, so no press falls between the two.
watch(drawn, settle, { flush: 'sync' });
onMounted(settle);
onBeforeUnmount(() => clearTimeout(timer));

// The button that was pressed is gone once the request is over. Its keyboard focus goes to CLOSE, not to the top of the page, also
// when it was lost before that: a change of the canvas placement moves this card, and what moves in the page loses the focus.
let pressed = '';
watch(
    () => cards.value.filter((card) => card.over).map((card) => card.id),
    (over, before) => {
        const held = root.value?.contains(document.activeElement) ? document.activeElement?.closest<HTMLElement>('[data-request]') : null;
        const id = held?.dataset.request ?? (document.activeElement === document.body ? pressed : '');
        if (!id || !over.includes(id) || before.includes(id)) return;
        void nextTick(() => root.value?.querySelector<HTMLElement>(`[data-request="${CSS.escape(id)}"] [data-close]`)?.focus());
    }
);

function held(card: RequestCard): boolean {
    return props.disabled === true || !settled.value || card.pressing !== null;
}
function press(card: RequestCard, wanted: SettingsPress): void {
    if (held(card)) return;
    pressed = card.id;
    emit('press', settings_press(wanted));
}
function accept(card: RequestCard): void {
    if (card.accept?.keys.length) press(card, { id: card.id, accept: card.accept.keys });
}
function tick(card: RequestCard, { key, ticked }: CardRow, event: Event): void {
    const box = event.target as HTMLInputElement;
    if (held(card)) {
        box.checked = ticked; // meant for what stood here a moment ago
        return;
    }
    const next = new Map(touched.value);
    next.set(card.id, new Map(next.get(card.id)).set(key, box.checked));
    touched.value = next;
}
const row_id = (card: RequestCard, key: string): string => `settings-request-${card.id}-${key.replace(/[^\w-]/g, '-')}`;
function toggle(id: string): void {
    open_row.value = open_row.value === id ? null : id;
}
</script>

<template>
    <div ref="root" class="asks nv-board lr">
        <p class="asks__heard" role="status">{{ words }}</p>
        <section
            v-for="card in cards"
            :key="card.id"
            :data-request="card.id"
            class="rack-card asks__card"
            :aria-label="`${card.session} · ${card.title}`"
            :aria-busy="card.pressing !== null"
        >
            <header class="asks__head">
                <strong>{{ card.title }}</strong>
                <span class="asks__who">
                    <code>{{ card.session }}</code><template v-if="card.session_title"> · {{ card.session_title }}</template>
                </span>
            </header>
            <p v-if="card.reason" class="asks__reason">
                <span>Its reason</span> <q>{{ card.reason }}</q>
            </p>
            <ul class="sd-cells sd-cells--one">
                <SettingRow
                    v-for="row in card.rows"
                    :id="row_id(card, row.key)"
                    :key="row.key"
                    :name="row.name"
                    :lines="row.lines"
                    :open="open_row === row_id(card, row.key)"
                    @toggle="toggle(row_id(card, row.key))"
                >
                    <template #readout>
                        <span class="asks__change">
                            <span class="asks__sr">from</span> <span>{{ row.from }}</span> <span aria-hidden="true">→</span>
                            <span class="asks__sr">to</span> <strong>{{ row.to }}</strong>
                        </span>
                    </template>
                    <label v-if="card.ticks" class="asks__tick">
                        <input
                            type="checkbox"
                            :checked="row.ticked"
                            :disabled="disabled || !row.can || card.pressing !== null"
                            :aria-disabled="held(card)"
                            :aria-label="row.name"
                            :aria-describedby="`${row_id(card, row.key)}-text`"
                            @change="tick(card, row, $event)"
                        />
                    </label>
                    <template v-if="row.chips.length || row.cost || row.state" #under>
                        <span v-for="chip in row.chips" :key="chip.label" :class="`sd-chip sd-chip--${chip.tone}`" :title="chip.title">{{
                            chip.label
                        }}</span>
                        <span v-if="row.cost" class="asks__cost"><BridgeSentence :text="row.cost" /></span>
                        <span v-if="row.state" class="asks__state">
                            <strong :class="`asks--${row.state.tone}`">{{ row.state.label }}</strong>{{ ' '
                            }}<BridgeSentence :text="row.state.text" />
                        </span>
                    </template>
                </SettingRow>
            </ul>
            <p v-if="card.problem" class="asks__problem" role="alert"><BridgeSentence :text="card.problem" /></p>
            <a
                v-if="card.over && card.restart_due"
                class="asks__restart"
                :href="restart_href"
                :target="restart_href.startsWith('#') ? undefined : 'tldrack-settings'"
            >
                Restart on PLUGINS →
            </a>
            <div class="asks__acts">
                <button
                    v-if="card.over"
                    type="button"
                    data-close
                    class="asks__btn"
                    :aria-disabled="held(card)"
                    @click="press(card, { id: card.id, close: true })"
                >
                    Close
                </button>
                <template v-else>
                    <button
                        v-if="card.accept"
                        type="button"
                        class="asks__btn asks__btn--accept"
                        :disabled="disabled"
                        :aria-disabled="held(card) || !card.accept.keys.length"
                        @click="accept(card)"
                    >
                        {{ card.pressing === 'accept' ? 'Applying…' : card.accept.label }}
                    </button>
                    <button
                        type="button"
                        class="asks__btn"
                        :disabled="disabled"
                        :aria-disabled="held(card)"
                        @click="press(card, { id: card.id, dismiss: true })"
                    >
                        {{ card.pressing === 'dismiss' ? 'Dismissing…' : 'Dismiss' }}
                    </button>
                </template>
            </div>
        </section>
    </div>
</template>

<style scoped>
/* `nv-board lr` is what the dense rows ask of a parent (`settings-dense.css`). On the rack their tokens come from here; the
   Settings page has its own, and its board's page-high box is not for a card. */
.asks.nv-board.lr {
    --lr-ink: var(--rack-text, #edf0f3);
    --lr-ink-2: var(--rack-text, #edf0f3);
    --lr-ink-3: var(--rack-muted, #b5bdc6);
    --lr-rule: var(--rack-muted, #b5bdc6);
    --lr-well: var(--rack-base, #22262b);
    --lr-well-line: color-mix(in srgb, var(--rack-muted, #b5bdc6) 28%, transparent);
    --lr-tint: var(--rack-raised, #383c42);
    --lr-amber: var(--fui-warn, #f8c146);
    --lr-tint-amber: color-mix(in srgb, var(--fui-warn, #f8c146) 14%, transparent);
    --lr-good: var(--color-accent-green, #93ffd4);
    --lr-bad: var(--fui-bad, #ff8a8a);
    --fui-accent: var(--color-accent-green, #93ffd4);
    --fui-mono: ui-monospace, 'SF Mono', Menlo, monospace;

    display: grid;
    gap: 10px;
    min-width: 0;
    min-height: 0;
    margin: 0;
    padding: 0;
    background: none;
    color: var(--lr-ink);
    font-size: 14px;
}
.asks__heard,
.asks__sr,
.asks :deep(.st-sr) {
    position: absolute;
    width: 1px;
    height: 1px;
    margin: 0;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
}
.asks__card {
    position: relative;
    flex-direction: column;
    gap: 10px;
    padding: 12px 14px;
    border-left: 3px solid var(--lr-amber);
    border-radius: 8px;
    background: var(--rack-surface, #2d3035);
    font-size: 14px;
    line-height: 1.45;
}
.asks__head {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 10px;
}
.asks__head strong {
    font-size: 16px;
}
.asks__who,
.asks__reason span {
    color: var(--lr-ink-3);
}
.asks__who {
    min-width: 0;
    overflow-wrap: anywhere;
}
.asks__reason,
.asks__problem {
    margin: 0;
    overflow-wrap: anywhere;
}
.asks__problem,
.asks--bad {
    color: var(--lr-bad);
}
.asks--ok {
    color: var(--lr-good);
}
.asks--warn {
    color: var(--lr-amber);
}
.asks--quiet {
    color: var(--lr-ink-3);
}
/* A setting is accepted by its name, so the name is never cut. */
.asks.nv-board.lr :deep(.sd-cell__name) {
    flex: 1 1 9rem;
    overflow: visible;
    overflow-wrap: anywhere;
    white-space: normal;
}
.asks__change {
    font-family: var(--fui-mono);
    font-size: 13px;
    overflow-wrap: anywhere;
}
.asks__cost,
.asks__state {
    flex: 1 1 100%;
    font-size: 13px;
    overflow-wrap: anywhere;
}
.asks__state strong {
    font-size: 12px;
    letter-spacing: 0.05em;
}
.asks__tick {
    display: grid;
    place-items: center;
    min-width: 32px;
    min-height: 32px;
    cursor: pointer;
}
.asks__tick input {
    width: 18px;
    height: 18px;
    margin: 0;
    accent-color: var(--lr-good);
    cursor: inherit;
}
.asks__tick:has(:disabled) {
    cursor: not-allowed;
    opacity: 0.45;
}
.asks__acts {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}
.asks__btn {
    min-height: 36px;
    padding: 6px 14px;
    border: 1px solid var(--lr-rule);
    border-radius: 7px;
    background: transparent;
    color: var(--lr-ink);
    font: 600 13px/1.3 inherit;
    font-family: inherit;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    overflow-wrap: anywhere;
    cursor: pointer;
}
.asks__btn:hover:not([aria-disabled='true']) {
    background: var(--lr-tint);
}
.asks__btn--accept,
.asks__btn--accept:hover:not([aria-disabled='true']) {
    border-color: var(--lr-good);
    background: var(--lr-good);
    color: #10151a;
}
.asks__btn:disabled,
.asks__btn[aria-disabled='true'] {
    opacity: 0.5;
    cursor: not-allowed;
}
.asks__btn:focus-visible,
.asks__restart:focus-visible,
.asks__tick input:focus-visible {
    outline: 2px solid var(--lr-good);
    outline-offset: 2px;
}
.asks__restart {
    align-self: flex-start;
    color: var(--lr-amber);
}
@media (pointer: coarse) {
    .asks__btn,
    .asks__tick {
        min-height: 44px;
    }
    .asks__tick {
        min-width: 44px;
    }
}
</style>
