import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import {
    close_session, eventually, finish_turn, marked_rows, open_rack, spawn_shell, start_rack, stop_rack, terminal_holds, terminal_ready, type_in_terminal,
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
    const heading = card.getByRole('button', { name: /FOR YOU/ });
    assert.equal(await heading.getAttribute('aria-expanded'), 'false');
    await heading.click();
    await card.getByRole('button', { name: /What the agent said before: Pull main/ }).click();
    await card.getByRole('blockquote').waitFor();
    const grip = card.getByRole('separator', { name: 'Resize Task list' });
    await grip.hover();
    const before = await grip.boundingBox();
    assert.ok(before);
    const height = await card.evaluate((node) => node.clientHeight);
    await page.mouse.down();
    await page.mouse.move(before.x + before.width / 2, before.y + before.height / 2 - 60);
    await page.mouse.up();
    await eventually('the bottom grip shrinks the task list', async () => await card.evaluate((node) => node.clientHeight) < height);
    await grip.dblclick();
    await eventually('reset fits the tasks again', async () => await card.evaluate((node) => node.clientHeight) === height);
    // A sealed shell draws no reply, so the journey prints the request the way an agent's renderer would.
    await card.getByRole('button', { name: /build/ }).click();
    const printed = await terminal_ready(page, 'build');
    await type_in_terminal(page, printed, "echo '  - [ ] Pull main in the main checkout'");
    await terminal_holds(printed, 'Pull main in the main checkout', 2);
    // A session's label may have been replaced by its auto-name since the task was filed.
    const review = card.locator('.group').filter({ has: page.getByRole('button', { name: 'Check the new login flow', exact: true }) });
    await review.locator('button.session').click();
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
    await card.getByText('2 open').waitFor({ timeout: UI_TIMEOUT_MS });
    assert.equal(await heading.getAttribute('aria-expanded'), 'false');
    await heading.click();
    await eventually('completion kept after reload', async () => await card.getByText('1 completed today').isVisible());
    // Two tasks stay open, one per session; each session's own box is a checkbox too.
    assert.equal(await card.getByRole('checkbox', { name: /^Mark done:/ }).count(), 2);
    await card.getByText('1 completed today').click();
    await card.getByRole('button', { name: /Undo completion/ }).click();
    await card.getByText('3 open').waitFor({ timeout: UI_TIMEOUT_MS });

    await close_session('review');
    await card.getByText('2 open').waitFor({ timeout: UI_TIMEOUT_MS });
    await eventually('the closed session leaves the task list', async () => await card.getByText('Check the new login flow').count() === 0);
    await spawn_shell('review');
    await page.getByRole('button', { name: /CLOSED 1/ }).click({ timeout: UI_TIMEOUT_MS });
    await page.getByRole('button', { name: /^Reopen review / }).click({ timeout: UI_TIMEOUT_MS });
    await card.getByRole('button', { name: 'review-2', exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
    assert.equal(await card.getByText('3 open').isVisible(), true);
    assert.equal(await card.getByText('Check the new login flow').isVisible(), true);
});
