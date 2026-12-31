import type { RackSession } from './multi-terminal-layout.ts';
import { target_zone } from './agent-zone-logic.ts';

export const FX_KEY = 'tldrack:terminal-fx-v1';
const native = { heat: 0, focus: 0, context: 0, heartbeat: 0, ripple: 0, transition: 0, glow: 0, scan: 0, circuit: 0 };
export type FxLevels = typeof native;
export const FX_PRESETS = {
    native,
    precision: { ...native, heat: 68, focus: 52, context: 72 },
    mission: { ...native, heat: 56, context: 80, heartbeat: 82, ripple: 68 },
    phosphor: { ...native, glow: 70, heat: 44, scan: 24 },
    retro: { ...native, glow: 58, scan: 86, transition: 55 },
    cyberdeck: { ...native, heartbeat: 70, context: 60, ripple: 86, transition: 92, circuit: 95, scan: 36, glow: 22 },
};
export type FxPreset = keyof typeof FX_PRESETS | 'custom';
export interface TerminalFxOptions {
    preset: FxPreset;
    intensity: number;
    custom: FxLevels;
}

function percent(value: unknown, fallback: number): number {
    return typeof value === 'number' && Number.isFinite(value) ? Math.max(0, Math.min(100, Math.round(value))) : fallback;
}

export function parse_fx(raw: string | null): TerminalFxOptions {
    let data;
    try {
        data = JSON.parse(raw ?? 'null');
    } catch {
        data = null;
    }
    const preset = data?.preset;
    const custom = { ...FX_PRESETS.mission };
    for (const key of Object.keys(custom) as (keyof FxLevels)[]) custom[key] = percent(data?.custom?.[key], custom[key]);
    return {
        preset: typeof preset === 'string' && (preset === 'custom' || Object.hasOwn(FX_PRESETS, preset)) ? (preset as FxPreset) : 'native',
        intensity: percent(data?.intensity, 80),
        custom,
    };
}

export function load_fx(): TerminalFxOptions {
    try {
        return parse_fx(localStorage.getItem(FX_KEY));
    } catch {
        return parse_fx(null);
    }
}

/** False when this browser stored nothing. */
export function save_fx(options: TerminalFxOptions): boolean {
    try {
        localStorage.setItem(FX_KEY, JSON.stringify(options));
        return true;
    } catch {
        return false;
    }
}

export function fx_levels(options: TerminalFxOptions): FxLevels {
    return options.preset === 'custom' ? options.custom : FX_PRESETS[options.preset];
}

/** One effect moved by hand: the levels in use, with that one changed, are the Custom preset from then on. */
export function with_fx_level(options: TerminalFxOptions, effect: keyof FxLevels, level: number): TerminalFxOptions {
    return { ...options, preset: 'custom', custom: { ...fx_levels(options), [effect]: level } };
}

export function fx_active(options: TerminalFxOptions): boolean {
    return options.intensity > 0 && Object.values(fx_levels(options)).some(Boolean);
}

export function fx_signal(row?: RackSession | null) {
    const failure = !!row?.stop_failure || !!row?.exited?.code;
    const waiting = row?.state === 'attention' || !!row?.waiting_decisions;
    const zone = row ? target_zone(row.state, row.activity) : 'desk';
    const done = row?.state === 'done' || row?.exited?.code === 0;
    const pulse = failure ? 'error' : waiting ? 'waiting' : done ? 'done' : zone;
    const used = row?.context_left == null ? 0 : 100 - row.context_left;
    return {
        pulse,
        speed: pulse === 'waiting' ? 0.65 : pulse === 'tests' ? 1.1 : pulse === 'thinking' ? 0.23 : zone !== 'desk' ? 0.8 : 0,
        color: pulse === 'error' ? '#ff506b' : waiting ? '#ffc158' : done ? '#72ffb1' : zone === 'tests' ? '#bd95ff' : '#47e5ff',
        pressure: used < 50 ? null : used < 75 ? '#42dafa' : used < 90 ? '#ffb344' : '#ff435a',
    };
}
