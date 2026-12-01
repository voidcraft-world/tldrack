/**
 * `820 B`, `8.2 KB`, `48 MB`, `1.4 GB` — binary units, one fraction digit under ten and none above,
 * so a column of these keeps one width. Empty for null, negative or non-finite: a row with no size
 * says nothing rather than `0 B`.
 *
 * The harbor's CHANGES rows print with it. A byte readout that rounds differently on purpose
 * (coarse KB, decimal units) is a different function, not this one.
 *
 * Imports nothing, so it runs under bare `node --test`.
 */
export function format_bytes(bytes: number | null | undefined): string {
    if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return '';
    if (bytes < 1024) return `${Math.round(bytes)} B`;
    const units = ['KB', 'MB', 'GB', 'TB'];
    let value = bytes / 1024;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
        value /= 1024;
        unit++;
    }
    return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}
