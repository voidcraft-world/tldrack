/**
 * The results file the page shows, bundled at build time: the page is static and asks no
 * server for anything. Which file, and why only that one rides in the bundle: owned by
 * results-plugin.ts — see the note there.
 */
import { file, raw } from 'virtual:bench-results';

export function load_results(): { file: string | null; raw: unknown } {
    return { file, raw };
}
