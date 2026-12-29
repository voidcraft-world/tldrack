/**
 * Journey: the standalone Office in a small window. With a session focused it draws the activity map over the scene, and
 * with old data it draws STALE. Each stays readable beside the other and beside the controls at the top, at every size
 * here, and STALE keeps the bottom left corner where there is room for both.
 *
 * No rack page is open, so the journey is the rack: it sends one over the Office's channel, once, and moves the page's
 * clock past the age the Office accepts.
 *
 * The planted break: `position: absolute; left: 8px; bottom: 8px` on `.office__stale` in `src/agent-office/AgentOfficeView.vue` puts
 * STALE under the map, and fails this at the sizes under 400 pixels wide.
 * A dock that keeps less room than the lens column takes (`padding-top: 60px` on `.office__dock`) draws the lens over it.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { OFFICE_PAGE } from '../../src/config/pages.ts';
import { OFFICE_CHANNEL, OFFICE_STALE_MS } from '../../src/engine/terminal/agent-office-link.ts';
import { UI_TIMEOUT_MS, open_page, start_rack, stop_rack, watch } from './harness.ts';

interface Box {
    x: number;
    y: number;
    width: number;
    height: number;
}

const NARROW = [
    { width: 380, height: 320 },
    { width: 380, height: 700 },
    { width: 340, height: 320 },
    { width: 470, height: 400 },
    { width: 470, height: 320 },
] as const;
const WIDE = { width: 900, height: 600 } as const;

async function box_of(part: Locator): Promise<Box> {
    const box = await part.boundingBox();
    assert.ok(box, 'the part is not drawn');
    return box;
}

const apart = (a: Box, b: Box): boolean => a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y;

describe('the standalone Office in a small window', () => {
    let page: Page;
    let stale: Locator;
    let map: Locator;

    before(async () => {
        await start_rack({ scene: true });
        page = await open_page(OFFICE_PAGE);
        stale = page.getByText('STALE', { exact: true });
        map = page.getByRole('complementary', { name: 'Selected agent activity' });
    });
    after(async () => {
        await stop_rack();
    });

    /** STALE overlaps nothing drawn over the scene, and is whole inside the window. */
    async function assert_readable(size: { width: number; height: number }): Promise<void> {
        const at = `${size.width}x${size.height}`;
        const tag = await box_of(stale);
        const canvas = await box_of(page.locator('.office__stage canvas'));
        const row = await box_of(page.getByRole('status', { name: 'Current session' }));
        assert.ok(canvas.y + canvas.height <= row.y, `3D canvas covers the session bar at ${at}: ${JSON.stringify({ canvas, row })}`);
        assert.ok(tag.x >= 0 && tag.y >= 0 && tag.x + tag.width <= size.width && tag.y + tag.height <= size.height, `STALE leaves the window at ${at}`);
        const others = {
            'the activity map': map,
            'the Scene button': page.getByRole('button', { name: 'Scene settings' }),
            'the lens': page.getByLabel('Office vision'),
            'the camera controls': page.locator('.office__tools'),
        };
        for (const [name, part] of Object.entries(others)) {
            const box = await box_of(part);
            assert.ok(apart(tag, box), `STALE and ${name} overlap at ${at}: ${JSON.stringify({ tag, box })}`);
        }
    }

    test('a focused session opens the map, and old data says STALE', async () => {
        // Held from before the data is sent: a page slow enough to draw it late would find it old already.
        const sent_at = Date.now();
        await page.clock.setFixedTime(sent_at);
        await page.evaluate((name) => {
            const channel = new BroadcastChannel(name);
            const sessions = [{ session: 'demo', state: 'busy', live: true, activity: { zone: 'terminal', tool: 'Bash', detail: 'npm test' } }];
            channel.postMessage({ type: 'office:rack', rack: { sessions, focused: 'demo', reachable: true, frozen: false } });
            channel.close();
        }, OFFICE_CHANNEL);
        await map.getByRole('status').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await stale.count(), 0);
        await page.clock.setFixedTime(sent_at + OFFICE_STALE_MS + 5_000);
        await stale.waitFor({ timeout: UI_TIMEOUT_MS });
    });

    for (const size of NARROW)
        test(`STALE is readable beside the open map at ${size.width}x${size.height}`, async () => {
            await page.setViewportSize(size);
            await assert_readable(size);
        });

    test('a wide window keeps STALE in the bottom left corner, level with the map', async () => {
        await page.setViewportSize(WIDE);
        await assert_readable(WIDE);
        const [tag, card] = [await box_of(stale), await box_of(map)];
        assert.ok(tag.x < 20 && Math.abs(tag.y + tag.height - card.y - card.height) <= 4, `STALE left its corner: ${JSON.stringify({ tag, card })}`);
    });

    test('closing the map gives STALE the bottom left corner of a narrow window', async () => {
        await page.setViewportSize(NARROW[0]);
        await map.getByRole('button', { name: 'Close activity map' }).click();
        await map.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        const [tag, row] = [await box_of(stale), await box_of(page.getByRole('status', { name: 'Current session' }))];
        assert.ok(tag.x < 20 && row.y - tag.y - tag.height < 14, `STALE left its corner: ${JSON.stringify({ tag, row })}`);
        assert.deepEqual(watch(page).problems(), []);
    });
});
