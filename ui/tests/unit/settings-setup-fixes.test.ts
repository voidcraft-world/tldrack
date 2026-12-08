import test from 'node:test';
import assert from 'node:assert/strict';

import { action_key, parse_doctor, type DoctorCheck } from '../../src/settings/doctor-client.ts';
import { parse_update } from '../../src/update/update-client.ts';
import { after_reply, initial_update_state } from '../../src/update/update-status.ts';
import { restart_door, restart_offered, restart_stake } from '../../src/settings/plugin-rows.ts';
import {
    SO_THE_FIX_IS_READ,
    check_row,
    door_consequence,
    door_key,
    door_link,
    door_tip,
    fix_command,
    fix_link,
    fix_snippet,
    is_post_door,
    primary_door,
    split_hint,
    type CheckDoor,
    type CheckRow,
    type LinkDoor,
    type PostDoor,
} from '../../src/settings/setup-fixes.ts';

/** One check as `GET /doctor` sends it, read through the page's own schema. */
function check(over: Record<string, unknown>): DoctorCheck {
    const parsed = parse_doctor({ sections: [{ title: 't', checks: [{ name: 'tmux', level: 'ok', ...over }] }], exit: 0, verdict: 'ready' });
    const first = parsed?.sections[0]?.checks[0];
    assert.ok(first);
    return first;
}

/** What a row draws of its fix, left to right: the words before, the line to copy, the line to fill in, the words after. */
function drawn(row: CheckRow): [string, string, string, string] {
    return [row.before, row.command, row.template, row.after];
}

test('the command is read out of every fix the doctor prints today', () => {
    const cases: Array<[string, string]> = [
        ['brew install tmux', 'brew install tmux'],
        ['brew install ttyd, or https://github.com/tsl0922/ttyd', 'brew install ttyd'],
        ['brew install node, or https://nodejs.org, to build the page (ui/dist)', 'brew install node'],
        ['install tmux with your package manager (Debian, Ubuntu: sudo apt-get install -y tmux)', 'sudo apt-get install -y tmux'],
        ['tldrack hooks --install', 'tldrack hooks --install'],
        ['if that is a wedged bridge: tldrack kill && tldrack up; else quit pid 4242', 'tldrack kill && tldrack up'],
        ['quit it, or run the rack elsewhere: tldrack up --port <n> --status-port <n>', 'tldrack up --port <n> --status-port <n>'],
        ['tldrack up builds it from a checkout (needs node and npm)', 'tldrack up'],
        ['turn on: tldrack next-step --mode shadow', 'tldrack next-step --mode shadow'],
        ['turn on: tldrack notify --init', 'tldrack notify --init'],
        ['run tldrack ledger ingest, then look again', 'tldrack ledger ingest'],
    ];
    for (const [fix, command] of cases) assert.equal(fix_command(fix), command, fix);
});

test('a fix with no command this page is sure of gives none: prose is never put on the clipboard', () => {
    const prose = [
        'fix or remove paths.json',
        'install it: https://docs.astral.sh/uv/, to run from a checkout',
        'install one of: claude, codex. Sessions still open, as plain shells',
        'fix or remove features.json, or save any switch on the Settings page',
        'check the name against the plugins line, or why that plugin did not load (bridge log)',
        'add "/srv/app" to settings.json plugins.worktree.repos, then restart the bridge',
        'turn on: settings.json "session_namer": true',
        // `tldrack` followed by a word that is not one of its commands is a sentence about the rack.
        'restart tldrack by hand',
        'tldrack update is not a command',
        '',
    ];
    for (const fix of prose) assert.equal(fix_command(fix), '', fix);
});

test('a flag takes a value only when the sentence ends there', () => {
    assert.equal(fix_command('tldrack hooks --install to get the rows back'), 'tldrack hooks --install');
    assert.equal(fix_command('(start: tldrack up)'), 'tldrack up');
    assert.equal(fix_command('tldrack status can say a restart is needed'), 'tldrack status');
});

test('the install page of a tool is the fix’s first https address, and nothing else is a link', () => {
    assert.equal(fix_link('brew install ttyd, or https://github.com/tsl0922/ttyd'), 'https://github.com/tsl0922/ttyd');
    assert.equal(fix_link('install it: https://docs.astral.sh/uv/, to run from a checkout'), 'https://docs.astral.sh/uv/');
    assert.equal(fix_link('see https://nodejs.org.'), 'https://nodejs.org');
    assert.equal(fix_link('see http://plain.example or javascript:alert(1)'), '');
    assert.equal(fix_link('brew install tmux'), '');
    // An address the browser itself cannot read is no link.
    assert.equal(fix_link('see https://[ for more'), '');
});

test('an optional part’s detail splits into its value and its how-to', () => {
    assert.deepEqual(split_hint('off  (turn on: tldrack notify --init)'), { value: 'off', hint: 'turn on: tldrack notify --init' });
    assert.deepEqual(split_hint('not running on :7682  (start: tldrack up)'), { value: 'not running on :7682', hint: 'start: tldrack up' });
    assert.deepEqual(split_hint('code_watch, plugin:laya  (change: the rack’s Settings page)'), {
        value: 'code_watch, plugin:laya',
        hint: 'change: the rack’s Settings page',
    });
    // A bracket that is not a how-to stays part of the value.
    assert.deepEqual(split_hint('/srv/config  (env)'), { value: '/srv/config  (env)', hint: '' });
    assert.deepEqual(split_hint('this rack (pid 12)'), { value: 'this rack (pid 12)', hint: '' });
});

test('a check that is ok shows its detail and no fix; a value that repeats its mark is dropped', () => {
    const path = check_row(check({ name: 'tmux', detail: '/usr/bin/tmux' }), 'tools');
    assert.deepEqual([path.name, path.value, path.how, path.command, path.door], ['tmux', '/usr/bin/tmux', '', '', null]);
    assert.equal(check_row(check({ name: 'next step', detail: 'on' }), 'optional parts').value, '');
    assert.equal(check_row(check({ name: 'hooks claude', detail: 'installed' }), 'hooks').value, '');
    assert.equal(check_row(check({ name: 'port 7681', detail: 'free' }), 'ports').value, 'free');
    // An ok check's detail is never split: a path may end in a bracket.
    assert.equal(check_row(check({ name: 'config', detail: '/srv/config  (env)' }), 'directories').value, '/srv/config  (env)');
});

test('a name drops the word its section already says', () => {
    assert.equal(check_row(check({ name: 'hooks claude-primary' }), 'hooks').name, 'claude-primary');
    assert.equal(check_row(check({ name: 'port 7681' }), 'ports').name, '7681');
    assert.equal(check_row(check({ name: 'page' }), 'page').name, 'page');
    assert.equal(check_row(check({ name: 'plugin settings' }), 'optional parts').name, 'plugin settings');
});

test('a fix is cut at its command: the words before, the command once, the words after', () => {
    const fixed = (fix: string, level = 'fail'): CheckRow => check_row(check({ name: 'x', level, detail: 'not found', fix }), 'tools');
    // The command alone: nothing round it to draw.
    assert.deepEqual(drawn(fixed('brew install tmux')), ['', 'brew install tmux', '', '']);
    // The install page is the INSTALL PAGE button's, so its clause is not drawn as words.
    const ttyd = fixed('brew install ttyd, or https://github.com/tsl0922/ttyd');
    assert.deepEqual([drawn(ttyd), ttyd.link], [['', 'brew install ttyd', '', ''], 'https://github.com/tsl0922/ttyd']);
    // Words after the command stay on screen: a purpose, a limit.
    assert.deepEqual(drawn(fixed('brew install node, or https://nodejs.org, to build the page (ui/dist)', 'warn')), [
        '',
        'brew install node',
        '',
        'to build the page (ui/dist)',
    ]);
    assert.deepEqual(drawn(fixed('tldrack up builds it from a checkout (needs node and npm)', 'warn')), [
        '',
        'tldrack up',
        '',
        'builds it from a checkout (needs node and npm)',
    ]);
    // Words on both sides: the condition, then the other branch.
    assert.deepEqual(drawn(fixed('if that is a wedged bridge: tldrack kill && tldrack up; else quit pid 9')), [
        'if that is a wedged bridge:',
        'tldrack kill && tldrack up',
        '',
        'else quit pid 9',
    ]);
    // A command that sat in brackets closes its bracket before the colon.
    assert.deepEqual(drawn(fixed('install tmux with your package manager (Debian, Ubuntu: sudo apt-get install -y tmux)')), [
        'install tmux with your package manager (Debian, Ubuntu):',
        'sudo apt-get install -y tmux',
        '',
        '',
    ]);
    assert.deepEqual(
        drawn(fixed('install nodejs with your package manager (Debian, Ubuntu: sudo apt-get install -y nodejs), or https://nodejs.org, to build the page (ui/dist)')),
        ['install nodejs with your package manager (Debian, Ubuntu):', 'sudo apt-get install -y nodejs', '', 'to build the page (ui/dist)'],
    );
    // The command is never also inside the words drawn beside it.
    for (const row of [ttyd, fixed('if that is a wedged bridge: tldrack kill && tldrack up; else quit pid 9')]) {
        assert.equal(`${row.before} ${row.after}`.includes(row.command), false);
    }
});

test('a fix with no command is drawn as its words, and a check that is ok draws none', () => {
    const file = check_row(check({ name: 'paths', level: 'fail', detail: 'bad json', fix: 'fix or remove paths.json' }), 'directories');
    assert.deepEqual([drawn(file), file.door, file.has_fix], [['fix or remove paths.json', '', '', ''], null, true]);
    const uv = check_row(check({ name: 'uv', level: 'warn', detail: 'not found', fix: 'install it: https://docs.astral.sh/uv/, to run from a checkout' }), 'tools');
    assert.deepEqual([uv.before, uv.command, uv.link], ['install it: https://docs.astral.sh/uv/, to run from a checkout', '', 'https://docs.astral.sh/uv/']);
    const ok = check_row(check({ name: 'tmux', detail: '/usr/bin/tmux' }), 'tools');
    assert.deepEqual([drawn(ok), ok.has_fix, ok.inline], [['', '', '', ''], false, false]);
});

test('a command with a placeholder is text to fill in, never a line to copy', () => {
    const port = check_row(
        check({
            name: 'port 7681',
            level: 'fail',
            detail: 'held by another program (pid 9: python3 -m http.server)',
            fix: 'quit it, or run the rack elsewhere: tldrack up --port <n> --status-port <n>',
        }),
        'ports',
    );
    assert.deepEqual(drawn(port), ['quit it, or run the rack elsewhere:', '', 'tldrack up --port <n> --status-port <n>', '']);
    assert.equal(port.snippet, '');
});

test('a whole line for settings.json can be copied; a key with no value stays words', () => {
    assert.equal(fix_snippet('turn on: settings.json "session_namer": true'), '"session_namer": true');
    assert.equal(fix_snippet('settings.json "session_namer": false'), '"session_namer": false');
    for (const words of ['turn on: settings.json "lease_module"', 'set: settings.json "plugins"', 'fix or remove settings.json', 'turn on: settings.json', '']) {
        assert.equal(fix_snippet(words), '', words);
    }
});

test('an off part with nothing to show but its how-to draws it in the value’s place, without the verb', () => {
    const namer = check_row(check({ name: 'session namer', level: 'off', detail: 'off  (turn on: settings.json "session_namer": true)' }), 'optional parts');
    assert.deepEqual(
        [namer.value, namer.inline, namer.before, namer.snippet, namer.command],
        ['', true, 'settings.json "session_namer": true', '"session_namer": true', ''],
    );
    // The whole how-to, verb and all, is still what a title is given.
    assert.equal(namer.how, 'turn on: settings.json "session_namer": true');
    const marks = check_row(check({ name: 'live marks', level: 'off', detail: 'off  (turn on: settings.json "lease_module")' }), 'optional parts');
    assert.deepEqual([marks.inline, marks.before, marks.snippet], [true, 'settings.json "lease_module"', '']);
    const pushes = check_row(check({ name: 'phone pushes', level: 'off', detail: 'off  (turn on: tldrack notify --init)' }), 'optional parts');
    assert.deepEqual([pushes.inline, drawn(pushes)], [true, ['', 'tldrack notify --init', '', '']]);
    // A part with a value of its own keeps it, and its how-to goes under the row.
    const plugins = check_row(
        check({ name: 'plugin settings', level: 'off', detail: 'none: every plugin at its defaults  (set: settings.json "plugins")' }),
        'optional parts',
    );
    assert.deepEqual([plugins.value, plugins.inline, plugins.before], ['none: every plugin at its defaults', false, 'settings.json "plugins"']);
});

test('nothing of a fix is drawn when a button already runs it, or when an off part’s switch is one link away', () => {
    const hooks = check_row(
        check({ name: 'hooks claude', level: 'warn', detail: 'not installed', fix: 'tldrack hooks --install', action: { kind: 'install-hooks', profile: 'claude' } }),
        'hooks',
    );
    assert.deepEqual([drawn(hooks), hooks.has_fix], [['', '', '', ''], false]);
    const off = check_row(check({ name: 'switched off', level: 'off', detail: 'code_watch  (change: the rack’s Settings page)' }), 'optional parts');
    assert.deepEqual([drawn(off), off.has_fix], [['', '', '', ''], false]);
    // A switches file that cannot be read is a warning with a file to mend: the link is there, and so are the words.
    const broken = check_row(
        check({ name: 'switched off', level: 'warn', detail: 'features.json could not be read', fix: 'fix or remove features.json, or save any switch on the Settings page' }),
        'optional parts',
    );
    assert.deepEqual([broken.door, broken.before], [{ kind: 'features' }, 'fix or remove features.json, or save any switch on the Settings page']);
});

test('the hooks check takes the bridge’s own action as its door, and its command leaves the row', () => {
    const row = check_row(
        check({
            name: 'hooks claude',
            level: 'warn',
            detail: "not installed: its rows stay 'unknown'",
            fix: 'tldrack hooks --install',
            action: { kind: 'install-hooks', profile: 'claude' },
        }),
        'hooks',
    );
    assert.deepEqual(row.door, { kind: 'install-hooks', profile: 'claude' });
    assert.equal(row.command, '');
    assert.equal(row.how, 'tldrack hooks --install');
    assert.equal(door_key(row.door!), 'install-hooks:claude');
    // One owner of that key's shape: the doctor client's.
    assert.equal(door_key(row.door!), action_key({ kind: 'install-hooks', profile: 'claude' }));
    assert.match(door_tip(row.door as PostDoor, row.how), /tldrack profiles --install-hooks claude.*Press twice/);
    // What the second press does is the same sentence without the two presses: the armed line.
    const consequence = door_consequence(row.door as PostDoor, row.how);
    assert.match(consequence, /It writes that agent's settings file and keeps a backup\.$/);
    assert.equal(door_tip(row.door as PostDoor, row.how), `${consequence} Press twice.`);
    // The whole of what the bridge said is still one hover away.
    assert.match(row.tip, /hooks claude: warning\nnot installed.*\ntldrack hooks --install/);
});

test('a how-to the bridge has a route for becomes a door, read from its words and not from the check’s name', () => {
    const next = check_row(check({ name: 'renamed', level: 'off', detail: 'off  (turn on: tldrack next-step --mode shadow)' }), 'optional parts');
    assert.deepEqual([next.value, next.command, next.door], ['', '', { kind: 'next-step', mode: 'shadow' }]);
    assert.equal(door_key(next.door!), 'next-step:shadow');
    assert.match(door_tip(next.door as PostDoor, next.how), /same as tldrack next-step --mode shadow\. Shadow:.*local model call/);
    assert.match(door_consequence(next.door as PostDoor, next.how), /every finished turn is one local model call\.$/);

    const pushes = check_row(check({ name: 'phone pushes', level: 'off', detail: 'off  (turn on: tldrack notify --init)' }), 'optional parts');
    assert.deepEqual([pushes.command, pushes.door], ['tldrack notify --init', null]);
    // `turn on:` is the how-to's own verb, not words round the command: the command alone is drawn.
    assert.deepEqual([pushes.before, pushes.after], ['', '']);

    const switched = check_row(check({ name: 'switched off', level: 'off', detail: 'code_watch  (change: the rack’s Settings page)' }), 'optional parts');
    assert.deepEqual([switched.value, switched.command, switched.door], ['code_watch', '', { kind: 'features' }]);
    assert.equal(door_key(switched.door!), 'features');
    assert.match(door_tip(switched.door as LinkDoor, switched.how), /^Open FEATURES/);

    // A mode this page does not know is no door: the command stays, to copy.
    const later = check_row(check({ name: 'next step', level: 'off', detail: 'off  (turn on: tldrack next-step --mode turbo)' }), 'optional parts');
    assert.deepEqual([later.command, later.door], ['tldrack next-step --mode turbo', null]);
});

test('a fix that ends in a restart of the bridge has RESTART BRIDGE on its own row, and keeps its words', () => {
    // `bridge/tldrack/doctor.py` `worktree_repos_check`: an edit that is the operator's, then a restart that is a route.
    const fix = 'add "/code/site" to settings.json plugins.worktree.repos, then restart the bridge';
    const repos = check_row(check({ name: 'worktree repos', level: 'warn', detail: 'agents work in worktrees of /code/site', fix }), 'plugins');
    assert.deepEqual(repos.door, { kind: 'restart' });
    assert.deepEqual([repos.before, repos.command, repos.has_fix], [fix, '', true], 'the edit is still said: only the restart has a route');
    // A button on the row, never a link to another tab: its key is the restart press's own arm.
    assert.equal(door_link(repos.door!), null);
    assert.equal(is_post_door(repos.door!), false, 'it is the last step of the fix, not the whole of it');
    assert.equal(door_key(repos.door!), 'restart');
    assert.match(SO_THE_FIX_IS_READ, /^so /);
    // The button is there with nothing pending: a hand edit of settings.json is no stake the PLUGINS
    // tab can see, so that tab offers no restart, and the row's own press does not ask for one.
    const idle = parse_update({ supported: true, branch: 'main', head: '1c169f8', code: 'current', boot_id: 'boot-1' });
    assert.ok(idle);
    const state = after_reply(initial_update_state(true), { kind: 'view', view: idle }, 1_790_000_600_000);
    assert.equal(restart_door(state, null), 'button');
    assert.equal(restart_offered(restart_stake({ features: [], error: null, unreadable: 0, builtins: [] }, [])), false);
    // A bridge that cannot be asked gives the row the command, as on PLUGINS.
    assert.equal(restart_door(state, 'This bridge predates RESTART BRIDGE.'), 'command');
    // A door that posts is no link, and the FEATURES door is the only one.
    assert.equal(door_link({ kind: 'install-hooks', profile: 'claude' }), null);
    assert.equal(door_link({ kind: 'next-step', mode: 'shadow' }), null);
    assert.deepEqual(door_link({ kind: 'features' }), { href: '#features', label: 'FEATURES' });
    // A wedged bridge on another pid is not this bridge: its `tldrack kill && tldrack up` stays a command to copy.
    const wedged = check_row(check({ name: 'port 7682', level: 'fail', detail: 'held by pid 9', fix: 'if that is a wedged bridge: tldrack kill && tldrack up; else quit pid 9' }), 'ports');
    assert.deepEqual([wedged.door, wedged.command], [null, 'tldrack kill && tldrack up']);
});

test('one door is filled: the first fix of a failure, else of a warning, in report order', () => {
    const hooks = (profile: string): CheckDoor => ({ kind: 'install-hooks', profile });
    const row = (level: 'ok' | 'warn' | 'fail' | 'off', door: CheckDoor | null) => ({ level, door });
    // Three accounts without hooks: three INSTALL buttons, one filled.
    assert.equal(primary_door([row('ok', null), row('warn', hooks('one')), row('warn', hooks('two')), row('warn', hooks('three'))]), 'install-hooks:one');
    // A failure outranks a warning that comes before it.
    assert.equal(primary_door([row('warn', hooks('one')), row('fail', hooks('two'))]), 'install-hooks:two');
    // A part that is off by choice is a plain press, and a link or a restart is never the filled one.
    assert.equal(primary_door([row('off', { kind: 'next-step', mode: 'shadow' }), row('warn', { kind: 'features' }), row('warn', { kind: 'restart' })]), null);
    assert.equal(primary_door([]), null);
});
