/**
 * What the card of an agent's request to change settings draws, and what a press on it sends. Pure.
 *
 * THE CARD SPEAKS IN THE OWNERS' WORDS. A line's title, sentences, cost and marks come from the bridge, which reads them from the
 * setting's owner. Only the reason is the session's.
 *
 * ONE CHANGE is one button that names it. SEVERAL have a tick each and one button with their count. What is ticked at first:
 * every line that can be accepted here and carries no mark. A line that spends, sends or acts alone is ticked by hand.
 *
 * WHAT IS TICKED NEVER GROWS BY ITSELF. The list is read again while the card is open. A line may lose its tick then (its value
 * moved, or it carries a mark now), and none gains one: `first` is what stood ticked when the card appeared.
 */
import type { SettingMark, SettingValue, SettingsRequestLine } from '@tldrack/schemas/settings.ts';

import type { DetailLine } from '../settings/feature-rows.ts';
import type { ShownRequest } from './settings-requests-client.ts';

export type Tone = 'ok' | 'warn' | 'bad' | 'quiet';

export interface Chip {
    label: string;
    title: string;
    tone: Tone;
}

export interface CardRow {
    key: string;
    name: string;
    from: string;
    to: string;
    /** What the name opens to. */
    lines: DetailLine[];
    /** The marks of this change, a restart, and whose browser it is of. */
    chips: Chip[];
    /** A marked line's cost, drawn without a press. */
    cost: string | null;
    /** This page can accept it. */
    can: boolean;
    ticked: boolean;
    /** Why it cannot be accepted here, or how it went. */
    state: { label: string; text: string; tone: Tone } | null;
}

export interface SessionName {
    session: string;
    /** What the rack calls it, beside its name. */
    title: string | null;
}

export interface RequestCard {
    id: string;
    session: string;
    session_title: string | null;
    reason: string;
    title: string;
    rows: CardRow[];
    /** Several changes: a tick per row. */
    ticks: boolean;
    /** Null once it is over. */
    accept: { label: string; keys: string[] } | null;
    /** The request is over: how it went is drawn, and CLOSE puts it away. */
    over: boolean;
    restart_due: boolean;
    problem: string | null;
    pressing: ShownRequest['pressing'];
}

const MARKS: Readonly<Record<SettingMark, Chip>> = {
    spends: { label: 'SPENDS', title: 'It can use your plan or your money', tone: 'warn' },
    sends: { label: 'SENDS OUT', title: 'It sends text off this machine', tone: 'warn' },
    acts: { label: 'ACTS ALONE', title: 'It lets the rack act with no press of yours', tone: 'warn' },
};
const RESTART: Chip = { label: 'RESTART', title: 'It applies at the bridge’s next start. Nothing here restarts it.', tone: 'quiet' };
const THIS_BROWSER: Chip = { label: 'THIS BROWSER', title: 'It changes this browser alone', tone: 'quiet' };

export function value_word(value: SettingValue): string {
    if (typeof value === 'boolean') return value ? 'ON' : 'OFF';
    return value === null ? 'default' : String(value);
}

/** The press that makes this one change, in words. */
export function change_label({ asked, title }: Pick<SettingsRequestLine, 'asked' | 'title'>): string {
    if (typeof asked === 'boolean') return `Turn ${asked ? 'on' : 'off'} ${title}`;
    return `Set ${title} to ${value_word(asked)}`;
}

/** Why this page cannot accept the line, or null. */
function blocked(line: SettingsRequestLine, client: string | null): CardRow['state'] {
    if (line.scope === 'browser' && line.client !== client) {
        const where = line.device ?? 'the browser it was asked of';
        return { label: 'NOT HERE', text: `It is a setting of ${where}: accept it there.`, tone: 'quiet' };
    }
    if (line.gone) return { label: 'GONE', text: 'This setting is not there any more.', tone: 'warn' };
    if (line.now !== line.seen) {
        return {
            label: 'MOVED SINCE',
            text: `It was ${value_word(line.seen)} when asked and is ${value_word(line.now)} now.`,
            tone: 'warn',
        };
    }
    return null;
}

const said = (line: SettingsRequestLine, otherwise: string): string => line.note ?? otherwise;

function outcome(line: SettingsRequestLine): CardRow['state'] {
    switch (line.outcome) {
        case 'applied':
            return line.applies === 'restart' && line.pending
                ? { label: 'WAITS FOR A RESTART', text: 'Saved. It applies at the bridge’s next start.', tone: 'warn' }
                : { label: 'APPLIED', text: said(line, ''), tone: 'ok' };
        case 'stale':
            return { label: 'MOVED SINCE', text: `Not changed: ${said(line, 'its value had moved')}.`, tone: 'warn' };
        case 'failed':
            return { label: 'FAILED', text: said(line, 'The bridge gave no reason.'), tone: 'bad' };
        case 'declined':
            return { label: 'LEFT AS IT WAS', text: '', tone: 'quiet' };
        case 'page':
            return { label: 'APPLYING…', text: '', tone: 'quiet' };
        case 'unknown':
            return { label: 'NOT KNOWN', text: said(line, 'Nobody can say whether it was applied.'), tone: 'warn' };
        default:
            return null;
    }
}

/** The keys that stand ticked when the card appears. */
export function first_ticks(shown: ShownRequest, client: string | null): Set<string> {
    return new Set(shown.request.lines.filter((line) => !line.marks.length && !blocked(line, client)).map((line) => line.key));
}

const TITLES = { replaced: 'asked again', withdrawn: 'took it back', expired: 'waited a day', dismissed: 'dismissed' } as const;

function card_title({ request }: ShownRequest): string {
    const count = `${request.lines.length} ${request.lines.length === 1 ? 'setting' : 'settings'}`;
    if (request.state === 'open') return `Asks to change ${count}`;
    if (request.state === 'decided') return `Decided · ${count}`;
    return `Over, nothing changed · ${TITLES[request.state]}`;
}

/** `touched`: the ticks the operator set or cleared, by key. `asker`: what the session that asked is called now, if it is live. */
export function request_card(
    shown: ShownRequest,
    client: string | null,
    first: ReadonlySet<string>,
    touched: ReadonlyMap<string, boolean> = new Map(),
    asker?: SessionName
): RequestCard {
    const { request, pressing, problem } = shown;
    const over = request.state !== 'open';
    const ticks = !over && request.lines.length > 1;
    const rows = request.lines.map((line): CardRow => {
        const marks = line.marks.map((mark) => MARKS[mark]);
        const state = over ? outcome(line) : blocked(line, client);
        const can = !over && state === null;
        return {
            key: line.key,
            name: line.title,
            from: value_word(line.seen),
            to: value_word(line.asked),
            lines: [
                { label: '', text: line.does ?? '' },
                { label: 'Costs', text: line.cost ?? '' },
                { label: 'Key', text: `\`${line.key}\`` },
            ].filter(({ text }) => text !== ''),
            chips: [
                ...marks,
                ...(line.applies === 'restart' ? [RESTART] : []),
                ...(line.scope === 'browser' && line.client === client ? [THIS_BROWSER] : []),
            ],
            cost: marks.length ? line.cost : null,
            can,
            ticked: can && (touched.get(line.key) ?? (first.has(line.key) && !marks.length)),
            state,
        };
    });
    const keys = rows.filter((row) => (ticks ? row.ticked : row.can)).map((row) => row.key);
    return {
        id: request.id,
        session: asker?.session ?? request.session,
        session_title: asker?.title ?? null,
        reason: request.reason,
        title: card_title(shown),
        rows,
        ticks,
        accept: over ? null : { label: ticks ? `Apply ${keys.length}` : change_label(request.lines[0]), keys },
        over,
        restart_due: request.restart_due,
        problem,
        pressing,
    };
}

/** What a screen reader is told when a card appears, and when it is over. Nothing in between: a line that moved says so in its row. */
export function card_words(card: RequestCard): string {
    if (!card.over) return `${card.session}: ${card.title}.`;
    const went = card.rows.flatMap((row) => (row.state ? [`${row.name}: ${row.state.label.toLowerCase()}`] : []));
    return `${card.title}. ${went.length ? `${went.join(', ')}.` : ''}`;
}
