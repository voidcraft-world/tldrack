import type { SessionIsland } from './multi-terminal-layout.ts';

/** The three island hues, one owner: every surface that tints an island by its work's fate reads
 *  these (`island_status` here, the REPO view's plots in `repo-scene-logic.ts`). */
export const ISLAND_HUES = {
    /** Blue: the work asks the operator for something (a PR, a look). A tree with no work in it asks nothing. */
    needed: '#58a6ff',
    /** Green: open, merged or landed. */
    handled: '#2ea043',
    /** Mint: nothing known either way, or nothing there to make a PR from. */
    unknown: '#93ffd4',
} as const;

/** Island hue: blue asks for a PR, green means open, merged or landed, mint is unknown or nothing to PR yet.
 * Exact status stays in words too: green alone never proves a merge. A landed island
 * (its work is on the base, `rack-view.ts::work_landed`) says LANDED ahead of any PR state. */
export function island_status(island: SessionIsland): { color: string; label: string; merged: boolean } {
    const state = island.pr_state;
    const tone =
        island.landed || state === 'open' || state === 'merged' ? 'handled' : state === 'none' || state === 'closed' ? 'needed' : island.pr;
    const color = tone === 'needed' ? ISLAND_HUES.needed : tone === 'handled' ? ISLAND_HUES.handled : ISLAND_HUES.unknown;
    const label = island.landed
        ? 'LANDED'
        : state === 'merged'
          ? 'PR MERGED'
          : state === 'open'
            ? 'PR OPEN'
            : state === 'closed'
              ? 'PR CLOSED'
              : state === 'none'
                ? 'NO PR'
                : island.idle
                  ? 'NOTHING TO PR'
                  : tone === 'handled'
                    ? 'PR OPEN / MERGED'
                    : tone === 'needed'
                      ? 'NEEDS PR'
                      : 'PR UNKNOWN';
    return { color, label, merged: island.landed === true || state === 'merged' };
}

/** What grows on the island under an agent, by how far its branch got: bare `sand` until it has a pull
 *  request, `grass` once one is open, `bloom` (blossom trees) once the work merged or landed. A closed PR and
 *  an unknown state are sand. Null: no worktree, so no island, in every scene. Only the ground: what the agent
 *  is DOING is the island's height, the flag and the pose (`floating-bot.ts`). */
export type IslandGround = 'sand' | 'grass' | 'bloom';

export function island_ground(island: SessionIsland | undefined): IslandGround | null {
    if (!island) return null;
    if (island_status(island).merged) return 'bloom';
    // An older sender's `handled` is open OR merged: grass, since it never proves a merge.
    return (island.pr_state ?? (island.pr === 'handled' ? 'open' : 'none')) === 'open' ? 'grass' : 'sand';
}
