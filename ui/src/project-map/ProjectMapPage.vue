<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';
import type { MapRecord, ProjectRef } from '@tldrack/schemas/project-map.ts';
import { is_local_access_blocked, LOCAL_ACCESS_DENIED_HINT, LOCAL_ACCESS_LOCKED_HINT } from '../engine/terminal/local-network-gate.ts';
import { map_hash, parse_map_address, PICK_PROJECT, type MapAddress } from './address.ts';

// The guarded client supplies only enabled projects and the run index for this selection.
// Each row links to a landing record so the run name stays out of the URL.
interface MapView {
    projects: ProjectRef[];
    selection: MapAddress;
    runs: Array<{ run: string; record: Pick<MapRecord, 'id' | 'project' | 'title'> }>;
    record: MapRecord | null;
}

type Failure = 'disabled' | 'offline' | 'removed';
const props = defineProps<{ load?: (address: MapAddress, signal: AbortSignal) => Promise<MapView | Failure> }>();

const messages = {
    disabled: ['Project map is unavailable', 'The map is switched off or this bridge does not support it.'],
    loading: ['Loading project map…', 'Checking access to this view.'],
    offline: ['Bridge offline', 'Reconnect to the bridge and try again.'],
    denied: ['Local access denied', LOCAL_ACCESS_DENIED_HINT],
    locked: ['Local access unavailable', LOCAL_ACCESS_LOCKED_HINT],
    removed: ['Selection unavailable', 'The project or record was removed, or access has changed.'],
    invalid: ['Invalid map link', 'Choose a project to start a new view.'],
} as const;

const status = ref<keyof typeof messages | null>('loading');
const view = shallowRef<MapView | null>(null);
const address = computed(() => view.value?.selection ?? PICK_PROJECT);
const picker = ref<HTMLSelectElement>();
const rows = ref<HTMLElement>();
const fold = ref<HTMLButtonElement>();
const focus_id = ref<string | null>(null);
const folded = ref(false);
const has_link = ref(false);
const can_go_back = ref(false);
let pending: AbortController | undefined;

// Keep only a place in the index across a failed read or hidden window. The next
// successful read supplies every label again, including the project name.
let place: { project: string; focus: 'row' | 'fold' | 'picker' | null } | undefined;
let scroll = 0;

function restore_scroll(): void {
    if (rows.value && !folded.value) rows.value.scrollTop = scroll;
}

// A collapsed list has no scroll box until it is shown again.
watch(folded, (closed) => {
    if (closed) scroll = rows.value?.scrollTop ?? scroll;
    else void nextTick(restore_scroll);
});

function back(): void {
    if (can_go_back.value) history.back();
}

function clear(reason: keyof typeof messages): void {
    pending?.abort();
    const { project } = address.value;
    if (project) {
        const active = document.activeElement;
        const focus = rows.value?.contains(active) ? 'row' : active === fold.value ? 'fold' : active === picker.value ? 'picker' : null;
        place = { project, focus };
        if (!folded.value && rows.value) scroll = rows.value.scrollTop;
    }
    view.value = null;
    status.value = reason;
}

function matches(data: MapView, requested: MapAddress): boolean {
    const { project, ref, known_at } = requested;
    return (
        data.selection.project === project &&
        data.selection.ref === ref &&
        data.selection.known_at === known_at &&
        (project === null || data.projects.some((item) => item.id === project)) &&
        data.runs.every(({ record }) => record.project === project) &&
        (data.record === null ? ref === null : data.record.project === project && data.record.id === ref)
    );
}

async function refresh(): Promise<void> {
    const hash = location.hash;
    has_link.value = !!hash;
    can_go_back.value = history.state?.map_back === true;
    const requested = parse_map_address(hash);
    const keep_index = !!requested?.project && requested.project === address.value.project && !document.hidden;
    const picking = picker.value === document.activeElement;
    const initial_focus = focus_id.value;
    if (keep_index && view.value) {
        pending?.abort();
        status.value = 'loading';
        view.value = { ...view.value, selection: requested, record: null };
    } else {
        clear('loading');
        if (place?.project !== requested?.project) {
            place = undefined;
            folded.value = false;
            scroll = 0;
            focus_id.value = null;
        }
    }
    if (document.hidden) return;
    if (!requested) return clear('invalid');
    if (!props.load) return clear('disabled');
    if (!navigator.onLine) return clear('offline');
    pending = new AbortController();
    const { signal } = pending;
    try {
        const result = await props.load(requested, signal);
        if (signal.aborted || location.hash !== hash) return;
        if (typeof result === 'string') return clear(result);
        if (!matches(result, requested)) return clear('removed');
        const resume = place;
        place = undefined;
        const moved = keep_index && initial_focus !== focus_id.value;
        const preferred = resume || moved ? focus_id.value : (requested.ref ?? focus_id.value);
        const row = result.runs.find(({ record }) => record.id === preferred);
        focus_id.value = row?.record.id ?? result.runs[0]?.record.id ?? null;
        const restore_row = resume?.focus === 'row' || rows.value?.contains(document.activeElement);
        view.value = result;
        status.value = null;
        await nextTick();
        if (signal.aborted) return;
        if (resume) restore_scroll();
        if (resume?.focus === 'picker' || (picking && !keep_index)) picker.value?.focus();
        else if (resume?.focus === 'fold') fold.value?.focus();
        else if (restore_row && !folded.value) {
            const target = rows.value?.querySelector<HTMLButtonElement>('[tabindex="0"]');
            (target ?? picker.value)?.focus({ preventScroll: !!resume });
        }
    } catch (error) {
        if (!signal.aborted) clear(is_local_access_blocked(error) ? error.state : 'offline');
    }
}

function navigate(next: MapAddress): void {
    const hash = map_hash(next);
    if (location.hash === hash) return;
    history.pushState(
        { map_back: next.project !== null && next.project === address.value.project },
        '',
        location.pathname + location.search + hash
    );
    void refresh();
}

function choose_project(event: Event): void {
    const project = (event.target as HTMLSelectElement).value;
    navigate(project ? { project, ref: null, known_at: null } : PICK_PROJECT);
}

function select_record(id: string): void {
    const { project, known_at } = address.value;
    if (project !== null) navigate({ project, ref: id, known_at });
}

function move(event: KeyboardEvent, index: number): void {
    const buttons = rows.value?.querySelectorAll('button');
    if (!buttons) return;
    const last = buttons.length - 1;
    const targets: Record<string, number> = { ArrowUp: Math.max(index - 1, 0), ArrowDown: Math.min(index + 1, last), Home: 0, End: last };
    if (!Object.hasOwn(targets, event.key)) return;
    event.preventDefault();
    buttons[targets[event.key]]?.focus();
}

function offline(): void {
    clear('offline');
}

onMounted(() => {
    window.addEventListener('hashchange', refresh);
    window.addEventListener('offline', offline);
    document.addEventListener('visibilitychange', refresh);
    void refresh();
});
onUnmounted(() => {
    pending?.abort();
    window.removeEventListener('hashchange', refresh);
    window.removeEventListener('offline', offline);
    document.removeEventListener('visibilitychange', refresh);
});
</script>

<template>
    <main class="project-map" @keydown.esc="back">
        <header>
            <h1>PROJECT MAP</h1>
            <button v-if="can_go_back" @click="back">← Back</button>
            <template v-if="view">
                <select ref="picker" aria-label="Project" @keydown.esc.stop :value="address.project ?? ''" @change="choose_project">
                    <option value="">Choose a project</option>
                    <option v-for="project in view.projects" :key="project.id" :value="project.id">{{ project.label }}</option>
                </select>
                <button v-if="address.known_at !== null" @click="navigate({ ...address, known_at: null })">
                    As of {{ new Date(address.known_at * 1000).toLocaleString() }} · Show latest
                </button>
            </template>
            <button v-else-if="has_link && status !== 'disabled'" @click="navigate(PICK_PROJECT)">Choose a project</button>
        </header>

        <section v-if="status && !view" class="map-notice" role="status">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <h2>{{ messages[status][0] }}</h2>
            <p>{{ messages[status][1] }}</p>
            <button v-if="status !== 'loading' && status !== 'disabled' && status !== 'invalid'" @click="refresh">Retry</button>
        </section>
        <template v-else-if="view">
            <p v-if="!view.projects.length" role="status">No projects are enabled.</p>
            <p v-else-if="!address.project" role="status">Choose a project to see its indexed runs.</p>
            <div v-else class="map-split">
                <div class="map-flat">
                    <section aria-label="Indexed runs">
                        <button
                            ref="fold"
                            :aria-expanded="!folded"
                            aria-controls="map-runs"
                            @click="folded = !folded"
                            @keydown.left.prevent="folded = true"
                            @keydown.right.prevent="folded = false"
                        >
                            {{ folded ? '▸' : '▾' }} INDEXED RUNS · {{ view.runs.length }}
                        </button>
                        <div v-show="!folded" id="map-runs" ref="rows">
                            <p v-if="!view.runs.length">No runs indexed for this view.</p>
                            <button
                                v-for="({ run, record }, index) in view.runs"
                                :key="record.id"
                                class="map-run"
                                :tabindex="record.id === focus_id ? 0 : -1"
                                :aria-current="record.id === address.ref"
                                @focus="focus_id = record.id"
                                @keydown="move($event, index)"
                                @click="select_record(record.id)"
                            >
                                <span>{{ run }}</span><strong>{{ record.title }}</strong>
                            </button>
                        </div>
                    </section>
                    <div class="map-selection" aria-live="polite">
                        <section aria-label="Selection">
                            <p v-if="status === 'loading'">Loading selection…</p>
                            <slot v-else name="main" :view="view" :select="select_record">
                                <template v-if="view.record">
                                    <strong>{{ view.record.kind === 'result' ? view.record.proof.kind : view.record.kind }}</strong>
                                    <h2>{{ view.record.title }}</h2>
                                    <p v-if="view.record.reason">{{ view.record.reason }}</p>
                                </template>
                                <p v-else-if="view.runs.length">Select a run to inspect its result.</p>
                            </slot>
                        </section>
                        <aside aria-label="Details">
                            <p v-if="status === 'loading'">Loading details…</p>
                            <slot v-else name="detail" :record="view.record" :select="select_record">
                                <template v-if="view.record">
                                    <strong>REVISION {{ view.record.rev }}</strong>
                                    <p>Observed {{ new Date(view.record.observed_at * 1000).toLocaleString() }}</p>
                                </template>
                            </slot>
                        </aside>
                    </div>
                </div>
                <aside v-if="!status && $slots.split" class="map-scene" aria-label="Linked view">
                    <slot name="split" :selection="address" :select="select_record" />
                </aside>
            </div>
        </template>
    </main>
</template>
