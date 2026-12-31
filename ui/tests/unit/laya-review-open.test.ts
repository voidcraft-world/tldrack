import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { afterEach, describe, test } from 'node:test';

// The two doors to the REVIEW window. Why one moves an open page and the other does not: owned by
// `src/laya-review/open.ts` — see the note there.
import { LAYA_REVIEW_GO_MESSAGE, LAYA_REVIEW_TARGET, open_laya_review, show_laya_review } from '../../src/laya-review/open.ts';

const ORIGIN = 'http://127.0.0.1:7682';

interface FakeWindow {
    location: { origin: string; pathname: string; href: string };
    posted: unknown[];
    focused: number;
    postMessage(message: unknown): void;
    focus(): void;
}

/** A popup as `window.open('', name)` hands it back: a fresh one is `about:blank`, an open one shows its page. */
function popup(pathname: string | null): FakeWindow {
    return {
        location: pathname === null ? { origin: 'null', pathname: 'blank', href: 'about:blank' } : { origin: ORIGIN, pathname, href: `${ORIGIN}${pathname}?view=recent&session=docs-lane` },
        posted: [],
        focused: 0,
        postMessage(message) {
            this.posted.push(message);
        },
        focus() {
            this.focused++;
        },
    };
}

/** The opener's own page, whose `window.open` answers with `found` (null: the browser blocked it). */
function stand_on_the_rack(found: FakeWindow | null): { targets: string[] } {
    const seen = { targets: [] as string[] };
    (globalThis as { window?: unknown }).window = {
        location: { origin: ORIGIN, href: `${ORIGIN}/index.html` },
        open(url: string, target: string) {
            assert.equal(url, '', 'an empty URL: the named window is found, never navigated by the open itself');
            seen.targets.push(target);
            return found;
        },
    };
    return seen;
}

afterEach(() => {
    delete (globalThis as { window?: unknown }).window;
});

describe('show_laya_review', () => {
    test('a fresh popup is pointed at the deck', () => {
        const win = popup(null);
        const seen = stand_on_the_rack(win);
        assert.equal(show_laya_review(), 'opened');
        assert.deepEqual(seen.targets, [LAYA_REVIEW_TARGET]);
        assert.equal(win.location.href, `${ORIGIN}/review.html`);
        assert.equal(win.focused, 1);
    });

    test('an open REVIEW comes forward where it stands: no message, no navigation', () => {
        const win = popup('/review.html');
        const before = win.location.href;
        stand_on_the_rack(win);
        assert.equal(show_laya_review(), 'focused');
        assert.deepEqual(win.posted, []);
        assert.equal(win.location.href, before);
        assert.equal(win.focused, 1);
    });

    test('a blocked popup is reported, so the button can say why nothing happened', () => {
        stand_on_the_rack(null);
        assert.equal(show_laya_review(), 'blocked');
    });
});

describe('open_laya_review', () => {
    test('an open REVIEW is moved to the place asked for, by message and not by reload', () => {
        const win = popup('/review.html');
        const before = win.location.href;
        stand_on_the_rack(win);
        assert.equal(open_laya_review(undefined, 'recent', { session: { name: 'schemas-lane', since: null } }), 'focused');
        assert.deepEqual(win.posted, [{ type: LAYA_REVIEW_GO_MESSAGE, href: `${ORIGIN}/review.html?view=recent&session=schemas-lane` }]);
        assert.equal(win.location.href, before);
    });

    test('a window of that name showing another page is navigated', () => {
        const win = popup('/plans.html');
        stand_on_the_rack(win);
        assert.equal(open_laya_review(), 'opened');
        assert.equal(win.location.href, `${ORIGIN}/review.html`);
    });
});

describe('the canvas pane’s REVIEW button', () => {
    const pane = readFileSync(new URL('../../src/agent-rack/AgentCanvasPane.vue', import.meta.url), 'utf8');

    test('sits after PLANS with only the switched PROJECT MAP and PLAYBOOKS buttons between them, in that order', () => {
        const plans = pane.indexOf('@click="open_plans"');
        const review = pane.indexOf('@click="open_review"');
        assert.notEqual(plans, -1);
        assert.ok(plans < review);
        const between = pane.slice(plans, review).split('<button').slice(1, -1);
        const labels = between.map((button) => button.match(/>([^<]*)<\/button>/)?.[1].trim());
        assert.deepEqual(labels, ['PROJECT MAP', 'PLAYBOOKS']);
        assert.match(between[0]!, /v-if="project_map_on"[\s\S]*@click\.stop="[^"]*\bopen_project_map\(/);
        assert.match(between[1]!, /v-if="playbooks_on"[\s\S]*@click="open_playbooks"/);
    });

    test('opens through the one owner of the REVIEW window, never an address of its own', () => {
        assert.match(pane, /show_laya_review\(\)/);
        assert.equal(pane.includes('REVIEW_PAGE'), false);
    });
});
