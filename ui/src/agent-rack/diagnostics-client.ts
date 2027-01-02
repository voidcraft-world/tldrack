import { z } from 'zod';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';

const text = z.string().min(1).max(2048);
const diagnostics = z.object({
    session: text,
    state: text,
    reason: text,
    frames: z.array(z.object({ label: text, detail: z.string().max(2048) })).max(128),
    evidence: z.array(z.object({ label: text, value: text })).max(128),
    instructions: z
        .array(z.object({ reason: text, count: z.number().int().positive() }))
        .max(5)
        .optional(),
    recording: z.boolean(),
    incidents: z.array(z.object({ id: text, at: z.number().nonnegative().max(8.64e12), kind: text })).max(128),
    recent_sessions: z.array(text).max(128).optional(),
    replay: z.object({ recorded: text, computed: text, match: z.boolean() }).optional(),
});
export type Inspection = z.infer<typeof diagnostics>;
export type Incident = Inspection['incidents'][number];

export async function read_inspection(
    origin: string,
    target: { session: string } | { incident: string },
    signal: AbortSignal,
    request = local_fetch
): Promise<Inspection> {
    const url = new URL('/diagnostics', origin);
    url.search = new URLSearchParams(target).toString();
    const response = await request(url, {
        cache: 'no-store',
        signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
    }).catch(() => {
        throw new Error('Could not reach the bridge. Try refreshing.');
    });
    const body: unknown = await response.json().catch(() => null);
    if (!response.ok) {
        const error = z.object({ error: text }).safeParse(body);
        throw new Error(error.success ? error.data.error : `Inspection unavailable (${response.status}).`);
    }
    const result = diagnostics.safeParse(body);
    if (!result.success || ('incident' in target ? !result.data.replay : result.data.replay || result.data.session !== target.session)) {
        throw new Error('The bridge returned an unexpected inspection. Try refreshing.');
    }
    return result.data;
}
