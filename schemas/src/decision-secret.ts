/**
 * What a request that is the operator's alone carries, and where a page gets it: `GET /decision-secret`. Which routes ask
 * for it, and what it is worth: owned by `bridge/tldrack/decision_secret.py` — see the note there.
 *
 * A module of its own, so a page that presses one switch loads this and not the coordinator's schemas (`lead.ts`).
 */
import { z } from 'zod';

export const DECISION_SECRET_HEADER = 'X-VC-Decision-Secret';
export const decision_secret_response_schema = z.object({ secret: z.string().min(32).max(128) });
