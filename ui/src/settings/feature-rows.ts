/**
 * One switch of the FEATURES tab as a dense row: a short name, the cost as a readout, the switch.
 * The sentences the bridge sends for a feature (`features-client.ts` owns them) move to the row's
 * title and to the detail a press on its name opens. Nothing is dropped. Pure.
 *
 * THE COST READOUT IS READ OUT OF THE COST SENTENCE. The bridge sends no short form of a cost, and
 * a key is opaque to the page, so `cost_readout` takes the one thing a glance needs from the
 * sentence itself: a cadence (`every 5 s`), a size (`2 GB`), or the moment the cost falls
 * (`COST_MOMENTS`: the exact phrases `bridge/tldrack/features.py` prints today). A sentence in no
 * shape it knows shows no readout. The readout is the FIRST thing the sentence names, so a
 * condition after it (`while the section is open`) is not in it: the whole sentence is the
 * readout's title and the row's detail, and is never rewritten.
 */
import type { RackPrefs } from '../config/rack-prefs.ts';
import { DEFAULT_RACK_PREFS, LITE_RACK_PREFS } from '../config/rack-prefs.ts';
import { without_code_marks } from '../update/update-status.ts';
import { RESTART_COMMAND, default_changes, lite_changes, waits_for_restart, type Feature } from './features-client.ts';

const UNITS: Readonly<Partial<Record<string, string>>> = { s: 's', sec: 's', second: 's', min: 'min', minute: 'min', h: 'h', hour: 'h' };

/** A cost with no number in it: when it falls, by the phrase that says so. First match wins. */
const COST_MOMENTS: ReadonlyArray<[RegExp, (found: RegExpExecArray) => string]> = [
    [/\beach time \w+ moves\b/, () => 'ON MOVE'],
    [/\bwhile a rack page is open\b/, () => 'PAGE OPEN'],
    [/\bwhen the bridge starts\b/, () => 'AT START'],
    [/\bper ([a-z]+)\b/, (found) => `PER ${(found[1] ?? '').toUpperCase()}`],
    // A plugin the bridge knows nothing about: its cost is not known, and the row says that much.
    [/^Whatever\b/, () => '?'],
];

/**
 * `Hashes the source every 5 s.` → `↻ 5 s`; `About 2 GB of disk…` → `2 GB`; `A model call per
 * audit…` → `PER AUDIT`; a sentence in no known shape → ''.
 */
export function cost_readout(cost: string): string {
    const cadence = /\bevery (\d+(?:\.\d+)?) ?(s|sec|second|min|minute|h|hour)s?\b/i.exec(cost);
    if (cadence) return `↻ ${cadence[1]} ${UNITS[(cadence[2] ?? '').toLowerCase()] ?? cadence[2]}`;
    const size = /\b(\d+(?:\.\d+)?) ?(GB|MB|TB)\b/.exec(cost);
    if (size) return `${size[1]} ${size[2]}`;
    for (const [shape, readout] of COST_MOMENTS) {
        const found = shape.exec(cost);
        if (found) return readout(found);
    }
    return '';
}

/** One sentence of a row's detail. `label` is empty for the sentence that says what the part does. */
export interface DetailLine {
    label: string;
    /** May carry the bridge's backtick marks (`BridgeSentence.vue` draws them). */
    text: string;
}

/** A feature's sentences, in the order the page has always shown them. */
export function feature_lines(feature: Feature): DetailLine[] {
    const lines: DetailLine[] = [
        { label: '', text: feature.does },
        { label: 'Costs', text: feature.cost },
        { label: 'Without it', text: feature.without },
    ];
    if (waits_for_restart(feature)) lines.push({ label: 'Applies', text: `at the next start: \`${RESTART_COMMAND}\`` });
    else if (feature.applies === 'restart') lines.push({ label: 'Applies', text: 'at the bridge’s next start' });
    return lines.filter((line) => line.text !== '');
}

/** Detail lines as one plain title: a line each, its label first. */
export function lines_tip(lines: readonly DetailLine[]): string {
    return lines.map((line) => without_code_marks(line.label ? `${line.label}: ${line.text}` : line.text)).join('\n');
}

export interface GroupTally {
    on: number;
    total: number;
    /** Switches whose saved answer waits for the bridge's next start. */
    pending: number;
    /** True when every switch in the group is read once, at start. */
    restart_only: boolean;
}

export function group_tally(features: readonly Feature[]): GroupTally {
    return {
        on: features.filter((feature) => feature.on).length,
        total: features.length,
        pending: features.filter(waits_for_restart).length,
        restart_only: features.length > 0 && features.every((feature) => feature.applies === 'restart'),
    };
}

export type PresetId = 'lite' | 'defaults';

/** What one preset would move right now: this browser's half, then the bridge's. */
export interface PresetPlan {
    /** `3D office off`, `Office quality LIGHT`… */
    browser: string[];
    /** The titles of the bridge switches it would turn off, and on. */
    bridge_off: string[];
    bridge_on: string[];
    /** False when the bridge's switches were not read: the plan then covers this browser alone. */
    bridge_read: boolean;
    moves: number;
}

const on_off = (on: boolean): string => (on ? 'on' : 'off');

export function preset_plan(preset: PresetId, prefs: RackPrefs, features: readonly Feature[] | null): PresetPlan {
    const target = preset === 'lite' ? LITE_RACK_PREFS : DEFAULT_RACK_PREFS;
    const browser: string[] = [];
    if (prefs.office !== target.office) browser.push(`3D office ${on_off(target.office)}`);
    if (prefs.office_quality !== target.office_quality) browser.push(`Office quality ${target.office_quality.toUpperCase()}`);
    if (prefs.motion !== target.motion) browser.push(`Motion ${on_off(target.motion)}`);
    if (prefs.effects !== target.effects) browser.push(`Shader effects ${on_off(target.effects)}`);
    const list = features ?? [];
    const changes = preset === 'lite' ? lite_changes(list) : default_changes(list);
    const moved = list.filter((feature) => feature.key in changes && changes[feature.key] !== feature.on);
    const bridge_off = moved.filter((feature) => feature.on).map((feature) => feature.title);
    const bridge_on = moved.filter((feature) => !feature.on).map((feature) => feature.title);
    return { browser, bridge_off, bridge_on, bridge_read: features !== null, moves: browser.length + moved.length };
}

/** What each preset is, in the page's words: the head of its button's title. */
const PRESET_ABOUT: Readonly<Record<PresetId, string>> = {
    lite: 'LITE is the rack with its costly parts off: no office and no motion in this browser, and the bridge’s LITE switches off. The rows, the terminal and the agents all still work.',
    defaults:
        'DEFAULTS is the rack as it ships: everything in this browser, and every bridge switch at its default. That is on for all but a part that acts with no click (auto-update) or reaches off this machine unasked (the update check).',
};

/** The preset button's title: what it is, exactly what a press would change now, and that it takes two. */
export function preset_tip(preset: PresetId, plan: PresetPlan): string {
    const parts: string[] = [];
    if (plan.browser.length) parts.push(`This browser: ${plan.browser.join(', ')}.`);
    if (plan.bridge_off.length) parts.push(`Bridge, off: ${plan.bridge_off.join(', ')}.`);
    if (plan.bridge_on.length) parts.push(`Bridge, on: ${plan.bridge_on.join(', ')}.`);
    const now = plan.moves === 0 ? 'Already in place: a press changes nothing.' : `A press changes ${plan.moves}. ${parts.join(' ')}`;
    const unread = plan.bridge_read ? '' : ' The bridge’s switches were not read, so a press sets this browser alone.';
    return `${PRESET_ABOUT[preset]}\n${now}${unread}\nBoth halves are set in one press. Press twice.`;
}
