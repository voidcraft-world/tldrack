import { fileURLToPath } from 'node:url';
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vite';

import { mermaid_metadata } from './scripts/mermaid-build.ts';
import { font_file_name } from './src/engine/terminal/terminal-fonts.ts';
import { bench_results } from './src/evals/results-plugin.ts';

/**
 * One build, one page per name in `src/config/pages.ts`. The bridge serves `dist/` at
 * `/`, and each page opens the others by relative address, so `base` is relative: the build
 * works at any path, behind any proxy.
 *
 * No alias: sources import each other by relative path, so a host application that imports
 * `@tldrack/ui/…` needs nothing from this file.
 */
const page = (name: string): string => fileURLToPath(new URL(name, import.meta.url));

export default defineConfig({
    base: './',
    // The standalone pages use only the Composition API. Hosts build the exported sources with their own Vue settings.
    plugins: [
        vue({ features: { optionsAPI: false } }),
        bench_results(),
        { name: 'tldrack-mermaid-metadata', apply: 'build', enforce: 'pre', transform: mermaid_metadata },
    ],
    // `@tldrack/schemas` is a link to `../schemas` in a checkout, which has no node_modules of
    // its own here: its `zod` is this package's, and there is exactly one copy in the bundle.
    resolve: { dedupe: ['zod'] },
    // The evals page bundles a results file, which lives beside this package (`../bench`).
    server: { fs: { allow: ['..'] } },
    build: {
        target: 'es2023',
        rollupOptions: {
            // A bundled typeface keeps a fixed name: ttyd's page asks for it. Owned by terminal-fonts.ts.
            output: { assetFileNames: (asset) => font_file_name(asset.names) ?? 'assets/[name]-[hash][extname]' },
            input: {
                index: page('index.html'),
                review: page('review.html'),
                diagram: page('diagram.html'),
                office: page('office.html'),
                evals: page('evals.html'),
                settings: page('settings.html'),
                training: page('training.html'),
                plans: page('plans.html'),
                map: page('map.html'),
                playbooks: page('playbooks.html'),
                findings: page('findings.html'),
                decisions: page('decisions.html'),
                stats: page('stats.html'),
                code_map: page('code-map.html'),
            },
        },
    },
});
