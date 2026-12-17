import { globSync, readFileSync, writeFileSync } from 'node:fs';
import { relative, resolve, sep } from 'node:path';
import { z } from 'zod';
import { report_table } from '../report-table.ts';

// The full inventory is mandatory. Ratchet missed lines per exercised component so a
// gain in one view cannot mask lost coverage in another. New coverage is banked on request.
const mode = process.argv[2];
if (process.argv.length > 3 || (mode && !['--tighten', '--record'].includes(mode))) throw new Error('Expected --tighten or --record');

const count = z.int().nonnegative();
const counter = z.object({ total: count, covered: count, pct: z.number() }).refine(({ total, covered }) => covered <= total);
const summary = z
    .record(z.string(), z.object({ lines: counter }))
    .parse(JSON.parse(readFileSync('coverage/coverage-summary.json', 'utf8')));
const components = globSync('src/**/*.vue')
    .map((path) => resolve(path))
    .sort();
if (!components.length || components.some((path) => !summary[path])) throw new Error('Vue coverage omitted source files.');

const baseline = new URL('./missed-lines.json', import.meta.url);
const limits = z.record(z.string(), count).parse(JSON.parse(readFileSync(baseline, 'utf8')));
const current: Record<string, number> = {};
const rows: (number | string)[][] = [];
let regressions = 0;
for (const path of components) {
    const name = relative('src', path).split(sep).join('/');
    const { covered, total, pct } = summary[path].lines;
    const missed = total - covered;
    const previous = limits[name];
    if (covered) current[name] = missed;
    else if (previous === undefined) continue;
    const regressed = !covered || (previous !== undefined && missed > previous);
    if (regressed) regressions++;
    rows.push([
        name,
        covered,
        total,
        pct,
        missed,
        previous ?? '—',
        regressed ? 'REGRESSION' : previous === undefined ? 'NEW' : missed < previous ? 'IMPROVED' : 'PASS',
    ]);
}
const { covered, total, pct } = summary.total.lines;
rows.push(['All components', covered, total, pct, total - covered, '—', regressions ? regressions + ' regressions' : '']);
report_table(
    'Vue coverage · ' + Object.keys(current).length + ' of ' + components.length + ' components exercised',
    ['Component', 'Covered', 'Lines', '%', 'Missed', 'Limit', 'Result'],
    rows
);

if (mode === '--record' || (mode === '--tighten' && !regressions)) {
    writeFileSync(baseline, JSON.stringify(current, null, 2) + '\n');
} else if (regressions) process.exitCode = 1;
