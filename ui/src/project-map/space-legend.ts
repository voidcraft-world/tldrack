import { HISTORY_GAP, type SpaceMark, type SpacePlot } from './space-layout.ts';

export const SPACE_KEY = {
    change: { glyph: '■', label: 'Change' },
    decision: { glyph: '◆', label: 'Decision' },
    experiment: { glyph: '●', label: 'Experiment' },
    verification: { glyph: '✓', label: 'Verification held' },
    refuted: { glyph: '×', label: 'Verification refuted' },
    issue: { glyph: '!', label: 'Open issue' },
    unknown: { glyph: '?', label: 'Unknown coverage' },
    path: { glyph: '─', label: 'Shared run' },
} satisfies Record<SpaceMark['kind'] | 'unknown' | 'path', { glyph: string; label: string }>;

/** Keep every selectable citation in the flat view. Count a shared entry once across the visible features. */
export function space_legend({ places, paths, coverage, partial }: SpacePlot) {
    const names = new Map(places.map((place) => [place.id, place.name]));
    const seen = new Map<string, SpaceMark['kind']>();
    const rows = places.map((place) => {
        const { id, name, marks, gaps, undated, whole } = place;
        const total =
            whole &&
            [whole.prior, whole.current].reduce(
                (sum, cell) => sum + cell.changes + cell.decisions + cell.experiments + cell.verifications,
                0
            );
        const entries = marks.map(({ entry, at, kind, title, state, sources }) => {
            seen.set(entry, kind);
            const key = SPACE_KEY[kind];
            const caption = kind === 'verification' || kind === 'refuted' ? 'Verification · ' + state : key.label + ' · ' + state;
            return { entry, at, kind, ...key, caption, title, state, sources };
        });
        const undated_label = (gaps.includes(HISTORY_GAP) ? 'at least ' : '') + undated + ' with no known date';
        return { id, name, place, total, entries, undated, undated_label, unknown: gaps.length ? { ...SPACE_KEY.unknown, gaps } : null };
    });
    const counts = { change: 0, decision: 0, experiment: 0, verification: 0, refuted: 0, issue: 0 };
    for (const kind of seen.values()) counts[kind]++;
    return {
        note: 'Each stack starts with the oldest dated evidence. Spacing does not measure effort.',
        rows,
        counts,
        paths: paths.map(({ run, stops }) => ({
            ...SPACE_KEY.path,
            run,
            features: [...new Set(stops.map(({ mark }) => mark.feature))].map((id) => names.get(id)),
            stops: stops.map(({ mark, refs }) => ({
                feature: mark.feature,
                entry: mark.entry,
                at: mark.at,
                title: mark.title,
                state: mark.state,
                refs,
            })),
        })),
        unknown: partial || coverage.length ? { ...SPACE_KEY.unknown, coverage } : null,
    };
}
