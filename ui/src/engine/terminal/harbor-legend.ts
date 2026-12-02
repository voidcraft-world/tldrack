/**
 * The Branch Harbor's KEY — what every mark on the water means, with how many
 * of each are on it right now.
 *
 * Why it exists: the operator used the harbor for weeks off a wrong reading of it
 * ("an island means a worktree, sand means just a branch, a flag means dirty").
 * That was the PRE-TRIAGE vocabulary; since 2026-10-08 grass vs sand is "keep"
 * vs "CLEANUP takes it", and the flag is every reason a branch needs a person,
 * dirty being only one. A map whose reader has the wrong key is worse than no
 * map, so the key is drawn beside it rather than left in a doc.
 *
 * Pure and alias-free: a surface draws it and a CLI can print the same rows,
 * so an agent running CLEANUP and the operator reading the water use one
 * vocabulary.
 *
 * A legend is overhead unless it is
 * data, so every row carries its live count, and a row whose mark is not on
 * the water right now is not drawn (`legend_rows`). MAIN and the two marks
 * are the exceptions — they are the reading frame, not states.
 */
import type { HarborView } from './harbor-types.ts';

/** Which glyph the panel draws beside the row — one per mark on the water. */
export type LegendGlyph =
    | 'main'
    | 'flag'
    | 'lamp'
    | 'grass'
    | 'atoll'
    | 'tick'
    | 'shoal'
    | 'buoy';

export interface LegendRow {
    id: string;
    glyph: LegendGlyph;
    /** The mark's name, as the panel's bands and the CLI say it. */
    label: string;
    /** One sentence: what it means, then what to do about it. */
    meaning: string;
    /** How many are on the water now; null for a reading-frame row (no count). */
    count: number | null;
}

/** A triage band's name, as the key, the REPO view's plots (`repo-scene-logic.ts`) and the CLI say it. */
export const BAND_LABEL = {
    needs_you: 'NEED YOU',
    in_use: 'IN USE',
    absorbed: 'ABSORBED',
    clean: 'CLEAN',
} as const;

/**
 * What each triage band MEANS, with no mark in it: one sentence the harbor's key
 * (below, behind its glyph) and the REPO view's bar (`agent-office/repo-verbs.ts`,
 * where a band is a plot, not a glyph) both print. The one copy of these words.
 */
export const BAND_MEANING: Readonly<Record<keyof typeof BAND_LABEL, string>> = {
    needs_you: 'Commits main lacks, an open PR, uncommitted edits, or not checked yet.',
    in_use: 'An agent or shell is working in it; never cleaned while one is.',
    absorbed: 'Its content is in main, but nothing PROVES it landed. DELETE ABSORBED takes these, each tip pinned.',
    clean: 'In main, nothing open, nothing checked out in the way. CLEANUP deletes all of these.',
};

/** `Amber flag` + a band's meaning → `Amber flag: commits main lacks, …`. */
const marked = (mark: string, meaning: string): string => `${mark}: ${meaning.charAt(0).toLowerCase()}${meaning.slice(1)}`;

/**
 * Every row of the key, in the order a reader triages: what wants you, what
 * is busy, what is safe to clear, then the remote tier.
 */
const ROWS: readonly Omit<LegendRow, 'count'>[] = [
    {
        id: 'main',
        glyph: 'main',
        label: 'MAIN',
        meaning: 'The big centre island: your main checkout. Everything else lands here.',
    },
    {
        id: 'needs_you',
        glyph: 'flag',
        label: BAND_LABEL.needs_you,
        meaning: `${marked('Amber flag', BAND_MEANING.needs_you)} Click it — its first line says which.`,
    },
    {
        id: 'in_use',
        glyph: 'lamp',
        label: BAND_LABEL.in_use,
        meaning: `${marked('A lamp', BAND_MEANING.in_use)} Lamp colour is that agent's state.`,
    },
    {
        id: 'absorbed',
        glyph: 'grass',
        label: BAND_LABEL.absorbed,
        meaning: marked('Bare grass', BAND_MEANING.absorbed),
    },
    {
        id: 'clean',
        glyph: 'atoll',
        label: BAND_LABEL.clean,
        meaning: marked('Flat sand ring', BAND_MEANING.clean),
    },
    {
        id: 'tick',
        glyph: 'tick',
        label: '✓ IN MAIN',
        meaning: 'Mint tick: proven in main — merged, squash-merged, or contained in a kept branch.',
    },
    {
        id: 'shoal',
        glyph: 'shoal',
        label: 'SHOAL',
        meaning: 'Sunken shoal past the outer ring: remote-only branches that already landed. SCUTTLE ALL deletes them on the remote.',
    },
    {
        id: 'buoy',
        glyph: 'buoy',
        label: 'BUOY',
        meaning: 'A buoy: a branch that lives only on the remote and has NOT landed. Someone\'s work — never auto-deleted.',
    },
];

/**
 * The one sentence that corrects the old reading. Shape is the triage, not
 * whether a worktree exists — a worktree is CLEANUP's business.
 */
export const LEGEND_FOOTNOTE = 'Grass = keep, sand = safe to delete. Shape is the verdict, not whether a worktree exists.';

/** The key for this view: counts filled in, marks absent from the water dropped. */
export function legend_rows(view: Pick<HarborView, 'counts' | 'islands' | 'remote_branches'>): LegendRow[] {
    const landed_remote = view.remote_branches.filter((row) => row.landed).length;
    const counts: Record<string, number | null> = {
        main: null,
        needs_you: view.counts.needs_you,
        in_use: view.counts.in_use,
        absorbed: view.counts.absorbed,
        clean: view.counts.clean,
        tick: view.islands.filter((island) => island.merged_mark).length,
        shoal: landed_remote,
        buoy: view.remote_branches.length - landed_remote,
    };
    return ROWS
        .map((row) => ({ ...row, count: counts[row.id] ?? null }))
        .filter((row) => row.count === null || row.count > 0);
}
