import type { z } from 'zod';
import type { FetchImpl } from './worktree-client.ts';

/** Both launch controls read with GET and save the action's JSON verbatim with POST. */
export async function launch_settings_request<T>(
    fetch_impl: FetchImpl,
    url: string,
    value: string | undefined,
    schema: z.ZodType<T>,
    messages: { restart: string; failed: string; invalid: string }
): Promise<T> {
    const response = await fetch_impl(url, {
        ...(value === undefined ? {} : { method: 'POST', body: value, headers: { 'Content-Type': 'application/json' } }),
        signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) {
        if (response.status === 404) throw new Error(messages.restart);
        const body: unknown = await response.json().catch(() => null);
        const error = body && typeof body === 'object' && 'error' in body ? body.error : null;
        throw new Error(typeof error === 'string' ? error : messages.failed);
    }
    const parsed = schema.safeParse(await response.json());
    if (!parsed.success) throw new Error(messages.invalid);
    return parsed.data;
}
