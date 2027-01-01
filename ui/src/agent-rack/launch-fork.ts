/**
 * Which LAUNCH chips offer COORDINATOR: one that launches Claude or Codex, on a bridge that can start a coordinator (it
 * answers `/lead/state`). Pure, so it is tested without a page.
 *
 * There is ONE coordinator button. What a coordinator may do beside leading, the script runner for one, is a switch on the
 * Settings page and never a choice at launch: who may run a script is owned by `bridge/tldrack/rack_script/access.py` — see
 * the note there.
 */
export function fork_eligible(profile: { kind: string; cli_found: boolean }): boolean {
    return profile.cli_found && (profile.kind === 'claude' || profile.kind === 'codex');
}
