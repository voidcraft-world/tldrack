import { z } from 'zod';

const ids = z.array(z.string().regex(/^[a-z0-9][a-z0-9-]{0,31}$/)).max(256);
export const profile_availability_schema = z.object({
    paused: ids,
    order: ids.refine((list) => new Set(list).size === list.length).optional(),
    error: z.string().nullable(),
});
type ProfileAvailability = z.infer<typeof profile_availability_schema>;
import { launch_settings_request } from './launch-settings-request.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import type { RackPayload, RackTransport } from './rack-transport.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

export interface ProfileAvailabilityView {
    state: ProfileAvailability | null;
    saving: boolean;
    error: string | null;
    saved: boolean;
}

export function with_profile_availability(
    base: RackTransport,
    base_url: BaseUrl,
    fetch_impl: FetchImpl = (...args) => local_fetch(...args)
): RackTransport {
    const listeners = new Set<(payload: RackPayload) => void>();
    let last: RackPayload | null = null;
    let view: ProfileAvailabilityView = { state: null, saving: false, error: null, saved: false };
    let reading = false;
    let checked = -Infinity;
    let generation = 0;
    let unsubscribe: (() => void) | null = null;

    function emit(): void {
        if (!last) return;
        for (const listener of listeners) listener({ ...last, profile_availability: view });
    }

    async function request(value?: string): Promise<void> {
        const saving = value !== undefined;
        if (saving && view.saving) return;
        if (!saving && (reading || view.saving || Date.now() - checked < 5000)) return;
        const version = ++generation;
        if (saving) view = { ...view, saving: true, error: null, saved: false };
        else reading = true;
        checked = Date.now();
        emit();
        try {
            const data = await launch_settings_request(fetch_impl, base_url('/profile-availability'), value, profile_availability_schema, {
                restart: 'Restart the bridge to pause launch profiles',
                failed: 'Could not load launch profiles',
                invalid: 'The bridge returned invalid profile availability',
            });
            if (version === generation) view = { state: data, saving: false, error: null, saved: saving || view.saved };
        } catch (error) {
            if (version === generation)
                view = {
                    ...view,
                    saving: false,
                    saved: false,
                    error: error instanceof Error ? error.message.slice(0, 240) : 'Launch profiles are unavailable',
                };
        } finally {
            if (!saving) reading = false;
            emit();
        }
    }

    return {
        send(action, session, value) {
            if (action === 'profile_pause' || action === 'profile_move') {
                if (value !== undefined) void request(value);
            } else base.send(action, session, value);
        },
        subscribe(listener) {
            listeners.add(listener);
            if (!unsubscribe)
                unsubscribe = base.subscribe((payload) => {
                    last = payload;
                    emit();
                    if (payload.reachable) void request();
                });
            else if (last) listener({ ...last, profile_availability: view });
            return () => {
                listeners.delete(listener);
                if (!listeners.size) {
                    unsubscribe?.();
                    unsubscribe = null;
                    generation += 1;
                }
            };
        },
    };
}
