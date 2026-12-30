import { AGENT_ROLE_LABELS, type RackRow } from '../engine/terminal/multi-terminal-layout.ts';

/**
 * The search box's text as one question: trimmed, whitespace collapsed. THE normal form both halves
 * compare by: the page's box against `ChatSearchView.query`, and the host's `chat-search.ts` against
 * the last question it asked.
 */
export function chat_query(text: string): string {
    return text.trim().replace(/\s+/g, ' ');
}

const CURLY_QUOTES = /[\u201c\u201d\u201e\u201f]/g;

/** The terms a query must ALL meet: words and `"quoted phrases"`, case-folded, each once. A term with a space in it
 *  is a phrase. The grammar: owned by `bridge/tldrack/ledger/search_terms.py` — see the note there. */
export function query_terms(query: string): string[] {
    const found = query
        .replace(CURLY_QUOTES, '"')
        .toLowerCase()
        .matchAll(/"([^"]*)(?:"|$)|(\S+)/g);
    return [...new Set(Array.from(found, ([, phrase, word]) => chat_query(phrase || word || '')).filter(Boolean))];
}

/** Each term as a pattern for lowercased text: the white space inside a phrase stands for any. */
function term_patterns(query: string): RegExp[] {
    return query_terms(query).map((term) => new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replaceAll(' ', '\\s+'), 'g'));
}

/** The box's text as the history page takes it. That page finds its whole text as it stands, so one phrase alone goes
 *  there without its quotes, which no message holds. */
export function history_query(text: string): string {
    const plain = text.replace(CURLY_QUOTES, '"').trim();
    return plain.startsWith('"') && query_terms(plain).length === 1 ? chat_query(plain.replaceAll('"', ' ')) : text;
}

/**
 * `matches` with what gives them their identity: every ancestor row, and the cohort heading each
 * one sits under. A narrowed list reveals a match inside a folded band or family without changing
 * the saved fold, and a child never shows without the rows that say whose it is.
 */
function with_context(rows: readonly RackRow[], matches: readonly RackRow[]): RackRow[] {
    const keep = new Set(matches);
    const ancestors = new Set(matches.flatMap((row) => row.ancestors ?? []));
    for (const row of rows) if (row.node_id && ancestors.has(row.node_id)) keep.add(row);
    let heading: RackRow | undefined;
    for (const row of rows) {
        if (row.kind === 'cohort') heading = row;
        if (keep.has(row) && heading) keep.add(heading);
    }
    return rows.filter((row) => keep.has(row));
}

/** Only the session rows `keep` picks, each with its context rows. */
export function only_rack_rows(rows: readonly RackRow[], keep: (row: RackRow) => boolean): RackRow[] {
    return with_context(
        rows,
        rows.filter((row) => row.kind === 'session' && keep(row))
    );
}

/** Only the sessions the operator starred (`star-client.ts`), each with its context rows. */
export function starred_rack_rows(rows: readonly RackRow[]): RackRow[] {
    return only_rack_rows(rows, (row) => row.starred === true);
}

/**
 * Search narrows the list to its matches, each with its context rows (`with_context`).
 *
 * A session row matches when its name, auto title and role meet every term, or when `chat` (the bridge's
 * answer for this query, `RackPayload.chat_search.matches`) names it: its conversation met the rest.
 */
export function search_rack_rows(rows: readonly RackRow[], query: string, chat: Readonly<Record<string, unknown>> = {}): RackRow[] {
    const terms = term_patterns(query);
    if (!terms.length) return [...rows];
    const matches = rows.filter((row) => {
        if (row.kind !== 'session') return false;
        if (row.session !== undefined && Object.hasOwn(chat, row.session)) return true;
        const role = row.agent_role ? AGENT_ROLE_LABELS[row.agent_role] : '';
        const text = `${row.session ?? ''} ${row.auto_name ?? ''} ${role}`.toLowerCase();
        return terms.every((term) => text.search(term) >= 0);
    });
    return with_context(rows, matches);
}

/** Most marks one snippet draws: a one-letter term must not turn a line into hundreds of nodes. */
const MAX_MARKS = 40;

/**
 * `text` cut into plain and matched runs, for every term of `query` (case-folded, overlaps merged).
 * Rendered as Vue text nodes and `<mark>`s, never as markup: a snippet is transcript text.
 */
export function highlight_terms(text: string, query: string): { text: string; match: boolean }[] {
    const lower = text.toLowerCase();
    const spans: [number, number][] = [];
    for (const term of term_patterns(query)) {
        for (const found of lower.matchAll(term)) {
            if (spans.length >= MAX_MARKS * 4) break;
            spans.push([found.index, found.index + found[0].length]);
        }
    }
    spans.sort((a, b) => a[0] - b[0]);
    const merged: [number, number][] = [];
    for (const span of spans) {
        const last = merged[merged.length - 1];
        if (last && span[0] <= last[1]) last[1] = Math.max(last[1], span[1]);
        else if (merged.length < MAX_MARKS) merged.push([...span]);
    }
    const parts: { text: string; match: boolean }[] = [];
    let start = 0;
    for (const [from, to] of merged) {
        if (from > start) parts.push({ text: text.slice(start, from), match: false });
        parts.push({ text: text.slice(from, to), match: true });
        start = to;
    }
    if (start < text.length) parts.push({ text: text.slice(start), match: false });
    return parts;
}

/** Characters of context a row keeps ahead of the first match. */
const SNIPPET_LEAD = 24;

/**
 * A matched line as one row of text whose first match is near its START: whitespace collapsed, and
 * cut `SNIPPET_LEAD` characters ahead of the first term (at a word boundary, behind an `…`). The
 * bridge's snippet keeps 80 characters ahead of it, which on a narrow rack ellipsizes the match
 * itself off the row's end. The tooltip keeps the whole snippet.
 */
export function focus_snippet(text: string, query: string): string {
    const line = text.replace(/\s+/g, ' ').trim();
    const lower = line.toLowerCase();
    const first = Math.min(
        ...term_patterns(query)
            .map((term) => lower.search(term))
            .filter((at) => at >= 0)
    );
    if (!Number.isFinite(first) || first <= SNIPPET_LEAD) return line;
    let cut = first - SNIPPET_LEAD;
    const space = line.indexOf(' ', cut);
    if (space >= 0 && space < first) cut = space + 1;
    return `…${line.slice(cut)}`;
}
