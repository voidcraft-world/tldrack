/**
 * The office's second view: the switch beside FIT, the hover tip on an island, the notice while
 * the repository has nothing to draw, and the session state on each island. What the office draws
 * in REPO mode, in the shape of `office-menu.ts`; `AgentOfficeView.vue` holds the mode and draws.
 *
 * ── The switch ─────────────────────────────────────────────────────────────
 * One two-word control beside FIT, `OFFICE | REPO`, in the house look (`styles/fui-panel.css`
 * `.fui-switch`): the current word bright and bold in its view's hue, the other dim, a 3px left
 * edge in the current hue, `role="switch"` checked in the repository. One click flips it.
 * It exists only while the rack carries a `repo` slot: an absent slot is a host that
 * cannot do it (`engine/terminal/repo-payload.ts` owns the slot). Turning the view ON needs the rack: it sends `{verb: 'open'}`,
 * which starts the owner's poll, so it is dead while the rack cannot take a click. Turning it OFF
 * never is: going back to the office is a change of view, and a switch that traps the operator in
 * a view they cannot use is worse than a `close` that has to wait. The view sends that `close`
 * once the rack can hear it again (`AgentOfficeView.vue` `close_pending`).
 *
 * ── The tip ────────────────────────────────────────────────────────────────
 * Three lines, the hover's whole job: the branch, its band, and the planner's verdict in its own
 * words. A tap here selects nothing: an island is not a session, and the four big buttons are the
 * only presses this view has.
 *
 * ── The states map ─────────────────────────────────────────────────────────
 * `repo-scene.ts` (THE STATES MAP) takes each island's session state beside the layout; this file
 * builds it from the rack the office already holds. A live session's branch is its worktree row's
 * (`OfficeRack.worktrees`); it meets an island by the island's own `branch`, and the map is keyed
 * by the island's `key` as the payload carries it, so no key is spelled here. Two sessions on one
 * branch give it the state that wants the operator most
 * (`multi-terminal-layout.ts` `URGENCY_RANK`), as the island lamp's own marker does. The rack's
 * worktree rows do not name their repository, so a branch of the same name in another repository
 * lends its state too: the hue is a hint, and the island's agent count stays the owner's.
 *
 * Pure: no Vue, no three. Tested by `tests/unit/repo-mode.test.ts`.
 */
import { BAND_LABEL } from '../engine/terminal/harbor-legend.ts';
import type { OfficeRack } from '../engine/terminal/agent-office-link.ts';
import { URGENCY_RANK } from '../engine/terminal/multi-terminal-layout.ts';
import type { RepoIsland, RepoPayload } from '../engine/terminal/repo-payload.ts';
import { ISLAND_HUES } from '../engine/terminal/island-status.ts';
import { repo_island_tone } from '../engine/terminal/repo-scene-logic.ts';
import type { TerminalDisplayState } from '../engine/terminal/terminal-status-logic.ts';

export type OfficeMode = 'office' | 'repo';

/** Said wherever an office press is dead because the rack cannot take it: the menu, the tips, REPO. */
export const RACK_DEAD = 'the rack cannot take a click right now';

/** Each view's hue on the switch: the office's accent, and the repository's landed green. */
export const MODE_HUE: Readonly<Record<OfficeMode, string>> = {
    office: 'var(--fui-accent)',
    repo: ISLAND_HUES.handled,
};

export interface ModeSwitchWord {
    mode: OfficeMode;
    label: 'OFFICE' | 'REPO';
    /** The current view's word: bright, bold, in its hue. */
    on: boolean;
}

export interface ModeSwitch {
    /** Always OFFICE then REPO. */
    words: [ModeSwitchWord, ModeSwitchWord];
    /** `aria-checked`: the repository is showing. */
    checked: boolean;
    /** The left edge's hue: the current view's. */
    edge: string;
    title: string;
    /** Drawn, and a press does nothing: going TO the repository while the rack cannot take it. */
    dead: boolean;
}

/** The `OFFICE | REPO` switch beside FIT, or null when the rack carries no `repo` slot. */
export function mode_switch(rack: OfficeRack | null, mode: OfficeMode, usable: boolean): ModeSwitch | null {
    if (!rack?.repo) return null;
    const words: [ModeSwitchWord, ModeSwitchWord] = [
        { mode: 'office', label: 'OFFICE', on: mode === 'office' },
        { mode: 'repo', label: 'REPO', on: mode === 'repo' },
    ];
    const base = { words, checked: mode === 'repo', edge: MODE_HUE[mode] };
    if (mode === 'repo') return { ...base, title: 'Back to the office', dead: false };
    return usable
        ? { ...base, title: 'The repository: one island per local branch', dead: false }
        : { ...base, title: RACK_DEAD, dead: true };
}

export interface RepoTip {
    branch: string;
    /** The band's name, `BASE` for the base branch. */
    band: string;
    /** The band's hue, as the hull under the pointer wears it. */
    tone: string;
    verdict: string;
}

/** The hover's lines for one island. */
export function repo_tip(island: RepoIsland, state: TerminalDisplayState | null = null): RepoTip {
    return {
        branch: island.branch,
        band: island.band === 'main' ? 'BASE' : BAND_LABEL[island.band],
        tone: repo_island_tone(island.band, state),
        verdict: island.verdict,
    };
}

export interface RepoNotice {
    head: string;
    body: string;
}

/** What the centre panel says instead of islands, or null when the islands are the answer. */
export function repo_notice(view: RepoPayload | null): RepoNotice | null {
    if (view === null || view.status === 'warming') {
        return { head: 'WAITING FOR THE REPOSITORY', body: 'Its branches are being read.' };
    }
    if (view.status === 'error' || view.status === 'unreachable') {
        return {
            head: view.status === 'error' ? 'REPOSITORY ERROR' : 'REPOSITORY UNREACHABLE',
            body: view.error ?? (view.status === 'error' ? 'The read failed.' : 'The worktree plugin did not answer.'),
        };
    }
    return null;
}

/** Island key → the state of the live session on it (the header's THE STATES MAP). */
export function repo_states(rack: OfficeRack | null, view: RepoPayload | null): Map<string, TerminalDisplayState> {
    const states = new Map<string, TerminalDisplayState>();
    if (!rack?.worktrees || !view) return states;
    const by_branch = new Map<string, TerminalDisplayState>();
    for (const session of rack.sessions) {
        const branch = session.live ? rack.worktrees[session.session]?.branch : undefined;
        if (!branch) continue;
        const held = by_branch.get(branch);
        if (held === undefined || URGENCY_RANK[session.state] < URGENCY_RANK[held]) by_branch.set(branch, session.state);
    }
    for (const island of view.islands) {
        const state = by_branch.get(island.branch);
        if (state !== undefined) states.set(island.key, state);
    }
    return states;
}
