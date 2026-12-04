/**
 * The parameters every fast-check property in `ui` runs under (`tests/unit/property-*.test.ts` and
 * `tests/e2e/sanitizer.e2e.ts`): one place decides how many examples and which seed.
 *
 * THE GATE (no variable set): a fixed seed and 100 runs, so the edit hook, `npm test` and CI draw the same
 * examples on every run and a property never flakes. A failure there is a bug, never bad luck.
 *
 * THE WEEKLY RUN (docs/TESTING.md § Names owns the contract the bridge's `conftest.py` also reads):
 * - `PROPERTY_RUNS=<n>` runs n examples on a random seed;
 * - `TLDRACK_PROPERTY_SEED=random` draws a seed; any other value is that seed, which is how a weekly
 *   failure replays on any machine (with the same `PROPERTY_RUNS`).
 * A seed this file drew is printed once, before the first property, so the run's log holds it even when
 * the failure report is cut. fast-check's own report also names the seed and the shrunk counterexample's
 * path.
 */
import type { Parameters } from 'fast-check';

/** The gate's seed. Any fixed number would do; changing it changes every example the gate draws. */
export const GATE_SEED = 0x7d1a_c4e3;
/** The gate's example count per property. */
export const GATE_RUNS = 100;

export const PROPERTY_RUNS_ENV = 'PROPERTY_RUNS';
export const PROPERTY_SEED_ENV = 'TLDRACK_PROPERTY_SEED';

/** The seed and run count the environment asks for: the gate's, or the weekly run's. Throws on a value
 *  that is not one, so a typo in the weekly job fails loudly instead of quietly running the gate. */
export function property_choice(env: NodeJS.ProcessEnv = process.env): { seed: number; num_runs: number; random: boolean } {
    const runs_text = env[PROPERTY_RUNS_ENV]?.trim() ?? '';
    const seed_text = env[PROPERTY_SEED_ENV]?.trim() ?? '';
    let num_runs = GATE_RUNS;
    if (runs_text) {
        num_runs = Number(runs_text);
        if (!Number.isInteger(num_runs) || num_runs < 1) throw new Error(`${PROPERTY_RUNS_ENV}=${runs_text}: a whole number of runs, 1 or more`);
    }
    if (seed_text && seed_text !== 'random') {
        const seed = Number(seed_text);
        if (!Number.isSafeInteger(seed)) throw new Error(`${PROPERTY_SEED_ENV}=${seed_text}: \`random\` or an integer seed`);
        return { seed: seed | 0, num_runs, random: false };
    }
    if (seed_text === 'random' || runs_text) return { seed: (Math.random() * 0x1_0000_0000) | 0, num_runs, random: true };
    return { seed: GATE_SEED, num_runs, random: false };
}

let chosen: { seed: number; num_runs: number } | null = null;

/** fast-check's `Parameters` for this run: pass it as `fc.assert(property, gate_params())`. Decided once
 *  per process, so every property in a file shares the one printed seed. */
export function gate_params<T = unknown>(): Parameters<T> {
    if (!chosen) {
        const choice = property_choice();
        if (choice.random || process.env[PROPERTY_SEED_ENV]) {
            process.stderr.write(`property: seed ${choice.seed}, ${choice.num_runs} runs (replay: ${PROPERTY_SEED_ENV}=${choice.seed} ${PROPERTY_RUNS_ENV}=${choice.num_runs})\n`);
        }
        chosen = { seed: choice.seed, num_runs: choice.num_runs };
    }
    return { seed: chosen.seed, numRuns: chosen.num_runs };
}
