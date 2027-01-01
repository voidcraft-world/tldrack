/**
 * The office's text: canvas-drawn lines on a texture, and the floating nameplate sprite.
 *
 * Every three.js surface that writes words (the office's desks, rooms, board and floor
 * readouts, and the REPO view's islands and plots) draws them here, so a name reads at one
 * size, in one face, with one halo wherever it floats.
 */
import { BOARD_COLORS, type BoardLine } from './office-board.ts';
import { CanvasTexture, LinearMipmapLinearFilter, SRGBColorSpace, Sprite, SpriteMaterial } from 'three';

/** The one chrome hue: room outlines, floor labels, the selection outline. */
export const OFFICE_CHROME = 0x8ccdaa;

export interface LabelLine {
    text: string;
    color: string;
}

/**
 * A canvas of text lines → a texture, plus its aspect (width / height).
 *
 * `fill` paints the whole canvas first — REQUIRED on an opaque material, where a
 * transparent pixel's black rgb would multiply the material colour to black.
 * `backing` is a translucent plate behind floating text, so a name stays legible
 * over a desk or a bright screen. Supersample the glyphs without changing their
 * layout; mipmaps integrate small strokes instead of skipping texels at distance,
 * and anisotropy preserves the floor inscriptions at oblique angles. Three clamps
 * the requested anisotropy to the GPU's supported limit.
 */
export function text_texture(
    lines: readonly LabelLine[],
    opts: { px?: number; fill?: string; backing?: string } = {}
): { texture: CanvasTexture; aspect: number } {
    const px = opts.px ?? 44;
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('agent office: this browser gave no 2D canvas for a label');
    const font = `600 ${px}px "SF Mono", Menlo, Consolas, monospace`;
    ctx.font = font;
    const pad = Math.round(px * 0.35);
    const line_h = Math.round(px * 1.2);
    const width = Math.ceil(Math.max(...lines.map((line) => ctx.measureText(line.text).width), 1)) + pad * 2;
    const height = line_h * lines.length + pad * 2;
    const raster_scale = 2;
    canvas.width = width * raster_scale;
    canvas.height = height * raster_scale;
    ctx.scale(raster_scale, raster_scale);
    const paint = opts.fill ?? opts.backing;
    if (paint) {
        ctx.fillStyle = paint;
        ctx.fillRect(0, 0, width, height);
    }
    ctx.font = font;
    ctx.textBaseline = 'middle';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = '#050706';
    ctx.lineWidth = px * 0.1;
    lines.forEach((line, i) => {
        const y = pad + line_h * (i + 0.5);
        // Opaque monitors already have dark ink; only floating/floor text needs a halo.
        if (!opts.fill) ctx.strokeText(line.text, pad, y);
        ctx.fillStyle = line.color;
        ctx.fillText(line.text, pad, y);
    });
    return { texture: office_texture(canvas), aspect: canvas.width / canvas.height };
}

export function office_texture<T extends HTMLCanvasElement | HTMLImageElement>(canvas: T): CanvasTexture<T> {
    const texture = new CanvasTexture(canvas);
    texture.colorSpace = SRGBColorSpace;
    texture.minFilter = LinearMipmapLinearFilter;
    texture.generateMipmaps = true;
    texture.anisotropy = 16;
    return texture;
}

/** Keep the counters in fixed columns so a change in status never resizes the sign. */
export function board_texture(lines: readonly BoardLine[]) {
    const [title, ...rows] = lines;
    const counters = rows.filter((line) => line.metric);
    const details = rows.filter((line) => !line.metric);
    const canvas = document.createElement('canvas');
    const width = 1120;
    const height = 460 + 50 * details.length;
    const density = Math.min(2, 4096 / height);
    canvas.width = Math.round(width * density);
    canvas.height = Math.round(height * density);
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('agent office: this browser gave no 2D canvas for the board');
    ctx.scale(density, density);
    ctx.textBaseline = 'middle';
    const rect = (color: string, x: number, y: number, w: number, h: number) => {
        ctx.fillStyle = color;
        ctx.fillRect(x, y, w, h);
    };
    const text = (value: string, color: string, px: number, x: number, y: number, limit: number) => {
        ctx.font = '700 ' + px + 'px "SF Mono", Menlo, Consolas, monospace';
        ctx.fillStyle = color;
        ctx.fillText(value, x, y, limit);
    };
    rect('#081629', 0, 0, width, height);
    rect('#18344b', 0, 0, width, 105);
    for (let i = 0; i < 3; i++) rect(title.color, 36 + 19 * i, 57 - i * 12, 12, 20 + i * 12);
    text(title.text, '#effaff', 52, 116, 56, width - 152);
    const column = (width - 48) / 3;
    counters.forEach(({ metric, color }, i) => {
        if (!metric) return;
        const x = 24 + i * column;
        rect('#122b40', x + 8, 133, column - 16, 294);
        rect(color, x + 8, 133, column - 16, 9);
        ctx.textAlign = 'center';
        text(String(metric.value), metric.value ? '#f3faff' : '#8199ad', 170, x + column / 2, 253, column - 44);
        text(metric.label, color, 48, x + column / 2, 376, column - 42);
    });
    ctx.textAlign = 'left';
    details.forEach(({ text: value, color }, i) => {
        const y = 452 + 50 * i;
        if (color === BOARD_COLORS.head) rect('#18344b', 32, y, width - 64, 46);
        text(value, color, 35, 46, y + 25, width - 92);
    });
    return { texture: office_texture(canvas), aspect: width / height };
}

/** A nameplate's height per line, office units. */
const NAMEPLATE_LINE_HEIGHT = 0.26;

/**
 * A floating nameplate: `lines` on a dark translucent plate, or, `focused`, every line
 * inverted onto a bright plate (status and worktree text must stay readable on it).
 * Scaled to `NAMEPLATE_LINE_HEIGHT` a line; the caller places it.
 */
export function nameplate_sprite(lines: readonly LabelLine[], focused = false): Sprite {
    const { texture, aspect } = focused
        ? text_texture(
              lines.map((line) => ({ ...line, color: '#102019' })),
              { fill: '#f4fff8' }
          )
        : text_texture(lines, { backing: 'rgba(8, 12, 15, 0.88)' });
    const sprite = new Sprite(new SpriteMaterial({ map: texture, transparent: true, depthWrite: false }));
    const height = NAMEPLATE_LINE_HEIGHT * lines.length;
    sprite.scale.set(height * aspect, height, 1);
    sprite.renderOrder = 2;
    return sprite;
}

/** Free a sprite's texture and material. Its geometry is three's one shared quad. */
export function dispose_sprite(sprite: Sprite): void {
    sprite.material.map?.dispose();
    sprite.material.dispose();
}
