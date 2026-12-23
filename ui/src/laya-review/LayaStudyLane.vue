<template>
    <section class="ls" aria-label="Blind study">
        <div class="lr-stats">
            <div v-if="parts.length > 1" class="ls-parts" role="group" aria-label="Part of the study">
                <button
                    v-for="p in parts"
                    :key="p.part"
                    type="button"
                    class="board-btn"
                    :class="{ 'is-on': p.part === part }"
                    :aria-pressed="p.part === part"
                    :disabled="in_flight"
                    :title="p.title"
                    @click="set_part(p.part)"
                >
                    <span class="fui-corner tl"></span><span class="fui-corner br"></span> {{ PART_LABELS[p.part]
                    }}<span class="fui-count ls-count">{{ p.text }}</span>
                </button>
            </div>
            <template v-if="shown">
                <div class="fui-meter lr-meter" role="img" :aria-label="shown.title" :title="shown.title">
                    <i class="fui-meter__fill" :style="{ width: `${((100 * shown.done) / Math.max(1, shown.total)).toFixed(1)}%` }"></i>
                </div>
                <span v-if="parts.length === 1" class="lr-fig" :title="shown.title">{{ shown.text }}</span>
            </template>
            <LayaUndoButton :disabled="in_flight || undo_target === null" :title="undo_title" @undo="undo" />
        </div>

        <PanelDownState v-if="part === 'turns' && faults.length" head="A DRAW CANNOT BE TRUSTED">
            <template #why>
                <span v-for="line in faults" :key="line" class="ls-fault">{{ line }}</span>
            </template>
            <template #how>{{ STUDY_FAULT_NOTE }}</template>
        </PanelDownState>

        <LayaDownState v-if="down" :down="down" @retry="load" />
        <template v-else-if="part === 'turns' && faults.length && shown?.total === 0" />
        <div v-else-if="loading && !turn && !claim" class="fui-techtext lr-loading" role="status">ASKING THE BRIDGE…</div>

        <div v-else-if="part === 'turns' && turn" class="lr-play">
            <LayaBlindCard
                :key="turn.item_id"
                v-model:conversation="conversation"
                :card="turn"
                label="Drawn turn"
                tag="BLIND STUDY"
                :note="STUDY_NOTE"
            />
            <div class="lr-side">
                <section v-if="explain" class="fui-panel lr-verdicts" aria-label="What a drawn turn is">
                    <p class="lr-explain">{{ STUDY_NOTE }}</p>
                </section>
                <div class="lr-bar">
                    <LayaChoiceBar :choices="turn_bar" label="Grade" :disabled="in_flight" :explain="explain" @choose="grade" />
                    <div class="lr-status" :class="{ 'lr-status--bad': status_line && !status_line.ok }" role="status">
                        {{ status_line?.text ?? '' }}
                    </div>
                </div>
            </div>
        </div>

        <div v-else-if="part === 'signoff' && claim" class="lr-play">
            <article :key="claim.item_id" class="fui-panel lr-card" aria-label="Proposed label">
                <span class="fui-corner tl"></span>
                <span class="fui-corner br"></span>
                <div class="lr-card__tags">
                    <span class="fui-tag fui-tag--warn" :title="SIGNOFF_NOTE">SIGN-OFF</span>
                    <span class="fui-tag">{{ claim.batch }}</span>
                </div>
                <div class="lr-text" tabindex="0">
                    <p v-if="claim.request" class="ls-request"><span class="lr-label">REQUEST</span> {{ claim.request }}</p>
                    <AgentMessage :text="claim.text" mode="full" />
                </div>
            </article>
            <div class="lr-side">
                <section class="fui-panel lr-verdicts" aria-label="The proposed label">
                    <p class="ls-question">{{ claim.question }}</p>
                    <p class="ls-proposed">
                        <span class="lr-label">PROPOSED</span><span class="fui-tag">{{ claim.proposed ? 'YES' : 'NO' }}</span>
                    </p>
                    <p v-if="explain" class="lr-explain">{{ SIGNOFF_NOTE }}</p>
                </section>
                <div class="lr-bar">
                    <LayaChoiceBar :choices="claim_bar" label="Agree or flip" :disabled="in_flight" :explain="explain" @choose="sign" />
                    <div class="lr-status" :class="{ 'lr-status--bad': status_line && !status_line.ok }" role="status">
                        {{ status_line?.text ?? '' }}
                    </div>
                </div>
            </div>
        </div>

        <PanelDownState v-else-if="shown && shown.done < shown.total" head="NO CARDS LOADED">
            <template #why>{{ shown.total - shown.done }} wait, but the bridge sent none</template>
            <template #how>
                <span class="lr-retry">
                    <button type="button" class="board-btn" @click="load">
                        <span class="fui-corner tl"></span><span class="fui-corner br"></span>RELOAD
                    </button>
                </span>
            </template>
        </PanelDownState>
        <PanelDownState v-else-if="shown?.total === 0" head="NO BATCH CAN BE SIGNED OFF">
            <template #why>A sign-off samples 40 different texts of a batch, and no batch has that many</template>
        </PanelDownState>
        <PanelDownState v-else-if="shown" :head="part === 'turns' ? 'EVERY DRAWN TURN IS GRADED' : 'EVERY SAMPLED LABEL IS SIGNED OFF'">
            <template #why>{{ shown.title }}</template>
        </PanelDownState>
        <PanelDownState v-else head="NO STUDY IS OPEN">
            <template #why>A study starts when <code>laya-lab study draw</code> writes its list of turns</template>
        </PanelDownState>

        <ul v-if="part === 'signoff' && stats.signoff" class="lr-explain" aria-label="Batches">
            <li v-for="b in stats.signoff.batches" :key="b.batch">{{ batch_line(b) }}</li>
        </ul>
    </section>
</template>

<script setup lang="ts">
/**
 * The deck's BLIND STUDY choice (`?stratum=study`): turns drawn at random, graded from the text alone, and the sign-off
 * of the turn signals' proposed labels. A lane of its own, not another deck card, because a deck card is built round
 * the label it shows: this one is handed `studies` and `signoffs`, whose shapes carry no score, stratum or model, and
 * the deck hides its κ strip while it is up. Which turns are drawn and what holds them: owned by
 * plugins/laya/laya_bridge/study.py — see the note there; the sign-off's rule: signals.py beside it.
 *
 * The rules are `review-deck-model.ts` (§ the blind study). Every press awaits its POST with the buttons held, as the
 * deck's do. The strip counts how many are graded and never how: a running tally would steer the next one.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import type { ReviewSignoffCard, ReviewStats, ReviewStudyCard } from '@tldrack/schemas/laya-review.ts';

import {
    fail_text,
    load_review_queue,
    post_review_signoff,
    post_review_study,
    post_review_undo,
    type LayaCall,
} from '../decide/laya-review-client.ts';
import { local_access_state } from '../engine/terminal/local-network-gate.ts';
import AgentMessage from './AgentMessage.vue';
import LayaBlindCard from './LayaBlindCard.vue';
import LayaChoiceBar from './LayaChoiceBar.vue';
import LayaDownState from './LayaDownState.vue';
import LayaUndoButton from './LayaUndoButton.vue';
import PanelDownState from './PanelDownState.vue';
import {
    PAGE,
    REFILL_AT,
    SIGNOFF_NOTE,
    STUDY_FAULT_NOTE,
    STUDY_NOTE,
    batch_line,
    choice_key,
    deck_down,
    merge_cards,
    signoff_choices,
    signoff_request,
    study_choices,
    study_faults,
    study_opening,
    study_parts,
    study_request,
    study_undo_target,
    type RetestChoice,
    type SignoffChoice,
    type StudyPart,
    type UndoEntry,
} from './review-deck-model.ts';
import { use_laya_view } from './view-state.ts';

const PART_LABELS: Readonly<Record<StudyPart, string>> = { turns: 'TURNS', signoff: 'SIGN-OFF' };

/** `refresh_token`: the host's refresh, as the deck has it. It merges in behind the card on screen. */
const props = defineProps<{ stats: ReviewStats; explain: boolean; refresh_token: number }>();
const emit = defineEmits<{ stats: [stats: ReviewStats]; busy: [busy: boolean] }>();
const conversation = defineModel<boolean>('conversation', { required: true });

const { down, loading, in_flight, status_line } = use_laya_view(load);
const part = ref<StudyPart>(study_opening(props.stats));
const turns = ref<ReviewStudyCard[]>([]);
const claims = ref<ReviewSignoffCard[]>([]);
const undo_stacks = ref<Record<StudyPart, UndoEntry[]>>({ turns: [], signoff: [] });
/** Item ids answered here: a read that started before an answer landed must not deal that card again. */
const answered = new Set<string>();
/** Bumped by every press, so a read that started before one never puts its older counts over the press's. */
let writes = 0;
let loads = 0;

const parts = computed(() => study_parts(props.stats));
const faults = computed(() => study_faults(props.stats));
const shown = computed(() => parts.value.find((p) => p.part === part.value) ?? null);
const turn = computed(() => turns.value[0] ?? null);
const claim = computed(() => claims.value[0] ?? null);
const turn_bar = computed(() => (turn.value ? study_choices(turn.value) : []));
const claim_bar = computed(() => (claim.value ? signoff_choices(claim.value) : []));
const undo_target = computed(() => study_undo_target(undo_stacks.value[part.value], props.stats, part.value));
const undo_title = computed(() => (part.value === 'turns' ? 'Take back the last blind grade' : 'Take back the last sign-off'));

watch(in_flight, (busy) => emit('busy', busy));

async function load(): Promise<void> {
    const mine = ++loads;
    const since = writes;
    loading.value = true;
    const got = await load_review_queue(props.stats.surface, PAGE, 'study');
    if (mine !== loads) return;
    loading.value = false;
    if (!got.ok) {
        // A failed refill leaves the card being read where it is; with none on screen it is the lane that is down.
        if (turn.value || claim.value) status_line.value = { ok: false, text: fail_text(got) };
        else down.value = deck_down(got, local_access_state());
        return;
    }
    down.value = null;
    turns.value = merge_cards(turns.value, got.data.studies ?? [], answered);
    claims.value = merge_cards(claims.value, got.data.signoffs ?? [], answered);
    const fresh = got.data.surfaces.find((s) => s.surface === props.stats.surface);
    if (fresh && since === writes) emit('stats', fresh);
}

function set_part(next: StudyPart): void {
    if (in_flight.value) return;
    part.value = next;
    status_line.value = null;
}

function drop(item_id: string): void {
    answered.add(item_id);
    turns.value = turns.value.filter((c) => c.item_id !== item_id);
    claims.value = claims.value.filter((c) => c.item_id !== item_id);
}

/** Refill once the hand is short and the counts say more wait than are held. */
function refill(): void {
    const held = part.value === 'turns' ? turns.value.length : claims.value.length;
    const left = shown.value ? shown.value.total - shown.value.done : 0;
    if (held <= REFILL_AT && left > held) void load();
}

/** Refusals after which the card on screen can never be answered: another page did it, or the list or label moved. */
const SPENT: ReadonlySet<string> = new Set(['not_drawn', 'already_answered', 'not_sampled', 'claim_changed']);

type Said = { stats?: ReviewStats | null };

async function press<T extends Said>(
    card: { item_id: string; surface: string },
    post: () => Promise<LayaCall<T, Said>>,
    answer_id: (data: T) => string | undefined
): Promise<void> {
    if (in_flight.value) return;
    const at = part.value;
    in_flight.value = true;
    status_line.value = null;
    try {
        const got = await post();
        writes += 1;
        const stats = got.ok ? got.data.stats : got.body?.stats;
        if (stats) emit('stats', stats);
        if (got.ok) {
            drop(card.item_id);
            const id = answer_id(got.data);
            if (id) undo_stacks.value[at].push({ answer_id: id, surface: card.surface, item_id: card.item_id });
        } else {
            const spent = got.code !== null && SPENT.has(got.code);
            if (spent) drop(card.item_id);
            // A claim whose label changed is asked again with the new one, under the same id.
            if (got.code === 'claim_changed') answered.delete(card.item_id);
            status_line.value = { ok: false, text: spent ? got.error : fail_text(got) };
        }
    } finally {
        in_flight.value = false;
    }
    refill();
}

function grade(choice: RetestChoice): void {
    const card = turn.value;
    if (card)
        void press(
            card,
            () => post_review_study(study_request(card, choice)),
            (data) => data.study?.answer_id
        );
}

function sign(choice: SignoffChoice): void {
    const card = claim.value;
    if (card)
        void press(
            card,
            () => post_review_signoff(signoff_request(card, choice)),
            (data) => data.signoff?.answer_id
        );
}

/** The bridge hands no card back for either (`review.py` `undo`), so the hand is read again. It comes back in the
 *  draw's own order, ahead of every turn not graded yet, with the buttons held until it has. */
async function undo(): Promise<void> {
    const target = undo_target.value;
    if (!target || in_flight.value) return;
    const at = part.value;
    in_flight.value = true;
    status_line.value = null;
    try {
        const got = await post_review_undo(target);
        writes += 1;
        const top = undo_stacks.value[at].at(-1);
        if (top?.answer_id === target.answer_id && (got.ok || got.code === 'already_undone' || got.code === 'unknown_answer')) {
            undo_stacks.value[at].pop();
            answered.delete(top.item_id);
        }
        const stats = got.ok ? got.data.stats : got.body?.stats;
        if (stats) emit('stats', stats);
        if (got.ok) {
            turns.value = at === 'turns' ? [] : turns.value;
            claims.value = at === 'signoff' ? [] : claims.value;
            await load();
        }
        status_line.value = got.ok ? { ok: true, text: got.data.message } : { ok: false, text: fail_text(got) };
    } finally {
        in_flight.value = false;
    }
}

function on_key(event: KeyboardEvent): void {
    if (down.value !== null) return;
    const bar: readonly (RetestChoice | SignoffChoice)[] = part.value === 'turns' ? turn_bar.value : claim_bar.value;
    const choice = choice_key(event, bar);
    if (choice === null) return;
    event.preventDefault();
    if (choice === 'undo') void undo();
    else if (part.value === 'turns') grade(choice as RetestChoice);
    else sign(choice as SignoffChoice);
}

watch(
    () => props.refresh_token,
    () => {
        if (!loading.value && !in_flight.value) void load();
    }
);
onMounted(() => {
    window.addEventListener('keydown', on_key);
    void load();
});
onBeforeUnmount(() => window.removeEventListener('keydown', on_key));
</script>

<style scoped>
/* Tokens and the play area: owned by laya-review.css — see the note there. */
.ls {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
}
.ls-parts {
    display: flex;
    gap: 8px;
}
.ls-count {
    margin-left: 6px;
}
.ls-fault {
    display: block;
}
.ls-question {
    margin: 0;
    color: var(--lr-ink);
    font-size: 1rem;
    line-height: 1.55;
}
.ls-proposed {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 0;
}
.ls-request {
    margin: 0 0 10px;
    padding: 6px 10px;
    border-radius: 3px;
    background: var(--lr-tint);
    color: var(--lr-ink-2);
    overflow-wrap: anywhere;
}
</style>
