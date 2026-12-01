/**
 * Tunables for the harbor: the repository's branches and worktrees as the worktree plugin reports
 * them on `/branches` (`plugins/worktree/worktree/harbor.py` owns the document), and the cleanup
 * plan `engine/terminal/harbor-logic.ts` builds from it.
 *
 * A surface is gated on the plugin answering with a READY document, not on a flag: a bridge
 * without the plugin grows no harbor, so there is nothing here to switch off.
 */
export const HARBOR_FLAGS = {
    /** `/branches` cadence while nothing is in flight (ms): branch state changes on the order of minutes. */
    poll_idle_ms: 5000,
    /** `/branches` cadence while a fetch, create or bulk delete is live (ms), so its steps read as motion. */
    poll_busy_ms: 1000,
    /** `/plugin/coordinator/live` cadence (ms). */
    live_poll_ms: 5000,
    /** Auto-disarm window for every two-step button (ms): the rack's KILL_ARM_MS / PR_ARM_MS. */
    arm_timeout_ms: 4000,
    /**
     * How stale the remote refs may be and still allow SCUTTLE (ms).
     *
     * Every fact behind the verdict is a LOCAL tracking ref. Being old is harmless in one
     * direction (an old `<remote>/<base>` has FEWER commits, so "landed on it" is still landed
     * today) and dangerous in the other: a branch PUSHED TO since the last fetch still reads at
     * its old, landed tip. Ten minutes is long enough that pressing FETCH once covers a cleanup
     * pass, and short enough that yesterday's refs never delete anything
     * (`harbor-logic.ts::stale_fetch_reason`).
     */
    scuttle_fetch_max_age_ms: 600_000,
    /** Islands listed past main; the rest print as `+N NOT SHOWN`, never a silent slice. */
    max_islands: 64,
};
