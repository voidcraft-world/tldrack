/**
 * The page's half of the `changed` event: which answers are worth reading again, worked out from the hints of the
 * stream and from the counts of each `/snapshot`.
 *
 * What a hint promises, and why a lost one is always found: owned by `bridge/tldrack/events.py` `ChangeHints` — see the
 * note there. This decides only WHEN to read. The read itself, one at a time: `agent-rack/plugin-poller.ts` `refresh`.
 *
 * WHAT MAY SLOW A POLL is `vouches` alone: the last `/snapshot` counted this domain, so the bridge tells of its every change,
 * and one that was not heard is in the next count. A bridge that predates hints counts none, and then this names a domain only
 * when the stream comes back, so such a page is a page that polls as it always did.
 *
 * A page that needs one domain and nothing else of the stream takes `watch_domain`, and polls no `/snapshot` for it.
 *
 * No timer, no fetch, no DOM: the stream is the caller's.
 */
import {
    CHANGE_DOMAINS,
    change_counts_schema,
    changed_event_schema,
    type ChangeCounts,
    type ChangeDomain,
} from '@tldrack/schemas/rack-events.ts';

/** `/snapshot`'s `changes`, or null: a bridge that predates it, or not one. */
export function parse_change_counts(value: unknown): ChangeCounts | null {
    const parsed = change_counts_schema.safeParse(value);
    return parsed.success ? parsed.data : null;
}

export interface ChangeTracker {
    /** A `changed` frame's data, already JSON. Anything else, a newer bridge's domain included, is ignored. */
    hint: (data: unknown) => void;
    /** The stream broke. What was hinted meanwhile is lost, so the next `counts` of the stream catches up. */
    stream_lost: () => void;
    /**
     * The counts of a `/snapshot` that the bridge answered: null from one that predates them. `from_stream` is a frame, whose
     * arrival means the stream is back. Never call it for a poll that failed: silence says nothing about changes.
     */
    counts: (counts: ChangeCounts | null, from_stream: boolean) => void;
    /** Did the last `counts` hold this domain? */
    vouches: (domain: ChangeDomain) => boolean;
}

/** `on_dirty` is called once for each domain to read again, however many of its changes that covers. */
export function create_change_tracker(on_dirty: (domain: ChangeDomain) => void): ChangeTracker {
    let epoch: string | null = null;
    /** The highest rev known of each domain, in `epoch`. */
    const known = new Map<ChangeDomain, number>();
    let lost = false;
    let counted: ChangeCounts['revs'] = {};

    /** Is this news? A repeated hint, or one that a later one overtook, is not. The first count that a page hears is, unless
     *  it is 0: the page's own first read may have begun before that change, and one read too many is the safe mistake. */
    function advance(domain: ChangeDomain, rev: number): boolean {
        const before = known.get(domain) ?? 0;
        known.set(domain, Math.max(rev, before));
        return rev > before;
    }

    /** Take `next` as the bridge's life. True when there was another one before, whose last changes may be unheard. */
    function enter(next: string | null): boolean {
        if (next === epoch) return false;
        const restarted = epoch !== null;
        epoch = next;
        known.clear();
        counted = {};
        return restarted;
    }

    return {
        hint(data) {
            const parsed = changed_event_schema.safeParse(data);
            if (!parsed.success) return;
            const { domain, rev } = parsed.data;
            const restarted = enter(parsed.data.epoch);
            const moved = advance(domain, rev);
            for (const one of CHANGE_DOMAINS) if (restarted || (moved && one === domain)) on_dirty(one);
        },
        stream_lost: () => {
            lost = true;
        },
        counts(counts, from_stream) {
            const restarted = enter(counts?.epoch ?? null);
            const back = from_stream && lost;
            if (from_stream) lost = false;
            counted = counts?.revs ?? {};
            for (const domain of CHANGE_DOMAINS) {
                const rev = counts?.revs[domain] ?? null;
                // Only a count with an earlier one of the same life proves that a gap in the stream missed nothing.
                const vouched = rev !== null && known.has(domain);
                const moved = rev !== null && advance(domain, rev);
                if (restarted || moved || (back && !vouched)) on_dirty(domain);
            }
        },
        vouches: (domain) => counted[domain] !== undefined,
    };
}

/**
 * Tell of each change of one domain that this stream hints at, until the returned function closes it. For a page that draws no
 * row: the frames of the rack, which come for every hook, are never parsed here.
 *
 * Each time the stream opens is told too. The bridge takes a client on before it answers, so what changed since the page's last
 * read, or while a broken stream was away, is either in the read that follows or hinted after it.
 */
export function watch_domain(
    stream: Pick<EventSource, 'addEventListener' | 'close'>,
    domain: ChangeDomain,
    on_changed: () => void
): () => void {
    const changes = create_change_tracker((dirty) => {
        if (dirty === domain) on_changed();
    });
    stream.addEventListener('open', on_changed);
    stream.addEventListener('changed', (event) => {
        try {
            changes.hint(JSON.parse((event as MessageEvent<string>).data));
        } catch {
            // malformed: the page's own poll finds what it was about
        }
    });
    return () => stream.close();
}
