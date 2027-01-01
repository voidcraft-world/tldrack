/** The Code page's rules: what counts, the directory tree, where each box goes, and which box a point is in. */
import type { CodeFile } from '@tldrack/schemas/code-map.ts';

/** What the page can count. Each file is in exactly one, or in none when it has no lines. */
export const CODE_GROUPS = {
    source: 'Code',
    doc: 'Docs',
    config: 'Config',
    vendored: 'Third-party',
} as const;
export type CodeGroup = keyof typeof CODE_GROUPS;

export function group_of(file: CodeFile): CodeGroup | null {
    if (file.lines === null) return null;
    if (file.vendored) return 'vendored';
    return file.kind === 'source' || file.kind === 'doc' || file.kind === 'config' ? file.kind : null;
}

export interface CodeLeaf {
    kind: 'file';
    name: string;
    path: string;
    lines: number;
    file: CodeFile;
}
export interface CodeDir {
    kind: 'dir';
    name: string;
    /** '' is the repository itself. */
    path: string;
    lines: number;
    files: number;
    children: CodeNode[];
}
export type CodeNode = CodeDir | CodeLeaf;

const by_lines = (a: CodeNode, b: CodeNode): number => b.lines - a.lines || (a.path < b.path ? -1 : 1);

/** The files of `groups` as a tree, the most lines first at every level. An empty file has no area, so it is left out. */
export function build_tree(files: readonly CodeFile[], groups: ReadonlySet<CodeGroup>): CodeDir {
    const root: CodeDir = { kind: 'dir', name: '', path: '', lines: 0, files: 0, children: [] };
    const dirs = new Map<string, CodeDir>([['', root]]);
    const dir_at = (path: string): CodeDir => {
        const known = dirs.get(path);
        if (known) return known;
        const cut = path.lastIndexOf('/');
        const made: CodeDir = { kind: 'dir', name: path.slice(cut + 1), path, lines: 0, files: 0, children: [] };
        dirs.set(path, made);
        dir_at(cut < 0 ? '' : path.slice(0, cut)).children.push(made);
        return made;
    };
    for (const file of files) {
        const group = group_of(file);
        if (!file.lines || group === null || !groups.has(group)) continue;
        const cut = file.path.lastIndexOf('/');
        const parent = dir_at(cut < 0 ? '' : file.path.slice(0, cut));
        parent.children.push({ kind: 'file', name: file.path.slice(cut + 1), path: file.path, lines: file.lines, file });
    }
    const total = (dir: CodeDir): void => {
        for (const child of dir.children) {
            if (child.kind === 'dir') total(child);
            dir.lines += child.lines;
            dir.files += child.kind === 'dir' ? child.files : 1;
        }
        dir.children.sort(by_lines);
    };
    total(root);
    return root;
}

/** The directory at `path`, or the nearest one above it that is still there. */
export function dir_at_path(root: CodeDir, path: string): CodeDir {
    let at = root;
    for (const name of path.split('/')) {
        const next = at.children.find((child): child is CodeDir => child.kind === 'dir' && child.name === name);
        if (!next) break;
        at = next;
    }
    return at;
}

export interface Crumb {
    name: string;
    path: string;
}
export function crumbs(repo: string, path: string): Crumb[] {
    const names = path === '' ? [] : path.split('/');
    return [{ name: repo, path: '' }, ...names.map((name, index) => ({ name, path: names.slice(0, index + 1).join('/') }))];
}

export function leaves(dir: CodeDir): CodeLeaf[] {
    return dir.children.flatMap((child) => (child.kind === 'dir' ? leaves(child) : [child]));
}

export interface LangTotal {
    lang: string;
    lines: number;
    files: number;
}
export function lang_totals(files: readonly CodeLeaf[]): LangTotal[] {
    const totals = new Map<string, LangTotal>();
    for (const { file, lines } of files) {
        const row = totals.get(file.lang) ?? { lang: file.lang, lines: 0, files: 0 };
        row.lines += lines;
        row.files += 1;
        totals.set(file.lang, row);
    }
    return [...totals.values()].sort((a, b) => b.lines - a.lines || (a.lang < b.lang ? -1 : 1));
}

export interface Rect {
    x: number;
    y: number;
    w: number;
    h: number;
}

/**
 * Squarified treemap (Bruls, Huizing & van Wijk 2000): one rectangle per weight, filling `rect`. `weights` come
 * largest first and above zero, which `build_tree` guarantees, so a row's worst aspect is its first or its last.
 */
export function squarify(weights: readonly number[], rect: Rect): Rect[] {
    const total = weights.reduce((sum, weight) => sum + weight, 0);
    if (total <= 0 || rect.w <= 0 || rect.h <= 0) return weights.map(() => ({ x: rect.x, y: rect.y, w: 0, h: 0 }));
    const areas = weights.map((weight) => (weight * rect.w * rect.h) / total);
    const out: Rect[] = [];
    let { x, y, w, h } = rect;
    for (let start = 0; start < areas.length;) {
        const side = Math.min(w, h);
        const worst = (sum: number, last: number): number =>
            Math.max((side * side * areas[start]) / (sum * sum), (sum * sum) / (side * side * last));
        let end = start + 1;
        let sum = areas[start];
        while (end < areas.length && worst(sum + areas[end], areas[end]) <= worst(sum, areas[end - 1])) sum += areas[end++];
        const across = side > 0 ? sum / side : 0;
        let along = 0;
        for (let index = start; index < end; index++) {
            const length = across > 0 ? areas[index] / across : 0;
            out.push(w >= h ? { x, y: y + along, w: across, h: length } : { x: x + along, y, w: length, h: across });
            along += length;
        }
        if (w >= h) {
            x += across;
            w = Math.max(0, w - across);
        } else {
            y += across;
            h = Math.max(0, h - across);
        }
        start = end;
    }
    return out;
}

export const HEADER_PX = 20;
const PAD_PX = 2;
/** A directory narrower or shorter than this shows its children with no name of its own. */
const NAMED = { w: 56, h: 44 };
/** Under this it is one block: its files would be specks. */
const OPENED = { w: 10, h: 10 };

export interface Box {
    node: CodeNode;
    rect: Rect;
    depth: number;
    /** A directory with its name on top. */
    named: boolean;
    /** A directory drawn as one block. */
    closed: boolean;
}

/** Every box of `dir`, a directory always before what is in it. `dir` itself has none: the page's path line names it. */
export function layout(dir: CodeDir, rect: Rect, depth = 0): Box[] {
    const rects = squarify(
        dir.children.map((child) => child.lines),
        rect
    );
    return dir.children.flatMap((node, index) => {
        const at = rects[index];
        if (node.kind === 'file') return [{ node, rect: at, depth, named: false, closed: false }];
        const closed = at.w < OPENED.w || at.h < OPENED.h;
        const named = !closed && at.w >= NAMED.w && at.h >= NAMED.h;
        const box: Box = { node, rect: at, depth, named, closed };
        if (closed) return [box];
        const top = named ? HEADER_PX : PAD_PX;
        return [box, ...layout(node, { x: at.x + PAD_PX, y: at.y + top, w: at.w - 2 * PAD_PX, h: at.h - top - PAD_PX }, depth + 1)];
    });
}

/** The innermost box at a point. */
export function box_at(boxes: readonly Box[], x: number, y: number): Box | null {
    return boxes.findLast(({ rect }) => x >= rect.x && x < rect.x + rect.w && y >= rect.y && y < rect.y + rect.h) ?? null;
}

const LANG_COLORS: Record<string, string> = {
    ts: '#58a6ff',
    js: '#f1e05a',
    vue: '#42b883',
    py: '#e39a41',
    swift: '#f0603f',
    kotlin: '#a97bff',
    java: '#c47f2c',
    c: '#8fa3c7',
    cpp: '#f34b7d',
    objc: '#438eff',
    go: '#2fc3e0',
    rust: '#dea584',
    ruby: '#e0484d',
    php: '#8892d6',
    csharp: '#6bbf4b',
    glsl: '#bc8cff',
    wgsl: '#bc8cff',
    html: '#ee6c4d',
    css: '#d66bd0',
    sh: '#7ee06a',
    sql: '#e38c00',
    md: '#c5d0dc',
};
export const lang_color = (lang: string): string => LANG_COLORS[lang] ?? '#8b949e';

export const SURFACE = '#0b0b11';
/** A file's fill: its hue over the dark surface, so light text reads on every one of them. */
export function lang_fill(lang: string): string {
    const channel = (hex: string, at: number): number => Number.parseInt(hex.slice(at, at + 2), 16);
    const mixed = [1, 3, 5].map((at) => Math.round(channel(lang_color(lang), at) * 0.46 + channel(SURFACE, at) * 0.54));
    return `rgb(${mixed.join(' ')})`;
}

const LANG_NAMES: Record<string, string> = {
    ts: 'TypeScript',
    js: 'JavaScript',
    vue: 'Vue',
    py: 'Python',
    swift: 'Swift',
    kotlin: 'Kotlin',
    java: 'Java',
    c: 'C',
    cpp: 'C++',
    objc: 'Objective-C',
    go: 'Go',
    rust: 'Rust',
    ruby: 'Ruby',
    php: 'PHP',
    csharp: 'C#',
    html: 'HTML',
    css: 'CSS',
    sh: 'Shell',
    md: 'Markdown',
    txt: 'Text',
    docker: 'Docker',
    git: 'Git',
    make: 'Make',
};
export const lang_name = (lang: string): string => LANG_NAMES[lang] ?? lang.toUpperCase();

const fmt_count = (count: number, one: string): string => `${count.toLocaleString('en-US')} ${one}${count === 1 ? '' : 's'}`;
export const fmt_lines = (lines: number): string => fmt_count(lines, 'line');
export const fmt_files = (files: number): string => fmt_count(files, 'file');

/** A share as whole percent; a small one that is there is never `0%`. */
export function fmt_share(part: number, whole: number): string {
    const percent = whole > 0 ? (part / whole) * 100 : 0;
    return percent > 0 && percent < 1 ? '<1%' : `${Math.round(percent)}%`;
}

/** Every word of `query` is somewhere in the path. */
export function path_matches(path: string, query: string): boolean {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const text = path.toLowerCase();
    return words.every((word) => text.includes(word));
}

/** The page's address after `#`, so Back zooms out and a link opens on the same place. */
export interface CodeAddress {
    repo: string;
    dir: string;
    file: string;
}
export function parse_address(hash: string): CodeAddress {
    const read = new URLSearchParams(hash.replace(/^#/, ''));
    return { repo: read.get('repo') ?? '', dir: read.get('dir') ?? '', file: read.get('file') ?? '' };
}
export function address_hash(address: CodeAddress): string {
    const named = Object.entries(address).filter(([, value]) => value !== '');
    return `#${new URLSearchParams(named).toString()}`;
}
