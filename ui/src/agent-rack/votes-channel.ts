/**
 * "A grade landed on the review page": how the rack's ≠ count moves with it and not a poll later. The two are pages of their
 * own, so it is said over a BroadcastChannel, which reaches this origin alone. It carries nothing: the rack asks its bridge.
 *
 * Free of the DOM at import: it runs under bare `node --test`.
 */
const VOTES_CHANNEL = 'tldrack:votes-graded';

export function say_votes_graded(): void {
    if (typeof BroadcastChannel === 'undefined') return;
    const channel = new BroadcastChannel(VOTES_CHANNEL);
    channel.postMessage(null);
    channel.close();
}

/** Calls `heard` on each one. Returns the stop function. */
export function on_votes_graded(heard: () => void): () => void {
    if (typeof BroadcastChannel === 'undefined') return () => {};
    const channel = new BroadcastChannel(VOTES_CHANNEL);
    channel.onmessage = heard;
    return () => channel.close();
}
