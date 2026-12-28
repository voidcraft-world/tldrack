/**
 * envelope-json.ts — THE reading of a message whose words arrived wrapped in JSON, so the Laya review page renders
 * them as the markdown they are. `agent-markdown.ts` `agent_message_source` is the one caller. Pure: its one import,
 * `fence-lines.ts`, has none.
 *
 * Why: a turn is not always opened by the operator. When another agent's message or a background task woke it, the
 * turn's opener is what the harness typed, and the harness carries that agent's report as a JSON string:
 *
 *     <teammate-message teammate_id="docs-lane" color="blue">
 *     {"type":"idle_notification","from":"docs-lane","idleReason":"available","result":"Done.\n\n| a | b |\n|---|---|\n…"}
 *     </teammate-message>
 *
 *     <task-notification>
 *     …
 *     <result>{"reports":[{"key":"lint","text":"## Lint\n\n| file | hits |\n…"}]}</result>
 *     </task-notification>
 *
 * Every line break in that report is the two characters `\n`, so its paragraphs, lists and tables print as one long
 * line of text. The ledger keeps the message as the harness wrote it (the wire serves text, and Laya's own reading
 * must not shift under it), so the page decodes it, here, on the way to the renderer.
 *
 * - **An envelope is a block**: a hyphenated tag alone on its line (the harness's own, never an HTML element), its
 *   body, and the matching closer alone on its line, outside a code fence (an agent quoting the format in a fenced
 *   example keeps its example). Plus the `<result>` of a message that begins `<task-notification>`.
 * - **Only a body that is one JSON object or array is decoded.** Prose, `[1] ran the tests`, and JSON quoted
 *   mid-sentence have no boundary to read from, and stay exactly as written.
 * - **The harness cuts a long task result** at a fixed length and says so on a last line, `... (truncated N chars,
 *   full result in <path>)`. A body with that line is completed where it was cut (`read_cut_json`) and the line is
 *   printed under what was decoded: it says where the rest is. Without that line, a body that does not parse is not
 *   ours to guess at.
 * - **Blank lines around the decoded body.** The renderer reads a lone tag line as an HTML block that runs to the
 *   next blank line, and everything inside it prints literally; a table straight under the opener would stay text.
 * - **Flat sections, never nested lists** (`json_as_markdown`): a table indented under a list item is fragile, and
 *   a report is read top to bottom anyway.
 */
import { scan_fences } from './fence-lines.ts';

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type Container = Json[] | { [key: string]: Json };

// ── JSON, whole or cut ───────────────────────────────────────────────────────

const CLOSER: Record<string, string> = { '{': '}', '[': ']' };

/**
 * A JSON text the harness cut mid-way, completed so it parses, or null when nothing in it is whole yet.
 *
 * One scan, tracking the open `{` and `[`. A cut inside a string VALUE closes the string where it was cut, less an
 * escape the cut split (`\` alone, or a `\u` short of its four digits): half a paragraph still reads. A cut anywhere
 * else (inside a key, after a `:` or a `,`, mid-number) falls back to the last point where the text was whole: after
 * a complete value, or right after an opener. Then every open container is closed.
 */
export function complete_cut_json(source: string): string | null {
    const stack: string[] = [];
    /** The last significant token: an opener, `,`, `:`, `k` for a key or `v` for a complete value. */
    let prev = '';
    /** Where the text was last whole, and what closes the containers open there; -1 until something is. */
    let whole_end = -1;
    let whole_closers = '';
    const closers = (): string =>
        stack
            .map((opener) => CLOSER[opener])
            .reverse()
            .join('');
    const mark = (end: number): void => {
        whole_end = end;
        whole_closers = closers();
    };
    let i = 0;
    scan: while (i < source.length) {
        const ch = source[i];
        if (ch === '"') {
            const is_key = stack.at(-1) === '{' && (prev === '{' || prev === ',');
            let j = i + 1;
            for (;;) {
                if (j >= source.length) {
                    if (is_key) break scan;
                    return `${source.slice(0, j)}"${closers()}`;
                }
                if (source[j] === '\\') {
                    const length = source[j + 1] === 'u' ? 6 : 2;
                    if (j + length > source.length) {
                        if (is_key) break scan;
                        return `${source.slice(0, j)}"${closers()}`;
                    }
                    j += length;
                } else if (source[j] === '"') {
                    break;
                } else {
                    j++;
                }
            }
            i = j + 1;
            prev = is_key ? 'k' : 'v';
            if (!is_key) mark(i);
        } else if (ch === '{' || ch === '[') {
            stack.push(ch);
            prev = ch;
            mark(++i);
        } else if (ch === '}' || ch === ']') {
            stack.pop();
            prev = 'v';
            mark(++i);
        } else if (ch === ',' || ch === ':') {
            prev = ch;
            i++;
        } else if (/\s/.test(ch)) {
            i++;
        } else {
            // A number or a literal: whole only when something follows it (`12` cut short may have been `123`).
            let j = i;
            while (j < source.length && !/[\s,\]}]/.test(source[j])) j++;
            if (j >= source.length) break;
            i = j;
            prev = 'v';
            mark(i);
        }
    }
    return whole_end < 0 ? null : source.slice(0, whole_end) + whole_closers;
}

/** The harness's own last line under a result it cut: `... (truncated 4210 chars, full result in <path>)`. */
const CUT_TRAILER = /\n(\.\.\. \([^\n]*\))[ \t]*$/;

function parse_container(text: string): Container | null {
    try {
        const value: unknown = JSON.parse(text);
        return value !== null && typeof value === 'object' ? (value as Container) : null;
    } catch {
        // Not JSON (or nested past what the parser will read): the caller leaves the body as written.
        return null;
    }
}

/**
 * An envelope's body as JSON: the object or array it is, and the harness's cut line when it was cut. Null for
 * anything else, a cut body with nothing whole in it included.
 */
export function read_cut_json(body: string): { value: Container; trailer: string | null } | null {
    const text = body.trim();
    if (text[0] !== '{' && text[0] !== '[') return null;
    const value = parse_container(text);
    if (value !== null) return { value, trailer: null };
    const cut = CUT_TRAILER.exec(text);
    if (!cut) return null;
    const completed = complete_cut_json(text.slice(0, cut.index));
    const partial = completed === null ? null : parse_container(completed);
    return partial === null ? null : { value: partial, trailer: cut[1] };
}

// ── JSON → markdown ──────────────────────────────────────────────────────────

/** A string longer than this, or with a line break, is the report itself; anything shorter is a field about it. */
const FIELD_CHARS = 120;
/** A container nested deeper than this prints as JSON: a report is not shaped like that, and the walk stays shallow. */
const MAX_DEPTH = 8;

function is_text(value: Json): value is string {
    return typeof value === 'string' && (value.includes('\n') || value.length > FIELD_CHARS);
}

function is_field(value: Json): value is null | boolean | number | string {
    return value === null || (typeof value !== 'object' && !is_text(value));
}

/** A key as plain words: nothing in it may open emphasis, a link, a tag, a table cell or code. */
function plain(key: string): string {
    return key.replace(/[\\`*_[\]<>|~]/g, '\\$&');
}

/** A value as inline code, in a span longer than any backtick run inside it. */
function code_span(value: string): string {
    const longest = Math.max(0, ...Array.from(value.matchAll(/`+/g), (run) => run[0].length));
    const ticks = '`'.repeat(longest + 1);
    return longest > 0 || value.startsWith(' ') || value.endsWith(' ') ? `${ticks} ${value} ${ticks}` : `${ticks}${value}${ticks}`;
}

/** A report's text, with a code fence it left open closed, so it cannot take the sections after it for code. */
function close_open_fence(text: string): string {
    const { open } = scan_fences(text);
    return open === null ? text : `${text}\n${open.fence}`;
}

function json_block(value: Json): string {
    const text = JSON.stringify(value, null, 2);
    const longest = Math.max(2, ...Array.from(text.matchAll(/`+/g), (run) => run[0].length));
    const fence = '`'.repeat(longest + 1);
    return `${fence}json\n${text}\n${fence}`;
}

/**
 * A JSON object or array as markdown, in document order. Per container: ONE line of its short fields
 * (`type` then its value as code, joined by `·`; an array's are its values alone), then each long or multi-line
 * string as its own block under a bold path (`**reviews › 1 › verdict**`), then its nested containers the same way.
 * The single text of the top object (an idle notification's `result`) prints with no label: it is the message.
 * Empty strings, nulls and empty containers say nothing and print nothing.
 */
export function json_as_markdown(value: Container): string {
    const out: string[] = [];
    const label = (path: readonly string[]): string => `**${path.map(plain).join(' › ')}**`;
    const walk = (node: Container, path: readonly string[]): void => {
        const list = Array.isArray(node);
        const entries: [string, Json][] = list ? node.map((item, index) => [String(index + 1), item]) : Object.entries(node);
        const fields = entries.filter(([, item]) => is_field(item) && item !== null && item !== '');
        if (fields.length > 0) {
            const line = fields
                .map(([key, item]) => (list ? code_span(String(item)) : `${plain(key)} ${code_span(String(item))}`))
                .join(' · ');
            out.push(path.length > 0 ? `${label(path)} · ${line}` : line);
        }
        const texts = entries.filter(([, item]) => is_text(item));
        for (const [key, item] of entries) {
            if (is_field(item)) continue;
            const at = [...path, key];
            if (is_text(item)) {
                const words = item.trim();
                if (words === '') continue;
                const bare = path.length === 0 && !list && texts.length === 1;
                out.push(...(bare ? [] : [label(at)]), close_open_fence(words));
            } else if (at.length >= MAX_DEPTH) {
                out.push(label(at), json_block(item));
            } else {
                walk(item, at);
            }
        }
    };
    walk(value, []);
    return out.join('\n\n');
}

// ── envelopes in a message ───────────────────────────────────────────────────

/** A harness tag alone on its line. Hyphenated on purpose: no HTML element is, and every envelope the harness
 *  writes is. Its attributes run to the line's last `>` (a summary attribute may hold one). */
const OPENER_LINE = /^[ \t]*<([a-z][a-z0-9]*(?:-[a-z0-9]+)+)(?:[ \t][^\n]*)?>[ \t]*$/gm;

const TASK_HEAD = '<task-notification>';
const RESULT_OPEN = '<result>';
const RESULT_CLOSE = '</result>';

/** The decoded body as it goes back between its tags: blank lines around it (why: the header), the cut line last.
 *  Null when it decodes to nothing, or is nested past what the walk can print: the body then stays as written. */
function decoded(read: { value: Container; trailer: string | null }): string | null {
    let markdown = '';
    try {
        markdown = json_as_markdown(read.value);
    } catch {
        return null;
    }
    if (markdown === '') return null;
    return `\n\n${markdown}${read.trailer === null ? '' : `\n\n${read.trailer}`}\n\n`;
}

function open_blocks(text: string): string {
    const opener = new RegExp(OPENER_LINE.source, OPENER_LINE.flags);
    let out = '';
    /** Everything before `at` is written out, and `at` is never inside a fence. */
    let at = 0;
    for (let match = opener.exec(text); match; match = opener.exec(text)) {
        if (scan_fences(text.slice(at, match.index)).open_at_end) continue;
        const body_start = match.index + match[0].length;
        const closer = new RegExp(`^[ \\t]*</${match[1]}>[ \\t]*$`, 'gm');
        closer.lastIndex = body_start;
        const close = closer.exec(text);
        if (!close) continue;
        const read = read_cut_json(text.slice(body_start, close.index));
        const body = read === null ? null : decoded(read);
        if (body === null) continue;
        out += text.slice(at, body_start) + body + close[0];
        at = close.index + close[0].length;
        opener.lastIndex = at;
    }
    return at === 0 ? text : out + text.slice(at);
}

/** A task notification's result runs to the LAST closer: a JSON string in it may quote the tag. */
function open_task_result(text: string): string {
    if (!text.trimStart().startsWith(TASK_HEAD)) return text;
    const start = text.indexOf(RESULT_OPEN);
    const end = text.lastIndexOf(RESULT_CLOSE);
    if (start < 0 || end < start) return text;
    const body_start = start + RESULT_OPEN.length;
    const read = read_cut_json(text.slice(body_start, end));
    const body = read === null ? null : decoded(read);
    return body === null ? text : text.slice(0, body_start) + body + text.slice(end);
}

/**
 * The message with every JSON body the harness wrapped decoded to markdown (what counts, and why: the header).
 * A message with none comes back as the same string.
 */
export function open_envelopes(text: string): string {
    if (!text.includes('</')) return text;
    return open_task_result(open_blocks(text));
}

/** The inside of a task notification's `<result>`, already out of its tags (`machine-notice.ts`): JSON as the markdown it
 *  holds, anything else read as a message. */
export function open_report(body: string): string {
    const read = read_cut_json(body);
    return (read === null ? null : decoded(read))?.trim() ?? open_envelopes(body);
}
