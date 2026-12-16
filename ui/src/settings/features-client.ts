/**
 * The page's side of the bridge's feature switches: `GET /features`, `POST /features`. What a
 * switch is, the two kinds (`now`, `restart`) and why a page may only ever switch a part off or
 * back on: owned by `bridge/tldrack/features.py` — see the note there.
 *
 * A PLUGIN ROW ALSO SAYS HOW IT FARED (`state`, `error`, `mounted_as`, `needs_setting`,
 * `enable_key`, `setting_said`), and the view names the plugins the bridge mounts itself
 * (`builtins`). All seven are readouts, so none of them can cost a row: a bridge that predates
 * them sends none, a word this page does not know reads as null, and the switch is drawn either
 * way. What each state means: owned by `bridge/tldrack/plugin_states.py`; `needs_setting`,
 * `enable_key` and `setting_said`: by `bridge/tldrack/features.py`.
 *
 * ONE BAD ROW DOES NOT BLANK THE LIST. A row this page cannot read is dropped and counted
 * (`unreadable`), so a switch a newer bridge describes differently costs that one row, and the
 * page says how many it left out. The envelope itself is strict: no `features` array is no view.
 *
 * `key` is opaque here, and so is `enable_key`. The page sends back exactly the string it was
 * given and never builds one.
 */
import { z } from 'zod';

import { bridge_read, bridge_write, type BridgeResult } from './bridge-call.ts';

export const FEATURE_APPLIES = ['now', 'restart'] as const;
export type FeatureApplies = (typeof FEATURE_APPLIES)[number];

/** What became of a plugin's directory at the bridge's last start. */
export const PLUGIN_STATES = ['loaded', 'idle', 'off', 'failed', 'skipped'] as const;
export type PluginLoadState = (typeof PLUGIN_STATES)[number];

/** What the settings file on disk says of a plugin's own `enabled`, in the bridge's four words. */
export const SETTING_SAID = ['yes', 'no', 'silent', 'unreadable'] as const;
export type SettingSaid = (typeof SETTING_SAID)[number];

const WORD_CHARS = 120;
/** A readout: any value is taken, and one that is not a short non-empty string reads as null. */
const short_word = z
    .unknown()
    .transform((text): string | null => (typeof text === 'string' && text !== '' ? text.slice(0, WORD_CHARS) : null))
    .optional();
const load_state = z
    .unknown()
    .transform((word): PluginLoadState | null => PLUGIN_STATES.find((known) => known === word) ?? null)
    .optional();
const said_word = z
    .unknown()
    .transform((word): SettingSaid | null => SETTING_SAID.find((known) => known === word) ?? null)
    .optional();
/** A key to send back as given: a short non-empty string whole, or null. Never cut: a cut key is another key. */
const opaque_key = z
    .unknown()
    .transform((key): string | null => (typeof key === 'string' && key !== '' && key.length <= WORD_CHARS ? key : null))
    .optional();
/** A readout that is yes, no, or not said. */
const yes_no = z
    .unknown()
    .transform((value): boolean | null => (typeof value === 'boolean' ? value : null))
    .optional();

const sentence = z.string().max(600);
const feature_schema = z.object({
    key: z.string().min(1).max(120),
    group: z.string().min(1).max(40),
    title: z.string().min(1).max(120),
    does: sentence,
    cost: sentence,
    without: sentence,
    on: z.boolean(),
    applies: z.enum(FEATURE_APPLIES),
    pending: z.boolean(),
    lite: z.boolean(),
    /** What a bridge with no stored switches runs it as. A bridge that predates the key ran everything. */
    default: z.boolean().optional().default(true),
    /** A plugin row's load state. Absent on any other row and from a bridge that predates it. */
    state: load_state,
    /** Failed: the exception's class name. Skipped: the plugin name another directory took. */
    error: short_word,
    /** Loaded or idle: the name it mounted under, `/plugin/<mounted_as>/`, and the name of its object in `settings.json`. */
    mounted_as: short_word,
    /** True while the plugin's own setting keeps it from running: neither the settings file on disk now nor the page has said yes. Null for a plugin with no such setting. */
    needs_setting: yes_no,
    /** The key that says that yes from this page, written true by the same route as a switch. Null when only the settings file can say it, and from a bridge that predates it. */
    enable_key: opaque_key,
    /** What the settings file says of that setting now: yes, no (any value but true), silent, or a file the bridge cannot read. Null for a plugin with no such setting, and from a bridge that predates it. */
    setting_said: said_word,
});
export type Feature = z.infer<typeof feature_schema>;

export interface FeaturesView {
    features: Feature[];
    /** The bridge's own sentence when its stored switches were unreadable, else null. */
    error: string | null;
    /** Rows the bridge sent that this page could not read. */
    unreadable: number;
    /** The plugins the bridge mounts itself: no directory, so no switch. Empty from a bridge that predates the key. */
    builtins: string[];
}

const MAX_BUILTINS = 50;

/** `builtins` as sent → the names this page will draw. Anything that is not a list of short names is no names. */
function builtin_names(raw: unknown): string[] {
    if (!Array.isArray(raw)) return [];
    const names = raw.filter((name): name is string => typeof name === 'string' && name !== '' && name.length <= WORD_CHARS);
    return [...new Set(names)].slice(0, MAX_BUILTINS);
}

const features_schema = z
    .object({ features: z.array(z.unknown()).max(500), error: z.string().max(600).nullish(), builtins: z.unknown().optional() })
    .transform((raw): FeaturesView => {
        const features: Feature[] = [];
        const seen = new Set<string>();
        for (const row of raw.features) {
            const parsed = feature_schema.safeParse(row);
            // A repeated key would give two switches one answer: the first row stands.
            if (!parsed.success || seen.has(parsed.data.key)) continue;
            seen.add(parsed.data.key);
            features.push(parsed.data);
        }
        return {
            features,
            error: raw.error || null,
            unreadable: raw.features.length - features.length,
            builtins: builtin_names(raw.builtins),
        };
    });

/** A `/features` body → the view, or null when it is not one. */
export function parse_features(body: unknown): FeaturesView | null {
    const parsed = features_schema.safeParse(body);
    return parsed.success ? parsed.data : null;
}

/** Why a plugin's switch waits: said once here, for the PLUGINS tab's head and its door on FEATURES. */
export const PLUGINS_ABOUT = 'A plugin is mounted when the bridge starts, so a switch waits for the next start.';

/** The groups the bridge names today, in page order. A group it adds later is drawn after them, under its own name. */
const KNOWN_GROUPS: ReadonlyArray<{ id: string; title: string; about: string }> = [
    { id: 'bridge', title: 'The bridge', about: 'Loops the bridge runs by itself. A change lands on the loop’s next tick.' },
    { id: 'plugins', title: 'Plugins', about: PLUGINS_ABOUT },
];

export interface FeatureGroup {
    id: string;
    title: string;
    about: string;
    features: Feature[];
}

export function group_features(features: readonly Feature[]): FeatureGroup[] {
    const groups: FeatureGroup[] = KNOWN_GROUPS.map((group) => ({ ...group, features: [] }));
    for (const feature of features) {
        let group = groups.find((candidate) => candidate.id === feature.group);
        if (!group) {
            group = { id: feature.group, title: feature.group, about: '', features: [] };
            groups.push(group);
        }
        group.features.push(feature);
    }
    return groups.filter((group) => group.features.length > 0);
}

/**
 * How a restart is spelled in a terminal. A restart is the operator's call, and nothing on the page
 * makes one unasked. PLUGINS offers it as a button pressed twice (`PluginsTab.vue`: the bridge then
 * restarts itself, `POST /update`), and FEATURES links there. A card that needs a restart the
 * bridge cannot be asked for (a bridge that predates the card's route, or cannot restart itself)
 * shows this line with its COPY (`RestartCommand.vue`).
 */
export const RESTART_COMMAND = 'tldrack kill && tldrack up';

/** True for a switch whose saved answer the running bridge has not taken yet: it waits for a restart. */
export function waits_for_restart(feature: Feature): boolean {
    return feature.applies === 'restart' && feature.pending;
}

/** LITE's half for the bridge: every switch the bridge marks `lite`, off. */
export function lite_changes(features: readonly Feature[]): Record<string, boolean> {
    return Object.fromEntries(features.filter((feature) => feature.lite).map((feature) => [feature.key, false]));
}

/**
 * DEFAULTS' half for the bridge: every switch at its own default, which is a bridge with no
 * stored switches. That is on for nearly all of them and OFF for a part that acts on the machine
 * with no click (auto-update), so DEFAULTS never switches one of those on behind the operator.
 */
export function default_changes(features: readonly Feature[]): Record<string, boolean> {
    return Object.fromEntries(features.map((feature) => [feature.key, feature.default]));
}

/** How many of `changes` would move a switch: 0 means the preset is already in place. */
export function changes_needed(features: readonly Feature[], changes: Readonly<Record<string, boolean>>): number {
    return features.filter((feature) => feature.key in changes && changes[feature.key] !== feature.on).length;
}

export function fetch_features(): Promise<BridgeResult<FeaturesView>> {
    return bridge_read('/features', features_schema, 'a feature list');
}

/** Set switches by key. The reply is the whole view after the write. */
export function set_features(changes: Readonly<Record<string, boolean>>): Promise<BridgeResult<FeaturesView>> {
    return bridge_write('/features', { set: changes }, features_schema, 'a feature list');
}
