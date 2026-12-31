/**
 * The layout choices one browser keeps: each one's storage key, its parser (the default for whatever it does not know) and the
 * choices as a menu lists them. `use-rack-layout.ts` holds them reactive for a page, and `settings/browser-settings.ts` lists them.
 */
import { CANVAS_LAYOUT_KEY, CANVAS_PLACEMENTS, parse_canvas_layout, type CanvasLayout } from './agent-canvas.ts';

export type SessionView = 'list' | 'graph';
export type SessionStats = 'on' | 'off';
export type Density = 'comfortable' | 'compact' | 'dense';

export interface LayoutChoice<T extends string> {
    storage_key: string;
    parse: (value: string | null) => T;
    labels: Readonly<Record<T, string>>;
}

export const RACK_LAYOUT = {
    session_view: {
        storage_key: 'tldrack:rack-view',
        parse: (value): SessionView => (value === 'graph' ? 'graph' : 'list'),
        labels: { list: 'List', graph: 'Graph' },
    } satisfies LayoutChoice<SessionView>,
    session_stats: {
        storage_key: 'tldrack:rack-session-stats',
        parse: (value): SessionStats => (value === 'on' ? 'on' : 'off'),
        labels: { off: 'Off', on: 'On' },
    } satisfies LayoutChoice<SessionStats>,
    density: {
        storage_key: 'tldrack:rack-density',
        parse: (value): Density => (value === 'comfortable' || value === 'compact' ? value : 'dense'),
        labels: { comfortable: 'Comfortable', compact: 'Compact', dense: 'Extra compact' },
    } satisfies LayoutChoice<Density>,
    canvas_layout: {
        storage_key: CANVAS_LAYOUT_KEY,
        parse: parse_canvas_layout,
        labels: CANVAS_PLACEMENTS,
    } satisfies LayoutChoice<CanvasLayout>,
};
