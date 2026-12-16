<template>
    <section class="fui-panel st-card" aria-labelledby="st-doctor-title">
        <div class="st-card__head">
            <h2 id="st-doctor-title" class="fui-techtext st-card__title" :title="ABOUT">Machine health</h2>
            <span v-if="report" class="fui-tag" :class="VERDICT_CLASS[verdict_level(report)]">{{ report.verdict }}</span>
            <span
                v-for="count in tally"
                :key="count.level"
                :class="LEVEL_CHIPS[count.level]"
                :title="`${count.n} ${LEVEL_WORDS[count.level]}`"
            >
                {{ LEVEL_MARKS[count.level] }} {{ count.n }}
            </span>
            <span class="lr-grow"></span>
            <button type="button" class="board-btn sd-btn--quiet" :disabled="loading" title="Run the checks again" @click="load">
                {{ loading ? 'CHECKING…' : 'REFRESH' }}
            </button>
        </div>

        <StatusNotes :notes="notes" />
        <div v-if="problem?.restart" class="sd-line">
            <RestartCommand why="Restart the bridge by hand, and this card reads its checks." />
        </div>
        <p v-if="!report && loading" class="lr-loading">Running the checks…</p>
        <p v-else-if="!report && !problem" class="lr-loading" title="No report yet">
            <span aria-hidden="true">—</span><span class="st-sr">No report yet</span>
        </p>

        <div v-if="report" class="st-picks">
            <strong>{{
                issues === 1 ? 'One check needs attention' : issues ? issues + ' checks need attention' : 'No outstanding warnings'
            }}</strong>
            <button class="board-btn" :aria-expanded="show_all" @click="show_all = !show_all">
                {{ show_all ? 'Hide passing checks' : 'Show all checks' }}
            </button>
        </div>
        <div v-if="report" class="sd-sections">
            <section v-for="section in shown" :key="section.title" class="sd-section" :aria-label="section.title">
                <h3 class="sd-label">{{ section.title }}</h3>
                <ul class="sd-checks">
                    <li
                        v-for="{ check, row, link, post, restarts, title } in section.rows"
                        :key="check.name"
                        class="sd-check"
                        :class="`sd-check--${check.level}`"
                        :title="row.tip"
                    >
                        <span class="st-mark" :class="`st-mark--${check.level}`" aria-hidden="true">{{ LEVEL_MARKS[check.level] }}</span>
                        <span class="sd-check__name"
                            >{{ row.name }}<span class="st-sr">: {{ LEVEL_WORDS[check.level] }}</span></span
                        >
                        <span v-if="!row.inline" class="sd-check__value">{{ row.value }}</span>
                        <a v-if="link" class="board-btn sd-btn--row sd-check__door" :href="link.href" :title="title">
                            {{ link.label }}
                        </a>
                        <button
                            v-else-if="post"
                            type="button"
                            class="board-btn sd-btn--row sd-check__door"
                            :class="door_class(post)"
                            :disabled="acting !== null"
                            :title="title"
                            @click="press_door(post)"
                        >
                            {{ door_label(post) }}
                        </button>
                        <button
                            v-else-if="restarts && restart.door.value === 'button'"
                            type="button"
                            class="board-btn sd-btn--row sd-check__door"
                            :class="{ 'sd-btn--armed': restart.armed.value }"
                            :disabled="acting !== null || restart.flying.value"
                            :title="restart.tip.value"
                            @click="restart.press()"
                        >
                            {{ restart.label.value }}
                        </button>
                        <div
                            v-if="row.has_fix"
                            class="sd-check__fix"
                            :class="{ 'sd-check__fix--inline': row.inline, 'sd-check__fix--beside': row.inline && row.door !== null }"
                        >
                            <span v-if="row.before" class="sd-check__how">{{ row.before }}</span>
                            <CopyCommand v-if="row.command" :command="row.command" :title="row.how" />
                            <code v-else-if="row.template" class="sd-check__template" :title="TEMPLATE_TIP">{{ row.template }}</code>
                            <span v-if="row.after" class="sd-check__how">{{ row.after }}</span>
                            <template v-if="restarts && restart.door.value === 'command'">
                                <span class="sd-chip sd-chip--warn" :title="restart_by_hand">BY HAND</span>
                                <RestartCommand :why="restart_by_hand" />
                            </template>
                            <CopyCommand v-if="row.snippet" bare into="settings.json" :command="row.snippet" :title="row.how" />
                            <a
                                v-if="row.link"
                                class="board-btn sd-btn--row sd-btn--quiet"
                                :href="row.link"
                                target="_blank"
                                rel="noopener noreferrer"
                                :title="`Open ${row.link} in a new tab`"
                            >
                                INSTALL PAGE ↗
                            </a>
                        </div>
                    </li>
                </ul>
            </section>
        </div>
    </section>

    <UpdateCard />
    <LayaCard />
</template>

<script setup lang="ts">
/**
 * SETUP: whether the rack itself is up to date (`UpdateCard.vue`), the machine's health, and the
 * two installs a first run needs (the agent hooks, Laya).
 *
 * THIS MACHINE is `tldrack doctor`, a section a column: each check is a mark, a name and a short
 * value. A check that is not ok carries its fix on its own row. Where the bridge has a route that
 * does it, the fix is a button and the command is the button's title; where it has none, the
 * command stays on screen with a COPY. Which is which, how a command is found and what is drawn
 * of the words round it: owned by `setup-fixes.ts` — see the note there.
 *
 * A FIX THAT ENDS IN A RESTART HAS RESTART BRIDGE ON ITS OWN ROW: the same press as the PLUGINS
 * tab's, pressed twice (`use-restart-press.ts` owns it, `setup-fixes.ts` why it is no link). What
 * the press came to is said by the update card at the top of this tab, which follows every run of
 * that route. On a bridge that cannot be asked, the row shows the command with its COPY, under the
 * word BY HAND.
 *
 * THE ONE RESTART LINE THAT IS NEVER A BUTTON is drawn only when the bridge answers 404 to
 * `/doctor`: a bridge that old has no restart action either (`bridge/tldrack/update.py` added it
 * later), so nothing on this page can ask it.
 *
 * A FIX THAT WRITES TAKES TWO PRESSES. The hooks install writes an agent's own settings file and
 * the suggester starts a model call per turn, so the first press arms the button and the second
 * runs it. While a button is armed, what its second press does is on screen as the card's first
 * status line (`armed-notes.ts` owns why). One arm for the card, the restart's included; a re-read
 * keeps it only while its button is still on screen. One door is filled, the first fix of a
 * failure or else of a warning (`setup-fixes.ts` `primary_door`): every other one is a plain press.
 *
 * The report is read when the tab opens, on REFRESH, when the browser tab comes back to the
 * front, and after a fix: never on a timer (`page-bridge.ts` owns the rule). A report already on
 * screen stays while a newer read is out, or failed: a stale answer with the reason beside it
 * beats an empty card.
 */
import './settings-dense.css';

import { computed, ref } from 'vue';

import { useArmedAction } from '../composables/useArmedAction.ts';
import CopyCommand from './CopyCommand.vue';
import LayaCard from './LayaCard.vue';
import RestartCommand from './RestartCommand.vue';
import StatusNotes from './StatusNotes.vue';
import UpdateCard from './UpdateCard.vue';
import { ARMED_READ_MS, armed_note } from './armed-notes.ts';
import {
    DOCTOR_LEVELS,
    LEVEL_MARKS,
    LEVEL_WORDS,
    doctor_counts,
    fetch_doctor,
    install_hooks,
    verdict_level,
    type DoctorLevel,
    type DoctorReport,
} from './doctor-client.ts';
import { set_next_step_mode } from './optional-parts-client.ts';
import { use_reload } from './page-bridge.ts';
import {
    SO_THE_FIX_IS_READ,
    check_row,
    door_consequence,
    door_key,
    door_link,
    door_tip,
    is_post_door,
    primary_door,
    type PostDoor,
} from './setup-fixes.ts';
import type { StatusNote } from './status-notes.ts';
import { use_armed_line, use_restart_press } from './use-restart-press.ts';

const ABOUT = 'What tldrack doctor prints, read from the running bridge. A part that is missing says how to get it.';
const RESTART_BY_HAND = 'This bridge cannot restart itself. After the edit, run this in a terminal.';
const VERDICT_CLASS: Readonly<Record<DoctorLevel, string>> = { ok: 'fui-tag--ok', warn: 'fui-tag--warn', fail: 'sd-tag--bad', off: '' };
/** A count beside the verdict: boxed in its level's hue, and a plain dim count for what is off by choice. */
const LEVEL_CHIPS: Readonly<Record<DoctorLevel, string>> = {
    ok: 'sd-chip sd-chip--ok',
    warn: 'sd-chip sd-chip--warn',
    fail: 'sd-chip sd-chip--bad',
    off: 'fui-count',
};
const TEMPLATE_TIP = 'Put your own value in place of each <…> before you run this. The page copies only a line that runs as written.';

const report = ref<DoctorReport | null>(null);
const loading = ref(false);
/** Why the last read gave no report, when the reason is not "the bridge is down" (the banner says that). `restart`: the fix is a restart. */
const problem = ref<{ text: string; restart: boolean } | null>(null);
/** The fix in flight, by its door's key: one at a time, since each ends in a fresh report. */
const acting = ref<string | null>(null);
/** What the last fix answered. On the card, not the check: a fixed check loses its button, and the answer must outlive it. */
const action_note = ref<{ ok: boolean; text: string } | null>(null);
/** One arm for the card: a fix that posts, or the restart a fix ends in. */
const arm = useArmedAction(ARMED_READ_MS);
const restart = use_restart_press({ arm, so_that: SO_THE_FIX_IS_READ });
/** Why a restart row shows the command: the bridge's no to this card's press, or that it cannot restart itself. */
const restart_by_hand = computed(() => restart.refused.value ?? RESTART_BY_HAND);

/** Every check with what its row shows of it: its fix, and which kind of door it has, if any. */
const sections = computed(() =>
    (report.value?.sections ?? []).map((section) => ({
        title: section.title,
        rows: section.checks.map((check) => {
            const row = check_row(check, section.title);
            const door = row.door;
            const post = door !== null && is_post_door(door) ? door : null;
            return {
                check,
                row,
                link: door ? door_link(door) : null,
                post,
                restarts: door?.kind === 'restart',
                title: door !== null && door.kind !== 'restart' ? door_tip(door, row.how) : '',
            };
        }),
    }))
);
const all_rows = computed(() => sections.value.flatMap((section) => section.rows));
const show_all = ref(false);
const issues = computed(() => all_rows.value.filter(({ check }) => check.level === 'warn' || check.level === 'fail').length);
const shown = computed(() =>
    show_all.value
        ? sections.value
        : sections.value
              .map((section) => ({
                  ...section,
                  rows: section.rows.filter(({ check }) => check.level !== 'ok'),
              }))
              .filter((section) => section.rows.length)
);
/** The one filled door, by its key. */
const primary = computed(() => primary_door(all_rows.value.map(({ check, row }) => ({ level: check.level, door: row.door }))));

/** How many checks stand at each level, the levels with none left out. */
const tally = computed(() => {
    if (!report.value) return [];
    const counts = doctor_counts(report.value);
    return DOCTOR_LEVELS.filter((level) => counts[level] > 0).map((level) => ({ level, n: counts[level] }));
});

const armed_line = use_armed_line(arm, restart, (key) => {
    const armed = all_rows.value.find(({ post }) => post !== null && door_key(post) === key);
    return armed?.post ? armed_note(door_label(armed.post), door_consequence(armed.post, armed.row.how)) : undefined;
});

const notes = computed<StatusNote[]>(() => {
    const out: StatusNote[] = [...armed_line.value];
    if (action_note.value) {
        out.push({
            key: 'action',
            tone: action_note.value.ok ? 'ok' : 'bad',
            label: action_note.value.ok ? 'DONE' : 'NOT DONE',
            text: action_note.value.text,
        });
    }
    if (problem.value) {
        // A refused read is a failure; a bridge that predates the route only waits for a restart.
        const tone = problem.value.restart ? 'warn' : 'bad';
        out.push({ key: 'problem', tone, urgent: true, label: report.value ? 'NOT RE-READ' : 'NO REPORT', text: problem.value.text });
    }
    return out;
});

let generation = 0;

async function load(): Promise<void> {
    const mine = ++generation;
    loading.value = true;
    const result = bridge.note(await fetch_doctor());
    if (mine !== generation) return; // a newer read is out: its answer is the one to draw
    loading.value = false;
    if (result.ok) {
        report.value = result.data;
        problem.value = null;
        // An arm must not outlive its button: keep it only for a door the new report still offers.
        arm.retain(all_rows.value.flatMap(({ row }) => (row.door ? [door_key(row.door)] : [])));
    } else if (result.kind === 'missing') {
        problem.value = { text: 'The running bridge predates this page’s checks. Restart it once by hand.', restart: true };
    } else {
        problem.value = result.kind === 'unreachable' ? null : { text: result.error, restart: false };
    }
}

const bridge = use_reload(() => void load());

function door_class(door: PostDoor): string {
    const key = door_key(door);
    if (arm.armed.value === key) return 'sd-btn--armed';
    return primary.value === key ? 'sd-btn--primary' : '';
}

/** The word on a door that posts. A link door carries its own (`door_link`), and the restart its own (`use-restart-press.ts`). */
function door_label(door: PostDoor): string {
    const key = door_key(door);
    const verb = door.kind === 'install-hooks' ? 'INSTALL' : 'TURN ON';
    if (acting.value === key) return door.kind === 'install-hooks' ? 'INSTALLING…' : 'TURNING ON…';
    return arm.armed.value === key ? `${verb}?` : verb;
}

/** A door that posts takes two presses. */
function press_door(door: PostDoor): void {
    arm.press(door_key(door), () => void run_door(door));
}

/** One fix: post it, say what the bridge answered, and read the report again. */
async function run_door(door: PostDoor): Promise<void> {
    acting.value = door_key(door);
    let answer: { ok: boolean; text: string };
    if (door.kind === 'install-hooks') {
        const result = bridge.note(await install_hooks(door.profile));
        answer = result.ok ? { ok: true, text: result.data.message } : { ok: false, text: result.error };
    } else {
        const result = bridge.note(await set_next_step_mode(door.mode));
        answer = result.ok ? { ok: true, text: `The next step suggester is ${result.data.mode}.` } : { ok: false, text: result.error };
    }
    acting.value = null;
    action_note.value = answer;
    if (answer.ok) await load();
}
</script>
