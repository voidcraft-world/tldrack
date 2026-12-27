/**
 * Where the PLAYBOOKS page frames a session's own terminal. The bridge says which port its terminals are on, and which host
 * that is on is owned by `agent-rack/rack-remote.ts` `page_ttyd_origin` — see the note there.
 *
 * ATTACH ONLY. The bare name would make the session when it is gone; `attach:` never does. That is a rule of the rack:
 * `engine/terminal/multi-terminal-layout.ts` `ttyd_url` — see the note there.
 */
import { z } from 'zod';
import { load_remote_config, page_ttyd_origin, parse_host_list } from '../agent-rack/rack-remote.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import { ttyd_url } from '../engine/terminal/multi-terminal-layout.ts';
import type { TerminalRenderOptions } from '../engine/terminal/terminal-render-options.ts';
import { ALLOWED_REMOTE_HOSTS } from '../global/environment.ts';

const snapshot_schema = z.object({ bridge: z.object({ port: z.number().int() }) });

/** Null: the bridge did not answer, or its address says nothing about its terminals. */
export async function terminal_origin(): Promise<string | null> {
    try {
        const answer = await local_fetch(`${bridge_origin()}/snapshot`);
        const { bridge } = snapshot_schema.parse(await answer.json());
        return page_ttyd_origin(bridge_origin(), bridge.port, load_remote_config(parse_host_list(ALLOWED_REMOTE_HOSTS)));
    } catch {
        return null;
    }
}

export const chat_url = (origin: string, session: string, render: TerminalRenderOptions): string =>
    ttyd_url(0, `attach:${session}`, render, 1, origin);
