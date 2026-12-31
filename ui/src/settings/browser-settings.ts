/**
 * Every setting that this browser keeps for itself, one entry each: the browser's half of the list that `tldrack settings`
 * prints (the bridge's half: `bridge/tldrack/settings_catalogue.py`).
 *
 * AN ENTRY OWNS NO VALUE. It reads and writes through the module that has always owned the setting (`rack-prefs.ts`,
 * `rack-layout.ts`, `terminal-render-options.ts`, `terminal-fx.ts`), whose parser and default it uses. What an entry does own is
 * the setting's WORDS: the tabs draw its title and its sentences from here.
 *
 * A NEW CONTROL NEEDS AN ENTRY HERE, or one in the bridge's catalogue: `tests/unit/settings-complete.test.ts` fails without it.
 *
 * WHO CHANGES ONE. The operator, with its control; or the operator, with the card of an agent's request, in the browser that
 * was asked (`apply_browser_lines`, called by `agent-rack/settings-requests-client.ts` alone). A write reaches the other tabs as a
 * `storage` event, which a browser sends to every document but the writer. So a write from the card tells its own page the
 * same way, and every control and pane on it follows as it would in another tab.
 *
 * IN CATALOGUE ORDER, NOT THE ORDER ASKED. A Terminal FX level makes the preset Custom, so the preset comes first. Each line is
 * read back once all are written, and one that another line has moved again says so.
 *
 * Free of the DOM at import: it runs under bare `node --test`.
 */
import type { BrowserSetting, SettingValue } from '@tldrack/schemas/settings.ts';

import { RACK_LAYOUT, type LayoutChoice } from '../agent-rack/rack-layout.ts';
import { DEFAULT_RACK_PREFS, RACK_PREFS_KEY, load_rack_prefs, save_rack_prefs, type RackPrefs } from '../config/rack-prefs.ts';
import {
    FX_KEY,
    FX_PRESETS,
    fx_levels,
    load_fx,
    parse_fx,
    save_fx,
    with_fx_level,
    type FxLevels,
    type FxPreset,
} from '../engine/terminal/terminal-fx.ts';
import { is_proportional_font_installed } from '../engine/terminal/terminal-fonts.ts';
import {
    DEFAULT_RENDER_OPTIONS,
    MAX_TERMINAL_FONT_SIZE,
    MIN_TERMINAL_FONT_SIZE,
    RENDER_OPTIONS_STORAGE_KEY,
    TERMINAL_FONT_FAMILIES,
    TERMINAL_RENDERERS,
    TERMINAL_THEME_IDS,
    clamp_render_options,
    load_render_options,
    offered_font_families,
    save_render_options,
    type TerminalRenderOptions,
} from '../engine/terminal/terminal-render-options.ts';
import type { DetailLine } from './feature-rows.ts';

type Choices = NonNullable<BrowserSetting['choices']>;

export interface BrowserEntry extends Pick<BrowserSetting, 'title' | 'tab' | 'kind' | 'min' | 'max'> {
    /** What it does, as the tab prints it. The list has the same sentences on one line. */
    lines: readonly DetailLine[];
    cost?: string;
    choices?: () => Choices;
    /** The storage key that a write moves. */
    storage_key: string;
    default: SettingValue;
    read: () => SettingValue;
    write: (value: SettingValue) => void;
}

const plain = (text: string): DetailLine[] => [{ label: '', text }];

// ── rack and canvas ──────────────────────────────────────────────────────────

function read_stored(key: string): string | null {
    try {
        return localStorage.getItem(key);
    } catch {
        return null;
    }
}

/** A layout choice with its own menu. */
function layout_choice<T extends string>(choice: LayoutChoice<T>, title: string, does: string): BrowserEntry {
    const { storage_key, parse, labels } = choice;
    return {
        title,
        tab: 'layout',
        kind: 'choice',
        lines: plain(does),
        choices: () => Object.entries<string>(labels).map(([value, label]) => ({ value, label })),
        storage_key,
        default: parse(null),
        read: () => parse(read_stored(storage_key)),
        write: (value) => localStorage.setItem(storage_key, parse(String(value))),
    };
}

// ── this browser's own switches ──────────────────────────────────────────────

function pref_entry(name: keyof RackPrefs, title: string, lines: readonly DetailLine[], more: Partial<BrowserEntry> = {}): BrowserEntry {
    return {
        title,
        tab: 'features',
        kind: 'switch',
        lines,
        storage_key: RACK_PREFS_KEY,
        default: DEFAULT_RACK_PREFS[name],
        read: () => load_rack_prefs()[name],
        write: (value) => void save_rack_prefs({ ...load_rack_prefs(), [name]: value }),
        ...more,
    };
}

// ── the terminal's look ──────────────────────────────────────────────────────

function render_entry(
    name: 'font_size' | 'renderer' | 'theme',
    title: string,
    does: string,
    more: Pick<BrowserEntry, 'kind' | 'choices' | 'min' | 'max'>
): BrowserEntry {
    return {
        title,
        tab: 'appearance',
        lines: plain(does),
        storage_key: RENDER_OPTIONS_STORAGE_KEY,
        default: DEFAULT_RENDER_OPTIONS[name],
        read: () => load_render_options()[name],
        write: (value) => write_render({ [name]: value }),
        ...more,
    };
}

function write_render(patch: Partial<Record<keyof TerminalRenderOptions, SettingValue>>): void {
    save_render_options(clamp_render_options({ ...load_render_options(), ...patch }));
}

export const RENDERER_LABELS = { webgl: 'webgl (GPU)', canvas: 'canvas', dom: 'dom' } as const;

/** Measured once per page: the answer costs a layout, and the settings are compared every few seconds. */
let fonts: { label: string; stack: string }[] | null = null;
function offered_fonts(): { label: string; stack: string }[] {
    if (fonts) return fonts;
    const found = offered_font_families(is_proportional_font_installed).filter((font) => !font.disabled);
    if (typeof document !== 'undefined' && document.body) fonts = found;
    return found;
}

/** The menu's name of the typeface in use. One that the menu does not have is named by its own font stack. */
function font_name(stack: string): string {
    return offered_fonts().find((font) => font.stack === stack)?.label ?? stack;
}

// ── terminal effects ─────────────────────────────────────────────────────────

export const FX_PRESET_WORDS: Readonly<Record<FxPreset, readonly [name: string, does: string]>> = {
    native: ['Native', 'Keep the terminal exactly as it is.'],
    precision: ['Precision', 'Follow recent output, highlight lines under the pointer and watch context usage.'],
    mission: ['Mission Control', 'Track activity at the edges, highlight new output and see command results.'],
    phosphor: ['Phosphor', 'Add a soft glow to the lettering and a fading trail at the latest write.'],
    retro: ['Retro', 'Layer scanlines and darkened corners over glowing text.'],
    cyberdeck: ['Cyberdeck', 'Light up circuit traces along the edges and sweep the screen when switching sessions.'],
    custom: ['Custom', 'Adjust each effect independently. Set a level to zero to turn it off.'],
};
export const FX_EFFECT_WORDS: Readonly<Record<keyof FxLevels, readonly [name: string, does: string]>> = {
    heat: ['Output heat', 'Briefly light the cursor row after a write.'],
    focus: ['Focus lens', 'Dim lines away from the pointer.'],
    context: ['Context pressure', 'Tint the edge at 50%, 75% and 90% used.'],
    heartbeat: ['Heartbeat', 'Follow the agent’s state around the border.'],
    ripple: ['Result ripple', 'Mark completion in green and failure in red.'],
    transition: ['Session sweep', 'Sweep across a newly selected session.'],
    glow: ['Phosphor glow', 'Soften the light around bright text.'],
    scan: ['Scanlines', 'Add fine horizontal lines and a vignette.'],
    circuit: ['Circuit traces', 'Draw illuminated paths along the edges.'],
};
const NEEDS_EFFECTS = 'It shows in the rack only while Shader effects is on.';
const LEVEL_IS_CUSTOM = 'A percentage. Setting one makes the preset Custom, from the levels in use.';

function fx_entry(
    more: Pick<BrowserEntry, 'title' | 'kind' | 'lines' | 'default' | 'read' | 'write'> & Partial<BrowserEntry>
): BrowserEntry {
    return { tab: 'terminal-fx', storage_key: FX_KEY, ...(more.kind === 'number' ? { min: 0, max: 100 } : {}), ...more };
}

const fx_level_entries = Object.fromEntries(
    Object.entries(FX_EFFECT_WORDS).map(([key, [name, does]]) => {
        const effect = key as keyof FxLevels;
        return [
            `terminal_fx_${effect}`,
            fx_entry({
                title: `Terminal FX: ${name}`,
                kind: 'number',
                lines: plain(`${does} ${LEVEL_IS_CUSTOM} ${NEEDS_EFFECTS}`),
                default: fx_levels(parse_fx(null))[effect],
                read: () => fx_levels(load_fx())[effect],
                write: (value) => void save_fx(with_fx_level(load_fx(), effect, Number(value))),
            }),
        ];
    })
) as Record<`terminal_fx_${keyof FxLevels}`, BrowserEntry>;

// ── the list ─────────────────────────────────────────────────────────────────

/** By key. The bridge lists each as `browser.<key>`. */
export const BROWSER_SETTINGS = {
    session_view: layout_choice(RACK_LAYOUT.session_view, 'Session view', 'Draws the sessions as a list or as a graph.'),
    density: layout_choice(RACK_LAYOUT.density, 'Density', 'How much room each session row takes.'),
    session_stats: {
        ...layout_choice(RACK_LAYOUT.session_stats, 'Session stats', 'Counts in the rack’s header, its groups and its directories.'),
        kind: 'switch',
        choices: undefined,
        default: RACK_LAYOUT.session_stats.parse(null) === 'on',
        read: () => RACK_LAYOUT.session_stats.parse(read_stored(RACK_LAYOUT.session_stats.storage_key)) === 'on',
        write: (value) => localStorage.setItem(RACK_LAYOUT.session_stats.storage_key, value === true ? 'on' : 'off'),
    } satisfies BrowserEntry as BrowserEntry,
    canvas_placement: layout_choice(
        RACK_LAYOUT.canvas_layout,
        'Canvas placement',
        'Where the agent canvas sits on a wide screen. A narrow one shows it alone.'
    ),

    terminal_font_size: render_entry('font_size', 'Font size', 'In CSS pixels. In the terminal, ⌘/Ctrl with + or − steps it too.', {
        kind: 'number',
        min: MIN_TERMINAL_FONT_SIZE,
        max: MAX_TERMINAL_FONT_SIZE,
    }),
    terminal_renderer: render_entry('renderer', 'Renderer', 'WebGL uses the GPU. Canvas uses the CPU. DOM uses browser text.', {
        kind: 'choice',
        choices: () => TERMINAL_RENDERERS.map((value) => ({ value, label: RENDERER_LABELS[value] })),
    }),
    terminal_typeface: {
        title: 'Typeface',
        tab: 'appearance',
        kind: 'choice',
        lines: plain('JetBrains, Plex and Atkinson come with the rack. Expressway needs your own installed copy.'),
        choices: () => {
            const names = offered_fonts().map((font) => font.label);
            return [...new Set([...names, font_name(load_render_options().font_family)])].map((value) => ({ value, label: value }));
        },
        storage_key: RENDER_OPTIONS_STORAGE_KEY,
        default: TERMINAL_FONT_FAMILIES[0].label,
        read: () => font_name(load_render_options().font_family),
        write: (value) => write_render({ font_family: offered_fonts().find((font) => font.label === value)?.stack ?? null }),
    } satisfies BrowserEntry as BrowserEntry,
    terminal_theme: render_entry('theme', 'Theme', 'The terminal’s colours, all sixteen ANSI slots included.', {
        kind: 'choice',
        choices: () => TERMINAL_THEME_IDS.map((value) => ({ value, label: value.toUpperCase() })),
    }),

    terminal_fx: fx_entry({
        title: 'Terminal FX preset',
        kind: 'choice',
        lines: plain(`Effects drawn over the terminal. ${NEEDS_EFFECTS}`),
        choices: () => Object.entries(FX_PRESET_WORDS).map(([value, [label, note]]) => ({ value, label, note })),
        default: parse_fx(null).preset,
        read: () => load_fx().preset,
        write: (value) => {
            if (value === 'custom' || Object.hasOwn(FX_PRESETS, String(value))) save_fx({ ...load_fx(), preset: value as FxPreset });
        },
    }),
    terminal_fx_intensity: fx_entry({
        title: 'Terminal FX intensity',
        kind: 'number',
        lines: plain(`How strong the preset’s effects are, as a percentage. ${NEEDS_EFFECTS}`),
        default: parse_fx(null).intensity,
        read: () => load_fx().intensity,
        write: (value) => void save_fx({ ...load_fx(), intensity: Number(value) }),
    }),
    ...fx_level_entries,

    office: pref_entry(
        'office',
        '3D office',
        [
            { label: '', text: 'Every agent at a desk, in the rack’s canvas pane.' },
            { label: 'Without it', text: 'The 3D library is never loaded and nothing is drawn per frame.' },
        ],
        { cost: 'A GPU: the scene is drawn on every frame while the office is on screen.' }
    ),
    office_quality: pref_entry(
        'office_quality',
        'Office quality',
        [
            { label: 'Sharp', text: 'supersamples the scene on every frame.' },
            { label: 'Light', text: 'draws the display’s own pixels, about 30 times a second.' },
        ],
        {
            kind: 'choice',
            choices: () => [
                { value: 'sharp', label: 'SHARP', note: 'Supersampled: the sharpest picture, the most GPU' },
                { value: 'light', label: 'LIGHT', note: 'The display’s own pixels, about 30 frames a second' },
            ],
        }
    ),
    motion: pref_entry('motion', 'Motion', [
        { label: '', text: 'The panels’ transitions.' },
        { label: 'Either way', text: 'the scanner on a control that is still working keeps running.' },
    ]),
    effects: pref_entry('effects', 'Shader effects', [
        { label: 'Terminal', text: 'Choose a preset and adjust its intensity in Terminal FX. Native keeps the screen unchanged.' },
        { label: 'Office', text: 'Hover over a team to see dependencies, or choose a thermal view for activity, context or CPU.' },
        {
            label: 'Repo',
            text: 'Merge Singularity sends sparks to the base island when an open PR merges. Reduced motion skips the animation.',
        },
    ]),
};
export type BrowserKey = keyof typeof BROWSER_SETTINGS;

const ENTRIES = Object.entries(BROWSER_SETTINGS) as [BrowserKey, BrowserEntry][];

/** An entry's sentences on one line. */
export function browser_does(entry: BrowserEntry): string {
    return entry.lines.map(({ label, text }) => (label ? `${label}: ${text}` : text)).join(' ');
}

/** What the bridge takes as one plain line: a font stack somebody stored by hand may be none. */
const PLAIN_VALUE_RE = /^(?=.{1,120}$)[!-~]+(?: [!-~]+)*$/;

/** What `POST /settings/browser` is told: every setting, its value now, and what it takes. */
export function browser_settings(): BrowserSetting[] {
    return ENTRIES.flatMap(([key, entry]) => {
        const value = entry.read();
        const listed = entry.kind === 'choice' ? entry.choices?.() : undefined;
        if (listed && !(typeof value === 'string' && PLAIN_VALUE_RE.test(value))) return [];
        const { title, tab, kind, cost, min, max } = entry;
        return [
            {
                key,
                title,
                tab,
                kind,
                value,
                default: entry.default,
                does: browser_does(entry),
                ...(cost ? { cost } : {}),
                ...(listed ? { choices: listed } : {}),
                ...(kind === 'number' ? { min, max } : {}),
            },
        ];
    });
}

// ── applying what the operator accepted ──────────────────────────────────────

export interface AcceptedLine {
    key: BrowserKey | string;
    seen: SettingValue;
    asked: SettingValue;
}
export interface LineResult {
    key: string;
    ok: boolean;
    note: string | null;
}

function takes(entry: BrowserEntry, value: SettingValue): boolean {
    if (entry.kind === 'switch') return typeof value === 'boolean';
    if (entry.kind === 'number') return typeof value === 'number' && value >= (entry.min ?? 0) && value <= (entry.max ?? 0);
    return entry.choices?.().some((choice) => choice.value === value) ?? false;
}

const shown = (value: SettingValue): string => (typeof value === 'boolean' ? (value ? 'on' : 'off') : String(value));

/** Set each line's setting in this browser (the header owns the order), and say how each went, in the order given. */
export function apply_browser_lines(lines: readonly AcceptedLine[]): LineResult[] {
    const why = new Map<string, string>();
    const accepted = new Map(lines.map((line) => [line.key, line]));
    const written: [BrowserEntry, AcceptedLine][] = [];
    for (const line of lines) {
        const entry = ENTRIES.find(([key]) => key === line.key)?.[1];
        const now = entry?.read();
        if (!entry || now === undefined) why.set(line.key, 'this browser has no such setting');
        else if (now !== line.seen) why.set(line.key, `it was ${shown(line.seen)} when asked and is ${shown(now)} now`);
        else if (!takes(entry, line.asked)) why.set(line.key, 'this browser does not offer that value');
    }
    for (const [key, entry] of ENTRIES) {
        const line = accepted.get(key);
        if (!line || why.has(key)) continue;
        try {
            entry.write(line.asked);
            written.push([entry, line]);
        } catch {
            why.set(key, 'this browser did not store it');
        }
    }
    for (const [entry, line] of written) {
        const now = entry.read();
        if (now === line.asked) continue;
        why.set(line.key, now === line.seen ? 'this browser did not store it' : 'another line of this request changed it again');
    }
    for (const storage_key of new Set(written.map(([entry]) => entry.storage_key))) tell_this_page(storage_key);
    return lines.map(({ key }) => ({ key, ok: !why.has(key), note: why.get(key) ?? null }));
}

/** The `storage` event that every other tab gets, for the document that wrote (file header). */
function tell_this_page(key: string): void {
    if (typeof window === 'undefined' || typeof StorageEvent === 'undefined') return;
    window.dispatchEvent(new StorageEvent('storage', { key, newValue: read_stored(key) }));
}

// ── which browser this is ────────────────────────────────────────────────────

const CLIENT_KEY = 'tldrack:settings-client-v1';

/** This browser's id in the bridge's list: random, and kept here. Null where nothing can be kept, so nothing can be asked of it. */
export function browser_client(): string | null {
    try {
        const held = localStorage.getItem(CLIENT_KEY);
        if (held && /^[0-9a-f]{32}$/.test(held)) return held;
        const made = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
        localStorage.setItem(CLIENT_KEY, made);
        return localStorage.getItem(CLIENT_KEY);
    } catch {
        return null;
    }
}

// First match wins: Edge and Opera say Chrome too, and Chrome says Safari.
const BROWSERS: ReadonlyArray<readonly [RegExp, string]> = [
    [/\bEdgi?A?(?:iOS)?\//, 'Edge'],
    [/\bOPR\//, 'Opera'],
    [/\b(?:Firefox|FxiOS)\//, 'Firefox'],
    [/\b(?:HeadlessChrome|Chrome|CriOS)\//, 'Chrome'],
    [/\bSafari\//, 'Safari'],
];
const MACHINES: ReadonlyArray<readonly [RegExp, string]> = [
    [/\biPhone\b/, 'an iPhone'],
    [/\biPad\b/, 'an iPad'],
    [/\bAndroid\b/, 'Android'],
    [/\bMac OS X\b/, 'a Mac'],
    [/\bWindows\b/, 'Windows'],
    [/\bLinux\b/, 'Linux'],
];

/** `Chrome on a Mac`: enough to tell the operator's browsers apart, and nothing that names one. */
export function browser_device(agent: string = typeof navigator === 'undefined' ? '' : navigator.userAgent): string {
    const name = BROWSERS.find(([shape]) => shape.test(agent))?.[1] ?? 'A browser';
    const machine = MACHINES.find(([shape]) => shape.test(agent))?.[1];
    return machine ? `${name} on ${machine}` : name;
}
