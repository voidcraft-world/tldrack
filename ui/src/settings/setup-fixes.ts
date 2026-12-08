/**
 * One doctor check as the SETUP tab draws it: a mark, a name, a short value, and the way to fix it.
 * `doctor-client.ts` owns the report; this file owns what a row shows of one check. Pure.
 *
 * THE FIX IS A PRESS WHERE A ROUTE EXISTS. A check gets a `door` (a button) when the bridge already
 * has the route that does what its fix says:
 *
 *   install-hooks  the bridge names it itself, in `action` (`doctor-client.ts` owns that closed set)
 *   next-step      the fix is `tldrack next-step --mode <mode>`: `POST /next-step/settings` is that command
 *   features       the fix points at the Settings page's switches: the FEATURES tab is one link away
 *   restart        the fix ends in a restart of the bridge: RESTART BRIDGE is on the check's own row,
 *                  the same two presses as on PLUGINS (`use-restart-press.ts` owns the press, and
 *                  what the button gives way to on a bridge that cannot be asked). The words stay,
 *                  because what comes before the restart (a line for settings.json) is still the
 *                  operator's to do
 *
 * The door is chosen from the bridge's own words, never from a check's name, so a renamed check
 * loses its button and keeps its text. Every other fix stays on screen as its command, with COPY.
 *
 * THE RESTART IS ON THE ROW, NOT A LINK TO PLUGINS. That tab offers RESTART BRIDGE only while a
 * restart would change something it can see (a saved switch, a failed plugin), and an edit of
 * settings.json by hand is none of those: a link there led to a tab with no button.
 *
 * ONE DOOR IS FILLED (`primary_door`): the first posting door of a failed check, else of a warning,
 * in report order. Three accounts without hooks are three INSTALL buttons and one filled one.
 *
 * THE COMMAND IS READ OUT OF A SENTENCE, so only shapes `bridge/tldrack/doctor.py` prints today are
 * taken (`COMMAND`): an install line, or `tldrack` with one of its own commands (`CLI_COMMANDS`) and
 * its flags. Anything else is no command, and the row shows the fix as written. A wrong guess would
 * put a wrong line on the clipboard, so the reader prefers none. For the same reason a command with
 * a `<placeholder>` in it is drawn as text to fill in (`template`), never as a line to copy: pasted
 * as written, a shell reads `<n>` as a redirect.
 *
 * THE COMMAND IS SAID ONCE. The sentence round a command is cut at it: the words before, the
 * command in its well, the words after. Words on either side are always drawn, because they carry
 * the condition (`if that is a wedged bridge:`) or the limit (`needs node and npm`).
 */
import { LEVEL_WORDS, action_key, fix_of, type DoctorCheck, type DoctorLevel } from './doctor-client.ts';
import { NEXT_STEP_MODES, NEXT_STEP_MODE_NOTES, type NextStepSwitch } from './optional-parts-client.ts';

/** What `tldrack --help` lists. A word after `tldrack` that is not one of these is prose, not a command. */
const CLI_COMMANDS = 'decisions|doctor|hooks|kill|laya|lead|ledger|mission|next-step|notify|permissions|plan|profiles|repo|status|up';

/** What may follow a command's last word: the end, closing punctuation, a flag or a second command. */
const TAIL = String.raw`(?=$|\s*[,;.)]|\s+--|\s+&&)`;
/** A package, a value or a `<placeholder>`: never a flag, never a trailing full stop. */
const WORD = String.raw`(?!-)(?:<\w+>|[\w@:/+-]+(?:\.[\w@:/+-]+)*)`;
/** `tldrack <command> [word] [--flag [value]]…`. A word after the command or a flag counts only when the sentence ends there. */
const TLDRACK = String.raw`tldrack (?:${CLI_COMMANDS})(?![\w-])(?: ${WORD}${TAIL})?(?: --[a-z][a-z-]*(?: ${WORD}${TAIL})?)*`;
const COMMAND = new RegExp(String.raw`(?:^|[\s(:])(brew install ${WORD}|sudo apt-get install -y ${WORD}|${TLDRACK}(?: && ${TLDRACK})*)`);
/** A value the operator still has to choose: `--port <n>`. */
const PLACEHOLDER = /<\w+>/;

interface FoundCommand {
    command: string;
    /** Where it starts in the sentence. */
    at: number;
}

function find_command(text: string): FoundCommand | null {
    const found = COMMAND.exec(text);
    const command = found?.[1];
    return found && command ? { command, at: found.index + found[0].length - command.length } : null;
}

/** The runnable line inside a fix, or '' when it holds none this page is sure of. */
export function fix_command(text: string): string {
    return find_command(text)?.command ?? '';
}

/** The first https address in a fix (a tool's own install page), or ''. */
export function fix_link(text: string): string {
    const found = /https:\/\/[^\s,)]+/.exec(text)?.[0].replace(/\.+$/, '') ?? '';
    try {
        return found && new URL(found).protocol === 'https:' ? found : '';
    } catch {
        return '';
    }
}

/**
 * The line to paste into settings.json, when a fix is a whole one: `settings.json "session_namer": true`
 * → `"session_namer": true`. A key with no value (`settings.json "lease_module"`) is not a line: the
 * operator still has to choose the value, so it stays words.
 */
export function fix_snippet(text: string): string {
    return /(?:^|: )settings\.json ("\w+": (?:true|false))$/.exec(text)?.[1] ?? '';
}

/**
 * An optional part's detail carries its own how-to in brackets: `off  (turn on: tldrack notify --init)`.
 * → the value before it and the how-to as `verb: words`. A detail with no such tail is all value.
 */
export function split_hint(detail: string): { value: string; hint: string } {
    const found = /^(.*?)\s{2,}\(((?:turn on|start|change|set): .+)\)$/.exec(detail);
    return found ? { value: found[1] ?? '', hint: found[2] ?? '' } : { value: detail, hint: '' };
}

/** A how-to without its leading verb: `turn on: tldrack notify --init` → the command alone. The row's mark already says off. */
function without_verb(how: string): string {
    return how.replace(/^(?:turn on|start|change|set): /, '');
}

/**
 * The sentence on either side of its command. The install page's `, or https://…` is left out (the
 * INSTALL PAGE button carries it), and a command that sat in brackets, `(Debian, Ubuntu: <command>)`,
 * closes its bracket before the colon.
 */
function words_around(how: string, found: FoundCommand, link: string): { before: string; after: string } {
    let before = without_verb(how.slice(0, found.at)).trim();
    let after = how.slice(found.at + found.command.length);
    const opened = before.split('(').length > before.split(')').length;
    if (opened && /^\s*\)/.test(after)) {
        before = `${before.replace(/:$/, '')}):`;
        after = after.replace(/^\s*\)/, '');
    }
    if (link) after = after.replace(`, or ${link}`, '');
    return { before, after: after.replace(/^[\s,;.]+/, '').trim() };
}

/** A door that is a link to another tab of this page: it posts nothing, so it takes one press and no arm. */
export type LinkDoor = { kind: 'features' };
/** A door that does the whole fix with one request of its own, pressed twice. */
export type PostDoor = { kind: 'install-hooks'; profile: string } | { kind: 'next-step'; mode: NextStepSwitch };
/** The last step of a fix: RESTART BRIDGE, on the row (the header owns why it is no link). */
export type RestartFix = { kind: 'restart' };
export type CheckDoor = PostDoor | LinkDoor | RestartFix;

/** Where a link door goes, and what its button says; null for a door that is a button. */
export function door_link(door: CheckDoor): { href: string; label: string } | null {
    return door.kind === 'features' ? { href: '#features', label: 'FEATURES' } : null;
}

export function is_post_door(door: CheckDoor): door is PostDoor {
    return door.kind === 'install-hooks' || door.kind === 'next-step';
}

/** A stable key for one door's button, its arm and its in-flight state. A restart's is the restart press's own (`use-restart-press.ts` `RESTART`). */
export function door_key(door: CheckDoor): string {
    if (door.kind === 'install-hooks') return action_key(door);
    return door.kind === 'next-step' ? `next-step:${door.mode}` : door.kind;
}

/** What the restart is for on a SETUP row, to finish "Restarts the bridge in place, …" (`plugin-rows.ts` `restart_consequence`). */
export const SO_THE_FIX_IS_READ = 'so it reads what the fix changed';

/**
 * The one door the card fills, by its key, or null: the first posting door of a failed check, else
 * of a warning, in the order given (the header owns the rule). A link and a restart are never it:
 * neither is the whole of a fix.
 */
export function primary_door(rows: ReadonlyArray<{ level: DoctorLevel; door: CheckDoor | null }>): string | null {
    for (const level of ['fail', 'warn'] as const) {
        const first = rows.find((row) => row.level === level && row.door !== null && is_post_door(row.door));
        if (first?.door) return door_key(first.door);
    }
    return null;
}

function door_of(check: DoctorCheck, how: string, command: string): CheckDoor | null {
    if (check.action) return check.action;
    const mode = /^tldrack next-step --mode (\S+)$/.exec(command)?.[1];
    const known = NEXT_STEP_MODES.find((candidate) => candidate === mode);
    if (known) return { kind: 'next-step', mode: known };
    if (/\bSettings page\b/.test(how)) return { kind: 'features' };
    return /\brestart the bridge\b/.test(how) ? { kind: 'restart' } : null;
}

/** A value that only repeats its mark: ✓ already says on, · already says off. */
const RESTATES: Readonly<Partial<Record<DoctorLevel, readonly string[]>>> = { ok: ['on', 'installed'], off: ['off'] };

/** `hooks claude` under HOOKS is `claude`; `port 7681` under PORTS is `7681`. */
function short_name(name: string, section_title: string): string {
    const title = section_title.toLowerCase();
    const heads = title.endsWith('s') ? [`${title} `, `${title.slice(0, -1)} `] : [`${title} `];
    const head = heads.find((candidate) => name.toLowerCase().startsWith(candidate) && name.length > candidate.length);
    return head ? name.slice(head.length) : name;
}

export interface CheckRow {
    /** The check's name without its section's own word. */
    name: string;
    /** The short readout beside the name, or '' when the mark says it all. */
    value: string;
    /** How to fix it or turn it on, whole, as the bridge wrote it; '' for a check that is ok. For titles. */
    how: string;
    /** The line to copy, or ''. Empty when a button runs it (`door`) and when it has a placeholder (`template`). */
    command: string;
    /** A command the operator must fill in before it runs: drawn as text, never copied. */
    template: string;
    /** The words of the fix drawn before the command and after it. With no command, `before` is all of them. */
    before: string;
    after: string;
    /** A whole line for settings.json, to copy beside the words, or ''. */
    snippet: string;
    link: string;
    door: CheckDoor | null;
    /** Whether the row draws anything of the fix besides its door. */
    has_fix: boolean;
    /** True when the fix takes the empty value's place on the row, and no second line. */
    inline: boolean;
    /** Everything the bridge said about the check, for the row's title. */
    tip: string;
}

export function check_row(check: DoctorCheck, section_title: string): CheckRow {
    const fix = fix_of(check);
    const split = check.level === 'ok' ? { value: check.detail, hint: '' } : split_hint(check.detail);
    const how = fix || split.hint;
    const found = find_command(how);
    const door = door_of(check, how, found?.command ?? '');
    const link = fix_link(how);
    // Nothing of the fix is drawn when a button runs it, or when an off part's switch is one link away
    // (a file to mend still shows its words, and so does what comes before a restart).
    const runs_it = door !== null && is_post_door(door);
    const silent = how === '' || runs_it || (door?.kind === 'features' && check.level === 'off');
    const fill_in = found !== null && PLACEHOLDER.test(found.command);
    const none = { before: '', after: '' };
    const words = silent ? none : found ? words_around(how, found, link) : { before: without_verb(how), after: '' };
    const value = RESTATES[check.level]?.includes(split.value) ? '' : split.value;
    const command = silent || !found || fill_in ? '' : found.command;
    const template = !silent && found && fill_in ? found.command : '';
    const has_fix = [words.before, words.after, command, template, link].some((part) => part !== '');
    return {
        name: short_name(check.name, section_title),
        value,
        how,
        command,
        template,
        before: words.before,
        after: words.after,
        snippet: silent || found ? '' : fix_snippet(how),
        link,
        door,
        has_fix,
        inline: has_fix && value === '',
        tip: [`${check.name}: ${LEVEL_WORDS[check.level]}`, check.detail, fix].filter(Boolean).join('\n'),
    };
}

/** What a posting door does, with the command it stands for and what it costs: the sentence its armed step puts on screen (`armed-notes.ts`). */
export function door_consequence(door: PostDoor, how: string): string {
    if (door.kind === 'install-hooks') {
        return `Install the status hooks for ${door.profile}: the same merge as tldrack profiles --install-hooks ${door.profile}. It writes that agent's settings file and keeps a backup.`;
    }
    return `Set the next step suggester to ${door.mode}: the same as ${without_verb(how)}. ${NEXT_STEP_MODE_NOTES[door.mode]} It needs Ollama on this machine, and every finished turn is one local model call.`;
}

/** The title of a door's button. A restart's is the restart press's own (`use-restart-press.ts`). */
export function door_tip(door: PostDoor | LinkDoor, how: string): string {
    if (door.kind === 'features') return 'Open FEATURES: the switches of this bridge are there. A plugin has its switch on PLUGINS.';
    return `${door_consequence(door, how)} Press twice.`;
}
