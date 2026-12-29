/**
 * The wait of the automatic cleanup, one number for every repository the bridge serves. The switch itself is a row of
 * `features-client.ts`; the number is the worktree plugin's: `plugins/worktree/worktree/auto_cleanup.py` `WaitHours`
 * owns the file, the bounds and the default — see the note there.
 */
import { z } from 'zod';

import { bridge_read, bridge_write, type BridgeResult } from './bridge-call.ts';

/** The row the wait stands under (`bridge/tldrack/features.py` `AUTO_CLEANUP`). */
export const AUTO_CLEANUP_KEY = 'auto_cleanup';

const wait_schema = z.object({ wait_hours: z.number().int().min(1) }).transform((raw) => raw.wait_hours);

export const fetch_wait_hours = (): Promise<BridgeResult<number>> =>
    bridge_read('/plugin/worktree/auto-cleanup', wait_schema, 'an automatic cleanup status');

export const save_wait_hours = (wait_hours: number): Promise<BridgeResult<number>> =>
    bridge_write('/plugin/worktree/auto-cleanup', { wait_hours }, wait_schema, 'an automatic cleanup reply');
