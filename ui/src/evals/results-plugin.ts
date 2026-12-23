/**
 * The latest benchmark (`virtual:bench-results`) and study (`virtual:bench-study`) are picked
 * independently at build time. Only EVALS imports the study. Which file: owned by results-pick.ts — see the note there.
 *
 * Why at build time: each series shows only one run, and a glob of the folder
 * bundled them all, every run kept since the first. Each bench run grew both pages by its whole file
 * (the 2026-12-06 run: 17.6 KB gzip each) for nothing either page draws. Picked here, a page carries
 * the file it shows and no other. Study fixtures in the static export: owned by
 * `scripts/export-evals.mjs` — see the note there.
 *
 * Node only: `vite.config.ts` and the export load it, the pages import only the module it makes.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';

import { base_name, pick_results_file } from './results-pick.ts';

export const RESULTS_MODULE = 'virtual:bench-results';
export const STUDY_MODULE = 'virtual:bench-study';
/** `bench/results/`, beside this package. */
export const RESULTS_DIR = fileURLToPath(new URL('../../../bench/results/', import.meta.url));

export const STUDIES_DIR = fileURLToPath(new URL('../../../bench/studies/', import.meta.url));

function picked_file(dir: string): string | null {
    let names: string[];
    try {
        names = readdirSync(dir).filter((name) => name.endsWith('.json'));
    } catch {
        names = [];
    }
    return pick_results_file(names);
}

/** A dated copy of the fixture is still a fixture. Decide before the public build follows any study imports. */
export function study_source(dir: string = STUDIES_DIR): 'none' | 'fixture' | 'measured' {
    const picked = picked_file(dir);
    if (!picked) return 'none';
    const raw = JSON.parse(readFileSync(join(dir, picked), 'utf8'));
    return picked === 'fixture.json' || raw?.fixture === true ? 'fixture' : 'measured';
}

/** The module's code: the picked file's name and its JSON, or two nulls when the folder holds none. */
export function results_module_code(dir: string | null): string {
    const picked = dir === null ? null : picked_file(dir);
    if (dir === null || picked === null) return 'export const file = null;\nexport const raw = null;\n';
    return `export const file = ${JSON.stringify(base_name(picked))};\nexport { default as raw } from ${JSON.stringify(join(dir, picked))};\n`;
}

export function bench_results(dir: string = RESULTS_DIR, studies: string | null = STUDIES_DIR): Plugin {
    const sources = new Map([
        [RESULTS_MODULE, dir],
        [STUDY_MODULE, studies],
    ]);
    return {
        name: 'tldrack-bench-results',
        resolveId(id) {
            return sources.has(id) ? `\0${id}` : null;
        },
        load(id) {
            if (!id.startsWith('\0')) return null;
            const folder = sources.get(id.slice(1));
            if (folder === undefined) return null;
            // The dev server re-picks when a run lands in the folder.
            if (folder !== null) this.addWatchFile(folder);
            return results_module_code(folder);
        },
    };
}
