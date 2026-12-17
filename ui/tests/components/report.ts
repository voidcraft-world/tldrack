import { globSync, readFileSync } from 'node:fs';
import { relative, resolve } from 'node:path';
import { z } from 'zod';
import { report_table } from '../report-table.ts';

// Add a component once the suite exercises every executable line. A regression in
// one cannot be hidden by an unrelated component gaining coverage.
const protected_views = [
    'agent-rack/LaunchDirectorySettings.vue',
    'agent-rack/TaskGroupBar.vue',
    'agent-rack/TaskGroupDisclosure.vue',
    'laya-review/FuiDisclosure.vue',
    'laya-review/LayaUndoButton.vue',
    'settings/SettingChoice.vue',
    'settings/SettingSwitch.vue',
];

const counter = z.object({ total: z.int().nonnegative(), covered: z.int().nonnegative(), pct: z.number() });
const summary = z
    .record(z.string(), z.object({ lines: counter }))
    .parse(JSON.parse(readFileSync('coverage/coverage-summary.json', 'utf8')));
const components = globSync('src/**/*.vue')
    .map((path) => resolve(path))
    .sort();
if (!components.length || components.some((path) => !summary[path])) throw new Error('Vue coverage omitted source files.');

const exercised = components.filter((path) => summary[path].lines.covered > 0);
const rows = exercised.map((path) => {
    const { covered, total, pct } = summary[path].lines;
    return [relative('src', path), covered, total, pct];
});
const { covered, total, pct } = summary.total.lines;
rows.push(['All components', covered, total, pct]);
report_table(
    'Vue coverage · ' + exercised.length + ' of ' + components.length + ' components exercised',
    ['Component', 'Covered', 'Lines', '%'],
    rows
);

for (const name of protected_views) {
    const lines = summary[resolve('src', name)]?.lines;
    if (!lines?.covered || lines.covered !== lines.total) {
        console.error('Lost full component line coverage for ' + name);
        process.exitCode = 1;
    }
}
