import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import {
    eventually, finish_turn, marked_rows, open_rack, spawn_shell, start_rack, stop_rack, terminal_holds, terminal_ready, type_in_terminal,
    UI_TIMEOUT_MS,
} from './harness.ts';

after(stop_rack);

test('FOR YOU pools two sessions, opens a task where it was asked and keeps ticks after reload', async () => {
    await start_rack();
    await spawn_shell('build');
    await spawn_shell('review');
    const page = await open_rack();
    const card = page.getByRole('region', { name: 'For you' });
    await finish_turn('build', 'Two things left.\n### FOR YOU\n- [ ] Pull main in the main checkout\n- [ ] Restart the dev server');
    await finish_turn('review', '### FOR YOU\n- [ ] Check the new login flow');
    await card.getByText('3 open').waitFor({ timeout: UI_TIMEOUT_MS });
    await card.getByRole('button', { name: /What the agent said before: Pull main/ }).click();
    await card.getByRole('blockquote').waitFor();
    // A sealed shell draws no reply, so the journey prints the request the way an agent's renderer would.
    await card.getByRole('button', { name: /build/ }).click();
    const printed = await terminal_ready(page, 'build');
    await type_in_terminal(page, printed, "echo '  - [ ] Pull main in the main checkout'");
    await terminal_holds(printed, 'Pull main in the main checkout', 2);
    await card.getByRole('button', { name: /review/ }).click();
    await terminal_ready(page, 'review');
    // A press on the task opens its session and marks the request there: the printed line, which
    // the text opens, and not the command above it.
    await card.getByRole('button', { name: 'Pull main in the main checkout', exact: true }).click();
    const build = await terminal_ready(page, 'build');
    await build.locator('.rack-find-box').first().waitFor({ timeout: UI_TIMEOUT_MS });
    assert.deepEqual((await marked_rows(build)).map((row) => row.text), ['  - [ ] Pull main in the main checkout']);
    // Paging back to a request the conversation has moved on from needs an agent's scroll keys,
    // which a sealed shell does not have: bridge/tests/test_index_patch.py runs that loop.
    assert.equal(await card.evaluate((node) => node.scrollWidth <= node.clientWidth), true);
    await card.getByRole('checkbox', { name: /Pull main/ }).click();
    await card.getByText('2 open').waitFor({ timeout: UI_TIMEOUT_MS });
    await page.reload();
    await eventually('completion kept after reload', async () => await card.getByText('1 completed today').isVisible());
    // Two tasks stay open, one per session; each session's own box is a checkbox too.
    assert.equal(await card.getByRole('checkbox', { name: /^Mark done:/ }).count(), 2);
    await card.getByText('1 completed today').click();
    await card.getByRole('button', { name: /Undo completion/ }).click();
    await card.getByText('3 open').waitFor({ timeout: UI_TIMEOUT_MS });
});
