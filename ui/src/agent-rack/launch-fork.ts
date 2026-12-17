/**
 * What the LAUNCH fork offers on one chip besides MAIN and 🏝, and the `'lead'` action's value. Pure, so when
 * a choice is drawn is tested without a page.
 *
 * - COORDINATOR: a bridge that can launch one (it answers `/lead/state`), on a chip that launches Claude or Codex.
 * - RUNNER: a plain session opted into the script runner trial, only while the operator has the runner on for
 *   this rack (`RackPayload.script_runner`), on a chip that launches Claude or Codex.
 * - COORDINATOR+RUNNER: a COORDINATOR opted into the trial, its workers never. Only where BOTH of the above hold, so it is
 *   absent while the runner is off and costs no request of its own.
 *
 * The PLANS page offers the same two coordinator options on a plan (`plans/PlansPage.vue`): START COORDINATOR, and beside it
 * COORDINATOR+RUNNER by this rule, on AUTO.
 *
 * Who may run a script, and why the opt-in is per session: owned by `bridge/tldrack/rack_script/trial.py` — see
 * the note there; what a COORDINATOR's run keeps of it: `bridge/tldrack/lead/runs.py` § THE SCRIPT RUNNER TRIAL.
 */

/** The runner's switch, as `GET /features` keys it (`bridge/tldrack/features.py`). Here, the one module free of the
 *  SCRIPT RUNS section's own imports, so a page that only launches into the trial reads the switch without them. */
export const SCRIPT_RUNNER_FEATURE = 'script_runner';

export function fork_eligible(profile: { kind: string; cli_found: boolean }): boolean {
    return profile.cli_found && (profile.kind === 'claude' || profile.kind === 'codex');
}

export interface ForkFacts {
    /** The bridge can launch a COORDINATOR (`RackPayload.lead`). */
    lead_available: boolean;
    /** The operator has the script runner on for this rack (`RackPayload.script_runner`). */
    runner_on: boolean;
    /** An installed Claude or Codex CLI, directly or through AUTO. */
    eligible: boolean;
}

export interface ForkOffers {
    lead: boolean;
    runner: boolean;
    lead_runner: boolean;
}

export function fork_offers(facts: ForkFacts): ForkOffers {
    const lead = facts.lead_available && facts.eligible;
    const runner = facts.runner_on && facts.eligible;
    return { lead, runner, lead_runner: lead && runner };
}

/** The `'lead'` action's value for a COORDINATOR (or, with `runner_trial`, a COORDINATOR+RUNNER) on `profile`. One JSON string,
 *  re-validated on every hop (`lead-client.ts::parse_lead_launch_request`). */
export function lead_launch_value(profile: string, runner_trial: boolean): string {
    return JSON.stringify(runner_trial ? { profile, runner_trial: true } : { profile });
}
