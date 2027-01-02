<script setup lang="ts">
import { computed, defineAsyncComponent, inject, nextTick, provide, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';
import type { MapDigestReply } from '@tldrack/schemas/map-digest.ts';
import type { MapEnrolled, MapEnrolledReply, MapRequestInput, MapRecord, SourceRef } from '@tldrack/schemas/project-map.ts';
import { is_local_access_blocked, LOCAL_ACCESS_DENIED_HINT, LOCAL_ACCESS_LOCKED_HINT } from '../engine/terminal/local-network-gate.ts';
import { FINDINGS_PAGE } from '../config/pages.ts';
import { SPACE_LINK } from './space-link.ts';
import { track_visits } from './pilot-visit.ts';
import { provide_idea_drafts } from './idea-drafts.ts';
import { idea_hash, map_hash, parse_map_address, PICK_PROJECT, take_map_run, type MapAddress } from './address.ts';
import { map_call, MapFailure } from './client.ts';
import {
    keep_shown_project,
    load_map,
    read_record,
    load_rack_run,
    NO_FILTER,
    same_selection,
    shown_project,
    type MapView,
    type RunRow,
    map_navigation,
    SHOW_GOAL,
} from './selection.ts';
import type { TracePosition } from './tree-layout.ts';
import { record_words } from './record-words.ts';

provide_idea_drafts();
const PilotPanel = defineAsyncComponent(() => import('./PilotPanel.vue'));
const pilot_open = ref(false);
const track = track_visits();
const main = ref<HTMLElement>();
const assigned = shallowRef<{ case: string }>();
let case_button: HTMLElement | undefined;
const inspection = shallowRef<Awaited<ReturnType<typeof read_record>>>();
function pilot_link(project: string) {
    return map_hash({ project, ref: null, known_at: null, pilot: true });
}

function open_assigned(id: string, button: HTMLElement) {
    case_button = button;
    history.pushState({ pilot_recap: true }, '');
    assigned.value = { case: id };
}

async function inspect_assigned(id: string, event: MouseEvent, rev?: number, at?: number) {
    const { project } = address.value;
    if (!pending || !project || !assigned.value) return;
    const { signal } = pending;
    const active = assigned.value;
    const opener = event.currentTarget as HTMLElement;
    try {
        const data = await read_record({ project, ref: id, known_at: at ?? null }, signal, rev);
        if (signal.aborted || assigned.value !== active || inspection.value || drawer.value) return;
        recap_opener = opener;
        history.pushState({ pilot_recap: true, pilot_detail: true }, '');
        inspection.value = data;
        await nextTick();
        card.value?.focus();
    } catch (error) {
        if (!signal.aborted && assigned.value === active) fail(error);
    }
}

const ProjectReturn = defineAsyncComponent(() => import('./ProjectReturn.vue'));
const recap = ref<InstanceType<typeof ProjectReturn>>();
const recap_project = ref<string>();
const digest_button = ref<HTMLButtonElement>();
let recap_opener: HTMLElement | undefined;

function go_to_digest() {
    tools_open.value = true;
    if (!digest_open.value) toggle_digest();
    void nextTick(() => digest_button.value?.focus());
}

const MapSplit = defineAsyncComponent(() => import('./MapSplit.vue'));
const split_button = ref<HTMLButtonElement>();
const split_open = ref(false);
const split_width = ref<number | null>();

function toggle_split() {
    split_open.value = !split_open.value;
    if (split_open.value) split_button.value?.focus({ preventScroll: true });
    history.replaceState({ ...history.state, split: split_open.value ? address.value.project : null }, '');
}
function close_split() {
    toggle_split();
    split_button.value?.focus({ preventScroll: true });
}

const ResultCard = defineAsyncComponent(() => import('./ResultCard.vue'));
const SourceDrawer = defineAsyncComponent(() => import('./SourceDrawer.vue'));
const ReadingDigest = defineAsyncComponent(() => import('./ReadingDigest.vue'));
const CardList = defineAsyncComponent(() => import('./CardList.vue'));
const LinkInspector = defineAsyncComponent(() => import('./LinkInspector.vue'));
const RoadmapPanel = defineAsyncComponent(() => import('./RoadmapPanel.vue'));
const FeatureTimeline = defineAsyncComponent(() => import('./FeatureTimeline.vue'));
const timeline_filter = ref('');
const timeline_button = ref<HTMLButtonElement>();
let timeline_opener: HTMLElement | undefined;
const ProjectSearch = defineAsyncComponent(() => import('./ProjectSearch.vue'));
const searching = ref(false);
const links_button = ref<HTMLButtonElement>();
const collapsed = ref(false);
const DecisionTree = defineAsyncComponent(() => import('./DecisionTree.vue'));

type Failure = 'disabled' | 'offline' | 'removed';
const props = defineProps<{ load?: (address: MapAddress, signal: AbortSignal) => Promise<MapView | Failure> }>();

const messages = {
    disabled: ['Project map is unavailable', 'Map switched off or unsupported.'],
    loading: ['Loading project map…', 'Checking access.'],
    offline: ['Bridge offline', 'Reconnect and try again.'],
    denied: ['Local access denied', LOCAL_ACCESS_DENIED_HINT],
    locked: ['Local access unavailable', LOCAL_ACCESS_LOCKED_HINT],
    removed: ['Selection unavailable', 'Project or record removed, or access changed.'],
    fault: ['Cannot read the map', 'Invalid bridge response.'],
    stale: ['Project settings changed', 'Reload and check settings.'],
    unplaced: ['Repository unavailable', 'Check Manage projects.'],
    ahead: ['Time unavailable', 'Choose an earlier date.'],
    refused: ['Request refused', 'Check project access.'],
    full: ['Map limit reached', 'Incomplete selection.'],
    invalid: ['Invalid map link', 'Choose a project.'],
} as const;

const status = ref<keyof typeof messages | null>('loading');
const view = shallowRef<MapView | null>(null);
const others = computed(() => view.value?.records?.filter((item) => item.id !== view.value?.record?.id) ?? []);
const address = computed<MapAddress>(() => view.value?.selection ?? PICK_PROJECT);
const navigation = map_navigation(() => address.value);
const { cell, timeline, inspecting, goal } = navigation;
let goal_opener: HTMLElement | undefined;
function compare_goals(event: MouseEvent, id?: string) {
    goal_opener = event.currentTarget as HTMLElement;
    if (goal.value === undefined || (id && goal.value !== id)) navigation.show_goal(id);
    else main.value?.querySelector<HTMLElement>('.roadmap button')?.focus();
}
provide(SHOW_GOAL, compare_goals);

const direction = inject(SPACE_LINK, null);
const live_grid = computed(() => {
    const grid = direction?.grid.value?.page;
    return grid && grid.project.id === address.value.project && address.value.known_at === null ? grid : undefined;
});
const features = computed(() => live_grid.value?.features ?? []);
function open_feature(id: string) {
    const grid = live_grid.value;
    if (!grid || !features.value.some((f) => f.id === id)) return;
    navigation.select_cell({ id, column: 'both', days: grid.days });
    void nextTick(() => main.value?.querySelector<HTMLElement>('.feature-tree [aria-selected=true]')?.focus());
}
const tools_open = ref(false);
const recap_visible = computed(() => !address.value.ref && address.value.known_at === null);
const compact = computed(() => recap_visible.value && !!features.value.length && !tools_open.value);
// A link can cross runs. Only a cited source identifies a run, and only loaded
// direction entries can name its features. Never borrow current labels for a past view.
const context = computed(() => {
    const labels = new Map<string, Set<string>>();
    const add = (id: string, name: string) => {
        if (!labels.has(id)) labels.set(id, new Set());
        labels.get(id)?.add(name);
    };
    for (const source of view.value?.page?.sources ?? []) {
        if ('run' in source.locator) add(source.id, 'Run ' + source.locator.run);
    }
    const grid = live_grid.value;
    if (grid && view.value?.record) {
        const names = new Map(grid.features.map((f) => [f.id, f.name]));
        for (const entry of grid.entries)
            for (const record of entry.records)
                for (const { feature } of entry.features) {
                    const name = names.get(feature);
                    if (name) add(record.ref, 'Feature ' + name);
                }
    }
    return labels;
});
function record_context(item: MapRecord) {
    const ids = [item.id, ...item.evidence];
    if (item.kind === 'idea' && item.origin) ids.push(item.origin);
    return [...new Set(ids.flatMap((id) => [...(context.value.get(id) ?? [])]))].join(' · ');
}
const roadmap = computed(() => {
    const { project, known_at } = address.value;
    if (!project || status.value || goal.value === undefined) return undefined;
    const point = timeline.value;
    const scope = point ? undefined : cell.value;
    const feature = point ? point.feature : scope?.id;
    const grid = point ? undefined : live_grid.value;
    if (scope && grid?.days !== scope.days) return undefined;
    const cutoff = scope?.column === 'prior' && grid ? grid.windows.prior.through : (point?.cutoff ?? null);
    const at = known_at === null ? cutoff : Math.min(known_at, cutoff ?? known_at);
    return {
        key: [project, feature, at, cell.value?.days, cell.value?.column].join('/'),
        project,
        feature,
        cell: scope,
        grid,
        known_at: at,
        selected: goal.value,
        comparing: navigation.comparing.value,
        onCompare: navigation.compare_checks,
        idea: !point && view.value?.record?.kind === 'idea' ? view.value.record : undefined,
        onChoose: navigation.show_goal,
        onClose: back,
        onSelect: (id: string) => (at === known_at ? select_record(id) : void open_record(id, at)),
        onInspect: inspect,
        onFailed: fail,
    };
});
watch(
    () => address.value.project,
    (project, _, cleanup) => {
        if (project && main.value) cleanup(track(main.value, project, () => assigned.value?.case));
    },
    { flush: 'post' }
);

const picker = ref<HTMLSelectElement>();
const rows = ref<HTMLElement>();
const card = ref<HTMLElement>();
const fold = ref<HTMLButtonElement>();
const focused_record = ref(0);
const focus_id = ref<string | null>(null);
const folded = ref(false);
const digest_open = ref(false);
const reading = ref<InstanceType<typeof ReadingDigest>>();
const opening = shallowRef<Promise<MapDigestReply | null>>();
let allocating: AbortController | undefined;

function stop_opening(): void {
    allocating?.abort();
    opening.value = undefined;
}

function toggle_digest(): void {
    const project = address.value.project;
    if (!project) return;
    digest_open.value = !digest_open.value;
    if (!digest_open.value) return stop_opening();
    // A remount after a hidden tab has no opening request to replay.
    allocating = new AbortController();
    const { signal } = allocating;
    opening.value = import('./card-client.ts')
        .then(({ digest_call }) => digest_call({ op: 'allocate_slots', project }, signal))
        .catch((error) => {
            if (!signal.aborted) fail(error);
            return null;
        });
}

// What the operator typed outlives a hidden tab. The cards it found do not.
const cards_open = ref(false);
const card_filter = ref({ ...NO_FILTER });
const has_link = ref(false);
const can_go_back = ref(false);
const settings = shallowRef<MapEnrolledReply>();
const repository = ref('');
const managing = ref(false);
const detail = ref('');
const drawer = shallowRef<{ id: string; cited?: SourceRef; record: MapRecord | null; pinned?: boolean; opener: HTMLElement }>();
const trace = shallowRef<{ selection: MapAddress; position?: TracePosition }>();
const tree = ref<{ position(): TracePosition }>();
const trace_button = ref<HTMLButtonElement>();
let return_scroll = 0;
const checked = ref(new Map<string, SourceRef>());
let pages = 1;
let rack_run = take_map_run();
let launch_hash = '';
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

function fail(error: unknown): void {
    if (is_local_access_blocked(error)) return clear(error.state);
    if (!(error instanceof MapFailure)) return clear('offline');
    switch (error.code) {
        case 'off':
        case 'unsupported':
            return clear('disabled');
        case 'unknown_ref':
        case 'unknown_project':
            return clear('removed');
        case 'unplaced':
            clear('unplaced');
            detail.value = error.message.replaceAll('_', ' ');
            return;
        case 'stale_rev':
            return clear('stale');
        case 'ahead':
        case 'fault':
        case 'full':
            return clear(error.code);
        default:
            return clear('refused');
    }
}

type SettingsRequest = Extract<MapRequestInput, { op: 'enrolled' | 'configure' | 'enroll' | 'reconcile' }>;
async function manage(request: SettingsRequest): Promise<void> {
    if (managing.value || !pending || address.value.project || location.hash) return;
    const { signal } = pending;
    managing.value = true;
    try {
        if (request.op === 'enrolled') {
            const result = await map_call(request, signal);
            if (!signal.aborted) settings.value = result;
        } else {
            await map_call(request, signal);
            if (!signal.aborted) await refresh();
        }
    } catch (error) {
        if (!signal.aborted) fail(error);
    } finally {
        if (!signal.aborted) managing.value = false;
    }
}

function enroll(): void {
    const repo = settings.value?.repositories.find(({ key }) => key === repository.value);
    if (repo) void manage({ op: 'enroll', repository: repo.key, label: repo.label, anew: false });
}

function configure(project: MapEnrolled): void {
    void manage({ op: 'configure', project: project.id, if_rev: project.rev, label: null, enabled: !project.enabled });
}

function inspect(id: string, event: MouseEvent, cited?: SourceRef, record: MapRecord | null = null): void {
    if (!address.value.project || status.value || drawer.value) return;
    history.pushState({ ...history.state, proof: true }, '');
    drawer.value = { id, cited, record, opener: event.currentTarget as HTMLElement };
}

function close_drawer(): void {
    if (drawer.value && history.state?.proof) history.back();
}

function trace_result(): void {
    return_scroll = window.scrollY;
    history.pushState({ ...history.state, trace: true, path: map_hash(address.value) }, '');
    trace.value = { selection: address.value };
}

function select_feature(feature: string | null) {
    timeline_opener = document.activeElement instanceof HTMLButtonElement ? document.activeElement : undefined;
    timeline_filter.value = '';
    navigation.select_feature(feature);
}

function restore_timeline_focus() {
    const opener = timeline_opener;
    void nextTick(() => {
        const current = main.value?.querySelector<HTMLButtonElement>('[data-column][aria-current="true"]');
        (opener?.isConnected ? opener : (current ?? timeline_button.value))?.focus({ preventScroll: true });
    });
}

function restore_panels() {
    navigation.restore();
    if (cell.value && address.value.project) recap_project.value = address.value.project;
    if (inspecting.value) collapsed.value = false;
}

function popped(): void {
    // A different fragment goes through refresh first, including its project access check.
    if (view.value && map_hash(address.value) === location.hash) {
        const was_open = timeline.value;
        const links = inspecting.value;
        const comparing = goal.value !== undefined;
        restore_panels();
        if (comparing && goal.value === undefined) {
            const opener = goal_opener;
            void nextTick(() => (opener?.isConnected ? opener : main.value?.querySelector<HTMLButtonElement>('[data-roadmap]'))?.focus());
        }
        if (was_open && !timeline.value) restore_timeline_focus();
        if (links && !inspecting.value) void nextTick(() => links_button.value?.focus());
    }
    if (assigned.value && !history.state?.pilot_recap) {
        assigned.value = undefined;
        inspection.value = undefined;
        void nextTick(() => case_button?.focus());
    } else if (inspection.value && !history.state?.pilot_detail) {
        inspection.value = undefined;
        void nextTick(() => recap_opener?.focus());
    }
    if (trace.value && !history.state?.trace) {
        trace.value = undefined;
        void nextTick(() => {
            window.scrollTo(0, return_scroll);
            trace_button.value?.focus({ preventScroll: true });
        });
    }
    if (!drawer.value) return;
    const { opener, pinned } = drawer.value;
    drawer.value = undefined;
    if (pinned) return void refresh();
    void nextTick(() => (opener.isConnected ? opener : picker.value)?.focus({ preventScroll: true }));
}

function inspect_citation(source: SourceRef, event: MouseEvent, record = view.value?.record ?? null): void {
    inspect(source.id, event, source, record);
}

// A view of the past shows what was known then. The drawer says what a source is at now, and that stays in the drawer.
function keep_check(source: SourceRef): void {
    recap.value?.remember(source.id);
    if (address.value.known_at === null) checked.value.set(source.id, source);
}

function row_id(row: RunRow): string {
    return row.record?.id ?? row.source ?? row.run;
}

function open_run(row: RunRow, event: MouseEvent): void {
    if (row.record) select_record(row.record.id);
    else if (row.source) inspect(row.source, event);
}

function more_runs(): void {
    pages++;
    void refresh();
}

function back(): void {
    if (goal.value !== undefined || assigned.value || trace.value || timeline.value || inspecting.value || cell.value || can_go_back.value)
        history.back();
}

function reset_details(reloading?: MapAddress | null): void {
    navigation.reset();
    // Across a hidden tab keep only opaque ids. Both the selection and the path
    // have to pass their own fresh read before the event can be shown again.
    if (trace.value && history.state?.trace && reloading && !reloading.reading && same_selection(trace.value.selection, reloading)) {
        if (tree.value) trace.value.position = tree.value.position();
    } else if (
        history.state?.trace &&
        !reloading?.reading &&
        reloading?.ref?.startsWith('result-') &&
        history.state.path === map_hash(reloading)
    ) {
        // Back from another project can restore a path entry after its component is gone.
        trace.value = { selection: reloading };
    } else {
        trace.value = undefined;
        if (history.state?.proof || history.state?.trace) history.replaceState({ map_back: can_go_back.value }, '');
    }
    drawer.value = undefined;
    checked.value.clear();
    focused_record.value = 0;
    detail.value = '';
    settings.value = undefined;
    repository.value = '';
    managing.value = false;
}

function clear(reason: keyof typeof messages, reloading?: MapAddress | null): void {
    stop_opening();
    assigned.value = undefined;
    inspection.value = undefined;
    case_button = undefined;
    if (reason !== 'loading') keep_shown_project(null);
    goal_opener = undefined;
    timeline_opener = undefined;
    if (address.value.pilot) recap_opener = undefined;
    reset_details(reloading);
    pending?.abort();
    const { project } = address.value;
    if (project) {
        const active = document.activeElement;
        const focus = rows.value?.contains(active) ? 'row' : active === fold.value ? 'fold' : active === picker.value ? 'picker' : null;
        place = { project, focus };
        if (!folded.value && rows.value) scroll = rows.value.scrollTop;
    }
    if (reason !== 'loading' || document.hidden || reloading?.project !== recap_project.value) {
        recap_project.value = undefined;
        recap_opener = undefined;
    }
    view.value = null;
    status.value = reason;
}

function matches(data: MapView, requested: MapAddress): boolean {
    const { project, ref } = requested;
    return (
        same_selection(data.selection, requested) &&
        data.selection.feature === requested.feature &&
        !!data.selection.pilot === !!requested.pilot &&
        !!data.selection.reading === !!requested.reading &&
        (project === null || data.projects.some((item) => item.id === project)) &&
        data.runs.every(({ record }) => !record || record.project === project) &&
        (data.record === null ? ref === null : data.record.project === project && data.record.id === ref)
    );
}

function accept_launch(result: MapView, run: string): void {
    if (result.selection.project) {
        const match = result.runs.find((row) => row.run === run);
        if (!match || (match.record?.id ?? null) !== result.selection.ref) throw new MapFailure('unknown_ref');
        focus_id.value = row_id(match);
        pages = result.pages ?? 1;
    }
    if (result.landing !== 'choose') rack_run = null;
    launch_hash = map_hash(result.selection);
    history.replaceState(null, '', location.pathname + location.search + launch_hash);
    has_link.value = !!launch_hash;
}

async function refresh(): Promise<void> {
    const hash = location.hash;
    has_link.value = !!hash;
    can_go_back.value = history.state?.map_back === true;
    const requested = parse_map_address(hash);
    if (hash !== launch_hash) rack_run = null;
    const keep_index =
        !requested?.reading &&
        !requested?.pilot &&
        !address.value.pilot &&
        !address.value.reading &&
        !!requested?.project &&
        requested.project === address.value.project &&
        !document.hidden;
    if (requested?.known_at != null) {
        stop_opening();
        digest_open.value = false;
    }
    if (requested?.project !== address.value.project && !rack_run) keep_shown_project(null);
    const picking = picker.value === document.activeElement;
    const initial_focus = focus_id.value;
    const from_card = document.activeElement?.closest('.map-selection, .map-scene');
    const returning = keep_index && address.value.ref && !requested?.ref;
    if (keep_index && view.value) {
        pending?.abort();
        reset_details(requested);
        status.value = 'loading';
        view.value = { ...view.value, selection: requested, record: null, page: undefined, records: undefined };
    } else {
        clear('loading', requested);
        if (place?.project !== requested?.project) {
            place = undefined;
            split_open.value = !!requested?.project && !requested.reading && !requested.pilot && history.state?.split === requested.project;
            folded.value = false;
            digest_open.value = false;
            pilot_open.value = false;
            recap_opener = undefined;
            timeline_filter.value = '';
            tools_open.value = false;
            searching.value = false;
            collapsed.value = false;
            return_scroll = 0;
            cards_open.value = false;
            card_filter.value = { ...NO_FILTER };
            scroll = 0;
            pages = 1;
            focus_id.value = null;
        }
    }
    if (document.hidden) return;
    if (!requested) return clear('invalid');
    if (!navigator.onLine) return clear('offline');
    pending = new AbortController();
    const { signal } = pending;
    try {
        const launching = rack_run;
        // A time cursor alone cannot distinguish two revisions recorded in one second.
        const revision = requested.known_at !== null && history.state?.path === hash ? history.state.revision : undefined;
        const read = props.load ?? ((address, signal) => load_map(address, signal, pages, revision));
        const result = launching
            ? await load_rack_run(requested.project, launching, signal, shown_project())
            : await read(requested, signal);
        if (signal.aborted || location.hash !== hash) return;
        if (typeof result === 'string') return clear(result);
        if (!matches(result, launching ? result.selection : requested)) return clear('removed');
        if (launching) accept_launch(result, launching);
        keep_shown_project(result.selection.project);
        const resume = place;
        place = undefined;
        const moved = keep_index && initial_focus !== focus_id.value;
        const preferred = resume || moved ? focus_id.value : (result.selection.ref ?? focus_id.value);
        const row = result.runs.find((run) => row_id(run) === preferred) ?? result.runs[0];
        focus_id.value = row ? row_id(row) : null;
        const restore_row = resume?.focus === 'row' || rows.value?.contains(document.activeElement);
        // The drawer was discarded while hidden. Consume its history entry so
        // Back on the restored path still reaches the card in one step.
        if (trace.value && history.state?.proof) history.back();
        if (result.selection.feature) {
            const { open_feature_link } = await import('./feature-tree.ts');
            if (signal.aborted || location.hash !== hash) return;
            open_feature_link(result);
        }
        view.value = result;
        restore_panels();
        if (!keep_index && !resume && recap_project.value === result.selection.project && result.runs.length) folded.value = true;
        status.value = null;
        await nextTick();
        if (signal.aborted) return;
        if (resume) restore_scroll();
        if (recap_opener?.isConnected && !result.selection.ref) {
            recap_opener.focus();
            recap_opener = undefined;
        } else if (launching && !result.selection.project) picker.value?.focus();
        else if (launching && result.record) card.value?.focus();
        else if (from_card && result.record && document.activeElement === document.body) card.value?.focus();
        else if (returning && !timeline.value && !cell.value && goal.value === undefined) {
            (folded.value ? fold.value : (rows.value?.querySelector<HTMLButtonElement>('button[tabindex="0"]') ?? picker.value))?.focus();
        } else if (resume?.focus === 'picker' || (picking && !keep_index)) picker.value?.focus();
        else if (resume?.focus === 'fold') fold.value?.focus();
        else if ((restore_row || launching) && !folded.value) {
            const target = rows.value?.querySelector<HTMLButtonElement>('[tabindex="0"]');
            (target ?? picker.value)?.focus({ preventScroll: !!resume });
        }
    } catch (error) {
        if (!signal.aborted) fail(error);
    }
}

async function navigate(next: MapAddress, revision?: number): Promise<void> {
    const hash = map_hash(next);
    if (location.hash === hash && !timeline.value) return;
    history.pushState(
        {
            split: split_open.value ? address.value.project : null,
            map_back: next.project !== null && next.project === address.value.project,
            ...(revision && { path: hash, revision }),
        },
        '',
        location.pathname + location.search + hash
    );
    await refresh();
}

async function open_record(id: string, known_at: number | null, revision?: number, seen_rev?: number): Promise<void> {
    const { project } = address.value;
    if (!project) return;
    const from_timeline = !!timeline.value;
    await navigate({ project, ref: id, known_at }, revision);
    const record = view.value?.record;
    if (!pending || !record || record.id !== id || record.project !== project || !view.value?.page || document.hidden) return;
    recap.value?.remember(id, view.value.page.rev, known_at);
    if (from_timeline || recap_opener?.isConnected || seen_rev !== undefined) card.value?.focus();
    if (record.kind !== 'result' || !record.card || known_at !== null) return;
    const rev = seen_rev ?? record.rev;
    const { signal } = pending;
    try {
        const { mark_seen } = await import('./card-client.ts');
        if ((await mark_seen(project, id, rev, signal)) && !signal.aborted) reading.value?.seen_card(id, rev);
    } catch (error) {
        if (!signal.aborted) fail(error);
    }
}

function select_card(id: string, rev: number) {
    void open_record(id, null, undefined, rev);
}
function from_recap(id: string, event: MouseEvent, rev?: number, at?: number) {
    recap_opener = event.currentTarget as HTMLElement;
    void open_record(id, at ?? null, rev);
}
async function show_recap() {
    const { project } = address.value;
    if (!project) return;
    await navigate({ project, ref: null, known_at: null });
    if (address.value.project === project && !address.value.ref && !document.hidden) recap_project.value = project;
}

function choose_project(event: Event): void {
    const project = (event.target as HTMLSelectElement).value;
    const next = project ? { project, ref: null, known_at: null } : PICK_PROJECT;
    recap_project.value = rack_run ? undefined : project;
    if (rack_run) launch_hash = map_hash(next);
    navigate(next);
}

function select_record(id: string): void {
    const { project, known_at } = address.value;
    if (project !== null) void open_record(id, known_at, known_at !== null ? view.value?.page?.rev : undefined);
}

function move(event: KeyboardEvent, index: number): void {
    const buttons = (event.currentTarget as HTMLElement).parentElement?.querySelectorAll('button');
    if (!buttons) return;
    const last = buttons.length - 1;
    const targets: Record<string, number> = { ArrowUp: Math.max(index - 1, 0), ArrowDown: Math.min(index + 1, last), Home: 0, End: last };
    if (!Object.hasOwn(targets, event.key)) return;
    event.preventDefault();
    buttons[targets[event.key]]?.focus();
}

// Back within the map keeps the frozen batch. A new link in the same window
// and a restored tab both require another press before opening runs.
function restore(event: Event): void {
    if (event.type === 'visibilitychange' || !history.state) {
        recap_project.value = undefined;
        recap_opener = undefined;
    }
    void refresh();
}

function offline(): void {
    clear('offline');
}

let header_size: ResizeObserver | undefined;
onMounted(() => {
    const header = main.value?.querySelector('header');
    if (header) {
        header_size = new ResizeObserver(() => main.value?.style.setProperty('--map-top', header.offsetHeight + 6 + 'px'));
        header_size.observe(header);
    }
    window.addEventListener('popstate', popped);
    window.addEventListener('hashchange', restore);
    window.addEventListener('offline', offline);
    document.addEventListener('visibilitychange', restore);
    void refresh();
});
onUnmounted(() => {
    header_size?.disconnect();
    stop_opening();
    pending?.abort();
    window.removeEventListener('popstate', popped);
    window.removeEventListener('hashchange', restore);
    window.removeEventListener('offline', offline);
    document.removeEventListener('visibilitychange', restore);
});
</script>

<template>
    <main ref="main" class="project-map" @keydown.esc="back">
        <header>
            <h1>PROJECT MAP</h1>
            <button v-if="assigned" @click="back">← Back to {{ inspection ? 'recap' : 'case' }}</button>
            <button v-else-if="can_go_back || trace || inspecting || cell || goal !== undefined" @click="back">
                ← Back{{ trace ? ' to result' : '' }}
            </button>
            <template v-if="address.pilot">
                <span>Local pilot</span>
                <button v-if="!assigned" @click="navigate(PICK_PROJECT)">Choose a project</button>
            </template>
            <template v-else-if="address.reading">Comparison reading</template>
            <template v-else-if="view">
                <select ref="picker" aria-label="Project" @keydown.esc.stop :value="address.project ?? ''" @change="choose_project">
                    <option value="">Choose a project</option>
                    <option v-for="project in view.projects" :key="project.id" :value="project.id">
                        {{ project.label }} · {{ project.id.slice(-6) }}
                    </option>
                </select>
                <button v-if="recap_visible && features.length" :aria-expanded="tools_open" @click="tools_open = !tools_open">
                    {{ tools_open ? 'Hide tools' : 'Search, tools & 3D' }}
                </button>
                <a
                    v-show="!compact"
                    v-if="address.project"
                    :href="FINDINGS_PAGE + idea_hash(address.project, view.record?.kind === 'idea' ? view.record.id : undefined)"
                    >IDEAS · reveals decisions →</a
                >
                <button v-if="address.known_at !== null" @click="navigate({ ...address, known_at: null })">
                    As of {{ new Date(address.known_at * 1000).toLocaleString() }} · Show latest
                </button>
                <button
                    v-if="address.project && $slots.split"
                    v-show="!compact || split_open"
                    ref="split_button"
                    :aria-pressed="split_open"
                    :aria-controls="split_open ? 'map-scene' : undefined"
                    aria-label="3D view"
                    :disabled="!split_open && !view.runs.length && !view.record && !features.length"
                    title="Show or hide linked 3D column"
                    @click="toggle_split"
                >
                    {{ split_open ? '− 3D' : view.runs.length || view.record || features.length ? '+ 3D' : '3D · No run or record' }}
                </button>
            </template>
            <button v-else-if="has_link" @click="navigate(PICK_PROJECT)">Choose a project</button>
        </header>

        <section v-if="status && !view" class="map-notice" role="status">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <h2>{{ messages[status][0] }}</h2>
            <p>{{ messages[status][1] }} {{ detail }}</p>
            <button v-if="status !== 'loading' && status !== 'disabled' && status !== 'invalid'" @click="refresh">Retry</button>
        </section>
        <template v-else-if="view">
            <section v-if="!address.project" class="map-notice">
                <p v-if="view.landing === 'missing'" role="status">
                    This run is not in {{ view.searched?.label }}. Choose a project to browse its runs.
                </p>
                <p v-else-if="view.landing === 'ambiguous'" role="status">
                    More than one run matched in {{ view.searched?.label }}. Choose a project to browse its runs.
                </p>
                <p v-else-if="view.landing === 'limited'" role="status">
                    The search stopped before the end of the index for {{ view.searched?.label }}. Choose a project to browse older runs.
                </p>
                <p v-else-if="view.landing === 'choose' && view.projects.length" role="status">Choose the project for this run.</p>
                <p v-else role="status">
                    {{ view.projects.length ? 'Choose a project to see its indexed runs.' : 'No projects are enabled.' }}
                </p>
                <p v-if="!settings && view.projects.length">To avoid seeing answers first, open the local pilot from the settings below.</p>
                <button v-if="!settings" :disabled="managing" @click="manage({ op: 'enrolled' })">Manage projects</button>
                <template v-else>
                    <h2>Manage projects</h2>
                    <label>
                        <span>Repository</span>
                        <select v-model="repository">
                            <option value="">Choose a repository</option>
                            <option v-for="repo in settings.repositories" :key="repo.key" :value="repo.key">
                                {{ repo.label }} · {{ repo.key }}
                            </option>
                        </select>
                    </label>
                    <button :disabled="!repository || managing" @click="enroll">Enroll repository</button>
                    <div v-for="item in settings.projects" :key="item.id" class="setting">
                        <p>{{ item.label }} · {{ item.repository ?? item.id }} · {{ item.enabled ? 'Enabled' : 'Off' }}</p>
                        <p v-if="item.standing">Repository · {{ item.standing.replaceAll('_', ' ') }}</p>
                        <a v-if="item.enabled" :href="pilot_link(item.id)">Open local pilot</a>
                        <button :disabled="managing" @click="configure(item)">{{ item.enabled ? 'Turn off' : 'Enable' }}</button>
                        <button
                            v-if="item.standing"
                            :disabled="managing || !repository"
                            @click="manage({ op: 'reconcile', project: item.id, if_rev: item.rev, repository })"
                        >
                            Reconnect to selected repository
                        </button>
                    </div>
                </template>
            </section>
            <section v-else-if="address.pilot" aria-label="Local pilot" class="pilot-view">
                <div v-show="!assigned" class="pilot-only">
                    <PilotPanel :key="address.project" standalone :project="address.project" @recap="open_assigned" />
                </div>
                <ProjectReturn
                    v-if="assigned"
                    v-show="!inspection"
                    reading
                    :project="address.project"
                    @select="inspect_assigned"
                    @inspect="inspect"
                    @failed="fail"
                />
                <div v-if="inspection" class="map-selection comparison">
                    <section ref="card" aria-label="Selection" tabindex="-1" :data-shown="inspection.record.id">
                        <ResultCard
                            reading
                            :record="inspection.record"
                            :page="inspection.page"
                            :checked="checked"
                            @inspect="(source, event) => inspect_citation(source, event, inspection?.record)"
                        />
                    </section>
                </div>
            </section>
            <div v-else-if="address.reading" class="map-selection comparison">
                <section ref="card" aria-label="Selection" tabindex="-1">
                    <ResultCard
                        v-if="view.record?.kind === 'result' && view.page"
                        reading
                        :record="view.record"
                        :page="view.page"
                        :checked="checked"
                        @inspect="inspect_citation"
                    />
                </section>
                <aside>
                    <p>The full map reveals other cases and their answers.</p>
                    <button @click="navigate({ project: address.project, ref: address.ref, known_at: null })">Show full map</button>
                </aside>
            </div>
            <div v-else class="map-split" :aria-busy="!!status">
                <div class="map-flat">
                    <ProjectReturn
                        v-if="recap_project === address.project"
                        v-show="recap_visible"
                        :key="address.project"
                        ref="recap"
                        :project="address.project"
                        :cell="cell"
                        :reveal="navigation.reveal.value"
                        :compact="compact"
                        @cell="navigation.select_cell"
                        @feature="select_feature"
                        @select="from_recap"
                        @inspect="inspect"
                        @digest="go_to_digest"
                        @failed="fail"
                    />
                    <button v-else-if="!trace && !status" @click="show_recap">Open project recap</button>
                    <button v-if="!trace && !status" v-show="!compact" ref="timeline_button" @click="select_feature(cell?.id ?? null)">
                        Feature timeline
                    </button>
                    <FeatureTimeline
                        v-if="timeline"
                        v-model:filter="timeline_filter"
                        :point="timeline"
                        @select="select_record"
                        :project="address.project"
                        :known_at="address.known_at"
                        @scrub="navigation.scrub"
                        @inspect="navigation.select_decision"
                        @close="back"
                        @failed="fail"
                    >
                        <template #roadmap="{ name_of_feature }">
                            <button data-roadmap :aria-expanded="!!roadmap" @click="roadmap ? back() : compare_goals($event)">
                                Compare goals at this date
                            </button>
                            <RoadmapPanel v-if="roadmap" v-bind="roadmap" :feature_name="name_of_feature" />
                        </template>
                    </FeatureTimeline>
                    <section v-show="!compact" aria-label="Indexed runs">
                        <button
                            ref="fold"
                            :aria-expanded="!folded"
                            aria-controls="map-runs"
                            @click="folded = !folded"
                            @keydown.left.prevent="folded = true"
                            @keydown.right.prevent="folded = false"
                        >
                            {{ folded ? '▸' : '▾' }} {{ address.known_at === null ? 'INDEXED RUNS' : 'CURRENT RUN INDEX' }} ·
                            {{ view.runs.length }}{{ view.more ? '+' : '' }}
                        </button>
                        <div v-show="!folded" id="map-runs" ref="rows">
                            <p v-if="!view.runs.length">No runs indexed for this project.</p>
                            <button
                                v-for="(row, index) in view.runs"
                                :key="row_id(row)"
                                class="map-run"
                                :data-shown="row_id(row)"
                                :tabindex="row_id(row) === focus_id ? 0 : -1"
                                :aria-current="row_id(row) === address.ref"
                                @focus="focus_id = row_id(row)"
                                @keydown="move($event, index)"
                                @click="open_run(row, $event)"
                            >
                                <span>{{ row.run }}</span>
                                <strong
                                    >{{ row.title ?? row.record?.title
                                    }}<template v-if="!row.record"> · No result or decision · Inspect run</template
                                    ><small v-else-if="row.title">Opens · {{ row.record.title }}</small></strong
                                >
                            </button>
                        </div>
                        <button v-if="!folded && view.more" :disabled="!!status" @click="more_runs">More runs</button>
                    </section>
                    <section v-if="!trace" v-show="!compact" aria-label="Project search">
                        <button :aria-expanded="searching" @click="searching = !searching">{{ searching ? '▾' : '▸' }} SEARCH</button>
                        <ProjectSearch
                            v-if="searching"
                            :key="address.project + address.known_at"
                            :project="address.project"
                            :known_at="address.known_at"
                            :selected="address.ref"
                            :features="recap_visible ? features : []"
                            @feature="open_feature"
                            @select="from_recap"
                            @failed="fail"
                        />
                    </section>
                    <section v-if="address.known_at === null && !status" v-show="!compact" aria-label="Local pilot">
                        <button :aria-expanded="pilot_open" aria-controls="map-pilot" @click="pilot_open = !pilot_open">
                            {{ pilot_open ? '▾' : '▸' }} LOCAL PILOT
                        </button>
                        <a :href="pilot_link(address.project)">Open pilot alone</a>
                        <div id="map-pilot">
                            <PilotPanel v-if="pilot_open" :key="address.project" :project="address.project" :selected="view.record" />
                        </div>
                    </section>
                    <section v-if="address.known_at === null" v-show="!compact" aria-label="Reading digest">
                        <button ref="digest_button" :aria-expanded="digest_open" aria-controls="map-digest" @click="toggle_digest">
                            {{ digest_open ? '▾' : '▸' }} READING DIGEST · reveals today’s results
                        </button>
                        <div v-if="digest_open" id="map-digest">
                            <ReadingDigest
                                :key="address.project"
                                :project="address.project"
                                :selected="address.ref"
                                ref="reading"
                                :opening="opening"
                                @select="select_card"
                                @failed="fail"
                            />
                        </div>
                    </section>
                    <section v-if="address.known_at === null" v-show="!compact" aria-label="Turn cards">
                        <button :aria-expanded="cards_open" aria-controls="map-cards" @click="cards_open = !cards_open">
                            {{ cards_open ? '▾' : '▸' }} TURN CARDS · reveals results
                        </button>
                        <div v-if="cards_open" id="map-cards">
                            <CardList
                                v-model="card_filter"
                                :key="address.project"
                                :project="address.project"
                                :selected="address.ref"
                                @select="select_card"
                                @failed="fail"
                            />
                        </div>
                    </section>
                    <template v-if="!timeline && !status">
                        <button
                            v-show="!compact || !!roadmap"
                            data-roadmap
                            :aria-expanded="!!roadmap"
                            @click="roadmap ? back() : compare_goals($event)"
                        >
                            {{ roadmap ? '▾' : '▸' }} GOAL CASES
                        </button>
                        <RoadmapPanel v-if="roadmap" v-bind="roadmap" />
                    </template>
                    <DecisionTree
                        v-if="trace && view.record && view.page"
                        ref="tree"
                        :resume="trace.position"
                        :card="view.record"
                        :page="view.page"
                        @refresh="refresh"
                        @failed="fail"
                        :checked="checked"
                        @inspect="inspect_citation"
                    />
                    <div v-else class="map-selection" aria-live="polite">
                        <section ref="card" aria-label="Selection" tabindex="-1" :data-shown="view.record?.id">
                            <p v-if="status === 'loading'">Loading selection…</p>
                            <slot v-else name="main" :view="view" :select="select_record">
                                <button v-if="view.record?.kind === 'result' && view.page" ref="trace_button" @click="trace_result">
                                    Trace result →
                                </button>
                                <ResultCard
                                    v-if="view.record && view.page"
                                    :record="view.record"
                                    :page="view.page"
                                    :records="view.records"
                                    :checked="checked"
                                    @inspect="inspect_citation"
                                    @select="select_record"
                                    @refresh="refresh"
                                    @failed="fail"
                                />
                                <template v-else-if="view.record">
                                    <strong>{{ view.record.kind === 'result' ? view.record.proof.kind : view.record.kind }}</strong>
                                    <h2>{{ view.record.title }}</h2>
                                    <p v-if="view.record.reason">{{ view.record.reason }}</p>
                                </template>
                            </slot>
                        </section>
                        <aside aria-label="Details">
                            <button v-if="view.record" :aria-expanded="!collapsed" @click="collapsed = !collapsed">
                                {{ collapsed ? 'Show details' : 'Hide details' }}
                            </button>
                            <div v-show="!collapsed">
                                <p v-if="status === 'loading'">Loading details…</p>
                                <slot v-else name="detail" :record="view.record" :select="select_record">
                                    <template v-if="view.record">
                                        <strong>REVISION {{ view.record.rev }}</strong>
                                        <p v-if="record_context(view.record)">{{ record_context(view.record) }}</p>
                                        <p>Observed {{ new Date(view.record.observed_at * 1000).toLocaleString() }}</p>
                                        <p v-if="view.record.kind === 'result' && view.record.proof.kind === 'merge'">
                                            Verified head · {{ view.record.proof.head }}
                                        </p>
                                        <p
                                            v-if="
                                                view.record.kind === 'result' &&
                                                view.record.proof.kind !== 'claim' &&
                                                view.record.proof.commit
                                            "
                                        >
                                            Commit · {{ view.record.proof.commit }}
                                        </p>
                                        <template v-if="address.known_at === null">
                                            <button ref="links_button" :aria-expanded="inspecting" @click="navigation.inspect_link">
                                                Inspect links
                                            </button>
                                            <LinkInspector
                                                v-if="inspecting"
                                                :key="address.project + view.record.id"
                                                :project="address.project"
                                                :record="view.record.id"
                                                @inspect="inspect"
                                                @select="select_record"
                                                @failed="fail"
                                            />
                                        </template>
                                        <template v-if="others.length">
                                            <h3>Related records</h3>
                                            <p>Matching run IDs show work from the same run. Features reflect loaded periods.</p>
                                            <div>
                                                <button
                                                    v-for="(item, index) in others"
                                                    :key="item.id"
                                                    class="related"
                                                    :data-shown="item.id"
                                                    :tabindex="focused_record === index ? 0 : -1"
                                                    @focus="focused_record = index"
                                                    @keydown="move($event, index)"
                                                    @click="select_record(item.id)"
                                                >
                                                    {{ record_words(item) }} · {{ item.title
                                                    }}<small v-if="record_context(item)"> · {{ record_context(item) }}</small>
                                                </button>
                                            </div>
                                        </template>
                                    </template>
                                </slot>
                            </div>
                        </aside>
                    </div>
                </div>
                <MapSplit v-if="split_open && $slots.split" v-model="split_width" :opener="split_button" @close="close_split">
                    <p v-if="status" role="status">Checking selection…</p>
                    <slot
                        v-else
                        name="split"
                        :expect_grid="recap_visible && recap_project === address.project"
                        :selection="address"
                        :select="select_record"
                        :navigation="navigation"
                        :record="view.record"
                        :source="drawer?.id"
                        :inspect="inspect"
                        :feature="select_feature"
                        :failed="fail"
                        :recap="show_recap"
                    />
                </MapSplit>
            </div>
            <SourceDrawer
                v-if="drawer && address.project"
                :id="drawer.id"
                :reading="address.reading || address.pilot"
                :project="address.project"
                :cited="drawer.cited"
                :result="view.record?.kind === 'result' ? view.record.id : undefined"
                @pinned="drawer.pinned = true"
                :record="drawer.record"
                @checked="keep_check"
                @access_lost="fail"
                @close="close_drawer"
            >
                <template #actions="{ source, record }"><slot name="source-actions" :source="source" :record="record" /></template>
            </SourceDrawer>
        </template>
    </main>
</template>

<style scoped>
.comparison {
    grid-template-columns: 1fr;
    max-width: 44rem;
    margin: 1rem auto;
}
.pilot-view {
    container-type: inline-size;
}
.pilot-only {
    max-width: 54rem;
    margin: 1rem auto;
}
.project-map a {
    display: inline-block;
    padding: 10px 6px;
    color: var(--fui-accent);
}
.setting {
    margin-top: 12px;
    padding: 8px 0;
    border-top: 1px solid var(--line);
}
.related {
    display: block;
    text-align: left;
    margin: 6px 0;
}
</style>
