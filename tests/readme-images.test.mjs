// Run with the capture prerequisites listed in .claude/skills/readme-images/SKILL.md.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

test('the README demo opens the selected session and shows its files and device samples', (t) => {
    const demo = new URL('../scripts/readme-images/', import.meta.url);
    const scene = JSON.parse(readFileSync(new URL('scene.json', demo), 'utf8'));
    const out = mkdtempSync(join(tmpdir(), 'readme-images-'));
    t.after(() => rmSync(out, { recursive: true, force: true }));
    execFileSync(process.execPath, [fileURLToPath(new URL('capture.mjs', demo)), '--out', out]);

    const page = readFileSync(join(out, 'page.txt'), 'utf8');
    const lines = new Set(page.toLowerCase().split('\n'));
    for (const file of scene.canvas.files) assert.ok(lines.has(file.toLowerCase()), file);
    for (const device of scene.devices) assert.ok(lines.has(device.name.toLowerCase()), device.name);
    assert.doesNotMatch(page, /CANVAS OFFLINE/);
});
