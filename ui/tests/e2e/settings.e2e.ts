import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import { UI_TIMEOUT_MS, bridge_json, open_page, open_rack, save_directories, snapshot, spawn_shell, start_rack, stop_rack } from './harness.ts';

describe('settings from a sealed rack', () => {
    before(async () => { await start_rack(); });
    after(async () => { await stop_rack(); });

    test('one click opens the window, edits persist and Quick view shares the settings', async () => {
        const rack = await open_rack();
        const [settings] = await Promise.all([
            rack.waitForEvent('popup'),
            rack.getByRole('button', { name: /Rack settings/ }).click(),
        ]);
        await settings.getByRole('heading', { name: 'Directories' }).waitFor();
        await settings.getByRole('button', { name: 'Add directory' }).click();
        await settings.getByLabel('Display name').fill('Second');
        await settings.getByLabel('Path on the bridge').fill('relative');
        await settings.getByRole('button', { name: 'Save directory' }).click();
        await settings.getByText(/Use an absolute path/).waitFor();
        await settings.getByLabel('Path on the bridge').fill('/');
        await settings.getByRole('button', { name: 'Save directory' }).click();
        await settings.getByRole('button', { name: 'Set default to Second' }).click();
        await settings.locator('.dir-row', { hasText: 'Second' }).getByText('Default', { exact: true }).waitFor();
        await settings.reload();
        await settings.getByRole('button', { name: 'Grid', exact: true }).click();
        await settings.getByLabel('Filter directories').fill('second');
        assert.equal(await settings.locator('.dir-row').count(), 1);
        await settings.getByRole('tab', { name: 'Profiles' }).click();
        await settings.getByRole('button', { name: 'Pause' }).click();
        await settings.getByRole('button', { name: 'Resume' }).click();
        await settings.getByRole('button', { name: 'Pause' }).waitFor();
        await settings.getByRole('tab', { name: 'Features' }).click();
        await settings.getByRole('button', { name: 'Lite', exact: true }).click();
        await settings.getByText('Review changes before applying').waitFor();
        await settings.getByRole('button', { name: 'Cancel', exact: true }).click();
        await settings.getByText('Review changes before applying').waitFor({ state: 'hidden' });
        await settings.getByRole('tab', { name: 'Plugins' }).click();
        const plugin = settings.getByRole('switch', { name: 'worktree', exact: true });
        await plugin.waitFor({ state: 'attached' });
        const original = await plugin.isChecked();
        await settings.locator('label').filter({ has: plugin }).click();
        await settings.getByRole('button', { name: 'Discard plugin changes' }).click();
        assert.equal(await plugin.isChecked(), !original);
        await settings.getByRole('button', { name: 'Confirm discard' }).click();
        await settings.getByText('Pending restart', { exact: true }).waitFor({ state: 'hidden' });
        assert.equal(await plugin.isChecked(), original);
        await settings.getByLabel('Find a setting').fill('density');
        await settings.getByLabel('Find a setting').press('Enter');
        await settings.getByLabel('Density').selectOption('comfortable');
        await rack.getByRole('button', { name: 'Quick view' }).click();
        assert.equal(await rack.locator('#rack-density').inputValue(), 'comfortable');
        await rack.locator('#rack-stats').selectOption('on');
        await settings.locator('input[role="switch"]:checked').waitFor({ state: 'attached' });
        await settings.setViewportSize({ width: 390, height: 830 });
        await settings.getByLabel('Settings section').selectOption('directories');
        await settings.locator('.dir-row').first().waitFor();
        assert.equal(await settings.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
        await settings.close();
        await rack.close();
    });

    test('a directory image survives a reload and replaces the launch and group labels until removed', async () => {
        await save_directories('example');
        const settings = await open_page('settings.html#directories');
        settings.setDefaultTimeout(UI_TIMEOUT_MS);
        const edit = settings.getByRole('button', { name: 'Edit example' });
        await edit.click();
        const png = await settings.evaluate(() => {
            const canvas = document.createElement('canvas');
            canvas.width = 240;
            canvas.height = 120;
            const ctx = canvas.getContext('2d')!;
            ctx.fillStyle = '#f08';
            ctx.fillRect(0, 0, 240, 120);
            return canvas.toDataURL().split(',')[1];
        });
        const [picker] = await Promise.all([
            settings.waitForEvent('filechooser'),
            settings.getByRole('button', { name: 'Choose image' }).click(),
        ]);
        await picker.setFiles({
            name: 'sample.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64'),
        });
        await settings.getByRole('button', { name: 'Remove image' }).waitFor();
        const save = settings.getByRole('button', { name: 'Save directory' });
        await save.click();
        await settings.locator('.dir-row img').waitFor();
        await settings.reload();
        await settings.locator('.dir-row img').waitFor();
        await spawn_shell('example-shell');
        const rack = await open_rack();
        rack.setDefaultTimeout(UI_TIMEOUT_MS);
        const launch = rack.getByRole('button', { name: 'New session in example' });
        const heading = rack.getByTitle('Collapse example', { exact: true });
        await launch.locator('img').waitFor();
        await heading.locator('img').waitFor();
        assert.equal(await heading.locator('img').evaluate((img: HTMLImageElement) => img.naturalWidth), 80);
        const office = await open_page('office.html');
        await office.locator('.office__directory img[alt="example"]').waitFor({ timeout: UI_TIMEOUT_MS });
        if (process.env.SHOT) await office.screenshot({ path: `${process.env.SHOT}/directory-office.png` });
        await office.close();
        await edit.click();
        await settings.getByRole('button', { name: 'Remove image' }).click();
        await save.click();
        await settings.locator('.dir-row img').waitFor({ state: 'detached' });
        await rack.reload();
        await launch.getByText('example').waitFor();
        await heading.getByText('example').waitFor();
        await settings.close();
        await rack.close();
    });

    test('the automatic cleanup is off, and its wait is saved for every device', async () => {
        const rack = await open_rack();
        const [settings] = await Promise.all([rack.waitForEvent('popup'), rack.getByRole('button', { name: /Rack settings/ }).click()]);
        await settings.getByRole('tab', { name: 'Features' }).click();
        const wait = settings.getByLabel('Hours a finished worktree stays idle before it is removed');
        await wait.waitFor();
        assert.equal(await settings.getByRole('switch', { name: 'Automatic cleanup' }).isChecked(), false);
        assert.equal(await wait.inputValue(), '24');
        await wait.fill('48');
        await wait.press('Tab');
        await settings.reload();
        await settings.getByRole('tab', { name: 'Features' }).click();
        await wait.waitFor();
        assert.equal(await wait.inputValue(), '48');
        if (process.env.SHOT) await settings.getByText('Automatic cleanup').first().scrollIntoViewIfNeeded();
        if (process.env.SHOT) await settings.screenshot({ path: `${process.env.SHOT}/settings.png` });
        await settings.close();
    });

    test('Layout and Appearance open and save with the bridge gone', async () => {
        const settings = await open_page('settings.html#help');
        const loaded = (names: string[]) => names.every((name) => performance.getEntriesByType('resource').some((entry) => entry.name.includes(name) && (entry as PerformanceResourceTiming).responseEnd > 0));
        await settings.waitForFunction(loaded, ['LayoutTab', 'AppearanceTab']);
        await settings.route('**/*', (route) => route.abort());
        await settings.getByRole('tab', { name: 'Rack & canvas' }).click();
        await settings.getByLabel('Density').selectOption('compact');
        await settings.getByRole('tab', { name: 'Terminal', exact: true }).click();
        await settings.locator('[data-setting^="browser."]').first().waitFor();
        assert.equal(await settings.evaluate(() => localStorage.getItem('tldrack:rack-density')), 'compact');
        await settings.close();
    });
});

describe('profile display order', () => {
    before(async () => { await start_rack({ reviewer: 'double', lesson_draw: 0 }); });
    after(async () => { await stop_rack(); });

    test('dragging a launch tile moves the profile without starting a session and keeps its position after reload', async () => {
        const rack = await open_rack();
        const options = { timeout: UI_TIMEOUT_MS };
        const first = rack.locator('[data-profile-id="invented"]');
        const second = rack.locator('[data-profile-id="invented-codex"]');
        await rack.locator('.rack__project').first().click(options);
        await second.locator('.rack__chip').dragTo(first, options);
        await second.locator('.rack__chip-label', { hasText: 'P1' }).waitFor(options);
        assert.equal(await rack.locator('.rack__fork, .usage-dialog').count(), 0);
        assert.deepEqual((await snapshot()).sessions, []);
        assert.deepEqual((await bridge_json<{ order: string[] }>('/profile-availability')).order, ['invented-codex', 'invented']);
        await rack.reload();
        const directory = rack.locator('.rack__project').first();
        await directory.waitFor(options);
        assert.equal(await rack.locator('.rack__tile').count(), 0);
        await directory.click(options);
        await second.locator('.rack__chip-label', { hasText: 'P1' }).waitFor(options);
        await second.locator('.rack__chip').press('Alt+ArrowRight', options);
        await first.locator('.rack__chip-label', { hasText: 'P1' }).waitFor(options);
        await first.locator('.rack__more').click(options);
        await rack.getByRole('button', { name: 'Usage', exact: true }).click(options);
        await rack.locator('.usage-dialog').waitFor(options);
        await rack.keyboard.press('Escape');
        assert.deepEqual((await snapshot()).sessions, []);
    });
});
