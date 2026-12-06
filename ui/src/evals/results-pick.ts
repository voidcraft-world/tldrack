/**
 * Which results file a page shows. No imports, so the build's plugin (`results-plugin.ts`, run by
 * node) and the page's model (`evals-model.ts`) read the one rule.
 */

/** The invented results the page is built against. A real run always wins over it. */
export const FIXTURE_FILE = 'fixture.json';

/** A path's last part: the name a results file is known by. */
export function base_name(path: string): string {
    return path.slice(path.lastIndexOf('/') + 1);
}

/**
 * The results file the page shows, from the paths in `bench/results/`: the newest real run, and
 * the fixture only when there is no real run. A run is named for its date, so the greatest name
 * is the newest.
 */
export function pick_results_file(paths: readonly string[]): string | null {
    const real = paths.filter((path) => base_name(path) !== FIXTURE_FILE);
    if (real.length > 0) return real.reduce((best, path) => (base_name(path) > base_name(best) ? path : best));
    return paths.find((path) => base_name(path) === FIXTURE_FILE) ?? null;
}
