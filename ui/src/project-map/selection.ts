import { computed, shallowRef, type InjectionKey } from 'vue';
import {
    MAP_PAGE_MAX,
    MAP_REPLY_MAX,
    type MapRecord,
    type MapRun,
    type MapRunsReply,
    type MapSelection,
    type MapSelectReply,
    type ProjectRef,
} from '@tldrack/schemas/project-map.ts';
import type { SceneSelection } from './scene.ts';
import type { TimelineRequest } from '@tldrack/schemas/map-timeline.ts';
import { map_hash, PICK_PROJECT, type MapAddress, type MapCell } from './address.ts';
import { map_call, MapFailure } from './client.ts';

export type RunRow = Pick<MapRun, 'run' | 'record'> & Partial<Pick<MapRun, 'source' | 'title'>>;
export interface MapView {
    projects: ProjectRef[];
    selection: MapAddress;
    runs: RunRow[];
    more?: boolean;
    landing?: 'choose' | 'missing' | 'ambiguous' | 'limited';
    searched?: ProjectRef;
    pages?: number;
    record: MapRecord | null;
    page?: MapSelectReply;
    records?: MapRecord[];
}

export type TimelinePoint = Pick<TimelineRequest, 'feature' | 'cutoff' | 'ref' | 'file'> & { known_only: boolean; citation?: string };
export const SHOW_GOAL: InjectionKey<(event: MouseEvent, goal?: string) => void> = Symbol('show-goal');

interface Panels {
    goal?: string | null;
    comparing?: boolean;
    scene?: SceneSelection;
    cell?: MapCell;
    links?: boolean;
    point?: TimelinePoint;
}

// Several entries share a fragment. Carry only the place, never labels, search text or evidence.
// A pop restores choices only after the enclosing project and record have been checked.
export function map_navigation(address: () => MapAddress, stack: Pick<History, 'state' | 'back' | 'pushState' | 'replaceState'> = history) {
    const panels = shallowRef<Panels>({});
    const cell = computed(() => panels.value.cell);
    const timeline = computed(() => panels.value.point);
    const reveal = computed(() => panels.value.point?.feature ?? panels.value.scene?.feature);
    const scene = computed(() => panels.value.scene);
    const goal = computed(() => panels.value.goal);
    const comparing = computed(() => panels.value.comparing === true);
    const inspecting = computed(() => !!panels.value.links);

    function reset() {
        panels.value = {};
    }
    function restore() {
        const current = address();
        const { project, reading, pilot, ref, known_at } = current;
        const state = stack.state;
        if (!project || reading || pilot || state?.path !== map_hash(current) || !state.panels) return reset();
        const saved: Panels = state.panels;
        const next = !ref && known_at === null ? saved.cell : undefined;
        const old = cell.value;
        panels.value = {
            goal: saved.goal,
            comparing: saved.comparing,
            scene: saved.scene,
            cell: next && old && next.id === old.id && next.column === old.column && next.days === old.days ? old : next,
            links: !!ref && known_at === null && saved.links === true,
            point: saved.point,
        };
    }
    function write(next: Panels, replace = false) {
        const current = address();
        if (!current.project || current.reading || current.pilot) return;
        const state = { ...stack.state, path: map_hash(current), panels: next };
        if (replace) stack.replaceState(state, '');
        else stack.pushState(state, '');
        panels.value = next;
    }
    function move_point(point: TimelinePoint, feature: string | null): TimelinePoint {
        return point.feature === feature ? point : { feature, cutoff: point.cutoff, known_only: point.known_only, ref: null, file: null };
    }
    function select_cell(next?: MapCell) {
        const point = timeline.value;
        if (point && next) write({ cell: next, point: move_point(point, next.id) }, point.feature === next.id);
        else if (point && cell.value) write({ point });
        else if (next) write({ cell: next }, !!cell.value);
        else if (cell.value) stack.back();
    }
    function focus_tree() {
        if (scene.value) write({ ...panels.value, scene: undefined }, true);
    }
    function pick_scene(next: SceneSelection, days: number, keep_column = false) {
        const { feature, entry } = next;
        if (scene.value?.feature === feature && scene.value.entry === entry) return;
        const point = timeline.value;
        const current = cell.value;
        const target =
            current?.id === feature && (keep_column || current.column === 'both')
                ? current
                : { id: feature, days, column: 'both' as const };
        // Picking another layer of the same feature leaves the checked timeline or tree in place.
        if (point) {
            const same = point.feature === feature;
            write(
                {
                    ...panels.value,
                    cell: current ? target : undefined,
                    scene: next,
                    point: move_point(point, feature),
                },
                same || !point.ref
            );
        } else if (address().ref) {
            write({ ...panels.value, scene: next }, true);
        } else {
            write({ cell: target, scene: next }, !!current);
        }
    }
    function select_feature(feature: string | null) {
        const selected = scene.value?.feature === feature ? scene.value : undefined;
        write({ ...panels.value, scene: selected, point: { feature, cutoff: null, known_only: false, ref: null, file: null } });
    }
    function scrub(point: Pick<TimelinePoint, 'feature' | 'cutoff' | 'known_only'>) {
        write({ ...panels.value, scene: undefined, point: { ...point, ref: null, file: null } }, true);
    }
    function select_decision(ref: string, file: string | null, citation?: string) {
        if (timeline.value) write({ ...panels.value, scene: undefined, point: { ...timeline.value, ref, file, citation } });
    }
    // Opening keeps the cell or dated timeline under it. Choosing another goal stays one Back away.
    function show_goal(id: string | null = null) {
        write({ ...panels.value, goal: id }, goal.value !== undefined);
    }
    function compare_checks(on: boolean) {
        if (goal.value !== undefined) write({ ...panels.value, comparing: on }, true);
    }
    function inspect_link() {
        if (inspecting.value) stack.back();
        else write({ links: true });
    }
    return {
        cell,
        timeline,
        goal,
        show_goal,
        comparing,
        compare_checks,
        inspecting,
        scene,
        reveal,
        pick_scene,
        focus_tree,
        select_cell,
        select_feature,
        scrub,
        select_decision,
        inspect_link,
        reset,
        restore,
    };
}

export function timeline_selection(project: string, known_at: number | null, point?: TimelinePoint): TimelineRequest {
    const { feature = null, cutoff = null, ref = null, file = null } = point ?? {};
    known_at ??= point?.known_only ? cutoff : null;
    return { op: 'timeline_at', project, known_at, feature, cutoff, ref, file };
}

export function same_selection(a: MapSelection | MapAddress, b: MapSelection | MapAddress): boolean {
    return a.project === b.project && a.ref === b.ref && a.known_at === b.known_at;
}

// A run can land on a record beyond page one. Keep the original revision and only
// draw a card from the page that actually holds it and its citations.
export async function read_record(selection: MapSelection, signal: AbortSignal, revision?: number) {
    const request = { op: 'select', ...selection, limit: MAP_PAGE_MAX } as const;
    let page = await map_call(revision === undefined ? request : { ...request, rev: revision }, signal);
    if (revision !== undefined && page.rev !== revision) throw new MapFailure('fault');
    const rev = page.rev;
    // Only this first read says what each source is at now.
    const read_now = new Map(page.sources.map((source) => [source.id, source]));
    const records = new Map<string, MapRecord>();
    let selected: MapSelectReply | undefined;
    let before: number | undefined;
    for (;;) {
        if (!same_selection(selection, page.selection) || page.rev !== rev || (before !== undefined && page.records[0]?.rev >= before))
            throw new MapFailure('fault');
        for (const item of page.records) {
            if (records.has(item.id)) throw new MapFailure('fault');
            records.set(item.id, item);
        }
        if (page.records.some((r) => r.id === selection.ref)) selected = page;
        if (page.next_before === null) break;
        if (records.size >= MAP_REPLY_MAX) throw new MapFailure('full');
        before = page.next_before;
        page = await map_call({ ...request, rev, before }, signal);
    }
    const record = selection.ref && records.get(selection.ref);
    if (!selected || !record) throw new MapFailure('unknown_ref');
    return { page: { ...selected, sources: selected.sources.map((s) => read_now.get(s.id) ?? s) }, records: [...records.values()], record };
}

async function* run_pages(project: string, signal: AbortSignal, pages = Infinity) {
    let before: string | undefined;
    const seen = new Set<string>();
    for (let i = 0; i < pages; i++) {
        const reply: MapRunsReply = await map_call({ op: 'runs', project, before }, signal);
        if (reply.project.id !== project || reply.runs.some((row) => seen.has(row.source))) throw new MapFailure('fault');
        for (const row of reply.runs) seen.add(row.source);
        yield reply;
        if (!reply.next_before) return;
        before = reply.next_before;
    }
}

export async function load_map(selection: MapAddress, signal: AbortSignal, pages = 1, revision?: number): Promise<MapView> {
    const { projects } = await map_call({ op: 'projects' }, signal);
    const view: MapView = { projects, selection, runs: [], record: null };
    const { project } = selection;
    if (!project) return view;
    if (!projects.some((p) => p.id === project)) throw new MapFailure('unknown_project');
    if (!selection.reading && !selection.pilot) {
        for await (const reply of run_pages(project, signal, pages)) {
            view.runs.push(...reply.runs);
            view.more = reply.next_before !== null;
        }
    }
    const { ref, known_at } = selection;
    return ref ? { ...view, ...(await read_record({ project, ref, known_at }, signal, revision)) } : view;
}

// A press in the rack loads this window again at an address with no project. The project it showed is kept
// here, in the window's own storage, as its opaque id: the rack neither sends nor learns it.
const SHOWN_KEY = 'tldrack:project-map-shown';

export function keep_shown_project(project: string | null): void {
    try {
        if (project === null) sessionStorage.removeItem(SHOWN_KEY);
        else sessionStorage.setItem(SHOWN_KEY, project);
    } catch {
        // No storage: the next press asks for the project.
    }
}

export function shown_project(): string | null {
    try {
        return sessionStorage.getItem(SHOWN_KEY);
    } catch {
        return null;
    }
}

/**
 * The rack knows no project id. Never search across projects, even for an exact run id: with several, only the one
 * the operator chose now (`project`) or the one this window already showed (`shown`), and that one only if it holds the run.
 */
export async function load_rack_run(
    project: string | null,
    run: string,
    signal: AbortSignal,
    shown: string | null = null
): Promise<MapView> {
    const { projects } = await map_call({ op: 'projects' }, signal);
    const picker: MapView = { projects, selection: PICK_PROJECT, runs: [], record: null };
    if (project !== null || projects.length === 1) {
        const searched = project === null ? projects[0] : projects.find((item) => item.id === project);
        if (!searched) throw new MapFailure('unknown_project');
        return find_run(picker, searched, run, signal);
    }
    const kept = projects.find((item) => item.id === shown);
    const found = kept && (await find_run(picker, kept, run, signal));
    return found?.selection.project ? found : { ...picker, landing: 'choose' };
}

async function find_run(picker: MapView, searched: ProjectRef, run: string, signal: AbortSignal): Promise<MapView> {
    const { projects } = picker;
    const runs: MapRun[] = [];
    let pages = 0;
    for await (const reply of run_pages(searched.id, signal)) {
        pages++;
        runs.push(...reply.runs);
        const matches = reply.runs.filter((row) => row.run === run);
        if (matches.length > 1) return { ...picker, searched, landing: 'ambiguous' };
        const match = matches[0];
        if (match) {
            const selection = { project: searched.id, ref: match.record?.id ?? null, known_at: null };
            const view = { projects, selection, pages, runs, more: reply.next_before !== null, record: null };
            return selection.ref ? { ...view, ...(await read_record(selection, signal)) } : view;
        }
        if (reply.next_before && runs.length >= MAP_REPLY_MAX) return { ...picker, searched, landing: 'limited' };
    }
    return { ...picker, searched, landing: 'missing' };
}

/** What the card list is filtered by, as its fields have it: a date is a day, and an empty field asks for nothing. */
export interface CardFilter {
    title: string;
    evidence: string;
    since: string;
    until: string;
}
export const NO_FILTER: CardFilter = { title: '', evidence: '', since: '', until: '' };
