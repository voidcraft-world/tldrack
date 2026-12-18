import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { eventually, finish_turn, open_rack, spawn_shell, start_rack, stop_rack, terminal_ready, UI_TIMEOUT_MS } from './harness.ts';

after(stop_rack);

test('FOR YOU pools two sessions, follows the source and keeps ticks after reload', async () => {
    await start_rack();
    await spawn_shell('build');
    await spawn_shell('review');
    const page = await open_rack();
    const card = page.getByRole('region', { name: 'For you' });
    await finish_turn('build', 'Two things left.\n### FOR YOU\n- [ ] Pull main in the main checkout\n- [ ] Restart the dev server');
    await finish_turn('review', '### FOR YOU\n- [ ] Check the new login flow');
    await card.getByText('3 open').waitFor({ timeout: UI_TIMEOUT_MS });
    await card.getByText('Pull main in the main checkout').click();
    await card.getByRole('blockquote').waitFor();
    await card.getByRole('button', { name: /review/ }).click();
    await terminal_ready(page, 'review');
    await card.getByRole('button', { name: /build/ }).click();
    await terminal_ready(page, 'build');
    assert.equal(await card.evaluate((node) => node.scrollWidth <= node.clientWidth), true);
    await card.getByRole('checkbox', { name: /Pull main/ }).click();
    await card.getByText('2 open').waitFor({ timeout: UI_TIMEOUT_MS });
    await page.reload();
    await eventually('completion kept after reload', async () => await card.getByText('1 completed today').isVisible());
    assert.equal(await card.getByRole('checkbox').count(), 2);
    await card.getByText('1 completed today').click();
    await card.getByRole('button', { name: /Undo completion/ }).click();
    await card.getByText('3 open').waitFor({ timeout: UI_TIMEOUT_MS });
});
