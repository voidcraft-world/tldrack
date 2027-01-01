import test from 'node:test';
import assert from 'node:assert/strict';

import { DECISIONS_PAGE, DIAGRAM_PAGE, EVALS_PAGE, OFFICE_PAGE, PLANS_PAGE, PLAYBOOKS_PAGE, RACK_PAGE, REVIEW_PAGE, SETTINGS_PAGE, STATS_PAGE, CODE_MAP_PAGE, TRAINING_PAGE } from '../../src/config/pages.ts';
import { DEFAULT_TAB, SETTINGS_TABS, matching_tabs, page_links, tab_for_key, tab_from_hash, tab_hash } from '../../src/settings/settings-tabs.ts';

test('the page has its ten sections, in order, and opens on the first', () => {
    assert.deepEqual(SETTINGS_TABS.map((tab) => tab.id), ['directories', 'profiles', 'models', 'layout', 'appearance', 'terminal-fx', 'setup', 'features', 'plugins', 'help']);
    assert.equal(DEFAULT_TAB, 'directories');
    // Every tab says what it is for: the strip shows a word, and the title carries the sentence.
    assert.ok(SETTINGS_TABS.every((tab) => tab.label.length > 0 && tab.title.length > 10));
});

test('the hash names a tab: with or without its #, in any case', () => {
    assert.equal(tab_from_hash('#features'), 'features');
    assert.equal(tab_from_hash('features'), 'features');
    assert.equal(tab_from_hash('#APPEARANCE'), 'appearance');
    // The door FEATURES, the Laya card and the doctor's row all use.
    assert.equal(tab_from_hash('#plugins'), 'plugins');
    for (const tab of SETTINGS_TABS) assert.equal(tab_from_hash(tab_hash(tab.id)), tab.id);
});

test('an empty or unknown hash is the first tab, never an error', () => {
    for (const hash of ['', '#', '#nope', '#features/extra', '#__proto__', '# features']) assert.equal(tab_from_hash(hash), 'directories', hash);
});

test('the arrow keys walk the strip and wrap; Home and End jump; any other key is not the strip’s', () => {
    assert.equal(tab_for_key('directories', 'ArrowLeft'), 'help');
    assert.equal(tab_for_key('help', 'ArrowRight'), 'directories');
    assert.equal(tab_for_key('models', 'ArrowUp'), 'profiles');
    assert.equal(tab_for_key('models', 'ArrowDown'), 'layout');
    assert.equal(tab_for_key('appearance', 'Home'), 'directories');
    assert.equal(tab_for_key('features', 'End'), 'help');
    assert.equal(tab_for_key('plugins', 'Tab'), null);
});

test('search matches keywords and arrow keys stay within visible sections', () => {
    assert.equal(matching_tabs('  EFFORT  codex ')[0]?.id, 'models');
    assert.equal(matching_tabs('shader effects')[0]?.id, 'features');
    assert.equal(matching_tabs('terminal fx')[0]?.id, 'terminal-fx');
    assert.equal(matching_tabs('font')[0]?.id, 'appearance');
    for (const page of ['Training', 'Plans', 'Playbooks', 'Decisions']) assert.equal(matching_tabs(page)[0]?.id, 'help');
    assert.ok(matching_tabs('Stats').some((tab) => tab.id === 'help'));
    assert.equal(matching_tabs('anything else').length, 0);
    const tabs = matching_tabs('launch');
    assert.equal(tab_for_key('models', 'ArrowDown', tabs), 'directories');
    assert.equal(tab_for_key('appearance', 'ArrowDown', tabs), null);
});

test('the other pages are resolved beside this one, wherever it was served from', () => {
    const at_root = page_links(`http://127.0.0.1:7682/${SETTINGS_PAGE}#features`);
    const pages = [RACK_PAGE, OFFICE_PAGE, REVIEW_PAGE, DIAGRAM_PAGE, EVALS_PAGE, TRAINING_PAGE, PLANS_PAGE, PLAYBOOKS_PAGE, DECISIONS_PAGE, STATS_PAGE, CODE_MAP_PAGE];
    assert.deepEqual(
        at_root.map((link) => link.href),
        pages.map((page) => `http://127.0.0.1:7682/${page}`),
    );
    // Behind a proxy that serves the pages under a path, they stay under that path.
    const proxied = page_links(`https://machine.example/rack/${SETTINGS_PAGE}?x=1#setup`);
    assert.deepEqual(proxied.map((link) => link.href), pages.map((page) => `https://machine.example/rack/${page}`));
    assert.ok(proxied.every((link) => link.label && link.title));
});

test('an address that is not a URL yields no links', () => {
    assert.deepEqual(page_links('not a url'), []);
});
