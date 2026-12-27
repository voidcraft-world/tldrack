/**
 * How long ago, in the rack's mono shorthand: `now`, `12m`, `3h`, `2d`. Apart from `closed-client.ts`, so that a page that
 * draws a section of the rack does not load that client for it.
 */
export function closed_ago(closed_at: number, now_ms: number): string {
    const seconds = Math.max(0, now_ms / 1000 - closed_at);
    if (seconds < 60) return 'now';
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
    if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h`;
    return `${Math.floor(seconds / 86_400)}d`;
}
