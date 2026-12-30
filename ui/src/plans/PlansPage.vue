<script setup lang="ts">
/**
 * PLANS: every plan the rack knows, in one place, with the four things an operator does to one.
 *
 * - **Look**: plans are grouped by the directory they belong to (`plans-model.ts` `plan_directories`). Each is drawn
 *   by the card the rack's canvas pane uses (`PlanCard.vue`): its title, count and mark, and the chart with who holds what
 *   once STEPS is pressed. The title opens the plan's own page. The list never waits for a plan's steps, and why they
 *   are read only then: owned by `plan-library.ts` — see the note there.
 * - **Coordinator**: START COORDINATOR starts a coordinator that already has the plan, so it does not ask for one. It
 *   starts an agent on an account, so it takes two presses: the first opens RUN AS, the second picks the model
 *   and starts it (`plans-model.ts` `run_as_options`). While the operator has the script runner
 *   on, COORDINATOR+RUNNER beside it starts that same coordinator in the runner's trial (when it is drawn: owned by
 *   `agent-rack/launch-fork.ts` — see the note there). While they have adversarial review on, RUN AS also offers reviews
 *   for that one run, none chosen (`LaunchReviews.vue`). With any chosen the second press starts nothing: it asks for a
 *   third, under exactly what may run and the most it can use, and any change to that takes the question back. That is said
 *   from one reading of the plan's steps, and nothing can be confirmed while the list says there is a newer one.
 * - **Finish**: the card's MARK COMPLETE moves a plan to DONE whatever its steps say, and REOPEN brings it
 *   back. One press each: it is undone the same way, and nothing starts or stops.
 * - **Make**: NEW PLAN and IMPORT PLAN hand a request the bridge writes (`bridge/tldrack/plan_ask.py`
 *   owns the words, why this page cannot choose them, and why the two doors differ) to an agent.
 *   By default to a NEW SESSION, started in one of the saved launch directories with the request as
 *   its first prompt: that sends it, and starts an agent on an account, so it takes two presses like
 *   COORDINATOR. Or to a live session, into its input with no Enter, for the operator to read and send there.
 *   When it cannot go anywhere (the agent is mid-turn, a draft is in the way, no account is free) the
 *   page says why and offers the line to copy. What a new plan is for is a box of as many paragraphs
 *   as it takes: Enter is a new line there, and ⌘ or Ctrl with Enter sends. How a long one reaches
 *   the agent whole: owned by `bridge/tldrack/plan_ask.py` — see the note there.
 *
 * Nothing is kept in the page: four reads are polled (`/plans` as a light list, `/lead/state`, `/snapshot`, and the
 * runner's switch in `/features`), and `review-client.ts` reads whether reviews are on, so a reload shows the same; the saved directories are read when a
 * form opens. Only the last session and
 * directory picked are remembered, in this browser. What is a tile and who is on it: `plans-model.ts`.
 */
import { launch_directories_schema, type LaunchDirectories } from '@tldrack/schemas/launch-directories.ts';
import { PLAN_ASK_ABOUT_MAX } from '@tldrack/schemas/plan.ts';
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import PlanCard from '../agent-rack/PlanCard.vue';
import { read_feature_switch } from '../agent-rack/feature-switch.ts';
import { SCRIPT_RUNNER_FEATURE } from '../agent-rack/launch-fork.ts';
import { fetch_lead_state, post_lead_launch, type LeadState } from '../agent-rack/lead-client.ts';
import type { ReviewOwner } from '../agent-rack/review-client.ts';
import {
    plan_complete_refusal,
    post_plan_ask,
    post_plan_complete,
    post_plan_forget,
    type PlanCompleteRequest,
} from '../agent-rack/plan-client.ts';
import { fetch_plugin_state } from '../agent-rack/plugin-poller.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { RACK_PAGE } from '../config/pages.ts';
import { parse_profiles } from '../engine/terminal/terminal-status-logic.ts';
import { snapshot_sessions } from '../utils/snapshot-sessions.ts';
import { create_plan_library, type PlanLibraryState } from './plan-library.ts';
import {
    NEW_SESSION,
    NO_REVIEWS,
    about_room,
    ask_request,
    ask_targets,
    asked_reviews,
    directory_label,
    initial_directory,
    initial_target,
    lead_plan_request,
    matching_directories,
    offers_lead_runner,
    picked_targets,
    plan_directories,
    plan_tiles,
    reviewable_steps,
    row_done,
    run_as_options,
    type AskedReviews,
    type PlanSessionRow,
    type PlanTile,
    type ReviewPicks,
    type RunAs,
    type RunAsProfile,
} from './plans-model.ts';

/** Its own chunk: owned by `agent-rack/review-basics.ts` — see the note there. */
const LaunchReviews = defineAsyncComponent(() => import('./LaunchReviews.vue'));

const POLL_MS = 4000;
/** The rack's arm window (CLOSE?, PR?): long enough to read the label change, short enough to forget. */
const ARM_MS = 4000;
const LAST_SESSION_KEY = 'tldrack:plans-ask-session';
const LAST_DIRECTORY_KEY = 'tldrack:plans-ask-directory';

/** A remembered pick is a convenience: a browser that keeps no storage just starts on the defaults. */
function remembered(key: string): string | null {
    try {
        return localStorage.getItem(key);
    } catch {
        return null;
    }
}
function remember(key: string, value: string): void {
    try {
        localStorage.setItem(key, value);
    } catch {
        /* the next visit starts on the defaults */
    }
}

const base_url = (path: string): string => `${bridge_origin()}${path}`;
const page = (name: string): string => new URL(name, window.location.href).href;

/** Replaced whole, never changed in place: nothing in it needs watching. */
const plans = shallowRef<PlanLibraryState | null>(null);
const library = create_plan_library({ base_url, on_change: () => (plans.value = library.state()) });
const lead = ref<LeadState | null>(null);
const sessions = ref<PlanSessionRow[]>([]);
const profiles = ref<RunAsProfile[]>([]);
/** The operator has the script runner on for this rack. A read that did not answer keeps the last one. */
const runner_on = ref(false);
/** Reviews are on, as the rack's REVIEW button knows it: the same reader says so (`review-client.ts`), on its own pace.
 *  While they are off nothing of a run's reviews can be chosen. */
const reviews_on = ref(false);
/** False once a poll came back empty-handed: an older bridge, or none. */
const reachable = ref(true);
const now = ref(Date.now() / 1000);
const arm = useArmedAction(ARM_MS);

/** One line under the header: what the last press did, or why it did not. */
const notice = ref<{ text: string; bad: boolean; copy: string | null } | null>(null);
const copied = ref(false);

async function poll(): Promise<void> {
    const [answered, next_lead, next_snapshot, next_runner] = await Promise.all([
        library.read(),
        fetch_lead_state(base_url),
        fetch_plugin_state(base_url, '/snapshot', (body) => ({
            sessions: snapshot_sessions(body),
            profiles: parse_profiles((body as { profiles?: unknown } | null)?.profiles),
        })),
        read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE),
    ]);
    reachable.value = answered;
    plans.value = library.state();
    lead.value = next_lead;
    if (next_snapshot?.sessions) sessions.value = next_snapshot.sessions;
    if (next_snapshot?.profiles) profiles.value = next_snapshot.profiles;
    if (next_runner !== null) runner_on.value = next_runner;
    now.value = Date.now() / 1000;
}

let timer: number | null = null;
let reviews: ReviewOwner | null = null;
let left = false;
onMounted(() => {
    // Off the first paint: owned by `agent-rack/review-basics.ts` — see the note there.
    void import('../agent-rack/review-client.ts').then(({ create_review_owner }) => {
        if (left) return;
        reviews = create_review_owner({ base_url, on_change: () => (reviews_on.value = reviews?.view() !== undefined) });
    });
    void poll();
    timer = window.setInterval(() => {
        if (!document.hidden) void poll();
    }, POLL_MS);
});
onBeforeUnmount(() => {
    left = true;
    reviews?.dispose();
    if (timer !== null) window.clearInterval(timer);
});

/** The plans whose steps are open. */
const steps_open = ref(new Set<string>());
const steps_of = (tile: PlanTile): 'open' | 'closed' => (steps_open.value.has(tile.plan.key) ? 'open' : 'closed');
function toggle_steps(tile: PlanTile): void {
    if (!steps_open.value.delete(tile.plan.key)) steps_open.value.add(tile.plan.key);
}

const all_tiles = computed(() => {
    const opened = new Map([...(plans.value?.bodies ?? [])].filter(([key]) => steps_open.value.has(key)));
    return plan_tiles(plans.value?.rows, lead.value, sessions.value, now.value, opened);
});
const all_directories = computed(() => plan_directories(all_tiles.value));
const total = computed(() => all_tiles.value.running.length + all_tiles.value.finished.length);
const query = ref('');
const searching = computed(() => query.value.trim() !== '');
/** The directories whose DONE list is open. */
const done_open = ref(new Set<string>());
const directory_groups = computed(() => matching_directories(all_directories.value, query.value));
const matches = computed(() => directory_groups.value.reduce((sum, group) => sum + group.running.length + group.finished.length, 0));
watch(query, () => {
    arm.disarm();
    run_as.value = null;
});

function remember_done(path: string, event: Event): void {
    if (searching.value || !(event.currentTarget instanceof HTMLDetailsElement)) return;
    if (event.currentTarget.open) done_open.value.add(path);
    else done_open.value.delete(path);
}

/** The plan whose RUN AS row is open, which of its two buttons opened it, and what is chosen in it. It opens with no
 *  review ticked, and closing it forgets them. */
const run_as = ref<{
    key: string;
    runner_trial: boolean;
    picks: ReviewPicks;
    /** The RUN AS choice that waits for the third press, and everything the page said when it was picked. Only ever set
     *  beside chosen reviews. */
    confirming: { id: string; said: string } | null;
} | null>(null);
const run_as_choices = computed(() => run_as_options(lead.value, sessions.value, profiles.value));
/** The plan the open row's reviews are chosen from. */
const reviews_key = computed(() => (reviews_on.value ? (run_as.value?.key ?? null) : null));
const review_body = computed(() => (reviews_key.value === null ? undefined : plans.value?.bodies.get(reviews_key.value)));
const review_steps = computed(() => (review_body.value?.plan ? reviewable_steps(review_body.value.plan) : null));
/** The reviews the open row asks for, in words and as they would be sent; null for manual only. */
const asked = computed(() => (run_as.value ? asked_reviews(run_as.value.picks, review_body.value) : null));
/** Every plan with something open that needs its steps, and no other: each is read whole, and kept only this long. */
watch(
    () => new Set([...steps_open.value, ...(reviews_key.value === null ? [] : [reviews_key.value])]),
    (keys) => {
        library.open(keys);
        plans.value = library.state();
    }
);
/** What a confirmation stands for: the reviews as they would be sent, the reading of the plan they were said from, and the
 *  account and models they start with. */
const said_of = (choice: RunAs): string => JSON.stringify([asked.value?.choice, asked.value?.revision, choice]);
/** The choice being confirmed, while it still means what it meant when it was picked. A poll can move it under the button:
 *  the plan was pushed again, a step was finished, or the account or model named is another one now. */
const confirming = computed(() => {
    const picked = run_as.value?.confirming;
    if (!picked || !asked.value || asked.value.refusal) return null;
    return run_as_choices.value.find((choice) => choice.id === picked.id && said_of(choice) === picked.said) ?? null;
});
const moved = computed(() => !!run_as.value?.confirming && !confirming.value);
/** Switched off, what was ticked is forgotten: switching it on again starts from none. */
watch(reviews_on, (on) => {
    if (!on && run_as.value) run_as.value = { ...run_as.value, picks: NO_REVIEWS, confirming: null };
});
function pick_reviews(picks: ReviewPicks): void {
    if (run_as.value) run_as.value = { ...run_as.value, picks, confirming: null };
}
const lead_runner = computed(() => offers_lead_runner(lead.value, runner_on.value));

// ── NEW PLAN / IMPORT PLAN ──────────────────────────────────────────────────

const form = ref<'new' | 'import' | null>(null);
const about = ref('');
const doc_path = ref('');
const picked_target = ref(remembered(LAST_SESSION_KEY));
const sending = ref(false);

/** A lead does not write files, so it is not offered a plan to write. */
const targets = computed(() => ask_targets(sessions.value).filter((item) => form.value !== 'new' || !item.lead));
/** The last pick while it is still on offer, else a new session (`plans-model.ts`). */
const target = computed({
    get: () => initial_target(picked_target.value, targets.value),
    set: (value: string) => {
        picked_target.value = value;
    },
});
const fresh = computed(() => target.value === NEW_SESSION);

/** The saved launch directories, read when a form opens; null on a bridge that has none to say. */
const directories = ref<LaunchDirectories | null>(null);
const picked_directory = ref(remembered(LAST_DIRECTORY_KEY));
const directory = computed({
    get: () => initial_directory(directories.value, picked_directory.value) ?? '',
    set: (value: string) => {
        picked_directory.value = value;
    },
});

async function read_directories(): Promise<void> {
    const state = await fetch_plugin_state(base_url, '/launch-directories', (body) => {
        const parsed = launch_directories_schema.safeParse(body);
        return parsed.success ? parsed.data : null;
    });
    if (state) directories.value = state;
}

/** The room NEW PLAN's request has used: why the page counts instead of capping the field is `about_room`'s note. */
const room = computed(() => about_room(about.value));
const count = (value: number): string => value.toLocaleString('en-US');
const ABOUT_PLACEHOLDER = 'moving parsing off the main thread\n\nA line or several paragraphs: paste the whole thing.';

const ready = computed(() => {
    const field = form.value === 'new' ? about.value : doc_path.value;
    const fits = form.value !== 'new' || room.value.over === 0;
    return (
        !sending.value && fits && field.trim().length > 0 && (fresh.value || targets.value.some((item) => item.session === target.value))
    );
});
const START_KEY = 'ask\u0000new-session';
const start_armed = computed(() => arm.armed.value === START_KEY);

function open_form(kind: 'new' | 'import'): void {
    form.value = form.value === kind ? null : kind;
    notice.value = null;
    arm.disarm();
    if (form.value) void read_directories();
}

/** In a box of paragraphs Enter is a new line, so the form's send is ⌘ or Ctrl with it. */
function send_on_chord(event: KeyboardEvent): void {
    if (!(event.metaKey || event.ctrlKey) || event.isComposing) return;
    event.preventDefault();
    press_send();
}

/** A new session starts an agent on an account and sends the request, so it is armed; a draft is not. */
function press_send(): void {
    if (!ready.value) return;
    if (fresh.value) arm.press(START_KEY, () => void send_ask());
    else void send_ask();
}

async function send_ask(): Promise<void> {
    if (!ready.value || !form.value) return;
    sending.value = true;
    copied.value = false;
    const kind = form.value;
    const where = target.value;
    const cwd = fresh.value ? directory.value || null : null;
    const result = await post_plan_ask(base_url, ask_request(kind, kind === 'new' ? about.value : doc_path.value, where, cwd));
    sending.value = false;
    remember(LAST_SESSION_KEY, where);
    if (cwd) remember(LAST_DIRECTORY_KEY, cwd);
    if (result.ok) {
        const work = kind === 'new' ? 'writing the plan' : 'converting the document';
        const place = result.cwd ? ` in ${directory_label(directories.value, result.cwd)}` : '';
        const account = result.profile ? ` on ${result.profile}` : '';
        notice.value = result.started
            ? {
                  text: `Started ${result.session}${account}${place}: it is ${work} and stops before any step. It shows here at its first save.`,
                  bad: false,
                  copy: null,
              }
            : { text: `In ${result.session}'s input. Read it there, change it if you like, and press Enter.`, bad: false, copy: null };
        form.value = null;
        about.value = '';
        doc_path.value = '';
        void poll();
    } else {
        notice.value = { text: result.error, bad: true, copy: result.text };
    }
}

async function copy(text: string): Promise<void> {
    try {
        await navigator.clipboard.writeText(text);
        copied.value = true;
    } catch {
        notice.value = { text: 'The browser would not copy it. Select the line below and copy it by hand.', bad: true, copy: text };
    }
}

// ── a plan's own buttons ────────────────────────────────────────────────────

async function copy_path(tile: PlanTile): Promise<void> {
    await copy(tile.plan.path);
    notice.value = { text: `Copied ${tile.plan.path}`, bad: false, copy: null };
}

const choosing = (tile: PlanTile, runner_trial: boolean): boolean =>
    run_as.value?.key === tile.plan.key && run_as.value.runner_trial === runner_trial;

/** START COORDINATOR, or with `runner_trial` its COORDINATOR+RUNNER: open RUN AS for it, or close it again. */
function choose_run_as(tile: PlanTile, runner_trial = false): void {
    arm.disarm();
    run_as.value = choosing(tile, runner_trial) ? null : { key: tile.plan.key, runner_trial, picks: NO_REVIEWS, confirming: null };
}

/** The second press: start what the first one named, on the model this one names. With reviews chosen it only asks. */
function press_run_as(tile: PlanTile, choice: RunAs): void {
    if (run_as.value?.key !== tile.plan.key) return;
    // Reviews are ticked and the plan they were ticked on is not here: never start without them.
    if (!asked.value && picked_targets(run_as.value.picks) > 0) return;
    if (!asked.value) void lead_plan(tile, choice, null);
    else run_as.value.confirming = confirming.value?.id === choice.id ? null : { id: choice.id, said: said_of(choice) };
}

/** The third press, under what it allows. */
function press_confirmed(tile: PlanTile): void {
    if (confirming.value && asked.value) void lead_plan(tile, confirming.value, asked.value);
}

async function lead_plan(tile: PlanTile, choice: RunAs, reviews: AskedReviews | null): Promise<void> {
    const runner_trial = !!run_as.value?.runner_trial;
    run_as.value = null;
    const result = await post_lead_launch(base_url, lead_plan_request(tile.plan.key, runner_trial, choice, reviews?.choice));
    const as = choice.pair || choice.profile ? ` as ${choice.label}` : '';
    const trial = runner_trial ? ' in the script runner trial' : '';
    const allowed = reviews ? ` ${reviews.scope.most}` : '';
    notice.value = result.ok
        ? {
              text: `Coordinator started${as}${trial}: ${result.session}. It is on the rack now, and it already has this plan.${
                  result.unconfirmed ? ` ${result.unconfirmed}.` : allowed
              }`,
              bad: !!result.unconfirmed,
              copy: null,
          }
        : { text: `Coordinator not started: ${result.error}`, bad: true, copy: null };
    void poll();
}

/** What a RUN AS button does when it is pressed. */
function run_as_title(choice: RunAs): string {
    const when = asked.value ? 'Asks you to confirm the reviews, then starts' : 'Starts now';
    if (choice.pair) return `${when} on a Claude account: the coordinator on ${choice.label}, ${choice.workers}`;
    if (choice.profile) return `${when} on ${choice.label}, a Codex account, on its own model: ${choice.workers}`;
    return `${when} on the freest Claude or Codex account, on your default models`;
}

async function complete_plan(tile: PlanTile, request: PlanCompleteRequest): Promise<void> {
    arm.disarm();
    run_as.value = null;
    const result = await post_plan_complete(base_url, request);
    const done = request.completed
        ? `Marked ${tile.file} complete. It is under DONE, where REOPEN brings it back.`
        : `Reopened ${tile.file}.${row_done(tile.plan) ? ' Every step is done, so it stays under DONE.' : ''}`;
    notice.value = result.ok
        ? { text: done, bad: false, copy: null }
        : { text: plan_complete_refusal(request, result.error), bad: true, copy: null };
    void poll();
}

function forget_plan(tile: PlanTile): void {
    run_as.value = null;
    arm.press(`forget\u0000${tile.plan.key}`, () => {
        void post_plan_forget(base_url, tile.plan.key).then((result) => {
            notice.value = result.ok
                ? {
                      text: `Forgot ${tile.file}. Its file is untouched; any tldrack plan verb on it lists it again.`,
                      bad: false,
                      copy: null,
                  }
                : { text: `Not forgotten: ${result.error ?? 'the bridge refused'}`, bad: true, copy: null };
            void poll();
        });
    });
}

const armed = (kind: 'forget', tile: PlanTile): boolean => arm.armed.value === `${kind}\u0000${tile.plan.key}`;
</script>

<template>
    <div class="nv-board plans">
        <header class="nv-head fui-panel plans__head">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <strong class="fui-techtext plans__title">PLANS</strong>
            <span class="fui-tag" aria-live="polite">{{ searching ? `${matches} of ${total}` : total }}</span>
            <div v-if="total || query" class="plans__search">
                <input
                    v-model="query"
                    type="search"
                    aria-label="Search plans by title or path"
                    placeholder="Search by title or path"
                    @keydown.esc="query = ''"
                />
                <button v-if="query" type="button" class="board-btn" aria-label="Clear search" @click="query = ''">CLEAR</button>
            </div>
            <span class="plans__grow"></span>
            <button
                type="button"
                class="board-btn"
                :class="{ 'is-on': form === 'new' }"
                :aria-expanded="form === 'new'"
                title="Ask an agent to write a new plan: a new session by default, or one already on the rack."
                @click="open_form('new')"
            >
                <span class="fui-corner tl"></span><span class="fui-corner br"></span>NEW PLAN
            </button>
            <button
                type="button"
                class="board-btn"
                :class="{ 'is-on': form === 'import' }"
                :aria-expanded="form === 'import'"
                title="Ask an agent to convert a plan document you already have: a new session by default, or one already on the rack."
                @click="open_form('import')"
            >
                <span class="fui-corner tl"></span><span class="fui-corner br"></span>IMPORT PLAN
            </button>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <form v-if="form" class="fui-panel plans__form" @submit.prevent="press_send">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <label class="plans__field plans__field--wide" :class="{ 'plans__field--full': form === 'new' }">
                <span class="plans__label">
                    <b>{{ form === 'new' ? 'What should it plan?' : 'Which document?' }}</b>
                    <span
                        v-if="form === 'new' && room.used > 0"
                        class="plans__count"
                        :class="{ 'plans__count--over': room.over > 0 }"
                        :role="room.over > 0 ? 'alert' : undefined"
                    >
                        {{ count(room.used) }} / {{ count(PLAN_ASK_ABOUT_MAX)
                        }}{{ room.over > 0 ? ` · ${count(room.over)} too many: nothing was cut, shorten it to send` : '' }}
                    </span>
                </span>
                <textarea
                    v-if="form === 'new'"
                    v-model="about"
                    rows="4"
                    autocomplete="off"
                    :placeholder="ABOUT_PLACEHOLDER"
                    @keydown.enter="send_on_chord"
                ></textarea>
                <input
                    v-else
                    v-model="doc_path"
                    type="text"
                    maxlength="512"
                    autocomplete="off"
                    spellcheck="false"
                    placeholder="docs/plans/old-plan.md"
                />
            </label>
            <label class="plans__field">
                <b>Which session?</b>
                <select v-model="target">
                    <option :value="NEW_SESSION">＋ a new session</option>
                    <option v-for="item in targets" :key="item.session" :value="item.session">
                        {{ item.label }}{{ item.lead ? ' · coordinator' : '' }}
                    </option>
                </select>
            </label>
            <label v-if="fresh" class="plans__field">
                <b>In which directory?</b>
                <select v-if="directories" v-model="directory">
                    <option v-for="row in directories.directories" :key="row.path" :value="row.path" :title="row.path">
                        {{ row.label }}
                    </option>
                </select>
                <select v-else disabled>
                    <option>the bridge's default</option>
                </select>
            </label>
            <button
                type="submit"
                class="board-btn plans__send"
                :class="{ 'plans__send--armed': start_armed }"
                :disabled="!ready"
                :title="
                    fresh
                        ? start_armed
                            ? 'Press again: this starts an agent on one of your accounts and sends the request'
                            : 'Start a session with this as its first prompt'
                        : 'Put the request in its input, with no Enter'
                "
            >
                <span class="fui-corner tl"></span><span class="fui-corner br"></span
                >{{ sending ? 'SENDING…' : fresh ? (start_armed ? 'START IT?' : 'START A SESSION') : 'PUT IN ITS INPUT' }}
            </button>
            <p class="plans__hint">
                <template v-if="fresh">
                    {{
                        form === 'new'
                            ? 'A new session starts on the freest account (AUTO) with this request as its first prompt, so it runs at once: it writes the plan and stops before starting it. Two presses, because it starts an agent.'
                            : 'A new session starts on the freest account (AUTO) with this request as its first prompt, so it runs at once: it converts the document into a tldrack plan beside it and stops. A relative path is read from the directory above. Two presses, because it starts an agent.'
                    }}
                </template>
                <template v-else>
                    {{
                        form === 'new'
                            ? 'The session gets a request to write the plan and stop before starting it. Nothing is sent: it sits in the input until you press Enter there.'
                            : 'The session gets a request to convert the document into a tldrack plan beside it. Nothing is sent: it sits in the input until you press Enter there.'
                    }}
                </template>
                <template v-if="form === 'new'">
                    A short line goes in the request itself; anything longer, or with line breaks, reaches the agent whole as a file the
                    request names. Enter is a new line; ⌘ or Ctrl + Enter sends.
                </template>
            </p>
        </form>

        <p
            v-if="notice"
            class="fui-callout plans__notice"
            :class="{ 'fui-callout--warn': notice.bad }"
            :role="notice.bad ? 'alert' : 'status'"
        >
            {{ notice.text }}
            <template v-if="notice.copy">
                <button type="button" class="board-btn plans__copy" @click="copy(notice.copy)">
                    <span class="fui-corner tl"></span><span class="fui-corner br"></span>{{ copied ? 'COPIED' : 'COPY THE REQUEST' }}
                </button>
                <code class="plans__line">{{ notice.copy }}</code>
            </template>
        </p>

        <p v-if="!reachable" class="fui-callout fui-callout--warn" role="alert">
            The bridge did not answer with its plans. If it is running, it predates this page: restart it.
        </p>
        <p v-else-if="total === 0" class="plans__empty">
            No plans yet. <b>NEW PLAN</b> starts a session to write one. <b>IMPORT PLAN</b> converts a plan document you already have. A
            plan appears here the first time any <code>tldrack plan</code> verb touches it.
        </p>

        <p v-else-if="!matches" class="plans__empty" role="status">No plans match your search.</p>

        <section v-for="group in directory_groups" :key="group.path" class="plans__group" :aria-label="`Plans in ${group.label}`">
            <h2 class="plans__dir">
                <b>{{ group.label }}</b><span class="plans__dir-path" :title="group.path">{{ group.path }}</span
                ><span v-if="group.running.length > 0" class="plans__h fui-techtext">IN PROGRESS · {{ group.running.length }}</span>
            </h2>
            <div v-if="group.running.length > 0" class="plans__grid" role="group" aria-label="Plans still running">
                <article v-for="tile in group.running" :key="tile.plan.key" class="plans__tile">
                    <PlanCard
                        :card="tile.card"
                        :origin="bridge_origin()"
                        :reviews_on="reviews_on"
                        :steps="steps_of(tile)"
                        @steps="toggle_steps(tile)"
                        @complete="complete_plan(tile, $event)"
                    />
                    <div class="plans__meta" :title="tile.plan.path">
                        <b>{{ tile.file }}</b><span>{{ tile.folder }}</span
                        ><span>pushed {{ tile.pushed }}</span>
                        <span v-if="tile.moving">{{ tile.moving }}</span>
                        <span v-if="tile.on_it.length > 0">on it: {{ tile.on_it.join(', ') }}</span>
                    </div>
                    <div class="plans__acts" @keydown.esc="run_as = null">
                        <button
                            type="button"
                            class="plans__btn"
                            :class="{ 'plans__btn--open': choosing(tile, false) }"
                            :aria-expanded="tile.run ? undefined : choosing(tile, false)"
                            :disabled="!!tile.run"
                            :title="
                                tile.run ? `COORDINATOR run ${tile.run.id} is already on this plan` : 'Start a coordinator with this plan'
                            "
                            @click="choose_run_as(tile)"
                        >
                            {{ tile.run ? `COORDINATOR ${tile.run.id}` : 'START COORDINATOR' }}
                        </button>
                        <!-- Only while the runner is on and no run is on the plan yet: `plans-model.ts` `offers_lead_runner`. -->
                        <button
                            v-if="lead_runner && !tile.run"
                            type="button"
                            class="plans__btn"
                            :class="{ 'plans__btn--open': choosing(tile, true) }"
                            :aria-expanded="choosing(tile, true)"
                            title="Start a coordinator with this plan, in the script runner trial (experimental): it may also hand the rack one Node script (tldrack run). Its workers are not in the trial."
                            @click="choose_run_as(tile, true)"
                        >
                            COORDINATOR+RUNNER
                        </button>
                        <button type="button" class="plans__btn" title="Copy the plan file's path" @click="copy_path(tile)">
                            COPY PATH
                        </button>
                        <button
                            type="button"
                            class="plans__btn plans__btn--quiet"
                            :class="{ 'plans__btn--armed': armed('forget', tile) }"
                            :title="
                                armed('forget', tile)
                                    ? 'Press again to drop it from this list'
                                    : 'Drop it from this list. The file is not touched.'
                            "
                            @click="forget_plan(tile)"
                        >
                            {{ armed('forget', tile) ? 'FORGET?' : 'FORGET' }}
                        </button>
                        <div v-if="!tile.run && run_as?.key === tile.plan.key" class="plans__run-as" role="group" aria-label="Run as">
                            <LaunchReviews
                                v-if="reviews_on"
                                :steps="review_steps"
                                :failed="review_body?.state === 'failed'"
                                :picks="run_as.picks"
                                @pick="pick_reviews"
                            />
                            <div v-if="asked" class="plans__scope" role="group" aria-label="The reviews this run may use">
                                <b>{{ asked.scope.most }}</b>
                                <ul>
                                    <li v-for="line in asked.scope.targets" :key="line">{{ line }}</li>
                                </ul>
                                <p v-for="line in asked.scope.terms" :key="line">{{ line }}</p>
                                <p v-if="asked.refusal" class="plans__refusal" role="status">{{ asked.refusal }}</p>
                                <p v-else-if="moved" class="plans__refusal" role="status">
                                    The plan or the account changed after you picked. Read this again, then pick RUN AS again.
                                </p>
                            </div>
                            <span class="plans__run-as-label">RUN AS</span>
                            <button
                                v-for="choice in run_as_choices"
                                :key="choice.id"
                                type="button"
                                class="plans__btn plans__btn--choice"
                                :class="{ 'plans__btn--open': confirming?.id === choice.id }"
                                :aria-pressed="asked ? confirming?.id === choice.id : undefined"
                                :disabled="!!asked?.refusal"
                                :title="run_as_title(choice)"
                                @click="press_run_as(tile, choice)"
                            >
                                <b>{{ choice.label }}</b><small>{{ choice.workers }}</small>
                            </button>
                            <button
                                v-if="confirming && asked"
                                type="button"
                                class="plans__btn plans__btn--armed plans__confirm"
                                title="Starts the coordinator now, and lets it use the reviews above"
                                @click="press_confirmed(tile)"
                            >
                                START ON {{ confirming.label }} WITH AT MOST {{ asked.choice.calls_max }}
                                {{ asked.choice.calls_max === 1 ? 'REVIEW' : 'REVIEWS' }}?
                            </button>
                        </div>
                    </div>
                </article>
            </div>

            <details
                v-if="group.finished.length > 0"
                class="plans__done"
                :open="searching || done_open.has(group.path)"
                @toggle="remember_done(group.path, $event)"
            >
                <summary class="plans__h fui-techtext">DONE · {{ group.finished.length }}</summary>
                <div class="plans__grid">
                    <article v-for="tile in group.finished" :key="tile.plan.key" class="plans__tile">
                        <PlanCard
                            :card="tile.card"
                            :origin="bridge_origin()"
                            :reviews_on="reviews_on"
                            :steps="steps_of(tile)"
                            @steps="toggle_steps(tile)"
                            @complete="complete_plan(tile, $event)"
                        />
                        <div class="plans__meta" :title="tile.plan.path">
                            <b>{{ tile.file }}</b><span>{{ tile.folder }}</span
                            ><span>pushed {{ tile.pushed }}</span>
                        </div>
                        <div class="plans__acts">
                            <button type="button" class="plans__btn" title="Copy the plan file's path" @click="copy_path(tile)">
                                COPY PATH
                            </button>
                            <button
                                type="button"
                                class="plans__btn plans__btn--quiet"
                                :class="{ 'plans__btn--armed': armed('forget', tile) }"
                                :title="
                                    armed('forget', tile)
                                        ? 'Press again to drop it from this list'
                                        : 'Drop it from this list. The file is not touched.'
                                "
                                @click="forget_plan(tile)"
                            >
                                {{ armed('forget', tile) ? 'FORGET?' : 'FORGET' }}
                            </button>
                        </div>
                    </article>
                </div>
            </details>
        </section>
    </div>
</template>

<style scoped>
.plans {
    --fui-accent: rgba(157, 218, 255, 0.9);
}
.plans__head {
    position: relative;
}
.plans__title {
    font-size: 0.95rem;
    color: var(--fui-text);
}
.plans__grow {
    flex: 1 1 auto;
}
.plans a.board-btn {
    text-decoration: none;
}
.plans :deep(.board-btn.is-on) {
    background: color-mix(in srgb, var(--fui-accent) 20%, transparent);
    border-color: var(--fui-accent);
}
.plans .board-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
}

.plans__form {
    position: relative;
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 12px 14px;
    padding: 14px 16px;
}
.plans__field {
    display: flex;
    flex-direction: column;
    gap: 5px;
    min-width: 220px;
    font-size: 0.9rem;
}
.plans__field--wide {
    flex: 1 1 420px;
}
/* A request of paragraphs gets the form's whole width; the pickers and the button sit on the row under it. */
.plans__field--full {
    flex-basis: 100%;
}
.plans__label {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 2px 12px;
}
.plans__field b {
    font-size: 0.8rem;
    letter-spacing: 0.04em;
    color: var(--fui-text);
}
.plans__count {
    font-size: 0.75rem;
    font-variant-numeric: tabular-nums;
    color: var(--fui-text-dim);
}
.plans__count--over {
    color: #f8c146;
}
.plans__search {
    display: flex;
    align-items: center;
    gap: 8px;
    flex: 0 1 24rem;
    min-width: 0;
}
.plans__search input {
    flex: 1;
    min-width: 0;
}
.plans__search input,
.plans__field input,
.plans__field select,
.plans__field textarea {
    min-height: 36px;
    padding: 6px 10px;
    color: var(--fui-text);
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid color-mix(in srgb, var(--fui-accent) 45%, transparent);
    border-radius: 3px;
    font: inherit;
    font-size: 1rem;
}
/* Four lines to start; it grows with what is pasted (where the browser sizes a field to its content), up to most of
   the window, and scrolls past that. */
.plans__field textarea {
    min-height: 6.6em;
    max-height: 60vh;
    line-height: 1.45;
    resize: vertical;
    field-sizing: content;
}
.plans__search input:focus-visible,
.plans__field input:focus-visible,
.plans__field select:focus-visible,
.plans__field textarea:focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: 1px;
}
.plans__send {
    min-height: 36px;
}
/* The armed amber every armed control on the rack wears (`.plans__btn--armed` below). */
.plans .plans__send--armed {
    color: #1d1d1f;
    background: #f8c146;
    border-color: #f8c146;
}
.plans__hint {
    flex: 1 1 100%;
    margin: 0;
    font-size: 0.85rem;
    color: var(--fui-text-dim);
}

.plans__notice {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 12px;
    margin: 0;
}
.plans__line {
    flex: 1 1 100%;
    padding: 8px 10px;
    font: 0.82rem/1.5 var(--fui-mono, ui-monospace, monospace);
    color: var(--fui-text);
    background: rgba(255, 255, 255, 0.05);
    border-radius: 3px;
    overflow-wrap: anywhere;
    user-select: all;
}
.plans__empty {
    margin: 8px 2px;
    max-width: 76ch;
    color: var(--fui-text-dim);
}
.plans__empty b {
    color: var(--fui-text);
}

.plans__group {
    min-width: 0;
}
/* The directory a group belongs to: its name first, then the whole path, which gives way before the count does. */
.plans__dir {
    display: flex;
    align-items: baseline;
    gap: 4px 12px;
    margin: 10px 2px;
    padding-bottom: 6px;
    border-bottom: 1px solid color-mix(in srgb, var(--fui-accent) 30%, transparent);
    font-size: 1rem;
    font-weight: 400;
}
.plans__dir b {
    flex: none;
    max-width: 60%;
    color: var(--fui-text);
    font-weight: 600;
    overflow-wrap: anywhere;
}
.plans__dir-path {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 0.8rem;
    color: var(--fui-text-dim);
}
.plans__dir .plans__h {
    flex: none;
    margin: 0 0 0 auto;
}
.plans__done {
    margin-top: 10px;
}
.plans__h {
    margin: 6px 2px 10px;
    font-size: 0.75rem;
    letter-spacing: 0.12em;
    color: var(--fui-slate, #b5bdc6);
}
summary.plans__h {
    cursor: pointer;
}
.plans__grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 440px), 1fr));
    gap: 14px;
    align-items: start;
}
.plans__tile {
    display: flex;
    flex-direction: column;
    min-width: 0;
    border-radius: 4px;
    overflow: hidden;
    background: var(--rack-raised, #383c42);
}
.plans__meta {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 12px;
    padding: 6px 10px 2px;
    font-size: 0.8rem;
    color: var(--rack-muted, #b5bdc6);
}
.plans__meta b {
    color: var(--rack-text, #edf0f3);
    font-weight: 600;
}
.plans__acts {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    padding: 6px 10px 10px;
}
.plans__btn {
    min-height: 28px;
    padding: 0 10px;
    color: var(--rack-text, #edf0f3);
    background: rgba(244, 247, 255, 0.06);
    border: 1px solid rgba(244, 247, 255, 0.22);
    border-radius: 3px;
    cursor: pointer;
    font:
        0.72rem ui-monospace,
        'SF Mono',
        Menlo,
        monospace;
    letter-spacing: 0.08em;
}
.plans__btn:hover:not(:disabled) {
    border-color: rgba(244, 247, 255, 0.5);
}
.plans__btn:disabled {
    opacity: 0.55;
    cursor: default;
}
.plans__btn--quiet {
    color: var(--rack-muted, #b5bdc6);
    margin-left: auto;
}
.plans__btn--open {
    border-color: rgba(244, 247, 255, 0.6);
    background: rgba(244, 247, 255, 0.14);
}
/* RUN AS takes its own line under the buttons, so opening it moves none of them. */
.plans__run-as {
    display: flex;
    flex: 1 1 100%;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
}
.plans__run-as-label {
    font-size: 0.72rem;
    letter-spacing: 0.08em;
    color: var(--rack-muted, #b5bdc6);
}
.plans__btn--choice {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
    padding: 6px 10px;
    letter-spacing: 0.02em;
}
.plans__btn--choice small {
    color: var(--rack-muted, #b5bdc6);
}
/* What a launch with reviews may do and use: read before the third press, so it is as large as the page's own text. */
.plans__scope {
    flex: 1 1 100%;
    min-width: 0;
    padding: 6px 10px;
    font-size: 0.85rem;
    border-left: 2px solid #f8c146;
    overflow-wrap: anywhere;
}
.plans__scope ul,
.plans__scope p {
    margin: 4px 0 0;
}
.plans__scope ul {
    padding-left: 1.2em;
}
.plans__scope p {
    color: var(--rack-muted, #b5bdc6);
}
.plans__scope .plans__refusal {
    color: #f8c146;
}
.plans__confirm {
    flex: 1 1 100%;
}
/* The armed amber every armed control on the rack wears: look at this before the second press. */
.plans__btn--armed {
    color: #1d1d1f;
    background: #f8c146;
    border-color: #f8c146;
}
@media (pointer: coarse) {
    .plans__btn {
        min-height: 44px;
        padding: 0 14px;
    }
}
</style>
