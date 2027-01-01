<script setup lang="ts">
/** Shared office renderer. The window supplies the rack it hears on the channel; the Canvas supplies its own. */
import { computed, defineAsyncComponent, inject, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch } from 'vue';
import { Box3, MOUSE, PerspectiveCamera, Raycaster, Scene, Vector2, Vector3, WebGLRenderer, type Mesh, type PlaneGeometry } from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { ACTIVITY_HISTORIES } from '../agent-rack/use-activity-history.ts';
import { HOT_ACTIVITY, dependency_vision, thermal_vision, type Vision } from '../engine/terminal/office-vision.ts';
import { floating_layout } from '../engine/terminal/floating-agents.ts';
import { SCENE_KEY, read_scene, create_scenery, type AgentScenery } from './agent-scenery.ts';
import { AgentOfficeScene } from '../engine/terminal/agent-office-scene.ts';
import {
    office_band_counts,
    build_office,
    type OfficeAgent,
    type OfficeDesk,
    type OfficeLayout,
} from '../engine/terminal/agent-office-logic.ts';
import { board_lines } from '../engine/terminal/office-board.ts';
import { office_worktree_for, type OfficeAction, type OfficeRack } from '../engine/terminal/agent-office-link.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { office_menu, office_menu_key, OFFICE_MENU_ARM_MS, type OfficeMenuItem, type OfficeMenuItemId } from './office-menu.ts';
import IslandMark from '../agent-rack/IslandMark.vue';
import { island_status } from '../engine/terminal/island-status.ts';
import { mdiFolder } from '../config/icons.ts';
import { use_office_icons } from './office-icons.ts';
import { cohort_label_for, directory_name } from '../engine/terminal/multi-terminal-layout.ts';
import { is_service_row } from '../engine/terminal/service-sessions.ts';
import { state_label } from '../engine/terminal/rack-board-logic.ts';
import { display_state_color_css } from '../config/terminal-status-flags.ts';
import { free_look, surface_hit, surface_pan, turn_view, type SurfacePan } from './office-surface.ts';
import { OfficeFlight } from './office-flight.ts';
import { camera_history, type ViewDirection } from './office-history.ts';
import { office_pinch } from './office-pinch.ts';
import { office_pointer_gesture } from './office-pointer.ts';
import { OfficeFrames, watched } from './office-frames.ts';
import { office_frame_due, office_pixel_ratio } from './office-render-quality.ts';
import {
    OFFICE_CAMERA,
    OFFICE_FOCUS,
    OFFICE_WHEEL,
    clip_planes,
    fit_view,
    screen_distance,
    focus_point,
    focus_view,
    move_progress,
    pivot_at,
    view_between,
    wheel_view,
    type CameraView,
    type Point3,
} from './office-camera.ts';
import { on_motion_change, should_animate } from '../config/fui-motion-flags.ts';
import { STILL, type SceneMotion } from '../engine/terminal/scene-motion.ts';
import { useRackPrefs } from '../composables/useRackPrefs.ts';
import { RepoScene } from '../engine/terminal/repo-scene.ts';
import { build_repo_layout, type RepoLayout } from '../engine/terminal/repo-scene-logic.ts';
import { repo_value } from './repo-verbs.ts';
import { MODE_HUE, RACK_DEAD, mode_switch, repo_notice, repo_states, repo_tip, type OfficeMode } from './repo-mode.ts';
import RepoVerbBar from './RepoVerbBar.vue';

const AgentActivityMap = defineAsyncComponent(() => import('../agent-rack/AgentActivityMap.vue'));
const props = defineProps<{ rack: OfficeRack | null; stale?: boolean; embedded?: boolean; quiet?: boolean; compact?: boolean }>();
const emit = defineEmits<{
    (event: 'focus'): void;
    (event: 'select', session: string): void;
    /** A menu verb. Whoever holds the rack's transport re-checks it (`agent-office-link.ts` `office_action_allowed`). */
    (event: 'action', action: OfficeAction, session: string): void;
    /** A REPO request's JSON (`engine/terminal/repo-payload.ts` owns it); the rack's owner parses it. */
    (event: 'repo', value: string): void;
}>();
const rack = computed(() => props.rack);
const icons = use_office_icons(() => rack.value);
const stale = computed(() => props.stale === true);
const background = ref(read_scene(null));
try {
    background.value = read_scene(localStorage.getItem(SCENE_KEY));
} catch {
    /* Storage can be blocked. */
}
const floating = computed(() => background.value !== 'desks');
const grouping = computed(() => (floating.value ? 'projects' : 'teams'));
const full_layout = computed<OfficeLayout | null>(() =>
    rack.value ? build_office(rack.value.sessions, rack.value.focused, grouping.value) : null
);
const isolate = ref(false);
const wall = ref(floating.value);
const current_room = computed(() => full_layout.value?.rooms.find((room) => room.desks.some((d) => d.agent.focused)));
const seated = computed(() => {
    const data = rack.value;
    const room = current_room.value;
    if (!isolate.value || !room || !data) return full_layout.value;
    const members = new Set(room.desks.map((d) => d.agent.session));
    return build_office(
        data.sessions.filter((s) => members.has(s.session)),
        data.focused,
        grouping.value
    );
});
const layout = computed(() => (seated.value && floating.value ? floating_layout(seated.value) : seated.value));
const motion = ref<'quiet' | 'lively' | 'still'>('quiet');
const settings = ref(false);
let scenery: AgentScenery | null = null;
let scenery_half = 0;
function change_scenery() {
    scenery?.dispose();
    scenery = background.value === 'desks' ? null : create_scenery(background.value);
    if (scenery) {
        if (layout.value && office) resize_stage(layout.value);
        scene?.add(scenery.group);
    }
    frames.wake('stage');
}
watch(background, () => {
    try {
        localStorage.setItem(SCENE_KEY, background.value);
    } catch {
        /* Keep the current choice in memory. */
    }
    if (renderer) change_scenery();
});
watch(floating, () => {
    if (!scene || !office) return;
    leave_focus();
    cancel_drag();
    clear_hover();
    close_menu();
    stop_flight();
    scene.remove(office.group);
    office.dispose();
    office = office_scene();
    office.group.visible = mode.value === 'office';
    scene.add(office.group);
    wall.value = floating.value;
    user_moved = false;
    framed_size = '';
    sent_to = null;
    awaited = null;
    history.clear();
    refresh_views();
    update_office(layout.value);
    office.set_vision(vision.value);
});
const counts = computed(() => layout.value && office_band_counts(layout.value));
function change_room(): void {
    isolate.value = !isolate.value;
    void nextTick(on_fit);
}
function toggle_wall(): void {
    wall.value = !wall.value;
    update_board();
    on_fit();
}
const unavailable = ref(false);
const hovered = shallowRef<OfficeAgent | null>(null);
const tip = ref({ x: 0, y: 0 });
const sent = ref<string | null>(null);
const dismissed_map = ref<string | null>(null);
const current_agent = computed(() => agent_for(rack.value?.focused ?? null));
const current_directory = computed(() => {
    const data = rack.value;
    const row = data?.sessions.find((entry) => entry.session === data.focused);
    const path = row?.island?.path || row?.cwd || row?.repo;
    const project = row && cohort_label_for(row);
    const icon = project && icons.value.get(project);
    return path ? { path, name: directory_name(path) ?? path, icon } : null;
});
const inspected_session = computed(() => hovered.value?.session ?? rack.value?.focused ?? null);
const inspected_agent = computed(() => {
    const session = inspected_session.value;
    if (mode.value === 'repo' || !session || session === dismissed_map.value) return null;
    return rack.value?.sessions.find((row) => row.session === session && row.live && !is_service_row(row)) ?? null;
});
watch(inspected_session, () => {
    dismissed_map.value = null;
});

/** The operator's quality switch, live: owned by office-render-quality.ts — see the note there. */
const prefs = useRackPrefs();
const quality = computed(() => prefs.value.office_quality);

const help_id = useId();
const help = ref<HTMLButtonElement | null>(null);
const host = ref<HTMLDivElement | null>(null);
let renderer: WebGLRenderer | null = null;
let camera: PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let office: AgentOfficeScene | null = null;
/** What draws, and when: owned by office-frames.ts — see the note there. */
const frames = new OfficeFrames({ step, draw, due: (now, last) => office_frame_due(quality.value, now, last) });
/** The office, waking the view when it is told something new. Who is hovered and which links show move no desk and no name. */
function office_scene(): AgentOfficeScene {
    return watched(
        new AgentOfficeScene(true, floating.value),
        ['tick', 'pick', 'pick_screen', 'frame_points', 'stage_size', 'label_anchor', 'update_labels', 'dispose'],
        (call) => (call === 'set_hovered' || call === 'set_vision' ? frames.wake() : frames.wake('stage', 'labels'))
    );
}
let resize: ResizeObserver | null = null;
let density: MediaQueryList | null = null;
let stop_density_watch: (() => void) | null = null;
let visibility: IntersectionObserver | null = null;
let visible = false;
let scene: Scene | null = null;
/** Re-measure the drawing buffer; set once the renderer exists. */
let resize_buffer: (() => void) | null = null;
/** Once the operator orbits, or sends the camera to an agent by pressing its row, a growing
 *  rack no longer re-frames the camera under them. */
let user_moved = false;
let framed_size = '';
const raycaster = new Raycaster();
const pointer = new Vector2();
let last_labels_ms = 0;
/** Place the nameplates again when that is due. True while they wait for it, and on the frame that did it: they set off on the next. */
function update_labels(now: number): boolean {
    if (!frames.pending('labels') || !camera || !office || !host.value) return false;
    if (now - last_labels_ms < 40) return true;
    last_labels_ms = now;
    frames.take('labels');
    office.update_labels(camera, host.value.clientWidth, host.value.clientHeight);
    return true;
}
/** Can the rack take a click right now? */
const usable = computed(() => rack.value?.reachable === true && !rack.value.frozen && !stale.value);
function select_session(session: string | null): void {
    if (!session || !usable.value) return;
    emit('select', session);
    sent.value = session;
    pressed_here = { session, at: performance.now() };
    dismissed_map.value = null;
}
const gesture = office_pointer_gesture(props.embedded === true);
const pinch = office_pinch();
let drag: { id: number; pan: SurfacePan | null; active: boolean; x: number; y: number } | null = null;
let preview: SurfacePan | null = null;
let alt_held = false;

// ── the REPO view ───────────────────────────────────────────────────────
//
// The switch, the tip, the notice and the states map: owned by repo-mode.ts — see the note there.
const mode = ref<OfficeMode>('office');
let repo: RepoScene | null = null;
const repo_view = computed(() => rack.value?.repo?.view ?? null);
const repo_layout = computed<RepoLayout | null>(() => (repo_view.value ? build_repo_layout(repo_view.value) : null));
const island_states = computed(() => repo_states(rack.value, repo_view.value));
const switch_button = computed(() => mode_switch(rack.value, mode.value, usable.value));
const notice = computed(() => (mode.value === 'repo' ? repo_notice(repo_view.value) : null));
const hovered_key = ref<string | null>(null);
const hovered_tip = computed(() => {
    const island = repo_view.value?.islands.find((row) => row.key === hovered_key.value);
    return island ? repo_tip(island, island_states.value.get(island.key) ?? null) : null;
});
/** A `close` the rack could not hear when the operator left: sent once it can. */
let close_pending = false;
let repo_framed_size = '';
const EMPTY_REPO: RepoLayout = { width: 0, depth: 0, islands: [], plots: [], texts: [] };

function send_repo(request: { verb: 'open' } | { verb: 'close' }): void {
    emit('repo', repo_value(request));
}
function set_mode(next: OfficeMode): void {
    if (next === mode.value) return;
    cancel_drag();
    close_menu();
    on_pointer_leave();
    leave_focus();
    stop_flight();
    settings.value = false;
    mode.value = next;
    if (next === 'repo') {
        close_pending = false;
        send_repo({ verb: 'open' });
        if (!repo && scene) {
            repo = watched(new RepoScene(), ['tick', 'pick', 'frame_points', 'dispose'], (call) =>
                call === 'update' ? frames.wake('stage') : frames.wake()
            );
            scene.add(repo.group);
            update_repo();
        }
    } else if (usable.value) {
        send_repo({ verb: 'close' });
    } else {
        close_pending = true;
    }
    if (office) office.group.visible = next === 'office';
    if (repo) repo.group.visible = next === 'repo';
    frames.wake('stage', 'labels');
    // The other stage is another place: a camera sent to an agent is let go, and FIT frames what is shown.
    move = null;
    sent_to = null;
    awaited = null;
    user_moved = false;
    fit();
    history.clear();
    refresh_views();
}
function on_switch(): void {
    const button = switch_button.value;
    if (!button || button.dead) return;
    set_mode(mode.value === 'repo' ? 'office' : 'repo');
}
watch(usable, (now) => {
    if (!now || !close_pending) return;
    close_pending = false;
    if (mode.value === 'office') send_repo({ verb: 'close' });
});
// A host that stops carrying the slot cannot draw the view: back to the office.
watch(
    () => rack.value?.repo === undefined,
    (gone) => {
        if (gone && mode.value === 'repo') set_mode('office');
    }
);
// The owner is one per rack, and a second office on the same rack (the window beside the pane)
// can close it. While this one still shows the repository, it asks again; nothing else re-opens.
watch(
    () => rack.value?.repo?.open,
    (now, was) => {
        if (mode.value === 'repo' && was === true && now === false && usable.value) send_repo({ verb: 'open' });
    }
);

function update_repo(): void {
    if (!repo) return;
    const next = repo_layout.value;
    repo.update(next ?? EMPTY_REPO, island_states.value);
    repo.update_merges(mode.value === 'repo' && prefs.value.effects && usable.value ? repo_view.value : null, quality.value === 'light');
    // Re-frame only when the footprint changed and the operator has not taken the camera.
    const size = next ? `${next.width.toFixed(1)}x${next.depth.toFixed(1)}` : '';
    if (mode.value === 'repo' && !user_moved && size !== repo_framed_size) {
        repo_framed_size = size;
        fit();
    }
    if (hovered_key.value !== null && !repo_view.value?.islands.some((row) => row.key === hovered_key.value)) {
        hovered_key.value = null;
    }
}
watch([repo_layout, island_states, mode, usable, () => prefs.value.effects], update_repo);

// ── the right-click menu ────────────────────────────────────────────────
//
// What it offers and in whose words: owned by office-menu.ts — see the note there.
/** The robot whose menu is open, and where on the page the menu is pinned. */
const menu = ref<{ session: string; x: number; y: number } | null>(null);
const menu_el = ref<HTMLElement | null>(null);
const menu_arm = useArmedAction(OFFICE_MENU_ARM_MS);
const menu_agent = computed(() => (menu.value ? agent_for(menu.value.session) : null));
const menu_items = computed<OfficeMenuItem[]>(() => {
    const agent = menu_agent.value;
    if (!agent) return [];
    const armed =
        (['kill', 'pr', 'cleanup'] as const).find((id: OfficeMenuItemId) => menu_arm.armed.value === office_menu_key(agent.session, id)) ??
        null;
    return office_menu(agent, office_worktree_for(rack.value, agent.session), armed, usable.value, rack.value?.inspector);
});
// An arm must not outlive its entry: a PR? that became CLEAN, a rack gone stale, a robot gone.
watch(
    menu_items,
    (items) => {
        const session = menu.value?.session;
        if (session && !menu_agent.value) return close_menu();
        menu_arm.retain(session ? items.filter((item) => item.press === 'arm').map((item) => office_menu_key(session, item.id)) : []);
    },
    { flush: 'sync' }
);

function menu_buttons(): HTMLButtonElement[] {
    return [...(menu_el.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])];
}
function open_menu(session: string | null, event: PointerEvent): void {
    close_menu();
    if (!session || !agent_for(session)) return;
    menu.value = { session, x: event.clientX, y: event.clientY };
    hovered.value = null;
    office?.set_hovered(session);
    void nextTick(() => {
        const el = menu_el.value;
        if (!el || !menu.value) return;
        // Pinned at the pointer, pulled back inside the page where it would hang off it.
        const box = el.getBoundingClientRect();
        menu.value = {
            session,
            x: Math.max(4, Math.min(menu.value.x, window.innerWidth - box.width - 4)),
            y: Math.max(4, Math.min(menu.value.y, window.innerHeight - box.height - 4)),
        };
        menu_buttons()[0]?.focus({ preventScroll: true });
    });
}
function close_menu(): void {
    if (!menu.value) return;
    menu.value = null;
    menu_arm.disarm();
    office?.set_hovered(null);
}
function press_menu_item(item: OfficeMenuItem): void {
    const session = menu.value?.session;
    if (!session || item.press === 'none') return;
    if (item.press === 'open') {
        if (item.url) window.open(item.url, '_blank', 'noopener');
        return close_menu();
    }
    if (item.id === 'select') {
        select_session(session);
        return close_menu();
    }
    const action = item.id;
    const run = () => {
        emit('action', action, session);
        close_menu();
    };
    if (item.press === 'send') run();
    else menu_arm.press(office_menu_key(session, action), run);
}
function on_menu_key(event: KeyboardEvent): void {
    if (event.key === 'Escape' || event.key === 'Tab') {
        event.preventDefault();
        close_menu();
        renderer?.domElement.focus({ preventScroll: true });
        return;
    }
    const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0;
    const buttons = menu_buttons();
    if (!buttons.length || (!step && event.key !== 'Home' && event.key !== 'End')) return;
    event.preventDefault();
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (at + step + buttons.length) % buttons.length;
    buttons[next].focus({ preventScroll: true });
}
/** A press anywhere off the menu leaves it. Capture phase: the canvas's own handlers still run. */
function on_document_press(event: Event): void {
    if (menu.value && !menu_el.value?.contains(event.target as Node | null)) close_menu();
}

function desk_for(session: string | null): OfficeDesk | null {
    if (!session || !layout.value) return null;
    for (const room of layout.value.rooms) {
        for (const desk of room.desks) if (desk.agent.session === session) return desk;
    }
    return null;
}
function agent_for(session: string | null): OfficeAgent | null {
    return desk_for(session)?.agent ?? null;
}

// ── the camera ──────────────────────────────────────────────────────────
//
// What FIT frames, where a pressed row sends the camera and how deep it sees: owned by
// office-camera.ts — see the note there. This holds the camera and applies it.
/** A move onto an agent, while it is in flight. `held` is how far along the camera stands. */
let move: { from: CameraView; to: CameraView; at: number; held: number } | null = null;
/** The agent the camera was sent to, and the point it was left pivoting on. */
let sent_to: { session: string; point: Point3 } | null = null;
/** A focused session with no desk yet (a new session a poll ahead of its row): sent once it sits. */
let awaited: string | null = null;
/** The robot pressed in THIS office, and when: its focus coming back is not a row pressed in the rack. */
let pressed_here: { session: string; at: number } | null = null;
const PRESS_ECHO_MS = 5000;
/** Everything on stage as one box, for the clip planes: measured when the stage changes, never per frame. */
const stage = new Box3();
/** A nameplate faces the camera and is nudged on screen, and the box holds only where it is
 *  anchored: the box is this much wider all round. */
const STAGE_PAD = 3;
const forward = new Vector3();
const screen_scale = new Vector3();

const listeners = new AbortController();
const keys = new Set<string>();
const flight = new OfficeFlight();
const flight_right = new Vector3();
const CENTRE = new Vector2();
let last_flight_ms = 0;
let inside = false;
/** F's view: where it came from, the screen it shows alone, and whether it left a stop in the history. */
const closeup = shallowRef<{ view: CameraView; screen: Mesh<PlaneGeometry> | null; moved: boolean; stop: boolean } | null>(null);

function stop_flight(): void {
    keys.clear();
    flight.stop();
}
function take_camera(): void {
    user_moved = true;
    awaited = null;
    move = null;
    closeup.value = null;
}

/** Fly by the keys held, or coast on what is left. Flight's arithmetic: owned by office-flight.ts — see the note there. */
function step_flight(now: number): void {
    if (!camera || !controls) return;
    const elapsed = now - last_flight_ms;
    last_flight_ms = now;
    if (!keys.size && !flight.moving) return;
    // A look by hand steers instead of the cursor. Any other press holds flight still until it is let go.
    const looking = drag !== null && !drag.pan;
    const paused = gesture.pressed() && !(looking && keys.size);
    if (paused || (!keys.size && !should_animate())) return flight.stop();
    camera.updateMatrixWorld();
    const cursor = inside && !looking && !menu.value ? pointer : null;
    raycaster.setFromCamera(cursor ?? CENTRE, camera);
    const root = solid_root();
    flight.step(elapsed, keys, {
        forward: camera.getWorldDirection(forward),
        right: flight_right.setFromMatrixColumn(camera.matrixWorld, 0),
        ray: raycaster.ray.direction,
        cursor,
        gap: (root && surface_hit(root, raycaster)?.distance) ?? half_span(),
    });
    if (flight.yaw || flight.pitch) turn_view(camera.position, controls.target, flight.yaw, flight.pitch);
    camera.position.add(flight.travel);
    controls.target.add(flight.travel);
}

/** Where the camera stands now. */
function here(): CameraView {
    if (!camera || !controls) throw new Error('no camera');
    return { position: camera.position.clone(), target: controls.target.clone() };
}
/** BACK and FORWARD: what counts as a stop is owned by office-history.ts — see the note there. */
const history = camera_history();
const views = ref({ back: false, forward: false });
function refresh_views(): void {
    views.value = { back: history.available('back'), forward: history.available('forward') };
}
function depart(from: CameraView, to: CameraView): boolean {
    const stop = history.depart(from, to);
    refresh_views();
    return stop;
}
function visit(direction: ViewDirection): void {
    if (!camera || !controls || gesture.pressed()) return;
    if (closeup.value && direction === 'back') return leave_focus();
    // A second press during a glide goes on from where the first one was heading.
    if (move) place_camera(move.to);
    stop_flight();
    stop_coasting();
    const from = here();
    const to = history.step(direction, from);
    refresh_views();
    if (!to) return;
    take_camera();
    sent_to = null;
    clear_hover();
    glide(from, to);
}
/** The mouse's side buttons are BACK and FORWARD over the view, while there is a stop to go to. */
let side_button: number | null = null;
function on_mouse_down(event: MouseEvent): void {
    // A middle press pans. Without this the browser starts its own scrolling.
    if (event.button === 1) event.preventDefault();
    side_button = null;
    if (event.button !== 3 && event.button !== 4) return;
    if (!views.value[event.button === 3 ? 'back' : 'forward']) return;
    event.preventDefault();
    side_button = event.button;
}
function on_mouse_up(event: MouseEvent): void {
    if (side_button === null || event.button !== side_button) return;
    side_button = null;
    event.preventDefault();
    if (event.target === renderer?.domElement) visit(event.button === 3 ? 'back' : 'forward');
}

function leave_focus(): void {
    const saved = closeup.value;
    if (!saved) return;
    closeup.value = null;
    user_moved = saved.moved;
    // Going back by F or Escape is BACK too, so FORWARD opens the same view again.
    if (saved.stop) history.step('back', here());
    refresh_views();
    place_camera(saved.view);
    frames.wake('labels');
}

/** Draw only the live face, so a bot, an outline or a nearer lid cannot cover the reading.
 * Recompute after a resize, a board update or a floating desk's next step. */
function frame_screen(screen: Mesh<PlaneGeometry>): void {
    if (!camera || !controls) return;
    let parent = screen.parent;
    while (parent && parent.visible && parent !== office?.group) parent = parent.parent;
    if (!parent || !parent.visible) return leave_focus();
    screen.updateWorldMatrix(true, false);
    screen.matrixWorld.decompose(controls.target, camera.quaternion, screen_scale);
    const { width, height } = screen.geometry.parameters;
    const distance = screen_distance(width * screen_scale.x, height * screen_scale.y, camera.aspect);
    camera.position.copy(controls.target);
    camera.translateZ(distance);
}

/** F, or a right-click (`pressed`), which only answers on what it hit: a screen or an island. */
function focus_under_pointer(pressed = false): void {
    if (!camera || !controls || !office) return;
    if (closeup.value && !(pressed && !closeup.value.screen)) return leave_focus();
    camera.updateMatrixWorld();
    if (!inside && !pressed) pointer.set(0, 0);
    raycaster.setFromCamera(pointer, camera);
    const screen = mode.value === 'office' ? office.pick_screen(raycaster) : null;
    const view = here();
    let to: CameraView | null = null;
    if (!screen && mode.value === 'office') {
        if (pressed) return;
        const desk = desk_for(office.pick(raycaster) ?? rack.value?.focused ?? null);
        if (!desk) return;
        to = focus_view(view, focus_point(desk), camera.aspect, 4.5, floating.value);
    } else if (mode.value === 'repo') {
        const key = repo?.pick(raycaster);
        const slot = repo_layout.value?.islands.find((item) => item.key === key);
        if (!slot) return;
        to = focus_view(view, { x: slot.x, y: 0.3, z: slot.z }, camera.aspect, 2 * slot.depth);
    }
    const moved = user_moved;
    stop_flight();
    take_camera();
    sent_to = null;
    clear_hover();
    stop_coasting();
    closeup.value = { view, screen, moved, stop: false };
    if (to) place_camera(to);
    if (screen) frame_screen(screen);
    if (closeup.value) closeup.value = { ...closeup.value, stop: depart(view, here()) };
    frames.step('pointer');
}

function on_key_down(event: KeyboardEvent): void {
    const canvas = renderer?.domElement;
    if (!canvas || !visible || drag?.pan || menu.value) return;
    if (event.key === 'Alt') {
        alt_held = true;
        show_pan(null);
    }
    if (event.defaultPrevented || event.isComposing || event.altKey || event.metaKey || event.ctrlKey) return;
    const over_view = event.target === document.body && (inside || !props.embedded);
    if (event.target !== canvas && !over_view && event.target !== help.value) return;
    const code = event.code;
    if (code === 'KeyF' || (code === 'Escape' && closeup.value)) {
        if (!event.repeat && !gesture.pressed()) {
            canvas.focus({ preventScroll: true });
            focus_under_pointer();
        }
    } else if (['KeyW', 'KeyA', 'KeyS', 'KeyD', 'Space', 'ShiftLeft', 'ShiftRight'].includes(code)) {
        if (event.target === help.value && code === 'Space') return;
        if (!event.repeat) {
            if (!code.startsWith('Shift')) canvas.focus({ preventScroll: true });
            if (!keys.size) {
                if (!flight.moving) last_flight_ms = performance.now();
                take_camera();
                sent_to = null;
                clear_hover();
            }
            keys.add(code);
            frames.step();
        }
    } else return;
    event.preventDefault();
    event.stopPropagation();
}
function on_key_up(event: KeyboardEvent): void {
    keys.delete(event.code);
    if (event.key === 'Alt') alt_held = false;
    if (!keys.size) frames.step('pointer');
}

/** Drain the orbit's remaining inertia without moving the point under the pointer. */
function stop_coasting(): void {
    if (!controls || !camera) return;
    const position = camera.position.clone();
    const target = controls.target.clone();
    controls.enableDamping = false;
    controls.update();
    controls.enableDamping = true;
    place_camera({ position, target });
}

/** The surfaces the cursor can be over: one focused screen, the repository or the office. */
function solid_root() {
    if (closeup.value?.screen) return closeup.value.screen;
    if (mode.value === 'repo') return repo?.group;
    return office && scenery ? [office.group, scenery.surface] : office?.group;
}
function half_span(): number {
    const plan = mode.value === 'repo' ? repo_layout.value : layout.value;
    return plan ? Math.max(plan.width, plan.depth) / 2 : 0;
}

/** The wheel and the pinch are ours, not OrbitControls': owned by office-camera.ts `wheel_view` — see the note there. */
function travel_by(notches: number, at: { clientX: number; clientY: number }): void {
    if (!notches || !camera || !controls || !ray_at(at)) return;
    const root = solid_root();
    const gap = (root && surface_hit(root, raycaster)?.distance) ?? null;
    take_camera();
    place_camera(wheel_view({ position: camera.position, target: controls.target }, raycaster.ray.direction, gap, notches, half_span()));
}
function on_wheel(event: WheelEvent): void {
    event.preventDefault();
    event.stopImmediatePropagation();
    close_menu();
    if (gesture.pressed()) return;
    const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 100 : 1);
    // A trackpad pinch arrives as a ctrl-wheel of a few pixels. A real wheel with Ctrl held sends whole notches.
    const boost = event.ctrlKey && Math.abs(pixels) < OFFICE_WHEEL.notch / 2 ? 10 : 1;
    travel_by((pixels * boost) / OFFICE_WHEEL.notch, event);
}

/** A left drag turns round what it took hold of, and a middle one pans at its depth. Decided for a left
 *  one once it is a drag: a click leaves the pivot. */
let pivot_held = false;
function hold_pivot(event: PointerEvent): void {
    const middle = (event.buttons & 4) !== 0;
    if (pivot_held || !camera || !controls || !(middle || (gesture.dragging() && event.buttons & 1))) return;
    if (props.embedded && event.pointerType === 'touch') return;
    pivot_held = true;
    ray_at(event);
    const root = solid_root();
    const hit = root && surface_hit(root, raycaster);
    if (!hit) return;
    const depth = hit.distance * raycaster.ray.direction.dot(camera.getWorldDirection(forward));
    controls.target.copy(pivot_at({ position: camera.position, target: controls.target }, depth).target);
}

function place_camera(view: CameraView): void {
    if (!camera || !controls) return;
    controls.target.set(view.target.x, view.target.y, view.target.z);
    camera.position.set(view.position.x, view.position.y, view.position.z);
    controls.update();
}

/** Frame the whole stage: the office with its wall monitor, or the repository. */
function fit(): void {
    if (!camera) return;
    const points =
        mode.value === 'repo'
            ? repo && repo_layout.value
                ? repo.frame_points(repo_layout.value)
                : []
            : office && layout.value
              ? office.frame_points(layout.value)
              : [];
    const view = fit_view(points, camera.aspect, floating.value && mode.value === 'office');
    if (!view) return;
    move = null;
    sent_to = null;
    place_camera(view);
}

function on_fit(): void {
    if (!camera) return;
    cancel_drag();
    stop_flight();
    const from = here();
    closeup.value = null;
    renderer?.domElement.focus({ preventScroll: true });
    user_moved = false;
    fit();
    depart(from, here());
}

/** Send the camera to `session`'s desk. False with no desk to go to, or no office on stage.
 *  `follow` is the desk moving under a camera already sent there: no stop to come back to. */
function send_camera(session: string, follow = false): boolean {
    const desk = desk_for(session);
    if (!camera || !controls || mode.value !== 'office' || !desk) return false;
    cancel_drag();
    leave_focus();
    stop_flight();
    const from = here();
    const to = focus_view(from, focus_point(desk), camera.aspect, floating.value ? 6 : undefined, floating.value);
    // A glide cut short is no stop: the one it left still is.
    if (!follow && !move) depart(from, to);
    glide(from, to);
    sent_to = { session, point: to.target };
    user_moved = true;
    return true;
}

function glide(from: CameraView, to: CameraView): void {
    move = { from, to, at: performance.now(), held: 0 };
    frames.step();
}

/** Stand the camera where a move in flight holds it at `now`. */
function step_move(now: number): void {
    if (!move) return;
    const progress = move_progress(now - move.at, should_animate() ? OFFICE_FOCUS.steps : 1);
    if (progress !== move.held) {
        move.held = progress;
        place_camera(view_between(move.from, move.to, progress));
    }
    if (progress >= 1) move = null;
}

/**
 * A layout that re-seats the agent the camera was sent to (its state crossed a band) takes the
 * camera along, while the camera still pivots on the point it was left on. The operator moving
 * the camera moves that pivot, and with it lets go.
 */
function follow_camera(): void {
    if (awaited !== null) {
        if (rack.value?.focused !== awaited) awaited = null;
        else if (send_camera(awaited)) awaited = null;
    }
    if (!sent_to || !controls) return;
    const desk = desk_for(sent_to.session);
    const on_it = move?.to.target === sent_to.point || controls.target.distanceToSquared(sent_to.point) < 1e-6;
    if (!desk || !on_it) {
        sent_to = null;
        return;
    }
    const point = focus_point(desk);
    if (point.x !== sent_to.point.x || point.y !== sent_to.point.y || point.z !== sent_to.point.z) send_camera(sent_to.session, true);
}

watch(
    () => (rack.value ? rack.value.focused : undefined),
    (now, was) => {
        const echo = pressed_here;
        pressed_here = null;
        awaited = null;
        // The first rack to arrive says where the pane already was: nobody pressed a row. Nor did
        // anyone when the rack restores its focus after a page load or a missed poll (from null),
        // or picks another session because the one on screen ended.
        if (!was || !now || !rack.value?.sessions.some((row) => row.session === was && row.live)) return;
        // A robot pressed in this office is already under the operator's eye: the camera stays where they put it.
        if (echo?.session === now && performance.now() - echo.at < PRESS_ECHO_MS) return;
        // In the embedded overview the spotlight tracks selection while the camera stays fitted.
        if (props.compact && !user_moved) return;
        if (mode.value === 'office' && !send_camera(now)) awaited = now;
    }
);

/** Hold the clip planes to the stage as the camera stands now. */
function update_clip(): void {
    if (!camera) return;
    if (frames.take('stage')) {
        // Another thing can stand under a still pointer now.
        frames.step('pointer');
        const group = mode.value === 'repo' ? repo?.group : office?.group;
        stage.makeEmpty();
        if (group) stage.setFromObject(group);
        if (!stage.isEmpty()) stage.expandByScalar(STAGE_PAD);
    }
    const planes = stage.isEmpty()
        ? { near: OFFICE_CAMERA.near_min, far: OFFICE_CAMERA.far_max }
        : clip_planes(camera.position, camera.getWorldDirection(forward), stage, camera.aspect);
    if (scenery && mode.value === 'office') {
        planes.near = OFFICE_CAMERA.near_min;
        planes.far = Math.max(planes.far, OFFICE_CAMERA.far_max);
    }
    if (planes.near === camera.near && planes.far === camera.far) return;
    camera.near = planes.near;
    camera.far = planes.far;
    camera.updateProjectionMatrix();
}

function ray_at(event: { clientX: number; clientY: number }) {
    if (!renderer || !camera) return;
    camera.updateMatrixWorld();
    const rect = renderer.domElement.getBoundingClientRect();
    pointer.set(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
    raycaster.setFromCamera(pointer, camera);
    return rect;
}

function pick_pan(alt: boolean, hover = false): SurfacePan | null {
    const screen = closeup.value?.screen;
    const session = !screen && mode.value === 'office' ? (office?.pick(raycaster) ?? null) : null;
    if (hover && renderer) {
        office?.set_hovered(session);
        hovered.value = agent_for(session);
        renderer.domElement.style.cursor = session ? 'pointer' : '';
    }
    if (alt || session) return null;
    const root = solid_root();
    const half = mode.value === 'office' ? scenery_half : half_span();
    return root ? surface_pan(root, raycaster, !!screen, half, preview) : null;
}

function show_pan(pan: SurfacePan | null): void {
    preview = pan;
    const el = host.value;
    if (!el) return;
    if (!pan) {
        delete el.dataset.orbitPan;
        return;
    }
    el.dataset.orbitPan = drag?.active ? 'dragging' : 'ready';
    el.style.setProperty('--pan-x', 50 + 50 * pointer.x + '%');
    el.style.setProperty('--pan-y', 50 - 50 * pointer.y + '%');
}

/** Coalesce hover picks to a frame, drawn or not. Zoom or flight can change the face under a still mouse. */
function update_preview(): void {
    if (!frames.pending('pointer') || !camera || gesture.pressed()) return;
    frames.take('pointer');
    if (!inside || menu.value || keys.size || flight.moving) return show_pan(null);
    camera.updateMatrixWorld();
    raycaster.setFromCamera(pointer, camera);
    show_pan(pick_pan(alt_held, true));
}

function on_pointer_move(event: PointerEvent): void {
    inside = event.pointerType !== 'touch';
    const rect = inside && ray_at(event);
    alt_held = event.altKey;
    frames.step('pointer');
    // A drag too short to be a `change` yet has started the orbit's inertia all the same.
    if (gesture.pressed()) coasting = COAST_STEPS;
    const spread = pinch.move(event, window.innerWidth, window.innerHeight);
    if (spread) travel_by(spread.notches, { clientX: spread.x, clientY: spread.y });
    let scroll = gesture.move(event);
    if (drag?.id === event.pointerId && camera && controls && rect) {
        if (!gesture.dragging()) return;
        if (!drag.active) {
            drag.active = true;
            // A drag out of F reveals the surroundings from here. Escape still goes back.
            const saved = closeup.value;
            take_camera();
            if (saved) closeup.value = { ...saved, screen: null };
            sent_to = null;
            if (drag.pan) stop_flight();
            stop_coasting();
            ray_at(event);
        }
        if (drag.pan) {
            const delta = drag.pan.slide(raycaster.ray);
            if (delta) {
                camera.position.add(delta);
                controls.target.add(delta);
                frames.wake('labels');
            }
            show_pan(drag.pan);
        } else {
            const dx = event.clientX - drag.x;
            const dy = event.clientY - drag.y;
            free_look(camera.position, controls.target, dx, dy, pointer.x - dx / rect.width, pointer.y + dy / rect.height);
            controls.update();
            drag.x = event.clientX;
            drag.y = event.clientY;
        }
        return;
    }
    hold_pivot(event);
    // touch-action:none leaves pinches with OrbitControls. Forward a single-finger swipe
    // through scrollable ancestors, including normal chaining at the strip's edges.
    for (let parent = host.value?.parentElement; parent && scroll !== 0; parent = parent.parentElement) {
        if (!/^(auto|scroll)$/.test(getComputedStyle(parent).overflowY)) continue;
        const before = parent.scrollTop;
        parent.scrollTop += scroll;
        scroll -= parent.scrollTop - before;
    }
    // An open menu holds the ring on its robot: the pointer is on its way to the menu.
    if (inside && !gesture.pressed() && !menu.value) {
        if (mode.value === 'repo') hover_island(event);
        else tip.value = { x: event.clientX, y: event.clientY };
    }
}

/** The island under the ray takes the outline and the tip. Nothing here is a press: no pointer cursor. */
function hover_island(event: PointerEvent): void {
    const key = repo?.pick(raycaster) ?? null;
    repo?.set_hovered(key);
    hovered_key.value = key;
    tip.value = { x: event.clientX, y: event.clientY };
}

function on_pointer_down(event: PointerEvent): void {
    settings.value = false;
    // The side buttons are BACK and FORWARD (`on_mouse_up`), no press on the view.
    if (event.button > 2) return event.stopImmediatePropagation();
    renderer?.domElement.focus({ preventScroll: true });
    if (event.button === 2 && event.pointerType !== 'touch' && !event.ctrlKey && !event.metaKey && !event.shiftKey && !gesture.pressed()) {
        // Both gestures own the press before OrbitControls can start its screen-space pan.
        event.stopImmediatePropagation();
        ray_at(event);
        renderer?.domElement.setPointerCapture(event.pointerId);
        drag = {
            id: event.pointerId,
            pan: pick_pan(event.altKey),
            active: false,
            x: event.clientX,
            y: event.clientY,
        };
    }
    if (closeup.value?.screen && !drag) {
        show_pan(null);
        return leave_focus();
    }
    gesture.down(event);
    pinch.down(event);
    pivot_held = false;
    if (event.button === 1) hold_pivot(event);
    clear_hover();
    show_pan(drag?.pan ?? null);
}

function on_pointer_up(event: PointerEvent): void {
    if (drag?.id === event.pointerId) drag = null;
    inside = event.pointerType !== 'touch';
    const tap = gesture.up(event);
    pinch.up(event.pointerId);
    if (inside || tap) ray_at(event);
    if (inside) tip.value = { x: event.clientX, y: event.clientY };
    frames.step('pointer');
    show_pan(null);
    if (!tap || !office) return;
    if (closeup.value?.screen) return tap === 'menu' ? leave_focus() : undefined;
    // No menu and no selection in the repository: a tap only shows the tip, which a touch has no hover for.
    if (mode.value === 'repo') return tap === 'menu' ? focus_under_pointer(true) : hover_island(event);
    const session = office.pick(raycaster);
    if (tap === 'menu' && !session) focus_under_pointer(true);
    else if (tap === 'menu') open_menu(session, event);
    else select_session(session);
}

/** The menu is ours (`office-pointer.ts` decides it on release), never the browser's. */
function on_context_menu(event: Event): void {
    event.preventDefault();
}

function on_pointer_cancel(event?: PointerEvent): void {
    if (drag && (!event || drag.id === event.pointerId)) {
        const canvas = renderer?.domElement;
        if (canvas?.hasPointerCapture(drag.id)) canvas.releasePointerCapture(drag.id);
        drag = null;
    }
    gesture.cancel(event?.pointerId);
    pinch.up(event?.pointerId);
    on_pointer_leave();
}

function cancel_drag(): void {
    if (drag) on_pointer_cancel();
}

function on_pointer_leave(): void {
    inside = false;
    if (document.activeElement !== renderer?.domElement) stop_flight();
    clear_hover();
}

function clear_hover(): void {
    show_pan(null);
    if (renderer) renderer.domElement.style.cursor = '';
    if (!menu.value) office?.set_hovered(null);
    hovered.value = null;
    repo?.set_hovered(null);
    hovered_key.value = null;
}

function update_office(next: OfficeLayout | null): void {
    if (!office || !next) return;
    office.update(next, icons.value);
    update_resources();
    update_board();
    follow_camera();
    // A hovered agent's tooltip follows its live state.
    if (hovered.value) hovered.value = agent_for(hovered.value.session);
}
watch(layout, update_office);
watch(icons, () => {
    update_office(layout.value);
    frames.wake('stage');
});

const histories = inject(ACTIVITY_HISTORIES, new Map());
const lens = ref<Vision>('links');
const show_lens = computed(() => prefs.value.effects && mode.value === 'office' && !unavailable.value && !closeup.value?.screen);
const sample_time = ref(Date.now());
const thermal = computed(() => lens.value !== 'standard' && lens.value !== 'links');
const vision = computed(() => {
    if (!show_lens.value || !usable.value || !rack.value || !layout.value || lens.value === 'standard') return null;
    if (lens.value === 'links') return dependency_vision(layout.value, inspected_session.value);
    return thermal_vision(lens.value, rack.value, histories, sample_time.value);
});
// A rack update can change both selection and layout. Attach links only after the new desks exist.
watch(vision, (value) => office?.set_vision(value), { flush: 'post' });

function update_resources(): void {
    if (!office || !layout.value) return;
    const resources = rack.value?.resources;
    office.update_resources(
        layout.value,
        resources ? { ...resources, stale: resources.stale || stale.value || !rack.value?.reachable || !!rack.value?.frozen } : undefined
    );
}
watch(() => [rack.value?.resources, stale.value], update_resources);
function resize_stage(next: OfficeLayout): void {
    if (!office) return;
    const { width, depth, height } = office.stage_size(next);
    scenery_half = scenery?.resize(width, depth, height) ?? Math.max(width, depth) / 2;
    // Reframe on new hardware, never on a metric tick or after a manual camera move.
    const size = [floating.value ? next.geometry_key : next.width + 'x' + next.depth, width, depth, height].join('|');
    if (mode.value === 'office' && !user_moved && size !== framed_size) {
        framed_size = size;
        fit();
    }
}

/** The wall monitor and the device bench beside it. Its counts are the layout's; its accounts and
 *  machines are the rack's, greyed once the rack stops answering (`office-board.ts` `board_lines`). */
function update_board(): void {
    if (!office || !layout.value) return;
    const aged = stale.value || !rack.value?.reachable || !!rack.value?.frozen;
    office.update_board(
        layout.value,
        (props.compact || floating.value) && !wall.value ? [] : board_lines(layout.value, rack.value?.board, aged),
        floating.value && !wall.value ? [] : (rack.value?.board?.machines ?? []),
        aged
    );
    resize_stage(layout.value);
}
watch(() => [rack.value?.board, stale.value, rack.value?.reachable, rack.value?.frozen], update_board);

/** How many more steps the orbit's inertia is given after the last one that moved the camera: OrbitControls calls a step
 *  under a thousandth of a unit none, and there are several before the rest of a coast is too little to see. */
const COAST_STEPS = 60;
let coasting = 0;

/** Everything before the drawing. The camera advances on EVERY animation frame, whatever is drawn: OrbitControls' damping
 *  decays per `update`, so stepping it only on drawn frames would make a `light` orbit coast twice as long as a `sharp` one.
 *  The update is arithmetic; the drawing is what costs. */
function step(now: number): number {
    step_move(now);
    step_flight(now);
    if (coasting > 0) coasting--;
    if (!closeup.value?.screen && controls && camera) {
        controls.update();
        if (camera.position.y < OFFICE_CAMERA.floor_clearance) {
            controls.target.y += OFFICE_CAMERA.floor_clearance - camera.position.y;
            camera.position.y = OFFICE_CAMERA.floor_clearance;
        }
    }
    update_preview();
    if (move || keys.size || flight.moving || coasting > 0) return 0;
    return sample_activity();
}

/** Activity cools with the clock, not with the rack. Answers how long until its next reading. */
const SAMPLE_MS = 1000;
function sample_activity(): number {
    if (!show_lens.value || lens.value !== 'activity') return Infinity;
    if (Date.now() - sample_time.value >= SAMPLE_MS) sample_time.value = Date.now();
    return SAMPLE_MS - (Date.now() - sample_time.value);
}

/** Whatever this reads wakes the view when it changes: owned by office-frames.ts — see the note there. */
function draw(now: number): SceneMotion {
    if (!renderer || !camera || !scene) return STILL;
    const quiet = props.quiet || (floating.value && motion.value === 'still');
    let moves: SceneMotion | undefined;
    if (mode.value === 'repo') moves = repo?.tick(now, quiet);
    else {
        moves = office?.tick(now, props.compact, quiet, motion.value === 'lively');
        const screen = closeup.value?.screen;
        if (screen) frame_screen(screen);
    }
    update_clip();
    const screen = closeup.value?.screen;
    const placing = mode.value === 'office' && !screen && update_labels(now);
    if (scenery) scenery.group.visible = mode.value === 'office';
    renderer.render(screen ?? scene, camera);
    // A screen alone hides everything that moves, and the camera keeps pace with the desk it stands on.
    if (screen) return STILL;
    return { settling: placing || moves?.settling === true, next_ms: moves?.next_ms ?? Infinity };
}
const stop_motion_watch = on_motion_change(() => frames.wake());
// A new quality is a new buffer size, and it lands on the next frame with no remount.
watch(quality, () => resize_buffer?.());

function update_running(): void {
    if (visible && !document.hidden) {
        frames.start(performance.now());
    } else {
        frames.stop();
        stop_flight();
        if (document.hidden || drag) on_pointer_cancel();
        else on_pointer_leave();
        close_menu();
    }
}

onMounted(() => {
    const el = host.value;
    if (!el) return;
    try {
        renderer = new WebGLRenderer({ antialias: true });
    } catch {
        unavailable.value = true;
        return;
    }
    const gl = renderer.getContext();
    const max_dimension = Math.min(gl.getParameter(gl.MAX_RENDERBUFFER_SIZE), ...gl.getParameter(gl.MAX_VIEWPORT_DIMS));
    el.appendChild(renderer.domElement);
    camera = new PerspectiveCamera(OFFICE_CAMERA.fov_deg, 1, OFFICE_CAMERA.near_min, OFFICE_CAMERA.far_max);
    scene = new Scene();
    change_scenery();
    office = office_scene();
    scene.add(office.group);
    controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    // The wheel and the pinch are ours (`travel_by`), and a middle drag pans.
    controls.enableZoom = false;
    controls.mouseButtons.MIDDLE = MOUSE.PAN;
    // OrbitControls keeps touch-action:none, so a pinch reaches us. The pointer classifier
    // handles embedded one-finger scrolling; the standalone view keeps one-finger orbit.
    if (props.embedded) controls.touches.ONE = null;
    controls.maxPolarAngle = Math.PI - 0.05;
    controls.minDistance = 0.4;
    controls.maxDistance = OFFICE_WHEEL.pivot_max;
    controls.addEventListener('change', () => {
        coasting = COAST_STEPS;
        frames.wake('labels', 'pointer');
    });
    controls.addEventListener('start', take_camera);

    const size = (): void => {
        if (!renderer || !camera) return;
        const width = Math.max(1, el.clientWidth);
        const height = Math.max(1, el.clientHeight);
        renderer.setDrawingBufferSize(
            width,
            height,
            office_pixel_ratio(width, height, window.devicePixelRatio, max_dimension, quality.value)
        );
        renderer.domElement.style.width = '100%';
        renderer.domElement.style.height = '100%';
        frames.wake('labels', 'pointer');
        camera.aspect = width / height;
        camera.updateProjectionMatrix();
        if (!user_moved) fit();
    };
    update_office(layout.value);
    office.set_vision(vision.value);
    size();
    resize_buffer = size;
    resize = new ResizeObserver(size);
    resize.observe(el);
    // Moving between displays or changing browser zoom can change DPR without resizing the host.
    const density_changed = (): void => {
        size();
        density?.removeEventListener('change', density_changed);
        density = matchMedia(`(resolution: ${window.devicePixelRatio}dppx)`);
        density.addEventListener('change', density_changed);
    };
    density_changed();
    stop_density_watch = () => density?.removeEventListener('change', density_changed);

    const canvas = renderer.domElement;
    const { signal } = listeners;
    canvas.tabIndex = 0;
    canvas.setAttribute(
        'aria-label',
        '3D camera. Right drag to pan nearby surfaces or look around. W to fly toward the cursor, S to back away, A and D to move sideways, Space to rise, Shift to descend, F to focus, right-click an agent for actions, Escape to return.'
    );
    canvas.addEventListener('pointerdown', on_pointer_down, { signal, capture: true });
    canvas.addEventListener('pointermove', on_pointer_move, { signal });
    canvas.addEventListener('pointerup', on_pointer_up, { signal });
    canvas.addEventListener('pointerleave', on_pointer_leave, { signal });
    canvas.addEventListener('pointercancel', on_pointer_cancel, { signal });
    canvas.addEventListener(
        'lostpointercapture',
        (event) => {
            if (event.pointerId === drag?.id) on_pointer_cancel(event);
        },
        { signal }
    );
    // The context comes back empty, and three.js draws nothing by itself.
    canvas.addEventListener('webglcontextrestored', () => frames.wake(), { signal });
    window.addEventListener('blur', () => on_pointer_cancel(), { signal });
    canvas.addEventListener('mousedown', on_mouse_down, { signal });
    document.addEventListener('mouseup', on_mouse_up, { signal });
    canvas.addEventListener('contextmenu', on_context_menu, { signal });
    // Capture: ahead of OrbitControls.
    canvas.addEventListener('wheel', on_wheel, { signal, passive: false, capture: true });
    canvas.addEventListener('blur', stop_flight, { signal });
    document.addEventListener('keydown', on_key_down, { signal });
    document.addEventListener('keyup', on_key_up, { signal });
    window.addEventListener('blur', stop_flight, { signal });
    document.addEventListener('pointerdown', on_document_press, { signal, capture: true });
    window.addEventListener('blur', close_menu, { signal });
    window.addEventListener('resize', close_menu, { signal });

    visibility = new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        update_running();
    });
    visibility.observe(el);
    document.addEventListener('visibilitychange', update_running, { signal });
});

onBeforeUnmount(() => {
    // Only a view this office opened: closing on every unmount would shut another office's.
    if (mode.value === 'repo' || close_pending) send_repo({ verb: 'close' });
    frames.stop();
    stop_motion_watch();
    resize_buffer = null;
    resize?.disconnect();
    stop_density_watch?.();
    visibility?.disconnect();
    cancel_drag();
    listeners.abort();
    controls?.dispose();
    scenery?.dispose();
    office?.dispose();
    repo?.dispose();
    repo = null;
    renderer?.dispose();
    renderer?.domElement.remove();
});

function state_color(agent: OfficeAgent): string {
    return display_state_color_css(agent.state);
}
</script>

<template>
    <div class="office" :class="{ 'office--embedded': embedded }" aria-label="3D agent office">
        <div ref="host" class="office__stage" />

        <div v-if="mode === 'office' && !unavailable && !closeup?.screen" class="office__vision">
            <button
                type="button"
                class="fui-control office__lens"
                aria-label="Scene settings"
                :aria-expanded="settings"
                @click="settings = !settings"
            >
                Scene {{ settings ? '▴' : '▾' }}
            </button>
            <div v-if="settings" class="fui-panel office__options" @keydown.esc="settings = false">
                <label
                    >Scene<select v-model="background" class="office__lens" aria-label="Scene layout">
                        <option value="tide">Low Tide</option>
                        <option value="tiles">White Tiles</option>
                        <option value="desks">Classic desks</option>
                    </select></label
                >
                <template v-if="floating">
                    <label
                        >Motion<select v-model="motion" class="office__lens" aria-label="Agent motion">
                            <option value="quiet">Quiet</option>
                            <option value="lively">Lively</option>
                            <option value="still">Still</option>
                        </select></label
                    >
                    <button v-if="!compact" type="button" :aria-pressed="wall" class="fui-control office__lens" @click="toggle_wall">
                        {{ wall ? 'Hide' : 'Show' }} stats and laptops
                    </button>
                </template>
            </div>
            <template v-if="show_lens && layout?.agents">
                <select
                    v-model="lens"
                    aria-label="Office vision"
                    class="fui-control office__lens"
                    title="Dependency Vision follows the hovered or selected team. Thermal Vision shades agents by the chosen metric."
                >
                    <option value="standard">Standard</option>
                    <option value="links">Team links</option>
                    <optgroup label="Thermal Vision">
                        <option value="activity">Activity</option>
                        <option value="context">Context</option>
                        <option value="cpu">CPU</option>
                    </optgroup>
                </select>
                <div v-if="thermal && vision" class="office__legend">
                    <span>0</span><span class="office__scale"></span>{{ lens === 'activity' ? `${HOT_ACTIVITY}+ / min` : '100%' }}
                    <span class="office__stripe"></span>Needs you
                </div>
                <div v-else-if="vision?.links.length" class="office__legend">
                    <span class="office__out">→ Worker</span><span class="office__back">← Done / waiting</span>
                </div>
            </template>
        </div>
        <!-- OFFICE | REPO sits one slot left of FIT. What it says and when it is dead: owned by repo-mode.ts — see the note there. -->
        <div v-if="!unavailable && !closeup?.screen" class="office__tools">
            <div class="office__help">
                <button ref="help" type="button" class="fui-control office__fit" aria-label="Camera controls" :aria-describedby="help_id">
                    ?
                </button>
                <div :id="help_id" role="tooltip" class="fui-panel office__keys">
                    <b>W</b> Fly to the cursor <b>S A D</b> Back / sideways <b>Space / Shift</b> Up / down <b>F</b>
                    {{ mode === 'office' ? (floating ? 'Focus agent' : 'Focus screen or desk') : 'Focus island' }} <b>Right-click</b>
                    {{ mode === 'office' ? (floating ? 'Agent actions' : 'Actions or focus screen') : 'Focus island' }}
                    <b>F / Esc</b> Return <b>Drag</b> Orbit <b>Right drag</b> Pan nearby surfaces or look around <b>Middle drag</b> Pan
                    <b>Wheel / Pinch</b> Zoom to the cursor <b>Mouse back / forward</b> Previous / next view
                </div>
            </div>
            <button
                v-if="switch_button"
                class="fui-switch office__switch"
                type="button"
                role="switch"
                aria-label="Office or repository view"
                :aria-checked="switch_button.checked"
                :title="switch_button.title"
                :aria-disabled="switch_button.dead"
                :style="{ '--fui-edge': switch_button.edge }"
                @click="on_switch"
            >
                <template v-for="(word, index) in switch_button.words" :key="word.mode">
                    <span v-if="index" class="fui-switch__bar" aria-hidden="true">|</span>
                    <span
                        :class="['fui-switch__word', { 'fui-switch__word--on': word.on }]"
                        :style="{ '--fui-word': MODE_HUE[word.mode] }"
                        >{{ word.label }}</span
                    >
                </template>
            </button>
            <div v-if="views.back || views.forward" class="office__views" role="group" aria-label="Camera history">
                <button
                    v-for="way in ['back', 'forward'] as const"
                    :key="way"
                    type="button"
                    class="fui-control office__fit"
                    :disabled="!views[way]"
                    :aria-label="way === 'back' ? 'Previous view' : 'Next view'"
                    :title="way === 'back' ? 'Previous view · mouse back button' : 'Next view · mouse forward button'"
                    @click="visit(way)"
                >
                    {{ way === 'back' ? '←' : '→' }}
                </button>
            </div>
            <button
                v-if="mode === 'repo' ? repo_layout : layout?.rooms.length"
                class="fui-control office__fit"
                type="button"
                :title="`Frame the whole ${mode === 'repo' ? 'repository' : 'office'} · wheel or pinch to zoom`"
                @click="on_fit"
            >
                <svg
                    aria-hidden="true"
                    width="15"
                    height="15"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.8"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                >
                    <path d="M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5" />
                </svg>
                FIT
            </button>
        </div>

        <section v-if="unavailable" class="fui-panel office__notice" role="status">3D unavailable · WebGL could not start</section>
        <section v-else-if="notice" class="fui-panel office__notice" role="status">
            <p class="fui-techtext office__notice-head">{{ notice.head }}</p>
            <p class="office__notice-body">{{ notice.body }}</p>
        </section>
        <section v-else-if="mode === 'office' && (!rack || layout?.rooms.length === 0)" class="fui-panel office__notice">
            <p class="fui-techtext office__notice-head">{{ rack ? 'NO AGENTS RUNNING' : 'WAITING FOR THE RACK' }}</p>
            <p class="office__notice-body">
                {{ rack ? 'Start one from the rack’s LAUNCH row.' : 'Keep a rack page open. It feeds this window.' }}
            </p>
        </section>

        <div class="office__dock">
            <span
                v-if="stale || (rack && !rack.reachable)"
                :class="['fui-tag', 'fui-tag--warn', 'office__stale', { 'office__stale--top': mode === 'repo' }]"
                >{{ stale ? 'STALE' : 'BRIDGE' }}</span
            >
            <aside v-if="!embedded && !closeup && inspected_agent" class="fui-panel office__map" aria-label="Selected agent activity">
                <button
                    class="fui-btn office__map-close"
                    type="button"
                    aria-label="Close activity map"
                    @click="dismissed_map = inspected_session"
                >
                    ×
                </button>
                <AgentActivityMap :agent="inspected_agent" :stale="stale || !rack?.reachable || rack?.frozen" />
            </aside>
        </div>

        <!-- The right-click menu. Entries and words: owned by office-menu.ts — see the note there. -->
        <div
            v-if="menu && menu_agent"
            ref="menu_el"
            class="fui-panel office__menu"
            role="menu"
            :aria-label="`Actions for ${menu_agent.label}`"
            :style="{ left: `${menu.x}px`, top: `${menu.y}px` }"
            @keydown="on_menu_key"
            @contextmenu.prevent
        >
            <span class="office__menu-name">{{ menu_agent.label }}</span>
            <span class="office__menu-state" :style="{ color: state_color(menu_agent) }">
                ● {{ state_label(menu_agent.state)
                }}<template v-if="menu_agent.island">
                    ·
                    <span :style="{ color: island_status(menu_agent.island).color }">{{
                        island_status(menu_agent.island).label
                    }}</span></template
                >
            </span>
            <button
                v-for="item in menu_items"
                :key="item.id"
                type="button"
                role="menuitem"
                :class="[
                    'office__menu-item',
                    {
                        'office__menu-item--danger': item.tone === 'danger' || item.tone === 'error',
                        'office__menu-item--open': item.tone === 'open',
                        'office__menu-item--armed': item.armed,
                    },
                ]"
                :aria-haspopup="item.id === 'inspect' ? 'dialog' : undefined"
                :disabled="item.press === 'none'"
                @click="press_menu_item(item)"
            >
                <span class="office__menu-label">{{ item.label }}</span>
                <span class="office__menu-detail">{{ item.detail }}</span>
            </button>
            <span v-if="!usable" class="office__menu-hint">{{ RACK_DEAD }}</span>
        </div>

        <div v-if="mode === 'repo' && !unavailable" class="office__repo-bar">
            <RepoVerbBar :view="repo_view" :usable="usable" @repo="(value: string) => emit('repo', value)" />
        </div>

        <div
            v-if="mode === 'repo' && hovered_tip"
            class="fui-panel office__tip"
            :style="{ left: `${tip.x + 14}px`, top: `${tip.y + 14}px` }"
            role="tooltip"
        >
            <span class="office__tip-name">{{ hovered_tip.branch }}</span>
            <span class="office__tip-state" :style="{ color: hovered_tip.tone }">● {{ hovered_tip.band }}</span>
            <span class="office__tip-detail">{{ hovered_tip.verdict }}</span>
        </div>

        <div
            v-if="hovered && !menu"
            class="fui-panel office__tip"
            :style="{ left: `${tip.x + 14}px`, top: `${tip.y + 14}px` }"
            role="tooltip"
        >
            <span class="office__tip-name">{{ hovered.label }}</span>
            <span class="office__tip-state" :style="{ color: state_color(hovered) }">
                ● {{ state_label(hovered.state) }}<template v-if="hovered.screen"> · {{ hovered.screen }}</template>
            </span>
            <span v-if="vision?.readings.has(hovered.session)" class="office__tip-detail">{{ vision.readings.get(hovered.session) }}</span>
            <span v-if="hovered.tool && hovered.pose !== 'idle'" class="office__tip-detail">
                {{ hovered.tool }}<template v-if="hovered.detail"> · {{ hovered.detail }}</template>
            </span>
            <span v-if="hovered.decisions" class="office__tip-ask">
                {{ hovered.decisions === 1 ? '1 decision waits' : `${hovered.decisions} decisions wait` }} on you · open it to answer
            </span>
            <template v-if="hovered.island">
                <IslandMark :island="hovered.island" />
                <span :style="{ color: island_status(hovered.island).color }">{{ island_status(hovered.island).label }}</span>
            </template>
            <span class="office__tip-hint">
                {{
                    !usable
                        ? RACK_DEAD
                        : `${sent === hovered.session ? 'in the rack’s pane' : 'click: open in the rack'} · F: focus · right-click: actions`
                }}
            </span>
        </div>
        <div v-if="compact && counts && mode === 'office' && !unavailable && !closeup?.screen" class="office__summary">
            <button
                type="button"
                :aria-pressed="isolate"
                :disabled="!current_room && !isolate"
                @click="change_room"
                :title="isolate ? 'Show all rooms' : 'Isolate selected room'"
            >
                {{ isolate ? 'Show all rooms' : 'Isolate room' }}
            </button>
            <button
                type="button"
                :aria-pressed="wall"
                :title="floating ? 'Show or hide stats and laptops' : 'Show or hide the wall monitor'"
                @click="toggle_wall"
            >
                <span>{{ counts.working }} working</span> <span>{{ counts.idle }} idle</span> <span>{{ counts.waiting }} waiting</span>
            </button>
        </div>
        <div
            v-if="mode === 'office' && current_agent && !unavailable && !closeup?.screen"
            class="office__current"
            role="status"
            aria-label="Current session"
        >
            <button
                class="office__title"
                type="button"
                :title="compact ? 'Focus terminal' : floating ? 'Focus agent' : 'Focus desk'"
                @click="compact ? emit('focus') : send_camera(current_agent.session)"
            >
                <span aria-hidden="true">▶</span>
                <strong :title="current_agent.label">{{ current_agent.label }}</strong>
            </button>
            <button
                type="button"
                v-if="current_directory"
                class="office__directory"
                :aria-pressed="isolate"
                @click="change_room"
                :title="current_directory.path"
            >
                <img v-if="current_directory.icon" :src="current_directory.icon.src" :alt="current_directory.name" width="26" height="26" />
                <template v-else>
                    <svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="currentColor">
                        <path :d="mdiFolder" />
                    </svg>
                    <bdi>{{ current_directory.name }}</bdi>
                </template>
            </button>
            <span v-if="current_agent.island" class="office__worktree">{{ island_status(current_agent.island).label }}</span>
        </div>
    </div>
</template>

<style scoped>
.office {
    position: relative;
    display: grid;
    grid-template: minmax(0, 1fr) auto auto / minmax(0, 1fr);
    container-type: size;
    height: 100%;
    background: #0b0f0e;
    color: var(--color-text-primary, #e4edf2);
    overflow: hidden;
}
/* An absolutely positioned stage with an auto end line reaches the grid's bottom
   padding edge, covering the summary and current session. Stop at the first row. */
.office__stage,
.office__dock {
    grid-area: 1 / 1 / 2 / 2;
}
.office__stage {
    position: absolute;
    inset: 0;
}
.office__stage[data-orbit-pan='ready'] :deep(canvas) {
    cursor:
        url('./pan-cursor.svg?no-inline') 2 2,
        grab;
}
.office__stage[data-orbit-pan='dragging'] :deep(canvas) {
    cursor: grabbing;
}
.office__stage[data-orbit-pan]::after {
    content: '';
    position: absolute;
    left: var(--pan-x);
    top: var(--pan-y);
    transform: translate(-50%, -50%);
    width: 162px;
    height: 162px;
    pointer-events: none;
    background: url('./pan-dots.svg?no-inline');
    opacity: 0.78;
}
.office__stage[data-orbit-pan='dragging']::after {
    opacity: 1;
}
.office__stage :deep(canvas:focus-visible) {
    outline: 1px solid var(--color-text-primary, #e4edf2);
    outline-offset: -1px;
}
.office__keys {
    position: absolute;
    display: none;
    top: 100%;
    right: 0;
    grid-template-columns: max-content 1fr;
    gap: 6px 14px;
    width: max-content;
    max-width: calc(100cqw - 20px);
    box-sizing: border-box;
    font:
        0.78rem/1.3 system-ui,
        sans-serif;
    padding: 12px;
}
.office__keys b {
    color: #8cd9b0;
    font-family: monospace;
}
.office__help:hover .office__keys,
.office__help:focus-within .office__keys {
    display: grid;
}
/* Where the Scene button and the lens under it are, in a pane that stacks them: the column is placed by these, and the dock
   keeps the same room free above the map. Each on its own had the lens drawn over STALE once the button was added. */
.office__vision,
.office__dock {
    --vision-top: 8px;
    --vision-gap: 3px;
    --control-height: 32px;
}
@container (max-width: 412px) {
    .office__vision,
    .office__dock {
        --vision-top: 48px;
    }
}
@container (max-width: 345px) {
    .office__vision,
    .office__dock {
        --vision-top: 56px;
    }
}
@media (pointer: coarse) {
    .office__vision,
    .office__dock {
        --control-height: 44px;
    }
}
.office__vision {
    position: absolute;
    top: var(--vision-top);
    left: 8px;
    z-index: 2;
}
.office__options {
    position: absolute;
    top: calc(100% + 4px);
    left: 0;
    display: grid;
    gap: 8px;
    padding: 10px;
    background: #101918f7;
    min-width: 218px;
    max-height: max(75px, calc(100cqh - 112px));
    overflow: auto;
    font: 600 13px system-ui;
}
.office__options label {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
}
.office__options select,
.office__options input {
    width: 118px;
}
.office__vision > button {
    margin-right: 4px;
}
@container (max-width: 560px) {
    .office__vision {
        display: grid;
        gap: var(--vision-gap);
        justify-items: start;
    }
    .office__vision > select {
        max-width: 102px;
    }
    .office__options {
        top: 36px;
        z-index: 3;
    }
}
.office__lens {
    min-height: 32px;
    background: #101918;
    color: #a1e8d1;
    font: 600 12px monospace;
}
.office__legend {
    display: flex;
    align-items: center;
    gap: 6px;
    width: fit-content;
    margin-top: 4px;
    padding: 5px 7px;
    background: #0b0f0ee8;
    font: 11px monospace;
    pointer-events: none;
}
.office__scale {
    width: 54px;
    height: 7px;
    background: linear-gradient(90deg, #257aff, #ffc340 55%, #ffffec);
}
.office__stripe {
    width: 12px;
    height: 10px;
    background: repeating-linear-gradient(135deg, #ff4a54 0 3px, #920516 3px 6px);
}
.office__out {
    color: #70f9cb;
}
.office__back {
    color: #ffbf57;
}
.office__summary {
    grid-row: 2;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 4px;
    background: #141c24;
    padding: 4px 6px;
    min-width: 0;
}
.office__summary button,
.office__current button {
    background: none;
    border: 0;
    cursor: pointer;
    color: inherit;
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    border-radius: 5px;
    padding: 4px;
    font: inherit;
}
.office__summary button {
    font: 600 12px system-ui;
    color: #c3d0df;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.office__summary button:last-child {
    flex: none;
}
.office__summary button[aria-pressed='true'],
.office__summary button:hover {
    background: #254039;
    color: var(--color-accent-green);
}
.office__summary span:first-child {
    color: #87baff;
}
.office__summary span:last-child {
    color: #ffbe68;
}
@container (max-width:338px) {
    .office__summary span:nth-child(2) {
        display: none;
    }
}
.office__current button:hover,
.office__current button[aria-pressed='true'] {
    background: #0b382820;
}
.office__summary + .office__current {
    grid-row: 3;
}
.office__current {
    grid-row: 2;
    display: flex;
    justify-content: center;
    align-items: center;
    gap: 10px;
    padding: 8px 14px;
    background: var(--color-accent-green);
    color: var(--fui-control-fill);
    font:
        16px system-ui,
        sans-serif;
}
.office__current strong {
    font-size: clamp(18px, 3cqw, 26px);
    line-height: 1.2;
}
.office__current .office__directory {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    max-width: 42%;
    padding-left: 10px;
    border-left: 1px solid #09141955;
    color: #14483e;
    font: 600 clamp(14px, 2cqw, 17px) var(--fui-mono);
}
.office__worktree {
    flex: none;
    white-space: nowrap;
    font-size: 12px;
    font-weight: 700;
    background: #14483e18;
    border-radius: 4px;
    padding: 3px 6px;
}
@container (max-width: 480px) {
    .office__current:has(.office__worktree) {
        flex-wrap: wrap;
        row-gap: 1px;
    }
    .office__current:has(.office__worktree) .office__title {
        flex-basis: 100%;
        justify-content: center;
    }
}
.office__directory svg {
    flex: none;
}
.office__current strong,
.office__directory bdi {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
/* The two arrows come and go. A narrow pane has no room for them beside the lens, so they hang below. */
@container (max-width: 520px) {
    .office__views {
        position: absolute;
        top: calc(100% + 6px);
        right: 0;
    }
}
@container (max-width: 390px) {
    .office__lens {
        width: 99px;
        padding: 0 3px;
    }
    .office__legend {
        display: grid;
        grid-template-columns: auto auto;
        font-size: 10px;
    }
    .office__scale,
    .office__out,
    .office__back {
        grid-column: 1 / -1;
    }
    .office__scale {
        grid-row: 1;
        width: 100%;
    }
}
.office__tools {
    position: absolute;
    z-index: 3;
    top: 8px;
    right: 8px;
    display: flex;
    gap: 6px;
}
.office__views {
    display: flex;
    gap: 2px;
}
.office__fit,
.office__switch {
    min-height: 32px;
}
/* The bottom edge has one owner: the tag at its left, the map at its right, and the tag above the map where the row is too
   narrow for both. Not positioned, so the repository's tag can leave it. */
.office__dock {
    z-index: 1;
    display: flex;
    align-items: flex-end;
    gap: 6px;
    min-height: 0;
    padding: 0 10px 10px 8px;
    pointer-events: none;
}
/* The controls' room at the top. The tag alone needs none, and a short embedded pane has none to give. */
.office__dock:has(.office__map) {
    padding-top: 60px;
}
.office__stale {
    flex: none;
}
/* The verb bar holds the bottom edge in the repository. */
.office__stale--top {
    position: absolute;
    top: 8px;
    left: 8px;
}
@container (max-width: 480px) {
    .office__dock {
        flex-direction: column;
        justify-content: flex-end;
    }
    /* The map is as wide as the pane here, or nearly: it and the tag above it start under the lens. */
    .office__dock:has(.office__map) {
        padding-top: calc(var(--vision-top) + 2 * var(--control-height) + var(--vision-gap) + 6px);
    }
    .office__stale {
        align-self: flex-start;
    }
}
@media (pointer: coarse) {
    .office__fit,
    .office__lens,
    .office__switch {
        min-height: 44px;
        min-width: 44px;
    }
}
.office__repo-bar {
    position: absolute;
    z-index: 4;
    left: 0;
    right: 0;
    bottom: 10px;
    display: flex;
    justify-content: center;
    pointer-events: none;
}
.office__notice {
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    max-width: min(420px, calc(100% - 40px));
    padding: 14px 18px;
    text-align: center;
}
.office__notice-head {
    margin: 0 0 6px;
    font-size: 0.78rem;
    letter-spacing: 0.12em;
}
.office__notice-body {
    margin: 0;
    font-size: 0.82rem;
    opacity: 0.8;
}
.office__map {
    box-sizing: border-box;
    width: min(390px, 100%);
    min-height: 0;
    max-height: 100%;
    margin-left: auto;
    display: flex;
    flex-direction: column;
    pointer-events: auto;
}
.office__map > .activity-map {
    max-height: min(480px, calc(100dvh - 110px));
}
.office__map-close {
    align-self: flex-end;
    min-width: 28px;
    min-height: 28px;
}
@media (pointer: coarse) {
    .office__map-close {
        min-width: 44px;
        min-height: 44px;
    }
}
.office__tip {
    position: fixed;
    z-index: 5;
    display: grid;
    gap: 2px;
    padding: 6px 10px;
    max-width: 360px;
    pointer-events: none;
    font-size: 0.8rem;
}
.office__tip-name {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.office__tip-detail {
    opacity: 0.75;
    overflow-wrap: anywhere;
}
/* The DECISIONS card's amber (`LeadDecisionsCard.vue`): the one line here that asks for something. */
.office__tip-ask {
    color: #f8c146;
}
.office__tip-hint {
    font-size: 0.72rem;
    opacity: 0.55;
}
.office__menu {
    position: fixed;
    z-index: 6;
    display: grid;
    gap: 2px;
    padding: 8px;
    width: min(320px, calc(100vw - 8px));
    font-size: 0.8rem;
}
.office__menu-name {
    padding: 0 6px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.office__menu-state {
    padding: 0 6px 6px;
    font-size: 0.72rem;
}
.office__menu-item {
    display: grid;
    gap: 1px;
    min-height: 36px;
    padding: 5px 6px;
    border: 1px solid transparent;
    border-radius: 3px;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.office__menu-item:hover:not(:disabled),
.office__menu-item:focus-visible {
    background: rgba(121, 192, 255, 0.16);
    outline: none;
}
.office__menu-item:focus-visible {
    border-color: rgba(121, 192, 255, 0.55);
}
.office__menu-item:disabled {
    opacity: 0.5;
    cursor: default;
}
.office__menu-label {
    font-weight: 600;
    letter-spacing: 0.06em;
    color: #8cd9b0;
}
.office__menu-detail {
    font-size: 0.72rem;
    opacity: 0.7;
    overflow-wrap: anywhere;
}
.office__menu-item--open .office__menu-label {
    color: #42ffa8;
}
.office__menu-item--danger .office__menu-label {
    color: #ff7b72;
}
.office__menu-item--danger:hover:not(:disabled),
.office__menu-item--danger:focus-visible {
    background: rgba(255, 123, 114, 0.16);
}
/* Armed is the rack row's amber (`AgentRackComponent.vue` `.row__btn--armed`), and it outranks every tone. */
.office__menu-item.office__menu-item--armed,
.office__menu-item.office__menu-item--armed:hover:not(:disabled),
.office__menu-item.office__menu-item--armed:focus-visible {
    border-color: rgba(248, 193, 70, 0.55);
    background: rgba(248, 193, 70, 0.14);
}
.office__menu-item--armed .office__menu-label {
    color: #f8c146;
}
.office__menu-hint {
    padding: 4px 6px 0;
    font-size: 0.72rem;
    opacity: 0.55;
}
@media (pointer: coarse) {
    .office__menu-item {
        min-height: 44px;
    }
}
</style>
