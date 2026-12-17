import { appendFileSync } from 'node:fs';

export function report_table(title: string, headings: string[], rows: (string | number)[][]): void {
    console.log(title);
    console.table(rows.map((row) => Object.fromEntries(headings.map((key, i) => [key, row[i]]))));
    const summary = process.env.GITHUB_STEP_SUMMARY;
    if (summary) {
        const lines = [headings, headings.map(() => '---'), ...rows].map((row) => '| ' + row.map(markdown_cell).join(' | ') + ' |');
        appendFileSync(summary, ['## ' + title, '', ...lines, '', ''].join('\n'));
    }
}

function markdown_cell(value: string | number): string {
    return String(value)
        .replaceAll('<', '&lt;')
        .replaceAll('|', '\\|')
        .replace(/[\r\n]+/g, ' ');
}
