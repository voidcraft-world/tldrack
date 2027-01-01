/**
 * The agent OFFICE in three.js: a `Group` you add to any scene, fed an
 * `OfficeLayout` (`agent-office-logic.ts` owns where everything goes and why).
 *
 * PORTABLE ON PURPOSE. Every surface is `MeshBasicMaterial` with the shading
 * BAKED into vertex colours (top face bright, sides darker), so the office
 * reads as solid boxes in a scene with no lights at all, and a host that adds
 * the group to its own scene needs no light that would relight its other
 * surfaces. The office window (`src/agent-office/`) mounts this same group.
 *
 * HUE MEANS STATE. A hue is spent only where it says something: the robots,
 * desks and floors are neutral graphite; the state hue is on the head lamp, the
 * screen, the nameplate's dot and activity sections within each room; the session's identity hue is on the
 * nameplate's name only; chrome (room outlines, labels, the selection outline) is the
 * one mint.
 *
 * Status screens and props are owned by floating-bot.ts.
 * CLASSIC DESK MOTION in held steps (`OFFICE_MOTION`). The lamp of an
 * agent blocked at its prompt pulses (the alarm). Every agent that wants you, that
 * one and a lead with decisions waiting alike, hops behind its chair
 * with one hand up, waving: a standing robot is easy to miss across a full floor,
 * a hopping one is not. A lead's lamp keeps its own state's hue and holds steady:
 * the lamp is the state, the hop is the ask. A WORKING agent types: its arms step between two held
 * angles. A worktree island rides its pool (`office-island.ts`). Nothing else
 * moves; desk placement is owned by `agent-office-logic.ts` — see the note there. The hop, the
 * wave and the water hold still under reduced motion (`should_animate`); the
 * raised hand and the pool stay, because they are the state, not the motion.
 */
import {
    BoxGeometry,
    RingGeometry,
    DoubleSide,
    BufferAttribute,
    Color,
    Group,
    LineBasicMaterial,
    LineLoop,
    Line,
    BufferGeometry,
    Float32BufferAttribute,
    Mesh,
    MeshBasicMaterial,
    PlaneGeometry,
    Sprite,
    Vector3,
    Vector2,
    type PerspectiveCamera,
    type Material,
    type Object3D,
    type Raycaster,
} from 'three';
import { BotParts, floating_bot, island_floor } from './floating-bot.ts';
import { activity_gesture, drifts, FACE_HEIGHT, type Gesture } from './floating-agents.ts';
import { STILL, next_step, type SceneMotion } from './scene-motion.ts';
import { SERVICE_SESSION_EMOJI } from './service-sessions.ts';
import { OfficeLinks } from './office-links.ts';
import { SHADE, type OfficeVision } from './office-vision.ts';
import { office_outline, selection_floor } from './office-outline.ts';
import { surface_hit } from '../../agent-office/office-surface.ts';
import { place_office_labels, type LabelAnchor, type LabelRect, type LabelPlacement } from '../../agent-office/office-labels.ts';
import { display_state_color, state_pulse_period_ms } from '../../config/terminal-status-flags.ts';
import { should_animate } from '../../config/fui-motion-flags.ts';
import { session_label_color } from './agent-zone-logic.ts';
import {
    board_texture,
    office_texture,
    OFFICE_CHROME,
    dispose_sprite,
    nameplate_sprite,
    text_texture,
    type LabelLine,
} from './office-text.ts';
import { resource_readout, type OfficeResources } from './office-resources.ts';
import { OfficeIsland, OFFICE_ISLAND_LIFT, OFFICE_WATER_LEVEL, WATER_WRAP_S, float_phase, island_float } from './office-island.ts';
import { island_ground, island_status } from './island-status.ts';
import {
    OFFICE_GEOMETRY,
    waiting_words,
    type OfficeBandKey,
    type OfficeDesk,
    type OfficeLayout,
    type OfficeRoom,
} from './agent-office-logic.ts';
import type { BoardLine, OfficeMachine } from './office-board.ts';
import { bench_size } from './office-devices.ts';
import { OfficeDeviceBench } from './office-device-bench.ts';

/** The office's motion, in one place. */
export const OFFICE_MOTION = {
    /** Working agents type. False holds every arm still. */
    typing: true,
    /** One typing step; two steps make a keystroke. */
    typing_step_ms: 180,
    /** An agent that wants you hops and waves. False leaves it standing, hand up. */
    hop: true,
    /** Hops per alarm period, each this long in the air and this high (office units).
     *  The height keeps the lamp under the nameplate at the top of a hop. */
    hops: 2,
    hop_air_ms: 400,
    hop_height: 0.2,
    face_hop_height: 0.46,
    /** One held frame of a hop. */
    hop_step_ms: 50,
    /** One held position of the raised hand. */
    wave_step_ms: 200,
    /** Islands ride their pools and the water runs. False holds both still. */
    floating: true,
    /** One held frame of the water and the swell. */
    float_step_ms: 90,
} as const;

/** The alarm period a hop falls back to when the status flags give none. */
const HOP_PERIOD_MS = 1600;

/** How high a waiting robot is off the floor at `now_ms`, in office units: `hops`
 *  quick hops at the head of each `period_ms`, then standing until the next. */
export function office_hop(now_ms: number, period_ms: number = HOP_PERIOD_MS, height: number = OFFICE_MOTION.hop_height): number {
    const m = OFFICE_MOTION;
    const at = Math.floor((((now_ms % period_ms) + period_ms) % period_ms) / m.hop_step_ms) * m.hop_step_ms;
    if (at >= m.hops * m.hop_air_ms) return 0;
    const u = (at % m.hop_air_ms) / m.hop_air_ms;
    return height * 4 * u * (1 - u);
}

const PALETTE = {
    ground: 0x0b0f0e,
    floor: 0x222b31,
    floor_team: 0x28323a,
    desk: 0x8a8f94,
    leg: 0x697782,
    chair: 0x4a5965,
    monitor: 0x46525d,
    screen_off: 0x111416,
    robot: 0xd8dde1,
    robot_dark: 0x7c8388,
    eye: 0x0e1214,
    chrome: OFFICE_CHROME,
    text_dim: '#9aa6ad',
} as const;

/** Per-face shade of a box: +x, −x, +y (top), −y, +z, −z — BoxGeometry's group order. */
const FACE_SHADE = [0.68, 0.62, 1.0, 0.4, 0.84, 0.76] as const;

/** A box whose faces carry baked shading — reads as a solid with no lights. */
function shaded_box(width: number, height: number, depth: number, hex: number): BoxGeometry {
    const geometry = new BoxGeometry(width, height, depth);
    const base = new Color(hex);
    const colors = new Float32Array(geometry.attributes.position.count * 3);
    // 4 vertices per face, faces in FACE_SHADE order (1×1×1 segments).
    for (let face = 0; face < 6; face++) {
        const shade = FACE_SHADE[face];
        for (let v = 0; v < 4; v++) {
            const i = (face * 4 + v) * 3;
            colors[i] = base.r * shade;
            colors[i + 1] = base.g * shade;
            colors[i + 2] = base.b * shade;
        }
    }
    geometry.setAttribute('color', new BufferAttribute(colors, 3));
    return geometry;
}

/**
 * THE FLOOR STACK. The ground, a room's floor and a band's tint are sheets a millimetre or two
 * apart: one floor to the eye, and closer than a depth buffer can tell apart once the camera
 * backs off, so from across a big office they tore through each other in stripes. Their ORDER
 * is therefore stated, not measured. Each sheet is pushed back in depth by polygon offset, the
 * lowest the furthest, in units of the buffer's own resolution and scaled by the sheet's slope
 * to the eye: the order holds at every distance and every angle. Nothing above the stack needs
 * one: lines take no polygon offset, and with floor text and water they lie over sheets that
 * have all been pushed away from them. The camera's side of the same fight: owned by
 * agent-office/office-camera.ts — see the note there.
 */
export const FLOOR_STACK = { ground: 3, floor: 2, band: 1 } as const;

/** The material of one sheet of the floor stack. */
function floor_sheet(hex: number, layer: number): MeshBasicMaterial {
    return new MeshBasicMaterial({ color: hex, polygonOffset: true, polygonOffsetFactor: layer, polygonOffsetUnits: layer });
}

/** A closed rectangle outline on the floor plane (y = 0), centred on the origin. */
function rect_outline(width: number, depth: number, material: LineBasicMaterial): LineLoop {
    const w = width / 2;
    const d = depth / 2;
    const geometry = new BufferGeometry();
    geometry.setAttribute('position', new Float32BufferAttribute([-w, 0, -d, w, 0, -d, w, 0, d, -w, 0, d], 3));
    return new LineLoop(geometry, material);
}

function hex_css(hex: number): string {
    return `#${hex.toString(16).padStart(6, '0')}`;
}

/** Shared geometry: one of each part for the whole office. */
function office_parts() {
    const g = OFFICE_GEOMETRY;
    return {
        desk_top: shaded_box(g.desk_width, 0.06, g.desk_depth, PALETTE.desk),
        desk_leg: shaded_box(0.06, g.desk_height - 0.06, g.desk_depth * 0.9, PALETTE.leg),
        monitor: shaded_box(0.72 * 1.5, 0.44 * 1.5, 0.05, PALETTE.monitor),
        monitor_stand: shaded_box(0.06, 0.22, 0.06, PALETTE.leg),
        seat: shaded_box(0.5, 0.08, 0.5, PALETTE.chair),
        seat_back: shaded_box(0.5, 0.5, 0.06, PALETTE.chair),
        body: shaded_box(0.42, 0.48, 0.3, PALETTE.robot),
        head: shaded_box(0.38, 0.3, 0.32, PALETTE.robot),
        arm: shaded_box(0.08, 0.3, 0.08, PALETTE.robot_dark),
        leg: shaded_box(0.1, ROBOT_LEG, 0.12, PALETTE.robot_dark),
        eye: shaded_box(0.07, 0.07, 0.02, PALETTE.eye),
        antenna: shaded_box(0.025, 0.16, 0.025, PALETTE.robot_dark),
        beacon: new RingGeometry(0.105, 0.14, 24),
        lamp: shaded_box(0.11, 0.11, 0.11, 0xffffff),
        screen: new PlaneGeometry(0.64, 0.36),
        hitbox: new BoxGeometry(g.desk_width, 1.9, DESK_FOOTPRINT.depth),
        server: shaded_box(g.server_width, g.server_height, g.server_depth, PALETTE.monitor),
        server_tray: shaded_box(g.server_width - 0.12, 0.18, 0.04, PALETTE.leg),
        server_vent: shaded_box(0.46, 0.035, 0.02, PALETTE.eye),
        server_hitbox: new BoxGeometry(g.server_width, g.server_height, g.server_depth + 0.1),
    };
}

const ROBOT_SCALE = 1.22;
const ROBOT_WIDTH = 0.78;
const ROBOT_DEPTH = 0.55;
/** A standing robot's legs, and how far it steps back behind its chair to stand. */
const ROBOT_LEG = 0.56;
const STAND_BACK = 0.45;
/** The raised hand: the arm swung up past vertical and stretched to clear the head,
 *  leaning out from the body between two held angles (radians from hanging). */
const RAISED_ARM = { stretch: 1.5, angles: [Math.PI - 0.12, Math.PI - 0.55] } as const;
const ARM_LENGTH = 0.3;
/** The robot's body sits this high when seated (on the seat) — its group's y = 0. */
const SEATED_BODY_BOTTOM = 0.5;

/** One desk's floor footprint in its rig's frame — desk front edge to behind a
 *  standing robot — used by the pick box while furniture is visible. */
const DESK_FOOTPRINT = (() => {
    const g = OFFICE_GEOMETRY;
    const front = g.desk_depth / 2;
    const back = -(g.seat_offset_z + STAND_BACK + 0.2);
    return { depth: front - back, centre_z: (front + back) / 2 };
})();
type OfficeParts = ReturnType<typeof office_parts>;

/** One session's furniture: a robot at a desk, or a server cabinet facing +z. */
class OfficeRig {
    /** The desk's place in its room's activity section. */
    readonly root = new Group();
    /** Everything that stands on the floor, or on the island when there is one: the
     *  island lifts it and the swell moves it, and the pool stays on `root`. */
    private readonly deck = new Group();
    readonly hitbox: Mesh;
    private readonly robot = new Group();
    private readonly bot?: ReturnType<typeof floating_bot>;
    private gesture: Gesture = 'rest';
    private bot_time = 0;
    private readonly furniture = new Group();
    private readonly surfaces: Mesh<BoxGeometry>[] = [];
    private readonly outline = office_outline(PALETTE.chrome);
    private dim = false;
    private focused = false;
    private idle = false;
    /** Shoulder pivots: an arm swings from its top. */
    private readonly arms: Group[] = [];
    /** The arm an agent that wants you raises, and the lamp-hued hand at its end. */
    private raised: { pivot: Group; arm: Mesh; hand: Mesh } | null = null;
    /** Where the robot stands or sits, before a hop moves it. Labels read this, so a
     *  plan made mid-hop places a name exactly where one made on the floor would. */
    private robot_y = 0;
    private waiting = false;
    private readonly phase: number;
    private readonly legs: Mesh[] = [];
    private readonly beacon: Mesh;
    private readonly lamp_material: MeshBasicMaterial;
    private readonly screen_material: MeshBasicMaterial;
    private nameplate: Sprite | null = null;
    private readonly label_origin = new Vector3();
    private readonly label_size = new Vector2();
    private label_lines = 1;
    private placement?: LabelPlacement;
    private readonly label_goal = new Vector3();
    private label_scale = 1;
    private label_alpha = 1;
    private distant = false;
    private label_target_alpha = 1;
    private readonly leader = new Line(
        new BufferGeometry().setAttribute('position', new Float32BufferAttribute(new Float32Array(6), 3)),
        new LineBasicMaterial({ color: PALETTE.chrome, transparent: true, opacity: 0.5, depthWrite: false })
    );
    private island: OfficeIsland | null = null;
    private label_key = '';
    private screen_key = '';
    private state_hex = 0;
    private pulse_ms: number | null = null;
    private typing = false;
    private hovered = false;
    readonly session: string;
    readonly kind: OfficeDesk['agent']['kind'];
    private readonly floating_names: boolean;

    constructor(
        session: string,
        kind: OfficeDesk['agent']['kind'],
        parts: OfficeParts,
        shared: { hitbox: MeshBasicMaterial; beacon: MeshBasicMaterial },
        floating_names: boolean,
        bots: BotParts | null
    ) {
        this.session = session;
        this.kind = kind;
        this.floating_names = floating_names;
        this.phase = float_phase(session);
        this.bot_time = this.phase;
        this.root.add(this.deck);
        const g = OFFICE_GEOMETRY;
        const solid = this.outline.material;
        this.furniture.name = 'furniture';

        this.screen_material = new MeshBasicMaterial({ color: PALETTE.screen_off });
        this.beacon = new Mesh(parts.beacon, shared.beacon);
        this.beacon.name = 'request-beacon';
        this.beacon.rotation.x = -Math.PI / 2;
        this.beacon.position.y = 1.59;
        this.beacon.raycast = () => {};
        this.robot.add(this.beacon);
        this.lamp_material = new MeshBasicMaterial({ color: 0xffffff });
        const add = (geometry: BoxGeometry, x: number, y: number, z: number, parent: Object3D = this.furniture): Mesh<BoxGeometry> => {
            const mesh = new Mesh(geometry, solid);
            mesh.position.set(x, y, z);
            parent.add(mesh);
            return mesh;
        };
        if (bots && kind === 'agent') {
            this.bot = floating_bot(bots, solid, this.lamp_material);
            this.robot.add(this.bot.root);
            this.deck.add(this.bot.platform);
            this.robot.name = 'robot';
            this.deck.add(this.robot);
        } else if (kind === 'service') {
            add(parts.server, 0, g.server_height / 2, 0);
            const front = g.server_depth / 2;
            // Stacked rack units and vents give the cabinet a server silhouette;
            // only the indicator lights and readout carry the session's state hue.
            for (let row = 0; row < 5; row++) {
                const y = 0.22 + row * 0.23;
                add(parts.server_tray, 0, y, front + 0.02);
                add(parts.server_vent, -0.08, y, front + 0.05);
                const led = new Mesh(parts.lamp, this.lamp_material);
                led.scale.set(0.45, 0.45, 0.2);
                led.position.set(0.3, y, front + 0.06);
                this.deck.add(led);
            }
        } else {
            // The desk: the agent sits on its −z side, the monitor stands on its +z half.
            this.surfaces.push(add(parts.desk_top, 0, g.desk_height - 0.03, 0));
            add(parts.desk_leg, -g.desk_width / 2 + 0.05, (g.desk_height - 0.06) / 2, 0);
            add(parts.desk_leg, g.desk_width / 2 - 0.05, (g.desk_height - 0.06) / 2, 0);
            add(parts.monitor_stand, 0, g.desk_height + 0.11, 0.2);
            this.surfaces.push(add(parts.monitor, 0, g.desk_height + 0.52, 0.2));
            // The chair.
            const seat_z = -g.seat_offset_z;
            add(parts.seat, 0, 0.45, seat_z);
            add(parts.seat_back, 0, 0.72, seat_z - 0.24);

            // The robot, built seated at the origin of its own group.
            add(parts.body, 0, 0.74, 0, this.robot);
            add(parts.head, 0, 1.16, 0.01, this.robot);
            add(parts.eye, -0.08, 1.18, 0.175, this.robot);
            add(parts.eye, 0.08, 1.18, 0.175, this.robot);
            add(parts.antenna, 0, 1.39, 0, this.robot);
            const lamp = new Mesh(parts.lamp, this.lamp_material);
            lamp.position.set(0, 1.5, 0);
            this.robot.add(lamp);
            for (const side of [-1, 1]) {
                // Arms hang from the shoulder: pivot at the top.
                const pivot = new Group();
                pivot.position.set(side * 0.26, 0.94, 0.02);
                const arm = new Mesh(parts.arm, solid);
                arm.position.set(0, -ARM_LENGTH / 2, 0);
                pivot.add(arm);
                this.robot.add(pivot);
                this.arms.push(pivot);
                if (side === 1) {
                    const hand = new Mesh(parts.lamp, this.lamp_material);
                    hand.position.set(0, -ARM_LENGTH * RAISED_ARM.stretch - 0.04, 0);
                    hand.name = 'raised-hand';
                    hand.visible = false;
                    pivot.add(hand);
                    this.raised = { pivot, arm, hand };
                }
                // Hung from the body, so they reach the floor once the robot stands.
                const leg = add(parts.leg, side * 0.11, SEATED_BODY_BOTTOM - ROBOT_LEG / 2, 0, this.robot);
                leg.visible = false;
                this.legs.push(leg);
            }
            this.robot.position.set(0, 0, seat_z + 0.04);
            this.robot.scale.setScalar(ROBOT_SCALE);
            this.robot.name = 'robot';
            this.deck.add(this.robot);
        }

        if (!this.bot) {
            this.deck.add(this.furniture);
            const screen = new Mesh(parts.screen, this.screen_material);
            screen.name = 'desk-screen';
            if (kind === 'service') {
                screen.position.set(0, g.server_height - 0.3, g.server_depth / 2 + 0.01);
            } else {
                screen.position.set(0, g.desk_height + 0.52, 0.2 - 0.035);
                screen.scale.set(1.5, 1.5, 1);
                screen.rotation.y = Math.PI; // faces −z, toward the seat
            }
            this.furniture.add(screen);
        }
        const centre_z = kind === 'service' ? 0 : DESK_FOOTPRINT.centre_z;
        this.hitbox = new Mesh(kind === 'service' ? parts.server_hitbox : parts.hitbox, shared.hitbox);
        this.hitbox.position.set(0, kind === 'service' ? g.server_height / 2 : 0.95, centre_z);
        this.hitbox.userData.session = session;
        this.deck.add(this.hitbox);
        this.leader.visible = false;
        this.deck.add(this.leader);
        const outlined: Mesh[] = [];
        this.deck.traverse((object) => {
            if (object instanceof Mesh && object.material === solid) outlined.push(object);
        });
        for (const part of outlined) {
            const glow = new Mesh(part.geometry, this.outline.glow);
            glow.name = 'office-outline-glow';
            glow.renderOrder = 1;
            part.add(glow);
        }
    }

    place(desk: OfficeDesk): void {
        this.root.position.set(desk.x, 0, desk.z);
        this.root.rotation.y = desk.facing === 1 ? 0 : Math.PI;
    }

    /** The marker rides the selected deck, including its island's lift and tilt. */
    mark_floor(marker: Mesh): void {
        const g = OFFICE_GEOMETRY;
        const service = this.kind === 'service';
        marker.scale.set(service ? g.server_pitch_x : g.desk_pitch_x, service ? g.server_depth + 0.55 : DESK_FOOTPRINT.depth + 0.2, 1);
        marker.position.set(0, 0.012, service ? 0 : DESK_FOOTPRINT.centre_z);
        if (marker.parent !== this.deck) this.deck.add(marker);
    }

    update(desk: OfficeDesk): void {
        const agent = desk.agent;
        if (agent.island && !desk.platform) {
            if (!this.island) {
                this.island = new OfficeIsland(this.phase);
                this.deck.add(this.island.group);
                this.root.add(this.island.water);
                // Until the first tick, and for good under reduced motion: level, at rest.
                this.deck.position.y = OFFICE_ISLAND_LIFT;
            }
            this.island.update(agent.island);
        } else if (this.island) {
            this.deck.remove(this.island.group);
            this.root.remove(this.island.water);
            this.island.dispose();
            this.island = null;
            this.deck.position.y = 0;
            this.deck.rotation.set(0, 0, 0);
        }
        this.state_hex = display_state_color(agent.state);
        // The alarm only: background's DOM breathe is not a 3D motion.
        this.pulse_ms = agent.state === 'attention' ? state_pulse_period_ms(agent.state) : null;
        this.typing = this.kind === 'agent' && (agent.pose === 'working' || agent.pose === 'thinking');
        this.lamp_material.color.setHex(this.state_hex);

        this.idle = this.kind === 'agent' && agent.pose === 'idle' && agent.screen === '';
        this.waiting = agent.pose === 'waiting' && this.kind === 'agent';
        if (this.bot) {
            this.gesture = activity_gesture(agent);
            this.bot.show_status(agent.emoji);
            this.bot.show_ground(island_ground(agent.island));
            this.bot.update(this.gesture, this.bot_time);
            const parked = this.gesture === 'rest';
            const rise = this.waiting ? OFFICE_MOTION.face_hop_height : 0;
            this.hitbox.position.y = parked ? 0.79 : FACE_HEIGHT + rise / 2;
            this.hitbox.scale.set(parked ? 0.83 : 1.25, parked ? 0.83 : 1.25 + rise / 1.9, parked ? 0.56 : 0.85);
        } else this.update_desk(agent.screen);
        this.update_name(agent);
    }

    private update_desk(screen: string): void {
        this.furniture.visible = !this.idle;
        const standing = this.waiting || this.idle;
        // Both standing poses reach the floor; only a waiting robot steps behind its chair.
        this.robot_y = standing ? ROBOT_SCALE * (ROBOT_LEG - SEATED_BODY_BOTTOM) : SEATED_BODY_BOTTOM * (1 - ROBOT_SCALE);
        this.robot.position.set(0, this.robot_y, -OFFICE_GEOMETRY.seat_offset_z + (this.waiting ? -STAND_BACK : 0.04));
        if (this.kind === 'agent') {
            const height = 1.56 * ROBOT_SCALE + this.robot_y + (this.waiting ? OFFICE_MOTION.hop_height : 0);
            this.hitbox.scale.set(
                this.idle ? ROBOT_WIDTH / OFFICE_GEOMETRY.desk_width : 1,
                height / 1.9,
                this.idle ? ROBOT_DEPTH / DESK_FOOTPRINT.depth : 1
            );
            this.hitbox.position.y = height / 2;
            this.hitbox.position.z = this.idle ? this.robot.position.z : DESK_FOOTPRINT.centre_z;
        }
        this.beacon.visible = this.waiting;
        for (const leg of this.legs) leg.visible = standing;
        for (const arm of this.arms) arm.rotation.set(0, 0, 0);
        if (this.raised) {
            // The hand goes up with the state, not with the motion: it holds its first
            // angle wherever the wave does not run.
            const stretch = this.waiting ? RAISED_ARM.stretch : 1;
            this.raised.arm.scale.y = stretch;
            this.raised.arm.position.y = -(ARM_LENGTH * stretch) / 2;
            this.raised.hand.visible = this.waiting;
            if (this.waiting) this.raised.pivot.rotation.z = RAISED_ARM.angles[0];
        }

        const screen_key = `${screen}|${this.state_hex}`;
        if (screen_key !== this.screen_key) {
            this.screen_key = screen_key;
            this.screen_material.map?.dispose();
            if (screen) {
                // White under dark text: the material's state hue tints the white.
                const { texture } = text_texture([{ text: ` ${screen} `, color: '#0b0f0e' }], { px: 64, fill: '#ffffff' });
                this.screen_material.map = texture;
                this.screen_material.color.setHex(this.state_hex);
            } else {
                this.screen_material.map = null;
                this.screen_material.color.setHex(PALETTE.screen_off);
            }
            this.screen_material.needsUpdate = true;
        }
    }
    private update_name(agent: OfficeDesk['agent']): void {
        // The nameplate's second line is what the agent is doing — readable from
        // any side, unlike the screen, which faces only its seat.
        const doing = this.waiting
            ? waiting_words(agent)
            : this.bot
              ? this.gesture === 'rest'
                  ? 'IDLE'
                  : this.gesture === 'background'
                    ? 'BACKGROUND'
                    : 'WORKING · ' + this.gesture.toUpperCase()
              : agent.screen;
        const island = agent.island ? island_status(agent.island) : null;
        const label_key = `${agent.emoji}|${agent.label}|${doing}|${this.state_hex}|${agent.lead}|${agent.focused}|${island?.label ?? ''}`;
        if (this.floating_names && label_key !== this.label_key) {
            this.label_key = label_key;
            this.set_nameplate(
                [
                    {
                        text: `${agent.focused ? '▸ ' : agent.lead ? '★ ' : ''}${agent.emoji && !this.bot ? `${agent.emoji} ` : ''}${agent.label}`,
                        color: session_label_color(agent.session),
                    },
                    ...(doing ? [{ text: `● ${doing}`, color: hex_css(this.state_hex) }] : []),
                    ...(island ? [{ text: island.label, color: island.color }] : []),
                ],
                agent.focused
            );
        }
        this.set_hovered(this.hovered, agent.focused);
    }

    shade(value: number): void {
        this.outline.heat.value = value;
        this.dim = value === SHADE.dim;
    }

    link_anchor(): Vector3 {
        if (this.bot) return this.root.position.clone().add(new Vector3(0, 0.06, 0.9));
        const point = new Vector3(0, this.robot_y + 1.35 * ROBOT_SCALE + (this.island ? OFFICE_ISLAND_LIFT : 0), this.robot.position.z);
        return point.applyQuaternion(this.root.quaternion).add(this.root.position);
    }

    set_hovered(hovered: boolean, focused: boolean): void {
        this.hovered = hovered;
        this.focused = focused;
        this.outline.strength.value = focused ? 1 : hovered ? 0.65 : 0;
        this.outline.glow.visible = focused || hovered;
    }

    private set_nameplate(lines: LabelLine[], focused: boolean): void {
        if (this.nameplate) {
            this.deck.remove(this.nameplate);
            dispose_sprite(this.nameplate);
        }
        const sprite = nameplate_sprite(lines, focused);
        if (this.bot) sprite.scale.multiplyScalar(1.36);
        const height = sprite.scale.y;
        this.label_size.set(sprite.scale.x, height);
        this.label_lines = lines.length;
        const above_face = this.hitbox.position.y + this.hitbox.scale.y * 0.95 + 0.17;
        sprite.position.set(
            0,
            (this.kind === 'service' ? 2.1 : this.bot ? above_face : 2.35) + height / 2,
            this.kind === 'service' || this.bot ? 0 : -OFFICE_GEOMETRY.seat_offset_z
        );
        this.label_origin.copy(sprite.position);
        this.placement = undefined;
        sprite.userData.session = this.session;
        sprite.material.opacity = this.label_alpha;
        this.nameplate = sprite;
        this.deck.add(sprite);
    }

    label_anchor(target: Vector3): Vector3 {
        target.set(
            0,
            this.kind === 'service' ? OFFICE_GEOMETRY.server_height : this.robot_y + 1.5 * ROBOT_SCALE,
            this.kind === 'service' ? 0 : this.robot.position.z
        );
        return this.deck.localToWorld(target);
    }

    project_label(camera: PerspectiveCamera, width: number, height: number): LabelAnchor | null {
        if (!this.nameplate) return null;
        const centre = this.deck.localToWorld(this.label_origin.clone());
        const depth = -centre.clone().applyMatrix4(camera.matrixWorldInverse).z;
        const ndc = centre.project(camera);
        this.nameplate.visible = depth > camera.near && ndc.z < 1;
        if (!this.nameplate.visible) this.leader.visible = false;
        if (!this.nameplate.visible || Math.abs(ndc.x) > 1.4 || Math.abs(ndc.y) > 1.4) return null;
        const world_scale = this.root.getWorldScale(new Vector3());
        const pixels = (height * camera.projectionMatrix.elements[5]) / (2 * depth);
        const w = this.label_size.x * world_scale.x * pixels,
            h = this.label_size.y * world_scale.y * pixels;
        this.distant = h / this.label_lines < 16;
        return {
            session: this.session,
            depth,
            focused: this.focused,
            floating: !!this.bot,
            lines: this.label_lines,
            previous: this.placement,
            left: ((ndc.x + 1) * width) / 2 - w / 2,
            top: ((1 - ndc.y) * height) / 2 - h / 2,
            width: w,
            height: h,
        };
    }

    /** Keep the gaps beside the bot and above the desk available to a neighbouring name.
     * Reserve the full hop even between jumps so the label does not bounce with the bot. */
    project_models(add: (object: Object3D, half_width: number, half_height: number, half_depth: number, z?: number) => void): void {
        if (this.kind === 'service') {
            const g = OFFICE_GEOMETRY;
            add(this.hitbox, g.server_width / 2, g.server_height / 2, g.server_depth / 2);
            return;
        }
        if (this.bot) {
            add(this.hitbox, OFFICE_GEOMETRY.desk_width / 2, 0.95, DESK_FOOTPRINT.depth / 2);
            return;
        }
        add(this.deck, ROBOT_WIDTH / 2, this.hitbox.position.y, ROBOT_DEPTH / 2, this.robot.position.z);
        if (!this.idle) {
            for (const surface of this.surfaces) {
                const { width, height, depth } = surface.geometry.parameters;
                add(surface, width / 2, height / 2, depth / 2);
            }
        }
    }

    apply_label(placement: LabelPlacement, camera: PerspectiveCamera, width: number, height: number): void {
        if (!this.nameplate) return;
        const point = this.deck.localToWorld(this.label_origin.clone()).project(camera);
        point.x += (placement.dx * 2) / width;
        point.y -= (placement.dy * 2) / height;
        this.label_goal.copy(this.deck.worldToLocal(point.unproject(camera)));
        const initial = !this.placement;
        this.placement = placement;
        this.label_target_alpha = placement.opacity;
        if (initial || !should_animate()) this.advance_label(1);
    }

    /** Ease only the nudge in desk space. Perspective follows the camera immediately, and
     * the last adjustment finishes even after camera change events stop. */
    private advance_label(amount: number): void {
        if (!this.nameplate?.visible || !this.placement) return;
        this.nameplate.position.lerp(this.label_goal, amount);
        this.label_scale += (this.placement.scale - this.label_scale) * amount;
        this.nameplate.scale.set(this.label_size.x * this.label_scale, this.label_size.y * this.label_scale, 1);
        this.leader.visible = this.nameplate.position.distanceTo(this.label_origin) > 0.12;
        if (this.leader.visible) {
            const start = this.deck.worldToLocal(this.label_anchor(new Vector3()));
            const end = this.nameplate.position;
            const positions = this.leader.geometry.getAttribute('position');
            positions.setXYZ(0, start.x, start.y, start.z);
            positions.setXYZ(1, end.x, end.y, end.z);
            positions.needsUpdate = true;
            this.leader.geometry.computeBoundingSphere();
        }
    }

    pick_label(): Sprite | null {
        return this.nameplate?.visible && this.nameplate.material.opacity >= 0.5 ? this.nameplate : null;
    }

    /** Is the nameplate still on its way to where it was placed? One behind the camera waits there until it is seen again. */
    private label_moves(): boolean {
        if (!this.placement || !this.nameplate?.visible) return false;
        const away = this.nameplate.position.distanceToSquared(this.label_goal);
        return away > 1e-8 || Math.abs(this.label_scale - this.placement.scale) > 0.001;
    }

    /** What moves here says so in the answer: owned by scene-motion.ts — see the note there. */
    tick(now_ms: number, delta_ms: number, adaptive: boolean, quiet: boolean, lively: boolean): SceneMotion {
        if (this.label_moves()) this.advance_label(should_animate() ? 1 - Math.exp(-delta_ms / 125) : 1);
        this.label_alpha += (this.label_target_alpha - this.label_alpha) * (1 - Math.exp(-delta_ms / 150));
        // An easing never arrives by itself. Under one step of an 8-bit pixel it has.
        if (Math.abs(this.label_target_alpha - this.label_alpha) < 1 / 512) this.label_alpha = this.label_target_alpha;
        const settling = this.label_moves() || this.label_alpha !== this.label_target_alpha;
        let next_ms = Infinity;
        const moves = (in_ms = 0): void => {
            next_ms = Math.min(next_ms, in_ms);
        };
        const prominent = this.hovered || this.focused || (this.waiting && !quiet);
        this.outline.material.color.setScalar(
            (adaptive || this.bot) && this.idle && !prominent && this.outline.heat.value === SHADE.normal ? 0.46 : 1
        );
        const alpha = adaptive && !prominent && (this.distant || quiet) ? 0 : this.label_alpha;
        if (this.nameplate) this.nameplate.material.opacity = alpha * (this.dim ? 0.35 : 1);
        this.leader.material.opacity = alpha * 0.5;
        const animate = !quiet && should_animate();
        this.beacon.visible = !this.bot && this.waiting && !quiet;
        if (this.beacon.visible) this.beacon.scale.setScalar(animate ? 1.15 + 0.18 * Math.sin(now_ms / 360) : 1);
        if (this.beacon.visible && animate) moves();
        if (this.pulse_ms) {
            const phase = (now_ms % this.pulse_ms) / this.pulse_ms;
            const lift = !animate ? 1 : 0.35 + 0.65 * (0.5 + 0.5 * Math.cos(phase * Math.PI * 2));
            this.lamp_material.color.setHex(this.state_hex).multiplyScalar(lift);
            if (animate) moves();
        }
        // Both layouts jump on the lamp's beat. Land immediately when motion is disabled.
        const moving = this.waiting && animate && OFFICE_MOTION.hop;
        const hop = moving
            ? office_hop(now_ms, this.pulse_ms ?? undefined, this.bot ? OFFICE_MOTION.face_hop_height : OFFICE_MOTION.hop_height)
            : 0;
        if (moving) moves(next_step(now_ms, OFFICE_MOTION.hop_step_ms));
        if (this.bot) {
            if (this.waiting) this.bot.update(this.gesture, this.bot_time, hop);
            else if (animate && (lively || prominent || this.typing)) {
                this.bot_time += delta_ms * (lively || prominent ? 0.00082 : 0.00048);
                this.bot.update(this.gesture, this.bot_time);
                if (drifts(this.gesture)) moves();
            }
            return { settling, next_ms };
        }
        if (!quiet && this.typing && OFFICE_MOTION.typing) {
            // Two held positions, alternating arms: a keystroke, not a wave.
            const step = Math.floor(now_ms / OFFICE_MOTION.typing_step_ms) % 2;
            this.arms[0].rotation.x = step === 0 ? -1.05 : -0.8;
            this.arms[1].rotation.x = step === 0 ? -0.8 : -1.05;
            moves(next_step(now_ms, OFFICE_MOTION.typing_step_ms));
        }
        if (this.waiting && this.raised) {
            this.robot.position.y = this.robot_y + hop;
            this.raised.pivot.rotation.z = RAISED_ARM.angles[moving ? Math.floor(now_ms / OFFICE_MOTION.wave_step_ms) % 2 : 0];
        }
        if (this.island && animate && OFFICE_MOTION.floating) {
            const beat = Math.floor(now_ms / OFFICE_MOTION.float_step_ms) * OFFICE_MOTION.float_step_ms;
            const float = island_float(beat, this.phase);
            this.deck.position.y = float.lift;
            this.deck.rotation.set(float.pitch, 0, float.roll);
            this.island.tick(beat % (WATER_WRAP_S * 1000));
            moves(next_step(now_ms, OFFICE_MOTION.float_step_ms));
        }
        return { settling, next_ms };
    }

    dispose(): void {
        this.leader.geometry.dispose();
        this.leader.material.dispose();
        this.island?.dispose();
        this.lamp_material.dispose();
        this.screen_material.map?.dispose();
        this.screen_material.dispose();
        this.outline.material.dispose();
        this.outline.glow.dispose();
        if (this.nameplate) dispose_sprite(this.nameplate);
    }
}

/** Keep floor text upright in screen space, including when a host rotates the office.
 * A small dead zone holds its facing near a side-on view so orbit damping cannot flicker it. */
function floor_label(width: number, height: number, material: MeshBasicMaterial): Mesh<PlaneGeometry, MeshBasicMaterial> {
    const mesh = new Mesh(new PlaneGeometry(width, height), material);
    mesh.rotation.x = -Math.PI / 2;
    const right = new Vector3();
    const screen_right = new Vector3();
    mesh.onBeforeRender = (_renderer, _scene, camera) => {
        right.set(1, 0, 0);
        if (mesh.parent) right.transformDirection(mesh.parent.matrixWorld);
        screen_right.setFromMatrixColumn(camera.matrixWorld, 0).normalize();
        const alignment = right.dot(screen_right);
        if (Math.abs(alignment) <= 0.05) return;
        const rotation = alignment < 0 ? Math.PI : 0;
        if (mesh.rotation.z === rotation) return;
        mesh.rotation.z = rotation;
        mesh.updateMatrixWorld();
    };
    return mesh;
}

/** A band's hue: its state's own (`display_state_color`). IDLE has none to spend: it is the
 *  absence the other two are read against, so it stays the dim grey of a dark screen. */
function band_hue(key: OfficeBandKey): number | null {
    if (key === 'waiting') return display_state_color('attention');
    return key === 'working' ? display_state_color('busy') : null;
}
/** How much of its hue a band's floor takes: enough to find the band from across the floor,
 *  little enough that the desks on it stay graphite and the lamps stay the brightest hue. */
const BAND_FLOOR_TINT = 0.16;

/** `amount` of the way from one hex colour to another, channel by channel AS WRITTEN (sRGB).
 *  `Color.lerp` mixes in linear light, where a tenth of a saturated hue reads as a third. */
function mix_hex(from: number, to: number, amount: number): number {
    const channel = (shift: number): number => {
        const a = (from >> shift) & 0xff;
        const b = (to >> shift) & 0xff;
        return Math.round(a + (b - a) * amount) << shift;
    };
    return channel(16) | channel(8) | channel(0);
}

/** A room's floor, outline, bands and name. */
function build_room(room: OfficeRoom, chrome: LineBasicMaterial, icon?: HTMLImageElement): { group: Group; dispose: () => void } {
    const group = new Group();
    group.position.set(room.x, 0, room.z);
    const owned: { dispose: () => void }[] = [];
    const floor_hex = room.kind === 'team' ? PALETTE.floor_team : PALETTE.floor;
    const floor_geometry = new PlaneGeometry(room.width, room.depth);
    const floor_material = floor_sheet(floor_hex, FLOOR_STACK.floor);
    const floor = new Mesh(floor_geometry, floor_material);
    floor.name = 'room-floor';
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = 0.002;
    group.add(floor);
    const outline = rect_outline(room.width, room.depth, chrome);
    outline.position.y = 0.006;
    group.add(outline);

    // Activity sections use tint and dividers; their geometry is owned by agent-office-logic.ts.
    room.bands.forEach((band, i) => {
        const hue = band_hue(band.key);
        const local_x = band.x - room.x;
        const local_z = band.z - room.z;
        if (hue !== null) {
            const tint_geometry = new PlaneGeometry(band.width, band.depth);
            const tint_material = floor_sheet(mix_hex(floor_hex, hue, BAND_FLOOR_TINT), FLOOR_STACK.band);
            const tint = new Mesh(tint_geometry, tint_material);
            tint.name = `band:${band.key}`;
            tint.rotation.x = -Math.PI / 2;
            tint.position.set(local_x, 0.003, local_z);
            group.add(tint);
            owned.push(tint_geometry, tint_material);
        }
        if (i > 0) {
            const edge = local_x - band.width / 2;
            const divider_geometry = new BufferGeometry().setAttribute(
                'position',
                new Float32BufferAttribute([edge, 0.006, local_z - band.depth / 2, edge, 0.006, local_z + band.depth / 2], 3)
            );
            const divider = new Line(divider_geometry, chrome);
            divider.name = 'band-divider';
            group.add(divider);
            owned.push(divider_geometry);
        }
    });

    // The name, painted on the floor along the room's front (+z) edge.
    const head = room.kind === 'team' ? `FEATURE ${room.label}` : room.label;
    const { texture, aspect } = icon
        ? { texture: office_texture(icon), aspect: 1 }
        : text_texture([{ text: head, color: hex_css(PALETTE.chrome) }], { px: 56 });
    const label_h = OFFICE_GEOMETRY.label_strip * (icon ? 0.85 : 0.5);
    const service_icon_size = room.kind === 'services' ? OFFICE_GEOMETRY.label_strip * 0.55 : 0;
    const label_w = Math.min(label_h * aspect, room.width - 0.4 - (service_icon_size ? service_icon_size + 0.2 : 0));
    const label_material = new MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false });
    const label = floor_label(label_w, label_w / aspect, label_material);
    label.position.set(-room.width / 2 + 0.25 + label_w / 2, 0.01, room.depth / 2 - OFFICE_GEOMETRY.label_strip / 2);
    group.add(label);
    if (service_icon_size) {
        const icon = text_texture([{ text: SERVICE_SESSION_EMOJI, color: hex_css(PALETTE.chrome) }]);
        const icon_material = new MeshBasicMaterial({ map: icon.texture, transparent: true, depthWrite: false });
        const mark = floor_label(service_icon_size, service_icon_size / icon.aspect, icon_material);
        mark.name = 'services-floor-icon';
        mark.position.set(room.width / 2 - 0.25 - service_icon_size / 2, 0.011, room.depth / 2 - OFFICE_GEOMETRY.label_strip / 2);
        group.add(mark);
        owned.push(mark.geometry, icon.texture, icon_material);
    }

    return {
        group,
        dispose: () => {
            floor_geometry.dispose();
            floor_material.dispose();
            outline.geometry.dispose();
            label.geometry.dispose();
            texture.dispose();
            label_material.dispose();
            for (const part of owned) part.dispose();
        },
    };
}

/** The wall monitor's place and size, office units. Tall enough to read from the overlook
 *  camera, capped so a huge rack does not raise a billboard; `gap` clears the back row's
 *  desk readouts and an island's pool. */
const BOARD = { scale: 2.3, min_height: 3.2, max_height: 7, min_width: 7.2, clearance: 1.1, gap: 2.6 } as const;

function board_height(layout: OfficeLayout, aspect: number): number {
    const height = Math.max(BOARD.min_height, layout.depth * 0.45, BOARD.min_width / aspect);
    return BOARD.scale * Math.min(BOARD.max_height, height);
}

/** Clear ground between the wall monitor's right edge and the device bench, office units. */
const BENCH_GAP = 1.2;

/** A nameplate's top over the floor, near enough: what a frame of the office leaves above its back row. */
const NAMEPLATE_TOP = 3.2;

/**
 * The office's WALL MONITOR: one big screen standing behind the back row, facing the default
 * camera, with the whole rack on it: how many agents work, wait and idle, each account's usage
 * (or that it is out), each machine. What it says is `office-board.ts` `board_lines`; this only
 * draws lines. It stands on the dark ground beyond the rooms, where there was nothing to read.
 */
class OfficeBoard {
    readonly group = new Group();
    private readonly screen_material = new MeshBasicMaterial({ color: 0xffffff });
    private readonly screen = new Mesh(new PlaneGeometry(1, 1), this.screen_material);
    /** The frame and legs: baked shading, and no selection outline, so the monitor owns its own. */
    private readonly solid = new MeshBasicMaterial({ vertexColors: true });
    private readonly frame: Mesh;
    private readonly legs: Mesh[];
    private readonly trim: Mesh;
    private readonly light: Mesh;
    private readonly foot: Mesh;
    private readonly parts: BoxGeometry[];
    private key = '';
    private aspect = 2;

    constructor() {
        const solid = this.solid;
        const frame = shaded_box(1, 1, 0.26, 0xbad1df);
        const leg = shaded_box(0.24, 1, 0.28, 0x294159);
        const trim = shaded_box(1, 1, 0.08, 0x102337);
        const light = shaded_box(1, 0.065, 0.04, 0x74ffdb);
        const foot = shaded_box(1, 0.22, 0.98, 0x233d55);
        this.parts = [frame, leg, trim, light, foot];
        this.trim = new Mesh(trim, solid);
        this.light = new Mesh(light, solid);
        this.foot = new Mesh(foot, solid);
        this.frame = new Mesh(frame, solid);
        this.legs = [new Mesh(leg, solid), new Mesh(leg, solid)];
        this.screen.name = 'board-screen';
        this.group.name = 'board';
        this.group.add(this.frame, this.trim, this.light, this.foot, this.screen, ...this.legs);
        this.group.visible = false;
    }

    /** Draw `lines`, as wide as the office allows, standing `gap` behind its back edge. */
    update(lines: readonly BoardLine[], layout: OfficeLayout, offset: number, gap: number): void {
        this.group.visible = lines.length > 0;
        if (!lines.length) return;
        const key = JSON.stringify(lines);
        if (key !== this.key) {
            this.key = key;
            this.screen_material.map?.dispose();
            const text = board_texture(lines);
            this.screen_material.map = text.texture;
            this.screen_material.needsUpdate = true;
            this.aspect = text.aspect;
        }
        const height = board_height(layout, this.aspect);
        const width = height * this.aspect;
        const centre_y = BOARD.clearance + height / 2;
        this.screen.scale.set(width, height, 1);
        this.screen.position.set(0, centre_y, 0.19);
        this.trim.scale.set(width + 0.26, height + 0.26, 1);
        this.trim.position.set(0, centre_y, 0.14);
        this.light.scale.x = width * 0.38;
        this.light.position.set(0, BOARD.clearance - 0.13, 0.19);
        this.foot.scale.x = width * 0.78 + 0.35;
        this.foot.position.y = 0.11;
        this.frame.scale.set(width + 0.42, height + 0.42, 1);
        this.frame.position.set(0, centre_y, 0);
        this.legs.forEach((leg, i) => {
            leg.scale.set(1, BOARD.clearance, 1);
            leg.position.set((i === 0 ? -1 : 1) * width * 0.32, BOARD.clearance / 2, 0);
        });
        this.group.position.set(offset, 0, -layout.depth / 2 - gap);
    }

    /** The monitor's right edge and its plane, in the office's frame: where the device bench starts. */
    right_edge(): { x: number; z: number } {
        return { x: this.group.position.x + this.frame.scale.x / 2, z: this.group.position.z };
    }

    /** The monitor's top corners as it stands, in the office's frame. None while it is down. */
    top_corners(): { x: number; y: number; z: number }[] {
        if (!this.group.visible) return [];
        const half = this.frame.scale.x / 2;
        const top = this.frame.position.y + this.frame.scale.y / 2;
        return [-half, half].map((x) => ({ x: x + this.group.position.x, y: top, z: this.group.position.z }));
    }

    dispose(): void {
        this.screen.geometry.dispose();
        this.screen_material.map?.dispose();
        this.screen_material.dispose();
        this.solid.dispose();
        for (const part of this.parts) part.dispose();
    }
}

/** One cached floor inscription; GPU texture changes only when the rounded readout does. */
class FloorReadout {
    readonly mesh = floor_label(1, 1, new MeshBasicMaterial({ transparent: true, depthWrite: false }));
    private key = '';
    private aspect = 1;
    // Over a pool it lies on: two transparent planes this close have no reliable depth order.
    constructor() {
        this.mesh.renderOrder = 1;
    }
    update(lines: string[], width: number, height: number): void {
        const key = lines.join('\n');
        if (key !== this.key) {
            this.key = key;
            this.mesh.material.map?.dispose();
            const text = text_texture(
                lines.map((text) => ({ text, color: PALETTE.text_dim })),
                { px: 48 }
            );
            this.mesh.material.map = text.texture;
            this.mesh.material.needsUpdate = true;
            this.aspect = text.aspect;
        }
        const w = Math.min(width, height * this.aspect);
        this.mesh.scale.set(w, w / this.aspect, 1);
    }
    dispose(): void {
        this.mesh.geometry.dispose();
        this.mesh.material.map?.dispose();
        this.mesh.material.dispose();
    }
}

export class AgentOfficeScene {
    /** Add this to a scene. Office units (≈ metres): scale the group to fit. */
    readonly group = new Group();
    private readonly parts = office_parts();
    private readonly shared = {
        chrome: new LineBasicMaterial({ color: PALETTE.chrome, transparent: true, opacity: 0.55 }),
        beacon: new MeshBasicMaterial({ color: 0xffbe68, side: DoubleSide }),
        hitbox: new MeshBasicMaterial({ visible: false }),
    };
    private readonly rooms_group = new Group();
    private readonly ground: Mesh;
    private rooms: { group: Group; dispose: () => void }[] = [];
    private readonly marker = selection_floor();
    private readonly rigs = new Map<string, OfficeRig>();
    private geometry_key = '';
    private icons?: ReadonlyMap<string, HTMLImageElement>;
    private hovered: string | null = null;
    private focused: string | null = null;
    private readonly readouts = new Map<string, FloorReadout>();
    private readonly board = new OfficeBoard();
    private readonly bench = new OfficeDeviceBench(shaded_box, { body: PALETTE.monitor, bench: PALETTE.desk });
    private links: OfficeLinks | null = null;
    private last_tick_ms: number | null = null;
    private motion: SceneMotion = STILL;
    private readonly floating_names: boolean;

    private readonly bots: BotParts | null;
    constructor(floating_names = true, floating = false) {
        this.bots = floating ? new BotParts() : null;
        this.floating_names = floating_names;
        this.ground = new Mesh(new PlaneGeometry(1, 1), floor_sheet(PALETTE.ground, FLOOR_STACK.ground));
        this.ground.name = 'ground';
        this.ground.rotation.x = -Math.PI / 2;
        if (!floating) this.group.add(this.ground);
        this.group.add(this.rooms_group);
        this.group.add(this.board.group, this.bench.group);
    }

    /**
     * The wall monitor's lines (`office-board.ts` `board_lines`), and the device bench beside it, one laptop per
     * machine (`office-device-bench.ts`); none takes either down. The bench stands to the monitor's right, a
     * step in front of it, so it moves with the monitor's width.
     */
    update_board(layout: OfficeLayout, lines: readonly BoardLine[], machines: readonly OfficeMachine[] = [], stale = false): void {
        const shown = layout.rooms.length > 0;
        const offset = this.bots && machines.length ? -(bench_size(machines.length).width + BENCH_GAP) / 2 : 0;
        const gap = this.bots ? BOARD.gap + 1.6 : BOARD.gap;
        this.board.update(shown ? lines : [], layout, offset, gap);
        const edge = lines.length ? this.board.right_edge() : { x: 0, z: -layout.depth / 2 - gap };
        this.bench.update(shown ? machines : [], stale, edge.x + BENCH_GAP, edge.z + BENCH_GAP);
        if (!this.bots) this.fit_ground(layout);
    }

    /** FIT backs away to include the displays. Keep ground under them for the camera to grab. */
    private fit_ground(layout: OfficeLayout): void {
        const { width, depth, height } = this.stage_size(layout);
        const margin = 6;
        this.ground.scale.set(Math.max(width, 1) + margin * 2, Math.max(depth, 1) + margin * 2 + height, 1);
        this.ground.position.z = -height / 2;
    }

    /** The display row extends past the hexes. Keep its lids inside the room even on a one-agent rack. */
    stage_size(layout: OfficeLayout) {
        let { width, depth } = layout;
        let height = 0;
        for (const corner of [...this.board.top_corners(), ...this.bench.top_corners()]) {
            width = Math.max(width, 2 * Math.abs(corner.x));
            depth = Math.max(depth, 2 * Math.abs(corner.z));
            height = Math.max(height, corner.y);
        }
        return { width, depth, height };
    }

    /** Floors rebuild when geometry or the decoded signs change. Desks update in place. */
    update(layout: OfficeLayout, icons?: ReadonlyMap<string, HTMLImageElement>): void {
        if (layout.geometry_key !== this.geometry_key || icons !== this.icons) {
            this.icons = icons;
            this.geometry_key = layout.geometry_key;
            for (const room of this.rooms) {
                this.rooms_group.remove(room.group);
                room.dispose();
            }
            this.rooms = layout.rooms.map((room) => {
                const icon = room.kind === 'project' ? icons?.get(room.key.slice('project:'.length)) : undefined;
                return this.bots ? island_floor(room, this.bots, layout, icon) : build_room(room, this.shared.chrome, icon);
            });
            for (const room of this.rooms) this.rooms_group.add(room.group);
            if (!this.bots) this.fit_ground(layout);
        }

        const seen = new Set<string>();
        this.focused = null;
        for (const room of layout.rooms) {
            for (const desk of room.desks) {
                const session = desk.agent.session;
                seen.add(session);
                let rig = this.rigs.get(session);
                if (rig && rig.kind !== desk.agent.kind) {
                    this.group.remove(rig.root);
                    rig.dispose();
                    rig = undefined;
                }
                if (!rig) {
                    rig = new OfficeRig(session, desk.agent.kind, this.parts, this.shared, this.floating_names, this.bots);
                    this.rigs.set(session, rig);
                    this.group.add(rig.root);
                }
                rig.place(desk);
                rig.update(desk);
                if (desk.agent.focused) {
                    this.focused = session;
                    if (!this.bots) rig.mark_floor(this.marker.mesh);
                }
            }
        }
        if (!this.focused) this.marker.mesh.removeFromParent();
        for (const [session, rig] of this.rigs) {
            if (seen.has(session)) continue;
            this.group.remove(rig.root);
            rig.dispose();
            this.rigs.delete(session);
        }
    }

    set_vision(vision: OfficeVision | null): void {
        for (const [session, rig] of this.rigs) rig.shade(vision?.shades.get(session) ?? SHADE.normal);
        if (!vision?.links.length) {
            this.links?.dispose();
            this.links = null;
            return;
        }
        if (!this.links) {
            this.links = new OfficeLinks();
            this.group.add(this.links.drawing);
        }
        this.links.update(vision.links, (session) => this.rigs.get(session)?.link_anchor());
    }

    label_anchor(session: string, target: Vector3): Vector3 | null {
        return this.rigs.get(session)?.label_anchor(target) ?? null;
    }

    /**
     * The points a camera must hold to show the whole office, in the group's own frame: every
     * room's corners, the nameplates over each room's back edge, the totals line along the
     * front, the wall monitor's top and the device bench's lids, each as it is drawn now. The rooms' own corners and not
     * the layout's box: a short front row leaves the box a corner with nothing in it, and a frame
     * held off by that corner is a frame held off the office. None for an empty office. How a
     * view is framed round them: owned by agent-office/office-camera.ts — see the note there.
     */
    frame_points(layout: OfficeLayout): { x: number; y: number; z: number }[] {
        if (!layout.rooms.length) return [];
        if (this.bots) {
            const corners = layout.rooms.flatMap((room) =>
                [-1, 1].flatMap((side) => {
                    const x = room.x + side * (room.width / 2 + 0.28);
                    return [
                        { x, y: -0.4, z: room.z + room.depth / 2 },
                        { x, y: -0.4, z: room.z - room.depth / 2 },
                        { x, y: 4.25, z: room.z - room.depth / 2 + 1.7 },
                    ];
                })
            );
            return [...corners, ...this.board.top_corners(), ...this.bench.top_corners()];
        }
        const points = layout.rooms.flatMap((room) =>
            [-1, 1].flatMap((side) => {
                const x = room.x + (side * room.width) / 2;
                const back = room.z - room.depth / 2;
                return [
                    { x, y: 0, z: room.z + room.depth / 2 },
                    { x, y: 0, z: back },
                    { x, y: NAMEPLATE_TOP, z: back },
                ];
            })
        );
        // The totals line lies flat on the ground past the front edge: its width is its scale's x, its depth the y.
        const total = this.readouts.get('total')?.mesh;
        if (total) {
            for (const side of [-1, 1]) points.push({ x: (side * total.scale.x) / 2, y: 0, z: total.position.z + total.scale.y / 2 });
        }
        return [...points, ...this.board.top_corners(), ...this.bench.top_corners()];
    }

    /** Re-plan only on camera/layout changes; sprites still follow perspective on every frame. */
    update_labels(camera: PerspectiveCamera, width: number, height: number): void {
        if (width <= 0 || height <= 0) return;
        camera.updateMatrixWorld();
        this.group.updateMatrixWorld(true);
        const anchors: LabelAnchor[] = [],
            models: LabelRect[] = [];
        const point = new Vector3();
        const project = (object: Object3D, half_width: number, half_height: number, half_depth: number, seat_z?: number): void => {
            let left = Infinity,
                right = -Infinity,
                bottom = -Infinity,
                top = Infinity;
            for (const x of [-half_width, half_width])
                for (const y of [-half_height, half_height])
                    for (const z of half_depth ? [-half_depth, half_depth] : [0]) {
                        point.set(x, seat_z === undefined ? y : y + half_height, z + (seat_z ?? 0));
                        point.applyMatrix4(object.matrixWorld).applyMatrix4(camera.matrixWorldInverse);
                        if (-point.z <= camera.near || -point.z >= camera.far) continue;
                        point.applyMatrix4(camera.projectionMatrix);
                        const px = ((point.x + 1) * width) / 2,
                            py = ((1 - point.y) * height) / 2;
                        left = Math.min(left, px);
                        right = Math.max(right, px);
                        top = Math.min(top, py);
                        bottom = Math.max(bottom, py);
                    }
            if (left < width && right > 0 && top < height && bottom > 0)
                models.push({ left, top, width: right - left, height: bottom - top });
        };
        for (const group of [this.board.group, this.bench.group]) {
            group.traverseVisible((object) => {
                if (object instanceof Mesh && object.geometry instanceof PlaneGeometry) {
                    const { width: w, height: h } = object.geometry.parameters;
                    project(object, w / 2, h / 2, 0);
                }
            });
        }
        for (const rig of this.rigs.values()) {
            const anchor = rig.project_label(camera, width, height);
            if (anchor) anchors.push(anchor);
            rig.project_models(project);
        }
        models.push({ left: width - 110, top: 0, width: 110, height: 50 });
        for (const placement of place_office_labels(anchors, width, height, models)) {
            this.rigs.get(placement.session)?.apply_label(placement, camera, width, height);
        }
    }

    update_resources(layout: OfficeLayout, resources?: OfficeResources): void {
        const seen = new Set<string>();
        if (this.bots) return;
        const rows = new Map(resources?.sessions.map((row) => [row.session, row]) ?? []);
        const paint = (key: string, lines: string[], x: number, z: number, width: number, height: number, y = 0.018): void => {
            seen.add(key);
            let readout = this.readouts.get(key);
            if (!readout) {
                readout = new FloorReadout();
                this.readouts.set(key, readout);
                this.group.add(readout.mesh);
            }
            readout.update(lines, width, height);
            readout.mesh.position.set(x, y, z);
        };
        const all = layout.rooms.flatMap((room) => room.desks);
        if (resources) {
            for (const room of layout.rooms) {
                for (const desk of room.desks) {
                    const row = rows.get(desk.agent.session);
                    // An island's pool reaches under this spot (`office-island.ts` `OFFICE_POOL`): its readout lies on the water.
                    paint(
                        `desk:${desk.agent.session}`,
                        resource_readout(row ? [row] : [], 1, resources.stale).split(' · '),
                        desk.x,
                        desk.z - desk.facing * (desk.agent.kind === 'service' ? -0.85 : 1.8),
                        1.85,
                        0.6,
                        desk.agent.island ? OFFICE_WATER_LEVEL + 0.006 : undefined
                    );
                }
                const room_rows = room.desks.flatMap((desk) => rows.get(desk.agent.session) ?? []);
                paint(
                    `room:${room.key}`,
                    [resource_readout(room_rows, room.desks.length, resources.stale)],
                    room.x,
                    room.z + room.depth / 2 - 0.14,
                    room.width - 0.4,
                    0.3
                );
            }
            if (all.length)
                paint(
                    'total',
                    [
                        `ALL SECTIONS · ${resource_readout(
                            all.flatMap((desk) => rows.get(desk.agent.session) ?? []),
                            all.length,
                            resources.stale
                        )}`,
                    ],
                    0,
                    layout.depth / 2 + 0.7,
                    Math.max(8, layout.width),
                    0.6
                );
        }
        for (const [key, readout] of this.readouts) {
            if (seen.has(key)) continue;
            this.group.remove(readout.mesh);
            readout.dispose();
            this.readouts.delete(key);
        }
    }

    pick_screen(raycaster: Raycaster): Mesh<PlaneGeometry> | null {
        const hit = surface_hit(this.group, raycaster)?.object;
        if (!hit) return null;
        if (hit.parent?.name === 'device-hinge' || hit.parent?.name === 'device') {
            return hit.parent.getObjectByName('device-screen') as Mesh<PlaneGeometry>;
        }
        if (hit.parent?.name === 'board') return hit.parent.getObjectByName('board-screen') as Mesh<PlaneGeometry>;
        return hit.name === 'desk-screen' ? (hit as Mesh<PlaneGeometry>) : null;
    }

    /** The session under a ray, or null. */
    pick(raycaster: Raycaster): string | null {
        const hitboxes = [...this.rigs.values()].flatMap((rig) => {
            const label = rig.pick_label();
            return label ? [rig.hitbox, label] : [rig.hitbox];
        });
        const hits = raycaster.intersectObjects(hitboxes, false);
        // A near nameplate can project over the next row. The screen under the pointer wins.
        const hit = this.bots ? (hits.find((item) => item.object instanceof Mesh) ?? hits[0]) : hits[0];
        return (hit?.object.userData.session as string | undefined) ?? null;
    }

    set_hovered(session: string | null): void {
        if (session === this.hovered) return;
        const previous = this.hovered ? this.rigs.get(this.hovered) : undefined;
        this.hovered = session;
        previous?.set_hovered(false, previous.session === this.focused);
        const next = session ? this.rigs.get(session) : undefined;
        next?.set_hovered(true, next.session === this.focused);
    }

    /** Advance the pulse and the typing. Call once a drawn frame. */
    tick(now_ms: number, adaptive = false, quiet = false, lively = false): SceneMotion {
        // Time that passed while nothing moved is nobody's: a nameplate that sets off after a rest starts with one frame's worth.
        const rested = !this.motion.settling && this.motion.next_ms > 0;
        const delta_ms = rested || this.last_tick_ms === null ? 16 : Math.min(100, Math.max(0, now_ms - this.last_tick_ms));
        this.last_tick_ms = now_ms;
        const animate = !quiet && should_animate();
        this.links?.tick(animate ? now_ms : 0);
        let settling = false;
        let next_ms = this.links && animate ? 0 : Infinity;
        for (const rig of this.rigs.values()) {
            const motion = rig.tick(now_ms, delta_ms, adaptive, quiet, lively);
            settling ||= motion.settling;
            next_ms = Math.min(next_ms, motion.next_ms);
        }
        this.motion = { settling, next_ms };
        return this.motion;
    }

    dispose(): void {
        this.links?.dispose();
        for (const readout of this.readouts.values()) readout.dispose();
        this.readouts.clear();
        this.board.dispose();
        this.bench.dispose();
        for (const room of this.rooms) room.dispose();
        for (const rig of this.rigs.values()) rig.dispose();
        this.rigs.clear();
        this.bots?.dispose();
        this.marker.dispose();
        this.ground.geometry.dispose();
        (this.ground.material as Material).dispose();
        for (const geometry of Object.values(this.parts)) geometry.dispose();
        for (const material of Object.values(this.shared)) material.dispose();
    }
}
