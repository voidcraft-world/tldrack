<template>
    <article class="fui-panel lr-card" :aria-label="label">
        <span class="fui-corner tl"></span>
        <span class="fui-corner br"></span>
        <div class="lr-card__tags">
            <span class="fui-tag fui-tag--warn" :title="note">{{ tag }}</span>
            <span v-if="card.truncated" class="fui-tag" :title="tail_title(card)">TAIL</span>
        </div>
        <div v-if="!conversation" class="lr-text" tabindex="0">
            <LayaReadText :text="card.text" :read="card.read ?? null" />
        </div>
        <FuiDisclosure v-model="conversation">Conversation · your ask, the turn, its closing</FuiDisclosure>
        <LayaConversation :text="card.text" :read="card.read ?? null" :at="card.at" :open="conversation" :turn="null" />
    </article>
</template>

<script setup lang="ts">
/**
 * A card graded from its text alone: a retest's (`LayaReviewDeck.vue`) and a drawn turn's (`LayaStudyLane.vue`). It
 * takes the text, when the turn ended and how much of it was cut, and has no prop for a label, a score or a stratum, so
 * neither caller can show one here. Key it by the card's `item_id`: a new card then starts at its first line.
 */
import type { ReviewRead } from '@tldrack/schemas/laya-review.ts';

import FuiDisclosure from './FuiDisclosure.vue';
import LayaConversation from './LayaConversation.vue';
import LayaReadText from './LayaReadText.vue';
import { tail_title } from './review-deck-model.ts';

defineProps<{
    card: { text: string; text_chars: number; truncated: boolean; at: string | null; read?: ReviewRead | null };
    label: string;
    tag: string;
    note: string;
}>();
/** The conversation round the turn, open or folded: the deck's own toggle, kept from card to card. */
const conversation = defineModel<boolean>('conversation', { required: true });
</script>
