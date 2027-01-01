/**
 * The PLAYBOOKS page's desk: what it reads from the bridge, when an edit is saved, and how RUN and STOP are sent. What a
 * playbook and a run are, the bounds, the routes and the refusals: owned by `schemas/src/playbooks.ts` — see the note there.
 * How a read is checked, which late answers are dropped, and how a press gets the decision secret: owned by
 * `agent-rack/section-reads.ts` — see the notes there.
 *
 * WHAT IS READ. While the page is on screen: the list, the one playbook that is shown when the bridge has a newer version of
 * it, its run while that is open, and the drafts of a change to it. Every POLL_MS, and while its run is open or a session that
 * was asked about it is there also when the bridge says that one of these answers changed (its `playbooks` hint:
 * `bridge/tldrack/playbooks/engine.py` THE BOARD IS TOLD). A hint says nothing of what changed, so it is a reason to read and is
 * never drawn. The first is read at once and those that follow within EVENT_GAP_MS by one more read. The poll goes on: not all
 * is hinted at, and a bridge that predates the hint sends none.
 *
 * A READ THAT WAS OUT WHEN A HINT CAME may have left the bridge before the change, so one more follows it (`owed`).
 *
 * SAVING. Every change is saved SAVE_AFTER_MS after the last one, one save at a time. What was typed goes only when the
 * operator says so:
 *
 *   no answer   it is sent again as soon as the bridge answers a read. A new playbook has no id to send again, so the desk
 *               first looks whether the bridge made it after all (`find_made`): else one lost answer makes two playbooks.
 *   refused     it says why, and is sent again with the next change, or with RETRY.
 *   stale rev   the playbook was also changed somewhere else. Nothing is saved until the operator keeps one of the two. The
 *               other version, when it is kept, comes with an Undo back to what was here.
 *
 * SKILLS are read for one directory when a step in it is shown, and again each time: a skill may have been written since. A read
 * that fails leaves what was read before. Only RUN says what a step will miss (`missing`), and that stays with the run.
 *
 * RUN APPROVES WHAT IS ON SCREEN. The last change is saved first, and the run names that rev, so the bridge refuses it when
 * the playbook has moved on. Nothing can be edited while it is on its way, and the desk never sends a RUN again by itself.
 *
 * A RUN STAYS ON THE BOARD ONCE IT IS OVER, until the operator goes back to editing: that is how they see its end. So does one
 * that the page was sent to (`board-address.ts`), also when its playbook has a newer one open or is archived by now.
 *
 * DRAFTS are listed beside the playbooks, and one is read whole when it is shown, with the version it was written against: the
 * marks compare the two, and ACCEPT waits until both are here. A draft is never saved. EDIT FIRST changes a copy in this page
 * alone, and ACCEPT sends that copy; with no edit it sends none, so the bridge takes the very draft that was shown. One that
 * cannot be accepted (its playbook moved on, or nobody answered) stays on the board with what was edited, and says why.
 *
 * THE DRAFTS OF THE PLAYBOOK ON THE BOARD are drawn on that board (`proposals.ts`), so they are read with it. JOIN puts the new
 * steps of one into its open run: what that does is owned by `playbook_joined` in `schemas/src/playbooks.ts`. It sends which
 * steps will wait for them as they are on screen, and the bridge refuses it when one of them has begun since.
 *
 * ARCHIVE takes a playbook out of the list and deletes nothing: its versions and runs stay, and BRING BACK writes its newest
 * version again. What is being typed is saved first, so it comes back with it. The archived ones are read only when they are
 * looked at; the list says how many there are.
 *
 * DELETE is for good, of one that is shown or archived. It saves nothing first, so it also works when the store has no room,
 * and while it is out no save of that playbook starts. When it is refused, what was typed is saved after all.
 *
 * DESCRIBE IT is sent once for each press and never again by itself: a lost answer may be a session that has started.
 *
 * Every text here is whatever a person or an agent wrote: draw it by interpolation, never as markup.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import {
    PLAYBOOKS_ACTION_ROUTE,
    PLAYBOOKS_ROUTE,
    PLAYBOOKS_SKILLS_ROUTE,
    PLAYBOOK_FORMAT,
    playbook_closed_reply_schema,
    playbook_changes,
    playbook_conflict_reply_schema,
    playbook_described_reply_schema,
    playbook_detail_reply_schema,
    playbook_discarded_reply_schema,
    playbook_draft_reply_schema,
    playbook_error_reply_schema,
    playbook_joined,
    playbook_list_reply_schema,
    playbook_run_action_reply_schema,
    playbook_run_reply_schema,
    playbook_runs_reply_schema,
    playbook_version_reply_schema,
    playbook_saved_reply_schema,
    playbook_skills_reply_schema,
    playbook_start_reply_schema,
    playbooks_query,
    type Playbook,
    type PlaybookActionInput,
    type PlaybookBody,
    type PlaybookDetailReply,
    type PlaybookDraftRow,
    type PlaybookLearned,
    type PlaybookListReply,
    type PlaybookRunsReply,
    type PlaybookRunRow,
    type PlaybookRow,
    type PlaybookRun,
    type PlaybookSkillsReply,
    type PlaybookStartReply,
    type PlaybookWriter,
} from '@tldrack/schemas/playbooks';
import { z } from 'zod';
import { controls, needs_operator, type StepPress } from './run-view.ts';
import { create_section_reads, error_text, read_failure, settle_status, type Read } from '../agent-rack/section-reads.ts';
import type { SectionBrowserDeps } from '../agent-rack/switched-section.ts';
import { new_step_id, open_book, type Editor } from './board-model.ts';

export const POLL_MS = 4000;
export const EVENT_GAP_MS = 1000;
export const SAVE_AFTER_MS = 800;

const NO_ANSWER = 'The bridge did not answer.';
const MAY_BE_SETTLED = 'No answer. It may have been carried out: if it was, this draft says so in a moment.';
const MAY_BE_ARCHIVED = 'No answer. It may be archived: look under Archived before you press again.';
const MAY_BE_DELETED = 'No answer. It may be deleted: look at the list before you press again.';
const MAY_HAVE_STARTED = 'No answer. It may have started: if it did, the run shows here in a moment.';

export type SaveState =
    | { status: 'saved' }
    /** Changed, and not sent yet. */
    | { status: 'waiting' }
    | { status: 'saving' }
    /** `again`: it is sent again once the bridge answers. */
    | { status: 'failed'; error: string; again: boolean }
    /** `mine_at`: when the last change here was made, in seconds. */
    | { status: 'conflict'; theirs: Playbook; mine_at: number };

/** What the operator writes for one run. It stays until that run has started. */
export interface RunNotes {
    run: string;
    steps: Readonly<Record<string, string>>;
}

export type Skills = PlaybookSkillsReply['skills'];

/** What a draft on the board is of. */
export interface BookDraft {
    id: string;
    /** The id of the playbook it changes. */
    playbook: string | null;
    /** The session that wrote it. */
    /** The name its session had then, and what that session is known by still. */
    by: string;
    by_lineage: string;
    at: number;
    /** The playbook it changes, by its title now, and the rev it was written against. Null: it is a new one. */
    of: { title: string; rev: number } | null;
    /** What it is compared with, null for a new playbook. Undefined: that was not read yet. */
    base: PlaybookBody | null | undefined;
    /** The rev that `base` is of. It is a later one than the draft's when that version is not kept any more. */
    base_rev: number;
    /** The rev its playbook has now, when it is not the draft's: it can no longer be accepted. */
    moved_to: number | null;
    /** Not waiting any more: accepted or discarded, here with a lost answer or somewhere else. */
    gone: boolean;
    /** EDIT FIRST was pressed. */
    editing: boolean;
    /** The body on the board is no longer the agent's. */
    edited: boolean;
}

/** One playbook as the page has it. */
export interface Book {
    /** The page's own name for it: a new playbook has no id yet. */
    readonly key: string;
    readonly id: string | null;
    readonly rev: number;
    readonly last_run: PlaybookRow['last_run'];
    readonly offers_ready: boolean;
    readonly historical: boolean;
    /** It is a draft, and no playbook yet. */
    readonly draft: BookDraft | null;
    readonly title: string;
    readonly steps: number;
    /** Its open run, in a word for the list. */
    readonly state: 'running' | 'needs you' | null;
    /** Null until it was read. */
    readonly editor: Editor | null;
    readonly save: SaveState;
    /** Its open run, or the one that was watched until its end. */
    readonly run: PlaybookRun | null;
    readonly open_runs: readonly PlaybookRunRow[];
    /** What RUN did not find where its steps run, for `run` as long as it is here. Null: nothing. */
    readonly missing: string | null;
    readonly notes: RunNotes;
    /** The press that is out. */
    readonly acting:
        'run' | 'stop' | 'keep' | 'undo' | 'accept' | 'join' | 'discard' | 'archive' | 'delete' | StepPress | 'close_sessions' | null;
    readonly notice: string | null;
    /** Why the last press did nothing, or may have. */
    readonly problem: string | null;
}

export interface Desk {
    status: 'loading' | 'ready' | 'missing' | 'failed';
    error?: string;
    /** The list was read at least once, so no books means that there are none. */
    listed: boolean;
    books: readonly Book[];
    /** The drafts that wait, the newest first. */
    drafts: readonly Book[];
    /** The sessions DESCRIBE IT started that have proposed no draft yet, and those asked about a playbook: owned by `bridge/tldrack/playbooks/writers.py`. */
    writers: readonly PlaybookWriter[];
    /** How many are archived. */
    archived: number;
    shown: Book | null;
    directories: readonly string[];
    /** By directory: the skills a session there would have, once they were read. */
    skills: ReadonlyMap<string, Skills>;
}

interface HeldDraft {
    row: PlaybookDraftRow;
    /** As the agent wrote it. Null until it was read. */
    body: PlaybookBody | null;
    base: PlaybookBody | null | undefined;
    base_rev: number;
    /** The rev its playbook has, as last read. */
    now_rev: number;
    gone: boolean;
    editing: boolean;
}

interface Held {
    key: string;
    id: string | null;
    /** The version that `editor` changes. 0: there is none yet. */
    rev: number;
    row: PlaybookRow | null;
    editor: Editor | null;
    /** The body that the bridge has at `rev`. */
    saved: PlaybookBody | null;
    save: SaveState;
    changed_at: number;
    /** The save that is out. */
    out: Promise<void> | null;
    /** A create that got no answer: what was sent, and the playbooks that were there before it. */
    lost: { body: PlaybookBody; before: ReadonlySet<string> } | null;
    run: PlaybookRun | null;
    missing: { run: string; skills: PlaybookStartReply['missing'] } | null;
    /** The run that the page was sent to, while it is the one on the board. */
    pinned: { id: string; historical: boolean } | null;
    draft: HeldDraft | null;
    /** The playbook revision against which the finished run's offers were read. */
    offered_at: number;
    open_runs: PlaybookRunRow[];
    pending_start: string | null;
    notes: RunNotes;
    acting: Book['acting'];
    notice: string | null;
    problem: string | null;
}

export interface PlaybooksDeskDeps extends SectionBrowserDeps {
    /** Told of each `playbooks` hint, and once when the stream opens, until the returned function is called. Null: there is no
     *  stream, and the poll carries it. */
    events: (on_event: () => void) => (() => void) | null;
    set_timeout?: (fn: () => void, ms: number) => unknown;
    clear_timeout?: (handle: unknown) => void;
    /** In milliseconds. */
    now?: () => number;
}

export interface PlaybooksDesk {
    view: () => Desk;
    show: (key: string) => void;
    /** Show one run on the board of its playbook, also one that is over. Resolves to why it is not there, or null. */
    show_run: (run: string, past_of?: string) => Promise<string | null>;
    /** Show the playbook or draft with this id, also before the list was read. Resolves to why it is not there, or null. */
    show_playbook: (id: string) => Promise<string | null>;
    past_runs: (id: string, before?: number) => Promise<Read<PlaybookRunsReply>>;
    versions: (id: string, before?: number) => Promise<Read<PlaybookDetailReply>>;
    version_body: (id: string, rev: number) => Promise<PlaybookBody | null>;
    learn: (key: string, items: PlaybookLearned[]) => Promise<void>;
    bring_back: (key: string, to: number) => Promise<void>;
    archive: (key: string) => Promise<void>;
    archived_books: () => Promise<Read<PlaybookListReply>>;
    /** Bring an archived playbook back as it was at `rev`, its newest, and show it. Resolves to why it did not, or null. */
    unarchive: (id: string, rev: number) => Promise<string | null>;
    /** DELETE of the one that is shown. */
    remove: (key: string) => Promise<void>;
    /** DELETE of an archived one, at its newest `rev`. Resolves to why it was not, or null. */
    remove_archived: (id: string, rev: number) => Promise<string | null>;
    /** A new playbook, shown and saved like any change. */
    blank: () => void;
    edit: (key: string, editor: Editor) => void;
    /** Which version stays, after a conflict. */
    keep: (key: string, which: 'mine' | 'theirs') => void;
    /** Send now what waits to be saved: RETRY, and leaving the page. */
    save_now: (key?: string) => void;
    /** A change here that the bridge does not have. */
    unsaved: () => boolean;
    /** EDIT FIRST, or back to looking at it. What was edited stays. */
    edit_draft: (key: string, editing: boolean) => void;
    accept: (key: string) => Promise<void>;
    discard: (key: string) => Promise<void>;
    /** Put the new steps of a draft into the open run of its playbook. `save`: accept the draft as well. */
    join: (key: string, save: boolean) => Promise<void>;
    /** Close a session that was asked. Resolves to why it may still be there, or null. */
    end_chat: (session: string) => Promise<string | null>;
    /** Start a session that writes a draft, for a new playbook or (`change`: its key) a change to one. */
    describe: (about: string, directory: string, change: string | null) => Promise<{ session: string } | { error: string }>;
    /** Read the skills of a saved directory. Resolves to what is known of them, which is none when no read has worked. */
    look_up: (directory: string) => Promise<Skills>;
    note: (key: string, notes: RunNotes) => void;
    start: (key: string) => Promise<void>;
    stop: (key: string) => Promise<void>;
    act: (key: string, step: string, action: StepPress, text?: string) => Promise<void>;
    close_sessions: (key: string) => Promise<void>;
    /** Put away a run that is over. */
    leave_run: (key: string) => void;
    refresh: () => void;
    dispose: () => void;
}

const NO_NOTES: RunNotes = { run: '', steps: {} };
const is_open = (run: PlaybookRun | null): boolean => run?.state === 'open';

function same_body(one: PlaybookBody, other: PlaybookBody, ignore_positions = false): boolean {
    const { fields, steps } = playbook_changes(one, other);
    if (fields.length || one.steps.some(({ id }, at) => other.steps[at]?.id !== id)) return false;
    return steps.every((step) => ignore_positions && step.change === 'changed' && step.fields.every((field) => field === 'position'));
}

/** A saved layout can follow a draft. The bridge checks the same comparison under the write lock. */
function draft_revision(draft: HeldDraft, target: Held | undefined): number | null {
    const { row, now_rev, base, base_rev } = draft;
    const latest = Math.max(now_rev, target?.rev ?? 0);
    if (latest === row.rev) return row.rev;
    if (!base || base_rev !== row.rev || target?.rev !== latest || !target.saved) return null;
    return same_body(base, target.saved, true) ? latest : null;
}

export function create_playbooks_desk(deps: PlaybooksDeskDeps): PlaybooksDesk {
    const later = deps.set_timeout ?? ((fn, ms) => setTimeout(fn, ms));
    const never = deps.clear_timeout ?? ((handle) => clearTimeout(handle as ReturnType<typeof setTimeout>));
    const now = deps.now ?? Date.now;

    /** New ones first, then as the bridge lists them. */
    let held: Held[] = [];
    /** Beside `held`, because nothing here is ever saved. */
    let drafted: Held[] = [];
    let shown: Held | null = null;
    /** The run, or the playbook, that is being read to be shown. */
    let sent_to: string | null = null;
    let made = 0;
    let directories: string[] = [];
    let writers: readonly PlaybookWriter[] = [];
    let archived = 0;
    let skills: ReadonlyMap<string, Skills> = new Map();
    const list: Pick<Desk, 'status' | 'error' | 'listed'> = { status: 'loading', listed: false };
    let save_timer: unknown = null;
    let event_timer: unknown = null;
    let stop_events: (() => void) | null = null;
    /** When a hint was last read for. A poll does not count: a step that is done right after one is still shown at once. */
    let heard_at = -Infinity;
    /** A hint came while a read was out. */
    let owed = false;

    const reads = create_section_reads({
        ...deps,
        refusals: playbook_error_reply_schema,
        pace: () => POLL_MS,
        poll: () => void poll(),
        signature: () => JSON.stringify([list, directories, writers, archived, held, drafted]),
        forget: () => {},
        forget_count: () => {},
    });

    // ── what is held ─────────────────────────────────────────────────────────

    function hold(more: Partial<Held> & Pick<Held, 'key'>): Held {
        return {
            id: null,
            rev: 0,
            row: null,
            editor: null,
            saved: null,
            save: { status: 'saved' },
            changed_at: 0,
            out: null,
            lost: null,
            run: null,
            missing: null,
            pinned: null,
            draft: null,
            offered_at: 0,
            open_runs: [],
            pending_start: null,
            notes: NO_NOTES,
            acting: null,
            notice: null,
            problem: null,
            ...more,
        };
    }

    const by_key = (key: string): Held | undefined => [...held, ...drafted].find((one) => one.key === key);
    const is_dirty = ({ editor, saved }: Held): boolean => editor !== null && editor.body !== saved;

    const is_edited = ({ draft, editor }: Held): boolean => !!draft?.body && !!editor && editor.body !== draft.body;

    function changed(): void {
        watch_events();
        deps.on_change();
    }

    /** The bridge's version takes the place of the one here. */
    function adopt(one: Held, { rev, body }: Playbook, previous?: PlaybookBody): void {
        one.editor = { ...open_book(body), previous };
        one.saved = body;
        one.rev = rev;
        one.save = { status: 'saved' };
    }

    /** The bridge has given a new playbook its id. A read may have listed it meanwhile. */
    function named(one: Held, id: string): void {
        one.id = id;
        if (shown?.id === id) shown = one;
        held = held.filter((other) => other === one || other.id !== id);
    }

    function take_run(one: Held, run: PlaybookRun, rev = one.rev): void {
        one.offered_at = rev;
        if (one.pinned?.id !== run.id) one.pinned = null;
        // The same body object until steps join the run: the board is drawn again only when it changes.
        if (one.run?.id === run.id) one.run = same_body(one.run.body, run.body) ? { ...run, body: one.run.body } : run;
        else {
            one.notice = null;
            one.problem = null;
            one.run = run;
        }
    }

    // ── reads ────────────────────────────────────────────────────────────────

    const read_playbook = (id: string, before?: number) =>
        reads.read(PLAYBOOKS_ROUTE, playbooks_query({ id, before }), playbook_detail_reply_schema);

    function take_drafts(rows: readonly PlaybookDraftRow[], playbooks: readonly PlaybookRow[]): void {
        const waiting = rows.map((row) => {
            const one = drafted.find(({ key }) => key === row.id);
            const body = row.playbook === null ? null : undefined;
            const draft = { row, body: null, base: body, base_rev: row.rev, now_rev: row.rev, gone: false, editing: false };
            return one ?? hold({ key: row.id, draft });
        });
        // One that is gone stays while it is on screen, or has an edit that nobody else has.
        const gone = drafted.filter((one) => !waiting.includes(one) && (one === shown || is_edited(one)));
        for (const { draft } of gone) if (draft) draft.gone = true;
        for (const one of gone) if (one.problem === MAY_BE_SETTLED) one.problem = null;
        for (const { draft } of waiting) {
            const rev = playbooks.find(({ id }) => id === draft?.row.playbook)?.rev;
            if (draft && rev !== undefined) draft.now_rev = rev;
        }
        drafted = [...gone, ...waiting];
    }

    function take_list({ playbooks, runs, drafts, writers: writing, directories: saved, archived: put_by }: PlaybookListReply): void {
        list.listed = true;
        archived = put_by;
        directories = saved.map(({ path }) => path);
        writers = writing;
        const creating = held.some(({ id, out }) => id === null && out !== null);
        const listed = playbooks.flatMap((row) => {
            const one = held.find(({ id }) => id === row.id) ?? (creating ? null : hold({ key: row.id, id: row.id }));
            if (one === null) return [];
            one.row = row;
            one.open_runs = runs.filter(({ playbook }) => playbook === row.id);
            return [one];
        });
        // One that is not listed any more was archived. It stays while it is on screen or has a change to keep.
        const others = held.filter((one) => !listed.includes(one) && (one.id === null || one === shown || is_dirty(one)));
        held = [...others, ...listed];
        take_drafts(drafts, playbooks);
        shown ??= held.find(({ row }) => row?.open_run) ?? held[0] ?? null;
    }

    async function poll(): Promise<void> {
        const get = () => reads.read(PLAYBOOKS_ROUTE, '', playbook_list_reply_schema);
        await reads.ask_quiet('list', get, (result) => {
            const closed = reads.closed([result]);
            if (closed) Object.assign(list, closed);
            else settle_status(list, result);
            if (result.kind !== 'ok') return;
            take_list(result.reply);
            for (const one of held) if (one.save.status === 'failed' && one.save.again) void save(one);
            if (shown?.draft) {
                const target = held.find(({ id }) => id !== null && id === shown?.draft?.row.playbook);
                if (target && target.rev < shown.draft.now_rev && shown.draft.body) read_shown(target);
                read_draft(shown, shown.draft);
            } else if (shown) {
                const { id } = shown;
                read_shown(shown);
                for (const one of drafted) if (id !== null && one.draft?.row.playbook === id) read_draft(one, one.draft);
            }
        });
        watch_events();
        catch_up();
    }

    /** A draft never changes, so it is read once. So is what it changes, which comes with the rev that is there now. */
    function read_draft(one: Held, draft: HeldDraft): void {
        const { id, playbook, rev } = draft.row;
        if (draft.gone || (draft.body && draft.base !== undefined)) return;
        const get = async () => {
            const read = await reads.read(PLAYBOOKS_ROUTE, playbooks_query({ draft: id }), playbook_draft_reply_schema);
            if (playbook === null || read.kind !== 'ok') return { read, now: null, base: null };
            const now = await read_playbook(playbook);
            const is = now.kind === 'ok' ? now.reply.playbook : null;
            return { read, now, base: is && (is.rev === rev ? is.body : ((await version_body(playbook, rev)) ?? null)) };
        };
        void reads.ask_quiet(`draft/${id}`, get, ({ read, now, base }) => {
            if (failed(read) || (now && failed(now)) || read.kind !== 'ok') return;
            const { draft: whole } = read.reply;
            if (whole?.id !== id) {
                draft.gone = whole === null;
                return;
            }
            draft.body ??= whole.body;
            one.editor ??= open_book(draft.body);
            const is = now?.kind === 'ok' ? now.reply.playbook : null;
            if (!is) return;
            const target = held.find(({ id }) => id === playbook);
            if (target && target.rev < is.rev) hold_playbook(is);
            draft.now_rev = is.rev;
            draft.base = base ?? is.body;
            draft.base_rev = base ? rev : is.rev;
        });
    }

    async function version_body(id: string, rev: number): Promise<PlaybookBody | null> {
        const result = await reads.read(PLAYBOOKS_ROUTE, playbooks_query({ id, rev }), playbook_version_reply_schema);
        return result.kind === 'ok' && result.reply.version?.rev === rev ? result.reply.version.body : null;
    }

    /** What the list says is newer than what is held of the playbook on screen. */
    function read_shown(one: Held): void {
        const { id, row } = one;
        if (id === null || row === null) return;
        if (one.editor === null || (row.rev > one.rev && !is_dirty(one) && one.out === null)) {
            const asked = reads.ask_quiet(
                'playbook',
                () => read_playbook(id),
                (result) => {
                    if (failed(result) || result.kind !== 'ok') return;
                    const { playbook } = result.reply;
                    // Something may have been typed, or saved, since it was asked for.
                    if (playbook?.id === id && !is_dirty(one) && playbook.rev > one.rev) {
                        adopt(one, playbook);
                        if (one.run && !is_open(one.run)) read_shown(one);
                    }
                }
            );
            void asked.then(catch_up);
        }
        const rev = one.rev;
        // A sibling run starting or finishing must never redirect STOP or a step action.
        const recovered = one.pending_start ? one.open_runs.find(({ request_id }) => request_id === one.pending_start) : undefined;
        const watching = one.run?.body.parallel ? one.run.id : null;
        const run = recovered?.id ?? one.pinned?.id ?? watching ?? row.open_run ?? one.run?.id;
        if (!run) return;
        // A finished board is immutable, but KEEP and UNDO change what it offers.
        if (one.run?.id === run && one.run.state !== 'open' && one.offered_at === rev) return;
        // The action answers with a newer run. A fresh read follows even when the answer was lost.
        if (one.acting) return;
        const get = () => reads.read(PLAYBOOKS_ROUTE, playbooks_query({ run }), playbook_run_reply_schema);
        const asked = reads.ask_quiet('run', get, (result) => {
            if (one.acting || failed(result) || result.kind !== 'ok' || result.reply.run?.id !== run) return;
            // A RUN whose answer was lost did start.
            if (is_open(result.reply.run) && (recovered || (!one.pending_start && one.problem === MAY_HAVE_STARTED))) {
                one.pending_start = null;
                one.problem = null;
                one.notes = NO_NOTES;
            }
            take_run(one, result.reply.run, rev);
            if (rev !== one.rev) read_shown(one);
            watch_events();
        });
        void asked.then(catch_up);
    }

    function failed(result: Read<unknown>): boolean {
        if (result.kind === 'ok') return false;
        settle_status(list, result);
        return true;
    }

    // ── events ───────────────────────────────────────────────────────────────

    function watch_events(): void {
        const on_board = shown?.id ?? null;
        const asked = on_board !== null && writers.some(({ playbook }) => playbook === on_board);
        const wanted = !reads.is_disposed() && deps.enabled() && deps.visible() && (asked || is_open(shown?.run ?? null));
        if (wanted) stop_events ??= deps.events(heard);
        else {
            stop_events?.();
            stop_events = null;
        }
    }

    function heard(): void {
        if (event_timer !== null) return;
        event_timer = later(
            () => {
                event_timer = null;
                if (is_reading()) {
                    owed = true;
                    return;
                }
                heard_at = now();
                void poll();
            },
            Math.max(0, heard_at + EVENT_GAP_MS - now())
        );
    }

    const is_reading = (): boolean => ['list', 'run', 'playbook'].some(reads.is_out);

    function catch_up(): void {
        if (!owed || is_reading() || !reads.may_ask()) return;
        owed = false;
        heard();
    }

    // ── saving ───────────────────────────────────────────────────────────────

    const post = async (action: PlaybookActionInput) => {
        const posted = await reads.post(PLAYBOOKS_ACTION_ROUTE, action);
        // Null: the page went away, or its switch went off, before it was sent.
        return posted === null ? { unsent: 'Playbooks are off.' } : posted;
    };

    /** The playbook of a create whose answer was lost, if the bridge made it. Undefined: nobody can tell yet. */
    async function find_made({ body, before }: NonNullable<Held['lost']>): Promise<Playbook | null | undefined> {
        const listed = await reads.read(PLAYBOOKS_ROUTE, '', playbook_list_reply_schema);
        if (listed.kind !== 'ok') return undefined;
        for (const { id, title, steps } of listed.reply.playbooks) {
            if (before.has(id) || title !== body.title || steps !== body.steps.length) continue;
            const read = await read_playbook(id);
            if (read.kind !== 'ok') return undefined;
            if (read.reply.playbook && same_body(read.reply.playbook.body, body)) return read.reply.playbook;
        }
        return null;
    }

    async function send_save(one: Held, body: PlaybookBody): Promise<void> {
        const failed_with = (error: string, again: boolean): void => {
            one.save = { status: 'failed', error, again };
        };
        if (one.lost) {
            const playbook = await find_made(one.lost);
            if (playbook === undefined) return failed_with(NO_ANSWER, true);
            if (playbook) {
                named(one, playbook.id);
                one.rev = playbook.rev;
                one.saved = playbook.body;
            }
            one.lost = null;
        }
        const before = new Set(held.flatMap(({ id }) => id ?? []));
        const posted = await post({ action: 'save', ...(one.id === null ? {} : { id: one.id }), if_rev: one.rev, body });
        if ('unsent' in posted) return failed_with(posted.unsent, true);
        const { status, body: reply } = posted;
        const saved = status === 200 ? playbook_saved_reply_schema.safeParse(reply).data : undefined;
        if (saved) {
            named(one, saved.playbook.id);
            one.rev = saved.playbook.rev;
            one.saved = body;
            one.save = { status: is_dirty(one) ? 'waiting' : 'saved' };
            return;
        }
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(reply).data : undefined;
        if (conflict && 'playbook' in conflict) {
            one.save = { status: 'conflict', theirs: conflict.playbook, mine_at: one.changed_at };
            return;
        }
        const failure = read_failure(playbook_error_reply_schema, status, reply, NO_ANSWER);
        if (failure.status === 'unknown' && one.id === null) one.lost = { body, before };
        failed_with(failure.error, failure.status === 'unknown');
    }

    /** Save until the bridge has what is here. False: it does not, and `save` says why. */
    async function save(one: Held): Promise<boolean> {
        if (one.draft) return false;
        while (is_dirty(one) || one.out) {
            if (one.editor === null || one.save.status === 'conflict' || one.acting === 'delete' || reads.is_disposed()) return false;
            if (one.out === null) {
                one.save = { status: 'saving' };
                one.out = send_save(one, one.editor.body).finally(() => {
                    one.out = null;
                    // A list that was asked for before this save says less than what is known now. A hint may have asked for it.
                    owed ||= is_reading();
                    reads.drop();
                    changed();
                });
                changed();
            }
            await one.out;
            const { status } = one.save as SaveState;
            if (status === 'failed' || status === 'conflict') return false;
        }
        return true;
    }

    function save_all(): void {
        if (save_timer !== null) never(save_timer);
        save_timer = null;
        for (const one of held) if (one.save.status === 'waiting') void save(one);
    }

    function edit(one: Held, editor: Editor): void {
        one.editor = editor;
        if (one.draft) return changed();
        one.changed_at = Math.floor(now() / 1000);
        if (one.save.status !== 'conflict' && one.out === null) one.save = { status: is_dirty(one) ? 'waiting' : 'saved' };
        if (save_timer !== null) never(save_timer);
        save_timer = later(save_all, SAVE_AFTER_MS);
        changed();
    }

    // ── RUN and STOP ─────────────────────────────────────────────────────────

    /** One press, its button drawn as out until the answer is in. What it answers is the problem to show. */
    async function press(key: string, acting: NonNullable<Book['acting']>, send: (one: Held) => Promise<string | null>): Promise<void> {
        const one = by_key(key);
        if (!one || one.acting) return;
        one.acting = acting;
        one.notice = null;
        one.problem = null;
        changed();
        one.problem = await send(one);
        one.acting = null;
        changed();
        reads.restart();
    }

    async function send_run(one: Held): Promise<string | null> {
        if (!(await save(one)) || one.id === null) return 'Nothing was started: the last change is not saved yet.';
        const { run, steps } = one.notes;
        const ids = one.editor?.body.steps.map(({ id }) => id) ?? [];
        const notes = ids.flatMap((step) => (steps[step]?.trim() ? [{ step, text: steps[step] }] : []));
        const request_id = one.editor?.body.parallel ? new_step_id() : null;
        one.pending_start = null;
        const posted = await post({
            action: 'run',
            ...(request_id ? { request_id } : {}),
            id: one.id,
            if_rev: one.rev,
            ...(run.trim() ? { note: run } : {}),
            ...(notes.length ? { notes } : {}),
        });
        if ('unsent' in posted) return `Nothing was started: ${posted.unsent}`;
        const { status, body } = posted;
        const started = status === 200 ? playbook_start_reply_schema.safeParse(body).data : undefined;
        if (started) {
            take_run(one, started.run);
            one.missing = { run: started.run.id, skills: started.missing };
            one.notes = NO_NOTES;
            return null;
        }
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(body).data : undefined;
        if (conflict && 'run' in conflict) {
            take_run(one, conflict.run);
            return 'This run was open already, so nothing new was started and your notes were not sent.';
        }
        if (conflict) {
            adopt(one, conflict.playbook);
            return 'Nothing was started: the playbook was changed somewhere else. That version is on the board now. Look at it, then start it.';
        }
        const failure = read_failure(playbook_error_reply_schema, status, body, '');
        if (failure.status === 'unknown') {
            one.pending_start = request_id;
            return MAY_HAVE_STARTED;
        }
        const about = playbook_error_reply_schema.safeParse(body).data?.steps ?? [];
        const titles = one.editor?.body.steps.flatMap(({ id, title }) => (about.includes(id) ? [title] : [])) ?? [];
        return `Nothing was started: ${failure.error}${titles.length ? ` (${titles.join(', ')})` : ''}`;
    }

    /** Null: it is closed. */
    async function close_session(name: string): Promise<string | null> {
        const reply = await reads.post('/kill-session?session=' + encodeURIComponent(name), {});
        if (!reply || 'unsent' in reply) return reply?.unsent ?? 'Playbooks are off.';
        const closed = z.object({ ok: z.literal(true), killed: z.boolean() }).safeParse(reply.body).success;
        return reply.status === 200 && closed ? null : 'Could not confirm the close. Check the session on the rack.';
    }

    async function send_action(
        one: Held,
        action: StepPress | 'stop' | 'close_sessions',
        id?: string,
        text?: string
    ): Promise<string | null> {
        const { run } = one;
        if (!run) return null;
        if (action === 'close_sessions' ? run.state === 'open' || one.pinned?.historical : run.state !== 'open') return null;
        let posted;
        if (action === 'stop' || action === 'close_sessions') {
            posted = await post({ action, run: run.id, if_rev: run.rev });
        } else {
            const step = run.steps.find((item) => item.step === id);
            const work = run.body.steps.find((item) => item.id === id);
            if (!step || !work || !controls(step, work).includes(action)) return null;
            if (action === 'close') {
                const name = step.session?.name;
                if (!name) return null;
                const problem = await close_session(name);
                if (one.run?.id !== run.id) return null;
                if (problem) return problem;
                one.notice = name + ' is closed. You can retry the step.';
                return null;
            }
            posted = await post({ action, run: run.id, step: step.step, if_rev: step.rev, ...(action === 'done' && text ? { text } : {}) });
        }
        // The rack can send this page to another run of the same playbook while the press is out.
        if (one.run?.id !== run.id) return null;
        if ('unsent' in posted) return posted.unsent;
        const { status, body } = posted;
        if (status === 200 && action === 'close_sessions') {
            const result = playbook_closed_reply_schema.safeParse(body).data;
            if (!result) return 'Could not confirm which sessions closed. Check the rack.';
            const left = run.body.steps.filter(({ id }) => result.left.includes(id)).map(({ title }) => title);
            one.notice = `Sessions closed · ${result.closed.length}` + (left.length ? `. Left open · ${left.join(', ')}` : '');
            return null;
        }
        const answer =
            status === 200
                ? playbook_run_action_reply_schema.safeParse(body).data
                : status === 409
                  ? playbook_conflict_reply_schema.safeParse(body).data
                  : undefined;
        if (answer && 'run' in answer && answer.run.id === run.id) {
            take_run(one, answer.run);
            return answer.ok || action === 'stop' ? null : 'This run changed. Check the updated step before pressing again.';
        }
        const failure = read_failure(playbook_error_reply_schema, status, body, '');
        if (failure.status === 'unknown' || status === 200) {
            if (status === 503 && (action === 'retry' || action === 'close_sessions'))
                return 'The rack could not read tmux. Nothing changed. Press again.';
            return action === 'stop'
                ? 'No answer. It may have stopped: look at what shows here before you press again.'
                : 'No answer. Check the run and its sessions before pressing again.';
        }
        if (failure.code === 'run_over') return null;
        return action === 'stop' ? `Not stopped: ${failure.error}` : failure.error;
    }

    /** Both presses change the saved playbook. Even during a run its copy on the board stays put. */
    async function revise(one: Held, change: number | PlaybookLearned[]): Promise<string | null> {
        const { id, rev: if_rev, run } = one;
        if (!id || !if_rev || is_dirty(one) || one.out) return 'Save your edits first.';
        let posted;
        if (typeof change === 'number') {
            posted = await post({ action: 'undo', id, if_rev, to: change });
        } else {
            if (!run || run.state === 'open' || one.offered_at !== if_rev) return 'Check the latest suggestions first.';
            const items = change.map(({ step, kind, text }) => ({ step, kind, text }));
            posted = await post({ action: 'keep', run: run.id, if_rev, items });
        }
        if ('unsent' in posted) return posted.unsent;
        const { status, body } = posted;
        const saved = status === 200 ? playbook_saved_reply_schema.safeParse(body).data : undefined;
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(body).data : undefined;
        const book = saved?.playbook ?? (conflict && 'playbook' in conflict ? conflict.playbook : null);
        one.offered_at = 0;
        if (book?.id === id && book.rev >= one.rev) adopt(one, book);
        if (conflict) return 'The playbook changed elsewhere. Nothing was saved. Check the latest version before trying again.';
        if (saved?.playbook.id === id) {
            one.notice = typeof change === 'number' ? `Brought back version ${change}.` : 'Saved to the playbook.';
            return null;
        }
        const failure = read_failure(playbook_error_reply_schema, status, body, '');
        if (failure.status === 'unknown' || status === 200) return 'Could not confirm the change. Check History before trying again.';
        return failure.error;
    }

    // ── ARCHIVE ──────────────────────────────────────────────────────────────

    async function send_archive(one: Held): Promise<string | null> {
        if (!(await save(one)) || one.id === null) return 'Nothing was archived: the last change is not saved yet.';
        const posted = await post({ action: 'archive', id: one.id, if_rev: one.rev });
        if ('unsent' in posted) return `Nothing was archived: ${posted.unsent}`;
        const { status, body } = posted;
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(body).data : undefined;
        if (conflict && 'run' in conflict) {
            take_run(one, conflict.run);
            return 'Nothing was archived: this run of it is open. Stop it first.';
        }
        if (conflict) {
            adopt(one, conflict.playbook);
            return 'Nothing was archived: the playbook was changed somewhere else. That version is on the board now.';
        }
        const done = status === 200 && playbook_saved_reply_schema.safeParse(body).data?.playbook.archived;
        if (!done) {
            const failure = read_failure(playbook_error_reply_schema, status, body, '');
            if (failure.status === 'unknown' || status === 200) return MAY_BE_ARCHIVED;
            // It is archived already: somewhere else, or here with a lost answer.
            if (failure.code !== 'bad_state') return `Nothing was archived: ${failure.error}`;
        }
        take_off(one);
        if (done) archived++;
        return null;
    }

    /** Off the page, which then shows its neighbour. A list that was asked for before that still has it. */
    function take_off(one: Held): void {
        const at = held.indexOf(one);
        held = held.filter((other) => other !== one);
        if (shown === one) shown = held[at] ?? held[at - 1] ?? null;
        reads.drop();
    }

    async function unarchive(id: string, rev: number): Promise<string | null> {
        const posted = await post({ action: 'undo', id, if_rev: rev, to: rev });
        if ('unsent' in posted) return posted.unsent;
        const { status, body } = posted;
        const saved = status === 200 ? playbook_saved_reply_schema.safeParse(body).data : undefined;
        if (saved?.playbook.id === id) {
            const one = hold_playbook(saved.playbook);
            one.notice = 'Brought back from the archive.';
            archived = Math.max(0, archived - 1);
            reads.drop();
            show(one);
            return null;
        }
        reads.restart();
        if (status === 409) return 'It was changed somewhere else. Look at the list again.';
        const failure = read_failure(playbook_error_reply_schema, status, body, '');
        return failure.status === 'unknown' || status === 200
            ? 'No answer. If it came back, it is in the list in a moment.'
            : failure.error;
    }

    // ── DELETE ───────────────────────────────────────────────────────────────

    /** Null: it is gone. Else why it is not, with what a conflict carries. */
    async function ask_delete(id: string, if_rev: number): Promise<{ why: string; theirs?: Playbook; run?: PlaybookRun } | null> {
        const posted = await post({ action: 'delete', id, if_rev });
        if ('unsent' in posted) return { why: `Nothing was deleted: ${posted.unsent}` };
        const { status, body } = posted;
        if (status === 200) return playbook_discarded_reply_schema.safeParse(body).success ? null : { why: MAY_BE_DELETED };
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(body).data : undefined;
        if (conflict && 'run' in conflict) return { why: 'Nothing was deleted: this run of it is open. Stop it first.', run: conflict.run };
        if (conflict)
            return { why: 'Nothing was deleted: the playbook was changed somewhere else. Look at it first.', theirs: conflict.playbook };
        const failure = read_failure(playbook_error_reply_schema, status, body, '');
        if (failure.status === 'unknown')
            return { why: status === 503 ? 'The rack could not read tmux. Nothing was deleted. Press again.' : MAY_BE_DELETED };
        return failure.code === 'unknown_playbook' ? null : { why: `Nothing was deleted: ${failure.error}` };
    }

    async function send_delete(one: Held): Promise<string | null> {
        if (one.out) await one.out;
        if (one.id === null && one.lost) return 'Nothing was deleted: the bridge has not said yet whether it has this playbook.';
        const refused = one.id === null ? null : await ask_delete(one.id, one.rev);
        if (refused === null) {
            take_off(one);
            return null;
        }
        const { why, theirs, run } = refused;
        if (run) take_run(one, run);
        if (theirs && is_dirty(one)) one.save = { status: 'conflict', theirs, mine_at: one.changed_at };
        else if (theirs) adopt(one, theirs);
        return why;
    }

    async function remove(key: string): Promise<void> {
        await press(key, 'delete', send_delete);
        save_all();
    }

    async function remove_archived(id: string, rev: number): Promise<string | null> {
        const refused = await ask_delete(id, rev);
        if (refused === null) {
            // One that was archived somewhere else can still be on the board.
            for (const one of held.filter((other) => other.id === id)) take_off(one);
            archived = Math.max(0, archived - 1);
            reads.drop();
            changed();
        }
        reads.restart();
        return refused?.why ?? null;
    }

    // ── drafts ───────────────────────────────────────────────────────────────

    /** The bridge's playbook, held and not drawn over an edit that is still to be saved. */
    function hold_playbook(playbook: Playbook): Held {
        let one = held.find(({ id }) => id === playbook.id);
        if (!one) held = [(one = hold({ key: playbook.id, id: playbook.id })), ...held];
        if (!is_dirty(one) && one.out === null && playbook.rev >= one.rev) adopt(one, playbook);
        return one;
    }

    /** Take a draft that was settled off the page. A list that was asked for before that still has it. */
    function put_away(one: Held, next: Held | null): void {
        drafted = drafted.filter((other) => other !== one);
        if (shown === one) shown = next;
        reads.drop();
    }

    /** Why a press on a draft did nothing. Null: its own line says it, for as long as it is so. */
    function draft_refused(draft: HeldDraft, status: number, reply: unknown, no_answer: string, nothing: string): string | null {
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(reply).data : undefined;
        if (conflict && 'playbook' in conflict) {
            draft.now_rev = conflict.playbook.rev;
            hold_playbook(conflict.playbook);
            return null;
        }
        const failure = read_failure(playbook_error_reply_schema, status, reply, '');
        if (failure.status === 'unknown' || status === 200) return no_answer;
        if (failure.code === 'unknown_draft') draft.gone = true;
        return failure.code === 'unknown_draft' ? null : `${nothing}: ${failure.error}`;
    }

    /** Save the board before approving, including a drag whose autosave has not started yet. */
    async function saved_first({ draft }: Held): Promise<string | null> {
        const target = held.find(({ id }) => id !== null && id === draft?.row.playbook);
        if (!target || (!is_dirty(target) && !target.out)) return null;
        if (!(await save(target))) return 'Nothing was changed: your last edit of this playbook is not saved yet.';
        return draft && draft_revision(draft, target) !== null
            ? null
            : 'Nothing was changed: your own edit was saved first. Ask for this again.';
    }

    async function settle_draft(one: Held, action: 'accept' | 'discard'): Promise<string | null> {
        const { draft, editor } = one;
        // What nobody could compare is not accepted.
        if (!draft?.body || !editor || draft.gone || draft.base === undefined) return 'This draft is not read yet.';
        const kept = action === 'accept' ? await saved_first(one) : null;
        if (kept !== null) return kept;
        const { id, playbook } = draft.row;
        const target = held.find(({ id }) => id !== null && id === playbook);
        const rev = action === 'accept' ? draft_revision(draft, target) : draft.row.rev;
        if (rev === null) return 'The playbook changed. Review the draft again.';
        const body = is_edited(one) ? { body: editor.body } : {};
        const posted = await post(action === 'accept' ? { action, draft: id, if_rev: rev, ...body } : { action, draft: id });
        if ('unsent' in posted) return `Nothing was changed: ${posted.unsent}`;
        const { status, body: reply } = posted;
        if (status === 200 && action === 'discard' && playbook_discarded_reply_schema.safeParse(reply).success) {
            put_away(one, held.find(({ id: is }) => is !== null && is === playbook) ?? held[0] ?? null);
            return null;
        }
        const saved = status === 200 ? playbook_saved_reply_schema.safeParse(reply).data : undefined;
        if (saved) {
            const made = hold_playbook(saved.playbook);
            made.notice = playbook ? `Accepted as version ${saved.playbook.rev}.` : 'Accepted. It runs when you press RUN.';
            put_away(one, made);
            return null;
        }
        return draft_refused(draft, status, reply, MAY_BE_SETTLED, 'Nothing was changed');
    }

    async function send_join(one: Held, save: boolean): Promise<string | null> {
        const { draft, editor } = one;
        const target = held.find(({ id }) => id !== null && id === draft?.row.playbook);
        const run = target?.run;
        if (!draft?.body || !editor || !draft.base || draft.gone) return 'This draft is not read yet.';
        if (!target || !run || run.state !== 'open') return 'No run of this playbook is open.';
        const states = new Map(run.steps.map(({ step, state }) => [step, state]));
        const kept = await saved_first(one);
        if (kept !== null) return kept;
        const joined = playbook_joined(run, states, draft.base, editor.body);
        if (!joined) return 'It has no new step that can join this run.';
        const posted = await post({
            action: 'join',
            draft: draft.row.id,
            run: run.id,
            if_rev: run.rev,
            waits: joined.waits,
            save,
            ...(is_edited(one) ? { body: editor.body } : {}),
        });
        if ('unsent' in posted) return `Nothing was added: ${posted.unsent}`;
        const { status, body: reply } = posted;
        const grown = status === 200 ? playbook_run_action_reply_schema.safeParse(reply).data : undefined;
        if (grown?.run.id === run.id) {
            if (target.run?.id === run.id) take_run(target, grown.run);
            const count = joined.added.length;
            target.notice = `${count} ${count === 1 ? 'step' : 'steps'} added to this run${save ? ', and saved for later runs' : ' only'}.`;
            put_away(one, target);
            return null;
        }
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(reply).data : undefined;
        if (conflict && 'run' in conflict) {
            if (target.run?.id === conflict.run.id) take_run(target, conflict.run);
            return 'Nothing was added: the run changed. Look at it, then press again.';
        }
        const no_answer = 'No answer. Look whether the steps are in the run before you press again.';
        return draft_refused(draft, status, reply, no_answer, 'Nothing was added');
    }

    async function describe(about: string, directory: string, change: string | null): Promise<{ session: string } | { error: string }> {
        const one = change === null ? null : held.find(({ key }) => key === change);
        const nothing = (why: string) => ({ error: `Nothing was started: ${why}` });
        if (one === undefined) return nothing('that playbook is not here any more.');
        if (one && (!(await save(one)) || one.id === null)) return nothing('the last change to that playbook is not saved yet.');
        const of = one?.id ? { id: one.id, if_rev: one.rev || (one.row?.rev ?? 0) } : { if_rev: 0 };
        const posted = await post({ action: 'describe', about, directory, ...of });
        if ('unsent' in posted) return nothing(posted.unsent);
        const { status, body } = posted;
        const started = status === 200 ? playbook_described_reply_schema.safeParse(body).data : undefined;
        if (started) return { session: started.session };
        const conflict = status === 409 ? playbook_conflict_reply_schema.safeParse(body).data : undefined;
        if (conflict && 'playbook' in conflict) {
            hold_playbook(conflict.playbook);
            changed();
            return nothing('that playbook was changed somewhere else. Look at it, then press again.');
        }
        const failure = read_failure(playbook_error_reply_schema, status, body, '');
        return failure.status === 'unknown' || status === 200
            ? { error: 'No answer. A session may have started: look on the rack before you press again.' }
            : nothing(failure.error);
    }

    // ── skills ───────────────────────────────────────────────────────────────

    async function look_up(directory: string): Promise<Skills> {
        // Not a poll's read (`ask_quiet`): a save that ends meanwhile makes this answer no less true.
        if (reads.may_ask()) {
            const result = await reads.read(PLAYBOOKS_SKILLS_ROUTE, playbooks_query({ directory }), playbook_skills_reply_schema);
            if (result.kind === 'ok' && !reads.is_disposed()) {
                skills = new Map(skills).set(directory, result.reply.skills);
                changed();
            }
        }
        return skills.get(directory) ?? [];
    }

    /** Each step that misses a skill, by its title, in one sentence. */
    function said_missing({ run, missing }: Held): string | null {
        if (!run || missing?.run !== run.id || !missing.skills.length) return null;
        const steps = run.body.steps.flatMap(({ id, title }) => {
            const names = missing.skills.flatMap(({ step, skill }) => (step === id ? [`/${skill}`] : []));
            return names.length ? [`${names.join(', ')} (${title})`] : [];
        });
        return `The run started, but these skills were not found where their steps run: ${steps.join('; ')}`;
    }

    // ── the page ─────────────────────────────────────────────────────────────

    function book_draft(one: Held, draft: HeldDraft): BookDraft {
        const { row, base, base_rev, now_rev, gone, editing } = draft;
        const playbook = held.find(({ id }) => id !== null && id === row.playbook);
        const of =
            row.playbook === null ? null : { title: playbook ? book(playbook).title : 'a playbook that is not listed', rev: row.rev };
        const moved_to = draft_revision(draft, playbook) === null ? Math.max(now_rev, playbook?.rev ?? 0) : null;
        return {
            id: row.id,
            playbook: row.playbook,
            by: row.by.name,
            by_lineage: row.by.lineage,
            at: row.at,
            of,
            base,
            base_rev,
            moved_to,
            gone,
            editing,
            edited: is_edited(one),
        };
    }

    function book(one: Held): Book {
        const { key, id, row, editor, save: saving, run, open_runs, notes, acting, notice, problem } = one;
        const live = open_runs.filter((row) => row.id !== run?.id || is_open(run));
        const ours = live.some((row) => row.steps.some(needs_operator));
        return {
            key,
            id,
            rev: one.rev,
            last_run: row?.last_run ?? null,
            historical: !!one.pinned?.historical,
            offers_ready: !!one.rev && one.offered_at === one.rev && saving.status === 'saved',
            draft: one.draft && book_draft(one, one.draft),
            title: editor?.body.title ?? row?.title ?? one.draft?.row.title ?? run?.body.title ?? '',
            steps: editor?.body.steps.length ?? row?.steps ?? run?.body.steps.length ?? 0,
            open_runs: live,
            state: is_open(run) || live.length ? (ours ? 'needs you' : 'running') : null,
            editor,
            save: saving,
            run,
            missing: said_missing(one),
            notes,
            acting,
            notice,
            problem,
        };
    }

    function show(one: Held): void {
        sent_to = null;
        shown = one;
        changed();
        reads.restart();
    }

    async function show_run(id: string, past_of?: string): Promise<string | null> {
        sent_to = id;
        const result = await reads.read(PLAYBOOKS_ROUTE, playbooks_query({ run: id }), playbook_run_reply_schema);
        // Another run was asked for, or a playbook was picked, while this one was on its way.
        if (sent_to !== id || reads.is_disposed()) return null;
        if (result.kind !== 'ok') return `The playbook run could not be read: ${result.kind === 'missing' ? NO_ANSWER : result.error}`;
        const { run } = result.reply;
        if (run?.id !== id) return 'That playbook run is not on this bridge.';
        if (past_of && (run.playbook !== past_of || run.state === 'open')) return 'That run is not in this playbook’s history.';
        let one = held.find((other) => other.id === run.playbook);
        if (!one) held = [...held, (one = hold({ key: run.playbook, id: run.playbook }))];
        one.pending_start = null;
        one.pinned = { id, historical: !!past_of };
        take_run(one, run);
        show(one);
        return null;
    }

    async function show_playbook(id: string): Promise<string | null> {
        const there = () => held.find((one) => one.id === id) ?? drafted.find((one) => one.key === id && !one.draft?.gone);
        if (!there()) {
            sent_to = id;
            const result = await reads.read(PLAYBOOKS_ROUTE, '', playbook_list_reply_schema);
            // Something else was picked while this was on its way.
            if (sent_to !== id || reads.is_disposed()) return null;
            if (result.kind !== 'ok') return `The playbook could not be read: ${result.kind === 'missing' ? NO_ANSWER : result.error}`;
            take_list(result.reply);
        }
        const one = there();
        if (!one) {
            changed();
            return id.startsWith('DRAFT-') ? 'That draft is no longer waiting.' : 'That playbook is not on this bridge any more.';
        }
        show(one);
        return null;
    }

    reads.restart();
    return {
        view: () => {
            const [books, drafts] = [held.map(book), drafted.map(book)];
            const on_board = [...books, ...drafts].find(({ key }) => key === shown?.key) ?? null;
            return { ...list, books, drafts, writers, archived, shown: on_board, directories, skills };
        },
        show: (key) => {
            const one = by_key(key);
            if (one) show(one);
        },
        show_run,
        show_playbook,
        past_runs: (runs, before) => reads.read(PLAYBOOKS_ROUTE, playbooks_query({ runs, before }), playbook_runs_reply_schema),
        versions: read_playbook,
        version_body,
        learn: (key, items) => press(key, 'keep', (one) => revise(one, items)),
        bring_back: (key, to) => press(key, 'undo', (one) => revise(one, to)),
        archive: (key) => press(key, 'archive', send_archive),
        archived_books: () => reads.read(PLAYBOOKS_ROUTE, playbooks_query({ show: 'archived' }), playbook_list_reply_schema),
        unarchive,
        remove,
        remove_archived,
        blank: () => {
            const titles = new Set(held.map((one) => book(one).title));
            let number = 1;
            while (titles.has(`New playbook ${number}`)) number++;
            const body = { format: PLAYBOOK_FORMAT, title: `New playbook ${number}`, summary: '', learn: 'ask', steps: [] } as const;
            const one = hold({ key: `new-${++made}` });
            held = [one, ...held];
            edit(one, open_book({ ...body, steps: [] }));
            show(one);
        },
        edit: (key, editor) => {
            const one = by_key(key);
            // What a RUN on its way approves is what is on screen.
            if (one && !one.acting && !is_open(one.run) && (!one.draft || one.draft.editing)) edit(one, editor);
        },
        keep: (key, which) => {
            const one = by_key(key);
            if (one?.save.status !== 'conflict') return;
            const { theirs } = one.save;
            if (which === 'theirs') adopt(one, theirs, one.editor?.body);
            else {
                one.rev = theirs.rev;
                one.saved = theirs.body;
                one.save = { status: 'waiting' };
                void save(one);
            }
            changed();
        },
        save_now: (key) => {
            const one = key === undefined ? undefined : by_key(key);
            if (one) void save(one);
            else save_all();
        },
        unsaved: () => held.some(is_dirty) || drafted.some(is_edited),
        edit_draft: (key, editing) => {
            const one = by_key(key);
            if (!one?.draft || !one.editor || one.acting) return;
            one.draft.editing = editing;
            changed();
        },
        accept: (key) => press(key, 'accept', (one) => settle_draft(one, 'accept')),
        discard: (key) => press(key, 'discard', (one) => settle_draft(one, 'discard')),
        join: (key, save) => press(key, 'join', (one) => send_join(one, save)),
        end_chat: async (session) => {
            const problem = await close_session(session);
            reads.restart();
            return problem;
        },
        describe,
        look_up,
        note: (key, notes) => {
            const one = by_key(key);
            if (!one || one.acting) return;
            one.notes = notes;
            changed();
        },
        start: (key) => press(key, 'run', send_run),
        stop: (key) => press(key, 'stop', (one) => send_action(one, 'stop')),
        act: (key, step, action, text) => press(key, action, (one) => send_action(one, action, step, text)),
        close_sessions: (key) => press(key, 'close_sessions', (one) => send_action(one, 'close_sessions')),
        leave_run: (key) => {
            const one = by_key(key);
            if (!one || one.acting || is_open(one.run)) return;
            one.notice = null;
            one.run = null;
            one.pinned = null;
            one.problem = null;
            // One that only its run brought here: it is archived, and there is nothing to edit.
            if (list.listed && one.row === null && one.editor === null) {
                held = held.filter((other) => other !== one);
                shown = held[0] ?? null;
            }
            changed();
            reads.restart();
        },
        refresh: () => {
            watch_events();
            reads.restart();
        },
        dispose: () => {
            for (const timer of [save_timer, event_timer]) if (timer !== null) never(timer);
            reads.controls.dispose();
            watch_events();
        },
    };
}

/** An error of the list, as the page draws it. */
export function desk_problem({ status, error, listed }: Desk): string | null {
    if (status === 'missing') return 'This bridge has no playbooks yet. Update it, then restart it.';
    if (status !== 'failed') return null;
    const said = error_text(error ?? NO_ANSWER).replace(/\.$/, '');
    return said.charAt(0).toUpperCase() + said.slice(1) + (listed ? '. What you see may be out of date.' : '.');
}
