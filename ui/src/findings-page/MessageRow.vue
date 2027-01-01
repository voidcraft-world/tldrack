<script setup lang="ts">
/**
 * One message between two sessions: what became of it, who sent it to whom, when, its first two lines, and why it waits or never
 * went. The press that shows the rest is there only when something is hidden.
 *
 * The text, both names and the reason are whatever some session wrote: interpolated, never bound as HTML.
 */
import { computed, ref } from 'vue';

import { TELL_TEXT_SHOWN_MAX, type SessionTell, type TellState } from '@tldrack/schemas/session-tells.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import { LINE, use_hidden_lines } from '../agent-rack/hidden-lines.ts';
import { mdiCancel, mdiCheck, mdiChevronDown, mdiClockOutline, mdiMinusCircleOutline } from '../config/icons.ts';
import PathIcon from './PathIcon.vue';

const props = defineProps<{ tell: SessionTell; now_ms: number }>();

const STATES: Readonly<Record<TellState, { word: string; icon: string }>> = {
    queued: { word: 'Waiting', icon: mdiClockOutline },
    delivered: { word: 'Delivered', icon: mdiCheck },
    dropped: { word: 'Dropped', icon: mdiMinusCircleOutline },
    refused: { word: 'Refused', icon: mdiCancel },
};
const FOLDED_LINES = 2;

const body = ref<HTMLElement | null>(null);
const hidden = use_hidden_lines(
    body,
    () => FOLDED_LINES,
    () => props.tell.text
);
const open = ref(false);
/** An end as the rack shows it. Its tmux name, which is what `tldrack tell` prints, is in the title. */
const from = computed(() => props.tell.from_name ?? props.tell.from);
const to = computed(() => props.tell.to_name ?? props.tell.to);
/** Folded, a blank line would be one of the two. */
const shown = computed(() => (open.value ? props.tell.text : props.tell.text.replace(/\n\s*\n/g, '\n')));
const when = (at: number): string => new Date(at * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
</script>

<template>
    <li class="message" :data-tell="tell.id" :data-state="tell.state">
        <span class="message__state"
            ><PathIcon :path="STATES[tell.state].icon" />{{ STATES[tell.state].word
            }}<span v-if="tell.times" class="message__times" :title="`${tell.times} times`"
                ><span aria-hidden="true">×{{ tell.times }}</span
                ><span class="message__unseen">{{ tell.times }} times</span></span
            ></span
        >
        <p class="message__ends">
            <b :title="tell.from">{{ from }}</b>{{ ' '
            }}<span class="message__to"><span aria-hidden="true">→</span><span class="message__unseen">to</span></span
            >{{ ' ' }}<b :title="tell.to">{{ to }}</b>
        </p>
        <time class="message__age" :datetime="new Date(tell.at * 1000).toISOString()" :title="when(tell.at)">{{
            closed_ago(tell.at, now_ms)
        }}</time>
        <button
            v-if="hidden > 0"
            type="button"
            class="message__more"
            :aria-expanded="open"
            :aria-label="`Whole message from ${from} to ${to}`"
            :title="open ? 'Show less' : 'Show all'"
            @click="open = !open"
        >
            <PathIcon :path="mdiChevronDown" />
        </button>
        <div class="message__said">
            <p
                ref="body"
                class="message__text"
                :class="{ 'message__text--cut': !open }"
                :style="{ '--message-line': LINE, '--message-lines': FOLDED_LINES }"
            >
                {{ shown }}
            </p>
            <p v-if="open && tell.truncated" class="message__cut">Only the first {{ TELL_TEXT_SHOWN_MAX.toLocaleString() }} characters.</p>
            <p v-if="tell.reason" class="message__reason">{{ tell.reason }}</p>
        </div>
    </li>
</template>

<style scoped>
.message {
    display: grid;
    grid-template-columns: 112px minmax(0, 1fr) auto 32px;
    align-items: center;
    column-gap: 12px;
    padding: 10px 10px 12px 16px;
    font-size: 15px;
}
.message + .message {
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
}
.message p {
    margin: 0;
}
.message__state {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    color: var(--message-mark);
    font-size: 13px;
    font-weight: 600;
}
.message[data-state='queued'] {
    --message-mark: var(--fui-accent);
}
.message[data-state='delivered'] {
    --message-mark: var(--color-accent-green);
}
.message[data-state='dropped'] {
    --message-mark: var(--fui-warn);
}
.message[data-state='refused'] {
    --message-mark: var(--fui-bad);
}
.message__times {
    position: relative;
    font-variant-numeric: tabular-nums;
}
.message__ends {
    min-width: 0;
    overflow-wrap: anywhere;
    font: 600 13.5px/1.5 var(--fui-mono);
}
.message__to,
.message__age {
    color: var(--rack-muted);
}
.message__to {
    position: relative;
    font-family: system-ui, sans-serif;
}
.message__age {
    font-size: 13px;
    font-variant-numeric: tabular-nums;
}
.message__more {
    display: grid;
    grid-column: 4;
    grid-row: 1;
    width: 32px;
    height: 32px;
    margin-block: -6px; /* a row with a press is as high as one without */
    padding: 0;
    border: 0;
    border-radius: 6px;
    background: none;
    color: var(--rack-muted);
    cursor: pointer;
    place-items: center;
}
@media (hover: hover) {
    .message__more:hover {
        background: var(--rack-raised);
        color: var(--rack-text);
    }
}
.message__more[aria-expanded='true'] svg {
    rotate: 180deg;
}
.message__said {
    grid-row: 2;
    grid-column: 2 / span 2;
    min-width: 0;
    max-width: 100ch;
}
/* The lines that the writer wrote are kept, and what is indented stays so. */
.message__text {
    overflow-wrap: anywhere;
    line-height: var(--message-line);
    white-space: pre-wrap;
}
.message__text--cut {
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: var(--message-lines);
    line-clamp: var(--message-lines);
}
.message__cut,
.message__reason {
    font-size: 13px;
    line-height: 1.5;
}
.message__cut {
    color: var(--rack-muted);
}
.message .message__reason {
    margin-top: 2px;
    overflow-wrap: anywhere;
    color: var(--message-mark);
}
/* Read out, and not drawn: the arrow says it. */
.message__unseen {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}
@media (max-width: 720px) {
    .message {
        grid-template-columns: minmax(0, 1fr) auto 32px;
        column-gap: 8px;
        padding: 10px 6px 12px 12px;
    }
    .message__ends {
        grid-row: 2;
        grid-column: 1 / -1;
        padding-top: 4px;
    }
    .message__more {
        grid-column: 3;
    }
    .message__said {
        grid-row: 3;
        grid-column: 1 / -1;
        padding-right: 6px;
    }
}
/* A finger needs more room than a pointer: into the gap beside it and the row's own edges. */
@media (pointer: coarse) {
    .message__more {
        width: 44px;
        height: 44px;
        margin: -12px -6px;
    }
}
</style>
