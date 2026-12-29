/**
 * The office's DEVICE BENCH in three.js: a low bench beside the wall monitor with one laptop per machine, its lid
 * a screen of six small graphs (the day of CPU, RAM, SWAP, BATT, DISK and TEMP) under a header with the
 * machine's name, battery and temperature, and a lamp on its base in the colour of its worst alarm.
 *
 * Where everything goes and every threshold: owned by `office-devices.ts` — see the note there. This only
 * draws. A lid is repainted only when what it says changes (its machine, or the rack going stale), which is
 * once a minute at most: the history it draws is read that often (`agent-rack/devices-client.ts`).
 *
 * Solid parts use the scene's baked-shading boxes (handed in, so one maker shades the whole office); the lid's
 * screen is an opaque canvas, like the wall monitor's.
 */
import { type BoxGeometry, type BufferGeometry, type CanvasTexture, Group, Mesh, MeshBasicMaterial, PlaneGeometry } from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { office_texture } from './office-text.ts';
import { BOARD_COLORS, type OfficeMachine } from './office-board.ts';
import {
    GRAPH_PANELS,
    LAPTOP,
    graph_level,
    graph_max,
    graph_value_text,
    laptop_slots,
    sparkline,
    type OfficeLevel,
} from './office-devices.ts';
import { latest } from './device-history.ts';

export type BoxMaker = (width: number, height: number, depth: number, hex: number) => BoxGeometry;

/** The lid's canvas: `paint_lid` lays out in `width` × `height`; the texture holds `density` times that, so a
 *  lid the camera draws large stays sharp without the layout changing. */
const SCREEN = { width: 1024, height: 680, density: 1.5, fill: '#081629', line: '#67efd1', grid: '#254158' } as const;

/** A laptop's trim, office units: the screen's bezel each side, the lid's thickness, the status lamp. */
const TRIM = { bezel: 0.12, lid: 0.1, lamp: { width: 0.3, height: 0.06, depth: 0.1, inset: 0.4 } } as const;

const LEVEL_COLOR: Record<OfficeLevel, string> = { ok: SCREEN.line, warn: BOARD_COLORS.warn, bad: BOARD_COLORS.bad };
const LAMP_COLOR = { ok: 0x5fd38d, warn: 0xf8c146, bad: 0xff7b72, off: 0x3a4246 } as const;

const FLOW_WORDS = { charging: '↑', draining: '↓', ac_draining: '↓ ON AC', full: 'FULL', holding: '' } as const;

/** The header's right side: `BAT 25% ↑ · 81°C`, or the machine's status where it has one. */
function header_right(machine: OfficeMachine): string {
    const parts = [
        ...(machine.battery === null
            ? []
            : [`BAT ${machine.battery}%${machine.flow && FLOW_WORDS[machine.flow] ? ` ${FLOW_WORDS[machine.flow]}` : ''}`]),
        ...(machine.temp === null ? [] : [`${machine.temp}°C`]),
        ...(machine.status ? [machine.status] : []),
    ];
    return parts.join(' · ');
}

/** Paint one lid: the header, then two columns of three graphs. `stale` greys every colour. */
export function paint_lid(ctx: CanvasRenderingContext2D, machine: OfficeMachine, stale: boolean): void {
    const { width, height } = SCREEN;
    const tint = (color: string): string => (stale ? BOARD_COLORS.dim : color);
    ctx.fillStyle = SCREEN.fill;
    ctx.fillRect(0, 0, width, height);
    const pad = 24;
    const header = 92;
    ctx.fillStyle = '#18344b';
    ctx.fillRect(0, 0, width, header - 16);
    ctx.textBaseline = 'middle';
    const right = header_right(machine);
    ctx.font = '600 30px "SF Mono", Menlo, Consolas, monospace';
    const right_width = Math.min(width * 0.56, ctx.measureText(right).width);
    ctx.fillStyle = tint(machine.alarm ? LEVEL_COLOR[machine.alarm] : BOARD_COLORS.text);
    if (right) ctx.fillText(right, width - pad - right_width, 41, right_width);
    ctx.font = '700 43px "SF Mono", Menlo, Consolas, monospace';
    ctx.fillStyle = tint(SCREEN.line);
    ctx.fillText(machine.label, pad, 41, width - pad * 3 - right_width);
    const cols = 2;
    const rows = Math.ceil(GRAPH_PANELS.length / cols);
    const cell_w = (width - pad * (cols + 1)) / cols;
    const cell_h = (height - header - pad * rows) / rows;
    GRAPH_PANELS.forEach((panel, i) => {
        const left = pad + (i % cols) * (cell_w + pad);
        const y = header + Math.floor(i / cols) * (cell_h + pad);
        const x = left + 16;
        const w = cell_w - 32;
        const values = machine.graphs?.series[panel.field] ?? [];
        const now = latest(values) ?? (panel.field === 'swap' ? null : machine[panel.field]);
        const color = tint(LEVEL_COLOR[graph_level(panel.field, now)]);
        ctx.fillStyle = '#122b40';
        ctx.fillRect(left, y, cell_w, cell_h);
        ctx.font = '600 30px "SF Mono", Menlo, Consolas, monospace';
        ctx.fillStyle = tint('#a9c4db');
        ctx.fillText(panel.label, x, y + 30);
        const value = graph_value_text(panel, now);
        ctx.font = '700 36px "SF Mono", Menlo, Consolas, monospace';
        ctx.fillStyle = now === null ? BOARD_COLORS.dim : color;
        ctx.fillText(value, x + w - ctx.measureText(value).width, y + 30);
        const top = y + 57;
        const box_h = cell_h - 68;
        ctx.fillStyle = SCREEN.grid;
        for (let row = 0; row <= 3; row++) ctx.fillRect(x, top + (row * box_h) / 3, w, 2);
        ctx.strokeStyle = color;
        ctx.fillStyle = color;
        ctx.lineWidth = 4;
        ctx.lineJoin = 'round';
        for (const run of sparkline(values, graph_max(panel, values), w - 8, box_h - 8)) {
            if (run.length === 1) {
                ctx.beginPath();
                ctx.arc(x + 4 + run[0].x, top + 4 + run[0].y, 3, 0, Math.PI * 2);
                ctx.fill();
                continue;
            }
            ctx.beginPath();
            run.forEach((point, j) => (j ? ctx.lineTo : ctx.moveTo).call(ctx, x + 4 + point.x, top + 4 + point.y));
            ctx.stroke();
            ctx.lineTo(x + 4 + run[run.length - 1].x, top + box_h);
            ctx.lineTo(x + 4 + run[0].x, top + box_h);
            ctx.globalAlpha = 0.17;
            ctx.fill();
            ctx.globalAlpha = 1;
        }
    });
    if (machine.graphs?.span_h) {
        const span = `${machine.graphs.span_h}H`;
        ctx.font = '600 22px "SF Mono", Menlo, Consolas, monospace';
        ctx.fillStyle = BOARD_COLORS.dim;
        ctx.fillText(span, width - pad - ctx.measureText(span).width, height - 12);
    }
}

function lid_texture(machine: OfficeMachine, stale: boolean): CanvasTexture {
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(SCREEN.width * SCREEN.density);
    canvas.height = Math.round(SCREEN.height * SCREEN.density);
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('agent office: this browser gave no 2D canvas for a device lid');
    ctx.scale(SCREEN.density, SCREEN.density);
    paint_lid(ctx, machine, stale);
    return office_texture(canvas);
}

// One shared chassis, including the recessed keyboard, hinge, touchpad and front lip.
function chassis(box: BoxMaker, body: number) {
    const { width, base, depth } = LAPTOP;
    const pieces = [
        box(width, base, depth, 0xb4c9d8),
        box(width - 0.1, 0.07, depth - 0.08, body).translate(0, -0.045, 0),
        box(width - 0.36, 0.03, 1.51, 0x213143).translate(0, base / 2, -0.35),
        box(1.56, 0.026, 0.82, 0x8199ae).translate(0, base / 2, 1),
        box(1.48, 0.028, 0.74, 0xa3bacc).translate(0, base / 2 + 0.004, 1),
        box(1.02, 0.05, 0.035, body).translate(0, 0.025, depth / 2),
        box(width - 0.56, 0.14, 0.19, 0x1c2d41).translate(0, base / 2, -depth / 2 + 0.09),
    ];
    for (let row = 0; row < 5; row++) {
        for (let col = 0; col < 14; col++) {
            const space = row === 4 && col === 4;
            if (row === 4 && col > 4 && col < 10) continue;
            const key = box(space ? 1.82 : 0.27, 0.052, 0.236, row === 3 && col === 13 ? 0x66e6bf : 0x40546b);
            const x = space ? 0 : (col - 6.5) * 0.31;
            const z = -0.91 + row * 0.28;
            pieces.push(key.translate(x, base / 2 + 0.033, z));
            if (!space) pieces.push(box(0.069, 0.006, 0.026, 0xbdd5e4).translate(x - 0.035, base / 2 + 0.06, z - 0.032));
        }
    }
    return mergeGeometries(pieces);
}

/** The parts every laptop shares: one geometry each, and the solid material. */
interface BenchParts {
    base: BufferGeometry;
    pedestal: BufferGeometry;
    bezel: BoxGeometry;
    lid: BoxGeometry;
    lamp: BoxGeometry;
    screen: PlaneGeometry;
    solid: MeshBasicMaterial;
}

class Laptop {
    readonly group = new Group();
    private readonly screen_material = new MeshBasicMaterial({ color: 0xffffff });
    private readonly lamp_material = new MeshBasicMaterial({ color: LAMP_COLOR.off });
    private key = '';

    constructor(parts: BenchParts) {
        const base = new Mesh(parts.base, parts.solid);
        base.position.y = LAPTOP.base / 2;
        const hinge = new Group();
        hinge.name = 'device-hinge';
        hinge.position.set(0, LAPTOP.base, -LAPTOP.depth / 2 + 0.04);
        hinge.rotation.x = -LAPTOP.tilt;
        const lid = new Mesh(parts.lid, parts.solid);
        lid.position.y = LAPTOP.lid / 2;
        const bezel = new Mesh(parts.bezel, parts.solid);
        bezel.position.set(0, LAPTOP.lid / 2, TRIM.lid / 2);
        const screen = new Mesh(parts.screen, this.screen_material);
        screen.name = 'device-screen';
        screen.position.set(0, LAPTOP.lid / 2, TRIM.lid / 2 + 0.015);
        hinge.add(lid, bezel, screen);
        const lamp = new Mesh(parts.lamp, this.lamp_material);
        lamp.name = 'device-lamp';
        lamp.position.set(LAPTOP.width / 2 - TRIM.lamp.inset, LAPTOP.base + TRIM.lamp.height / 2, LAPTOP.depth / 2 - TRIM.lamp.inset);
        const pedestal = new Mesh(parts.pedestal, parts.solid);
        pedestal.name = 'device-bench';
        this.group.add(pedestal, base, hinge, lamp);
        this.group.name = 'device';
    }

    update(machine: OfficeMachine, stale: boolean): void {
        const key = `${stale}|${JSON.stringify(machine)}`;
        if (key === this.key) return;
        this.key = key;
        this.screen_material.map?.dispose();
        this.screen_material.map = lid_texture(machine, stale);
        this.screen_material.needsUpdate = true;
        const lamp = stale || machine.status ? 'off' : (machine.alarm ?? (machine.tone === 'bad' ? 'bad' : 'ok'));
        this.lamp_material.color.setHex(LAMP_COLOR[lamp]);
    }

    dispose(): void {
        this.screen_material.map?.dispose();
        this.screen_material.dispose();
        this.lamp_material.dispose();
    }
}

/** The bench: placed by the scene beside the wall monitor (`AgentOfficeScene.update_board`). */
export class OfficeDeviceBench {
    readonly group = new Group();
    private readonly parts: BenchParts;
    private readonly laptops = new Map<string, Laptop>();
    private count = 0;

    constructor(box: BoxMaker, hex: { body: number; bench: number }) {
        const solid = new MeshBasicMaterial({ vertexColors: true });
        this.parts = {
            base: chassis(box, hex.body),
            pedestal: mergeGeometries([
                box(5.22, 0.16, 3.58, hex.bench).translate(0, -0.08, 0),
                box(4.94, 0.24, 3.29, 0x19304a).translate(0, -0.27, 0),
                box(4.52, 0.05, 0.055, 0x89ffda).translate(0, -0.25, 1.65),
            ]),
            bezel: box(LAPTOP.width - 0.055, LAPTOP.lid - 0.055, 0.022, 0x091424),
            lid: box(LAPTOP.width, LAPTOP.lid, TRIM.lid, hex.body),
            lamp: box(TRIM.lamp.width, TRIM.lamp.height, TRIM.lamp.depth, 0xffffff),
            screen: new PlaneGeometry(LAPTOP.width - 2 * TRIM.bezel, LAPTOP.lid - 2 * TRIM.bezel),
            solid,
        };
        this.group.name = 'devices';
        this.group.visible = false;
    }

    /** Stock the bench with `machines`, its left front corner at (`x`, 0, `z`). None takes it down. */
    update(machines: readonly OfficeMachine[], stale: boolean, x: number, z: number): void {
        this.count = machines.length;
        this.group.visible = machines.length > 0;
        const seen = new Set<string>();
        const slots = laptop_slots(machines.length);
        machines.forEach((machine, i) => {
            seen.add(machine.label);
            let laptop = this.laptops.get(machine.label);
            if (!laptop) {
                laptop = new Laptop(this.parts);
                this.laptops.set(machine.label, laptop);
                this.group.add(laptop.group);
            }
            laptop.update(machine, stale);
            laptop.group.position.set(slots[i].x, slots[i].y, slots[i].z - LAPTOP.depth / 2);
        });
        for (const [label, laptop] of this.laptops) {
            if (seen.has(label)) continue;
            this.group.remove(laptop.group);
            laptop.dispose();
            this.laptops.delete(label);
        }
        if (!machines.length) return;
        this.group.position.set(x, 0, z);
    }

    /** The lids' top corners, in the office's frame, as they stand. None while the bench is down. */
    top_corners(): { x: number; y: number; z: number }[] {
        if (!this.group.visible) return [];
        const rise = LAPTOP.base + LAPTOP.lid * Math.cos(LAPTOP.tilt);
        const back = -LAPTOP.depth + 0.04 - LAPTOP.lid * Math.sin(LAPTOP.tilt);
        return laptop_slots(this.count).flatMap((slot) =>
            [-1, 1].map((side) => ({
                x: this.group.position.x + slot.x + (side * LAPTOP.width) / 2,
                y: slot.y + rise,
                z: this.group.position.z + slot.z + back,
            }))
        );
    }

    dispose(): void {
        for (const laptop of this.laptops.values()) laptop.dispose();
        this.laptops.clear();
        this.parts.pedestal.dispose();
        this.parts.bezel.dispose();
        this.parts.base.dispose();
        this.parts.lid.dispose();
        this.parts.lamp.dispose();
        this.parts.screen.dispose();
        this.parts.solid.dispose();
    }
}
