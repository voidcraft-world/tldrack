/**
 * machine-notice.ts — THE reading of a message the harness typed (`<task-notification>`), so the Laya review page shows
 * what happened in one line and folds the rest, instead of printing its tags and a hook's whole output as prose.
 * `LayaNotice.vue` draws it; `turn-context.ts` `wake_summary` takes its line for the note above a turn. Pure, and it
 * imports only the pure `paste-blocks.ts`, so it adds nothing heavy to an entry chunk.
 *
 * Why: a hook that fails its checks wakes the agent with every type error of the repository, up to the ledger's 20,000
 * characters. Drawn as prose it buried the agent's answer, which is the message to grade, under pages of someone
 * else's output.
 *
 * The format, as the session ledger keeps it. Only the summary is always there:
 *
 *     <task-notification>
 *     <task-id>…</task-id> <tool-use-id>… <output-file>… <status>… <note>… <usage>…
 *     <summary>Workspace checks failed</summary>
 *     <event>one monitor line, or a few</event>
 *     <result>the background agent's report: markdown, or JSON holding it</result>
 *     </task-notification>
 *     <system-reminder>
 *     Stop hook blocking error from command "…": …
 *     </system-reminder>
 *
 * - **Nothing is dropped.** The summary and a short event read as words; the report, the hook's output, a long event and
 *   the leftover fields (`DETAILS`) are each a fold with its text verbatim, less the tags that named it.
 * - **A result runs to the LAST closer** (its text may quote the tag). It opens after the summary, which may name the tag
 *   (`Count <result> tags`), and before the notification closes: a hook's output may quote the format too.
 * - **A newer harness says first that nobody typed this** (`[SYSTEM NOTIFICATION - NOT USER INPUT] …`). Only that opening
 *   may stand before the tag, and it goes with the leftovers: a prompt that quotes a notification is no notice.
 * - **A clipped message has no closers.** What is open at the end of the text runs to it, and its size reads `61+ lines`.
 * - **Anything else is not a notice** (null) and draws as it did: a recap, an agent's message, a prompt.
 */
import { fold_size, type FoldSize } from './paste-blocks.ts';

const HEAD = '<task-notification>';
const TAIL = '</task-notification>';
const PREAMBLE = '[SYSTEM NOTIFICATION';
const REMINDER_HEAD = '<system-reminder>';
const REMINDER_TAIL = '</system-reminder>';

/** An event of at most this many lines and characters reads in place: most are one line of a monitor. */
const EVENT_LINES = 3;
const EVENT_CHARS = 300;

/** One folded part. `report`: an agent wrote it, so it renders as its message would; anything else is output, verbatim. */
export interface NoticeFold {
    key: 'report' | 'event' | 'output' | 'details';
    label: string;
    title: string;
    text: string;
}

export interface MachineNotice {
    /** What happened, on one line; null when the notification carries none. */
    summary: string | null;
    /** A short event, to read in place. */
    event: string | null;
    folds: NoticeFold[];
}

interface Span {
    /** The tag's own start and the end past its closer. */
    start: number;
    end: number;
    text: string;
    cut: boolean;
}

/** `<tag>…</tag>` in `text` at or past `after`, or null. `last`: it runs to the last closer. Without a closer it runs to the end, cut. */
function span_of(text: string, tag: string, { last = false, after = 0 } = {}): Span | null {
    const open = `<${tag}>`;
    const close = `</${tag}>`;
    const start = text.indexOf(open, after);
    if (start < 0) return null;
    const from = start + open.length;
    const at = last ? text.lastIndexOf(close) : text.indexOf(close, from);
    if (at < from) return { start, end: text.length, text: text.slice(from), cut: true };
    return { start, end: at + close.length, text: text.slice(from, at), cut: false };
}

/** The notification's inside and what follows it. A result may quote the closer, so the search starts past it. */
function split_envelope(source: string): { inside: string; after: string; cut: boolean } {
    let from = HEAD.length;
    const result = source.indexOf('<result>', Math.max(0, source.indexOf('</summary>')));
    const first_tail = source.indexOf(TAIL);
    if (result >= 0 && (first_tail < 0 || result < first_tail)) {
        from = Math.max(from, source.lastIndexOf('</result>'), result);
    }
    const end = source.indexOf(TAIL, from);
    if (end < 0) return { inside: source.slice(HEAD.length), after: '', cut: true };
    return { inside: source.slice(HEAD.length, end), after: source.slice(end + TAIL.length).trim(), cut: false };
}

/** The text without a blank first or last line; the indent of its first line stays. */
function trim_lines(text: string): string {
    return text.replace(/^(?:[ \t]*\r?\n)+/, '').trimEnd();
}

function fold(key: NoticeFold['key'], name: string, what: string, raw: string, cut: boolean): NoticeFold[] {
    const text = trim_lines(raw);
    if (text === '') return [];
    const size: FoldSize = { lines: text.split('\n').length, chars: text.length, cut };
    return [{ key, label: `${name} · ${fold_size(size)}`, title: `${what}: press to show it`, text }];
}

/** What follows the notification: a hook's output, inside its reminder tags. */
function output_folds(after: string): NoticeFold[] {
    const wrapped = after.startsWith(REMINDER_HEAD);
    const closed = after.endsWith(REMINDER_TAIL);
    const text = wrapped ? after.slice(REMINDER_HEAD.length, closed ? -REMINDER_TAIL.length : undefined) : after;
    const is_hook = /\bhook\b/i.test(trim_lines(text).split('\n')[0]);
    return is_hook
        ? fold('output', 'HOOK OUTPUT', 'What the hook printed for the agent', text, wrapped && !closed)
        : fold('output', 'SYSTEM TEXT', 'What the harness added for the agent', text, wrapped && !closed);
}

/** A harness message as its line and its folds, or null when `text` is not one (the header has the format). */
export function read_notice(text: string | null | undefined): MachineNotice | null {
    const said = (text ?? '').trim();
    const head = said.startsWith(PREAMBLE) ? said.indexOf(HEAD) : 0;
    const source = said.slice(Math.max(0, head));
    if (!source.startsWith(HEAD)) return null;
    const { inside, after, cut } = split_envelope(source);

    const summary = span_of(inside, 'summary');
    const result = span_of(inside, 'result', { last: true, after: summary?.end ?? 0 });
    const event = span_of(result ? inside.slice(0, result.start) : inside, 'event', { last: true, after: summary?.end ?? 0 });
    const event_text = event ? trim_lines(event.text).trim() : '';
    const event_reads = event_text.length <= EVENT_CHARS && event_text.split('\n').length <= EVENT_LINES;

    // What no part above took, in order.
    let details = head > 0 ? `${said.slice(0, head).trimEnd()}\n` : '';
    let at = 0;
    for (const span of [summary, event, result].filter((s) => s !== null).sort((a, b) => a.start - b.start)) {
        details += inside.slice(at, Math.max(at, span.start));
        at = Math.max(at, span.end);
    }
    details = (details + inside.slice(at)).replace(/\n(?:[ \t]*\n)+/g, '\n');

    return {
        summary: summary?.text.replace(/\s+/g, ' ').trim() || null,
        event: event_text !== '' && event_reads ? event_text : null,
        folds: [
            ...(result ? fold('report', 'REPORT', "The background agent's report", result.text, result.cut) : []),
            ...(event && !event_reads ? fold('event', 'EVENT', 'What the monitor saw', event_text, event.cut) : []),
            ...output_folds(after),
            ...fold('details', 'DETAILS', 'The rest of the notification', details, cut && result === null),
        ],
    };
}
