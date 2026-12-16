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
import { BoxGeometry, CanvasTexture, Group, LinearMipmapLinearFilter, Mesh, MeshBasicMaterial, PlaneGeometry, SRGBColorSpace } from 'three';
import { BOARD_COLORS, type OfficeMachine } from './office-board.ts';
import {
    GRAPH_PANELS,
    LAPTOP,
    bench_size,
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
const SCREEN = { width: 1024, height: 680, density: 1.5, fill: '#0d1113', line: '#8ccdaa', grid: '#1f2a2e' } as const;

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
    const pad = 28;
    const header = 78;
    ctx.textBaseline = 'middle';
    ctx.font = '700 44px "SF Mono", Menlo, Consolas, monospace';
    ctx.fillStyle = tint(BOARD_COLORS.head);
    ctx.fillText(machine.label, pad, header / 2 + 6);
    const right = header_right(machine);
    if (right) {
        ctx.font = '600 32px "SF Mono", Menlo, Consolas, monospace';
        ctx.fillStyle = tint(machine.alarm ? LEVEL_COLOR[machine.alarm] : BOARD_COLORS.text);
        ctx.fillText(right, width - pad - ctx.measureText(right).width, header / 2 + 6);
    }
    const cols = 2;
    const rows = Math.ceil(GRAPH_PANELS.length / cols);
    const cell_w = (width - pad * (cols + 1)) / cols;
    const cell_h = (height - header - pad * rows) / rows;
    GRAPH_PANELS.forEach((panel, i) => {
        const x = pad + (i % cols) * (cell_w + pad);
        const y = header + Math.floor(i / cols) * (cell_h + pad);
        const values = machine.graphs?.series[panel.field] ?? [];
        const now = latest(values);
        const color = tint(LEVEL_COLOR[graph_level(panel.field, now)]);
        ctx.font = '600 28px "SF Mono", Menlo, Consolas, monospace';
        ctx.fillStyle = tint(BOARD_COLORS.dim);
        ctx.fillText(panel.label, x, y + 16);
        const value = graph_value_text(panel, now);
        ctx.fillStyle = now === null ? tint(BOARD_COLORS.dim) : color;
        ctx.fillText(value, x + cell_w - ctx.measureText(value).width, y + 16);
        const top = y + 38;
        const box_h = cell_h - 42;
        ctx.strokeStyle = SCREEN.grid;
        ctx.lineWidth = 2;
        ctx.strokeRect(x, top, cell_w, box_h);
        ctx.strokeStyle = color;
        ctx.fillStyle = color;
        ctx.lineWidth = 4;
        ctx.lineJoin = 'round';
        for (const run of sparkline(values, graph_max(panel, values), cell_w - 8, box_h - 8)) {
            if (run.length === 1) {
                ctx.beginPath();
                ctx.arc(x + 4 + run[0].x, top + 4 + run[0].y, 3, 0, Math.PI * 2);
                ctx.fill();
                continue;
            }
            ctx.beginPath();
            run.forEach((point, j) => (j ? ctx.lineTo : ctx.moveTo).call(ctx, x + 4 + point.x, top + 4 + point.y));
            ctx.stroke();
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
    const texture = new CanvasTexture(canvas);
    texture.colorSpace = SRGBColorSpace;
    texture.minFilter = LinearMipmapLinearFilter;
    texture.generateMipmaps = true;
    texture.anisotropy = 16;
    return texture;
}

/** The parts every laptop shares: one geometry each, and the solid material. */
interface BenchParts {
    base: BoxGeometry;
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
        const screen = new Mesh(parts.screen, this.screen_material);
        screen.name = 'device-screen';
        screen.position.set(0, LAPTOP.lid / 2, TRIM.lid / 2 + 0.006);
        hinge.add(lid, screen);
        const lamp = new Mesh(parts.lamp, this.lamp_material);
        lamp.name = 'device-lamp';
        lamp.position.set(LAPTOP.width / 2 - TRIM.lamp.inset, LAPTOP.base + TRIM.lamp.height / 2, LAPTOP.depth / 2 - TRIM.lamp.inset);
        this.group.add(base, hinge, lamp);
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
    private readonly table: Mesh;
    private readonly table_geometry: BoxGeometry;
    private readonly laptops = new Map<string, Laptop>();
    private count = 0;

    constructor(box: BoxMaker, hex: { body: number; bench: number }) {
        const solid = new MeshBasicMaterial({ vertexColors: true });
        this.parts = {
            base: box(LAPTOP.width, LAPTOP.base, LAPTOP.depth, hex.body),
            lid: box(LAPTOP.width, LAPTOP.lid, TRIM.lid, hex.body),
            lamp: box(TRIM.lamp.width, TRIM.lamp.height, TRIM.lamp.depth, 0xffffff),
            screen: new PlaneGeometry(LAPTOP.width - 2 * TRIM.bezel, LAPTOP.lid - 2 * TRIM.bezel),
            solid,
        };
        this.table_geometry = box(1, 1, 1, hex.bench);
        this.table = new Mesh(this.table_geometry, solid);
        this.table.name = 'device-bench';
        this.group.name = 'devices';
        this.group.add(this.table);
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
        // One step per row: a back row stands higher, so the bench climbs under it.
        const size = bench_size(machines.length);
        const rows = Math.ceil(machines.length / LAPTOP.per_row);
        const top = LAPTOP.bench_height + (rows - 1) * LAPTOP.row_rise;
        this.table.scale.set(size.width + 0.4, top, size.depth + 0.4);
        this.table.position.set(size.width / 2, top / 2, -size.depth / 2);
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
        this.table_geometry.dispose();
        this.parts.base.dispose();
        this.parts.lid.dispose();
        this.parts.lamp.dispose();
        this.parts.screen.dispose();
        this.parts.solid.dispose();
    }
}
