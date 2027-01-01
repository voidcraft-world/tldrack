/**
 * The settings page's tabs, the URL hash that names one, and the links to the pages beside it.
 * Pure, so the tab strip's rules run under bare `node --test`.
 *
 * THE HASH IS THE DEEP LINK. `settings.html#features` opens on FEATURES, which is how the rack
 * (or a README) points at one tab. An unknown or empty hash is the first tab, never an error.
 */
import {
    DECISIONS_PAGE,
    DIAGRAM_PAGE,
    EVALS_PAGE,
    OFFICE_PAGE,
    PLANS_PAGE,
    PLAYBOOKS_PAGE,
    RACK_PAGE,
    REVIEW_PAGE,
    STATS_PAGE,
    CODE_MAP_PAGE,
    TRAINING_PAGE,
} from '../config/pages.ts';

export const SETTINGS_TABS = [
    { id: 'directories', label: 'Directories', group: 'Launch', title: 'Folder paths and the default project for new sessions' },
    { id: 'profiles', label: 'Profiles', group: 'Launch', title: 'Accounts, weekly usage, pause and resume, Auto' },
    { id: 'models', label: 'Models', group: 'Launch', title: 'Claude and Codex model and reasoning effort defaults' },
    {
        id: 'layout',
        label: 'Rack & canvas',
        group: 'This browser',
        title: 'List or graph view, session density, stats and canvas placement',
    },
    { id: 'appearance', label: 'Terminal', group: 'This browser', title: 'Appearance, font size, typeface, renderer and theme' },
    {
        id: 'terminal-fx',
        label: 'Terminal FX',
        group: 'This browser',
        title: 'Presets, shaders, output heat, focus lens, heartbeat, glow and scanlines',
    },
    { id: 'setup', label: 'Setup & updates', group: 'System', title: 'Machine health, doctor, install hooks, Laya and bridge updates' },
    {
        id: 'features',
        label: 'Features',
        group: 'System',
        title: 'Presets, Lite, 3D office quality, shader effects, motion, phone pushes, rack metrics, next step suggester, shared memory and script runner',
    },
    {
        id: 'plugins',
        label: 'Plugins',
        group: 'System',
        title: 'Load or enable plugins, worktree, coordinator, devices, agent canvas and restart the bridge',
    },
    {
        id: 'help',
        label: 'Help & tools',
        group: 'System',
        title: 'How the rack works, diagram, review, office, evals, training, plans, playbooks, decisions, stats, lines of code and keyboard shortcuts',
    },
] as const;

export type SwitchTitles = Partial<Record<SettingsTabId, string[]>>;

export function matching_tabs(query: string, switches: SwitchTitles = {}) {
    const words = query.toLowerCase().trim().split(/\s+/);
    return SETTINGS_TABS.filter(({ id, label, group, title }) => {
        const text = [label, group, title, ...(switches[id] ?? [])].join(' ').toLowerCase();
        return words.every((word) => text.includes(word));
    });
}

export const LAST_TAB = 'tldrack:settings-section';

export type SettingsTabId = (typeof SETTINGS_TABS)[number]['id'];

export const DEFAULT_TAB: SettingsTabId = SETTINGS_TABS[0].id;

/** `location.hash` (with or without its `#`) → the tab it names, else the first tab. */
export function tab_from_hash(hash: string): SettingsTabId {
    const name = hash.replace(/^#/, '').toLowerCase();
    return SETTINGS_TABS.find((tab) => tab.id === name)?.id ?? DEFAULT_TAB;
}

export function tab_hash(id: SettingsTabId): string {
    return `#${id}`;
}

/**
 * The tab a key moves focus to, or null when the key is not the strip's: the arrow keys wrap,
 * Home and End jump. (A tab strip takes ONE tab stop, and the arrows move inside it.)
 */
export function tab_for_key(current: SettingsTabId, key: string): SettingsTabId | null;
export function tab_for_key<Id extends string>(current: Id, key: string, tabs: readonly { id: Id }[]): Id | null;
export function tab_for_key(current: string, key: string, tabs: readonly { id: string }[] = SETTINGS_TABS): string | null {
    const index = tabs.findIndex((tab) => tab.id === current);
    if (index < 0) return null;
    const count = tabs.length;
    if (key === 'ArrowRight' || key === 'ArrowDown') return tabs[(index + 1) % count].id;
    if (key === 'ArrowLeft' || key === 'ArrowUp') return tabs[(index - 1 + count) % count].id;
    if (key === 'Home') return tabs[0].id;
    if (key === 'End') return tabs[count - 1].id;
    return null;
}

export interface PageLink {
    label: string;
    title: string;
    href: string;
}

/**
 * The pages beside this one, each resolved against this page's own address so they land on
 * whatever origin and path served it. The names: owned by `config/pages.ts` — see the note there.
 * An address that is not a URL yields no links.
 */
export function page_links(page_href: string): PageLink[] {
    const pages: ReadonlyArray<Omit<PageLink, 'href'> & { page: string }> = [
        { label: 'Back to rack', title: 'Back to the agent rack', page: RACK_PAGE },
        { label: 'Agent office', title: 'View sessions at their desks in 3D', page: OFFICE_PAGE },
        { label: 'Laya review', title: 'Laya review: grade the local model’s verdicts', page: REVIEW_PAGE },
        { label: 'Diagram', title: 'How the rack works, one diagram per tab', page: DIAGRAM_PAGE },
        { label: 'Evals', title: 'The eval results', page: EVALS_PAGE },
        { label: 'Training', title: 'Compare Laya snapshots and review training results', page: TRAINING_PAGE },
        { label: 'Plans', title: 'Find, create or import a plan', page: PLANS_PAGE },
        // Listed with the switch off too: the page itself says it is off, and links to the switch.
        { label: 'Playbooks', title: 'The procedures you repeat (experimental, off by default)', page: PLAYBOOKS_PAGE },
        { label: 'Decisions', title: 'Review and answer pending decisions from leads', page: DECISIONS_PAGE },
        { label: 'Stats', title: 'What TLDRack itself uses: model calls, Laya calls, CPU and memory', page: STATS_PAGE },
        { label: 'Code', title: 'Your repositories drawn by lines of code', page: CODE_MAP_PAGE },
    ];
    try {
        return pages.map(({ page, ...link }) => ({ ...link, href: new URL(page, page_href).href }));
    } catch {
        return [];
    }
}
