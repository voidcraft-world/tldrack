<script setup lang="ts">
/**
 * ASK: the operator talks to an agent about the playbook on the board, under that board. A request starts a session
 * (`DescribePlaybook.vue`), and from then on this is that session's own terminal, so a follow-up is typed as anywhere on the
 * rack. A session stays here for as long as it is there: owned by `bridge/tldrack/playbooks/writers.py` — see the note there.
 * What it proposes shows on the board as a ghost: owned by `proposals.ts`.
 */
import { computed, onMounted, ref, shallowRef, watch } from 'vue';
import type { PlaybookWriter } from '@tldrack/schemas/playbooks';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { useTtydFontStep } from '../composables/useTtydFontStep.ts';
import { TTYD_FRAME_ALLOW } from '../engine/terminal/terminal-clipboard.ts';
import { clamp_render_options, load_render_options, type TerminalRenderOptions } from '../engine/terminal/terminal-render-options.ts';
import { chat_url, terminal_origin } from './chat-terminal.ts';
import DescribePlaybook from './DescribePlaybook.vue';
import type { Book, PlaybooksDesk } from './playbooks-client.ts';
import { ARM_MS, WRITER_WORDS } from './run-view.ts';

const props = defineProps<{
    book: Book;
    /** The sessions that were asked about it. */
    chats: readonly PlaybookWriter[];
    /** The one its next session should start in comes first. */
    directories: readonly string[];
    desk: PlaybooksDesk;
}>();
const emit = defineEmits<{ close: []; open: [session: string] }>();
const about = defineModel<string>('about', { required: true });
/** The one on screen. Null: a new request. */
const session = defineModel<string | null>('session', { required: true });

/** Started here, and not in the bridge's list yet. */
const started = ref<string | null>(null);
const shown = computed(() => {
    const name = session.value;
    return name !== null && (name === started.value || props.chats.some((one) => one.session === name)) ? name : null;
});
watch(
    () => props.chats,
    (chats) => {
        if (chats.some((one) => one.session === started.value)) started.value = null;
    }
);
function begin(name: string) {
    started.value = session.value = name;
    props.desk.refresh();
}

const origin = ref<string | null>();
async function find_terminal() {
    origin.value = undefined;
    origin.value = await terminal_origin();
}
onMounted(find_terminal);
/** What the frame was opened with. A later size is pushed into it, so it keeps its connection. */
const render = shallowRef<TerminalRenderOptions>(load_render_options());
const opened_with = render.value;
const src = computed(() => (shown.value && origin.value ? chat_url(origin.value, shown.value, opened_with) : null));
const frame = ref<HTMLIFrameElement | null>(null);
const { push_font_size, on_frame_load } = useTtydFontStep({
    frame,
    get_options: () => render.value,
    apply: (next) => {
        render.value = clamp_render_options(next);
        push_font_size();
    },
    dpi_scale: 1,
});

const { armed, press, disarm } = useArmedAction(ARM_MS);
const ending = ref(false);
const problem = ref('');
watch(shown, () => {
    disarm();
    problem.value = '';
});
async function end(name: string) {
    ending.value = true;
    const why = await props.desk.end_chat(name);
    ending.value = false;
    if (why) problem.value = why;
    else if (session.value === name) started.value = session.value = null;
}
</script>

<template>
    <div class="chat" role="region" :aria-label="`Ask about ${book.title}`">
        <div class="tabs">
            <button
                v-for="one in chats"
                :key="one.session"
                class="board-btn"
                :aria-pressed="one.session === shown"
                @click="session = one.session"
            >
                {{ one.session }}
                <span :class="one.state">{{ one.drafted && one.state === 'idle' ? 'proposed' : WRITER_WORDS[one.state] }}</span>
            </button>
            <button class="board-btn" :aria-pressed="shown === null" @click="session = null">+ NEW REQUEST</button>
            <span class="grow"></span>
            <template v-if="shown">
                <button class="board-btn" @click="emit('open', shown)">Open on the rack</button>
                <button class="board-btn" :disabled="ending" @click="press('end', () => end(shown!))">
                    {{ ending ? 'ENDING…' : armed ? 'END IT? PRESS AGAIN' : 'END CHAT' }}
                </button>
            </template>
            <button class="board-btn" aria-label="Close the chat" @click="emit('close')">✕</button>
        </div>
        <p v-if="armed" role="status">This closes its session. What it proposed stays on the board.</p>
        <p v-if="problem" class="problem" role="alert">{{ problem }}</p>
        <DescribePlaybook
            v-if="shown === null"
            v-model:about="about"
            class="ask"
            :books="[book]"
            :of="book"
            :directories="directories"
            :describe="desk.describe"
            @started="begin"
            @close="emit('close')"
            @open="emit('open', $event)"
        />
        <iframe
            v-else-if="src"
            :key="src"
            ref="frame"
            :title="`Terminal of ${shown}`"
            :allow="TTYD_FRAME_ALLOW"
            :src="src"
            @load="on_frame_load"
        ></iframe>
        <p v-else-if="origin === null" class="problem" role="alert">
            Its terminal could not be found from here. <button class="board-btn" @click="find_terminal">Try again</button>
        </p>
    </div>
</template>

<style scoped>
.chat {
    display: flex;
    flex-direction: column;
    height: clamp(230px, 42vh, 520px);
    border-top: 2px solid var(--accent);
    background: var(--paper);
}
.tabs {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    padding: 8px 16px;
}
.tabs .board-btn {
    padding: 6px 10px;
}
.tabs [aria-pressed='true'] {
    color: var(--accent);
    background: var(--tint);
    border-color: var(--accent);
}
.grow {
    flex: 1;
}
/* A button lays its parts out side by side, without the space between them. */
.tabs button span {
    margin-left: 8px;
    color: var(--muted);
    text-transform: none;
}
.tabs button .asks {
    color: var(--warn);
}
.tabs button .writing {
    color: var(--good);
}
p {
    margin: 0;
    padding: 0 16px 8px;
    color: var(--muted);
}
.problem {
    color: var(--warn);
}
.ask {
    flex: 1;
    align-content: start;
    overflow: auto;
    padding: 4px 16px 12px;
}
iframe {
    flex: 1;
    width: 100%;
    min-height: 0;
    border: none;
    background: #000;
}
</style>
