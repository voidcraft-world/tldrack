// The module `results-plugin.ts` makes at build time: owned there — see the note there.
declare module 'virtual:bench-results' {
    /** The results file's name, or null when `bench/results/` holds none. */
    export const file: string | null;
    /** Its JSON, unread: the page parses it through its schema (`evals-model.ts` `parse_results`). */
    export const raw: unknown;
}

declare module 'virtual:bench-study' {
    export const file: string | null;
    export const raw: unknown;
}
