/** LESSONS on the findings page over `lessons-bridge.ts`, as a spec drives it. A spec mocks `local_fetch` itself, because that is hoisted. */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { vi } from 'vitest';

import { LESSONS_OPEN_POLL_MS } from '../../src/agent-rack/lessons-client.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import FindingsPage from '../../src/findings-page/FindingsPage.vue';
import { lessons_bridge, lineage_of, status, type LessonsBridge } from '../lessons-bridge.ts';

/** Read before the first test: on a busy machine the section's own chunk can outlast the wait for it. */
export async function load_section(): Promise<void> {
    await import('../../src/findings-page/SectionTab.vue');
    await import('../../src/findings-page/LessonsTab.vue');
}

export async function settle(): Promise<void> {
    for (let i = 0; i < 8; i++) await flushPromises();
}

export function lessons_page() {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    const bridge: LessonsBridge = lessons_bridge();
    const state = {
        /** Shared memory is on, and with it the fix jobs. */
        shared: true,
        /** Whose job's session is a live row of the rack. */
        rack_job: 1,
        asked: [] as string[],
    };
    const own: LessonsBridge['routes'] = {
        '/features': () => ({ features: [{ key: 'shared_memory', on: state.shared }, { key: 'lead_lessons', on: true }] }),
        '/snapshot': () => ({
            sessions: [{ session: 's1', auto_name: 'Make a hook', state: 'idle', lineage: { id: lineage_of(state.rack_job), created_at: 1 } }],
        }),
    };
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const url = new URL(String(input));
        state.asked.push(url.pathname);
        const answer = (bridge.routes[url.pathname] ?? own[url.pathname])?.(url.searchParams, init) ?? status(404);
        return answer instanceof Response ? answer : Response.json(answer);
    });
    let view: VueWrapper | null = null;
    const page = (): VueWrapper => view!;
    const section = () => page().get('.lessons');
    const card = () => page().get('.card');
    const button = (name: string, within: Pick<VueWrapper, 'findAll'> = page()) => {
        const found = within.findAll('button').find((one) => one.attributes('data-act') === name || one.text() === name);
        if (!found) throw new Error(`no button ${name} among ${page().findAll('.lessons button').map((one) => one.text()).join(' | ')}`);
        return found;
    };
    return {
        bridge,
        state,
        page,
        section,
        card,
        button,
        async open(hash = '#lessons'): Promise<void> {
            window.history.replaceState(null, '', `/findings.html${hash}`);
            view = mount(FindingsPage, { attachTo: document.body });
            await vi.waitFor(() => page().get('.lessons .lessons__rest'), { timeout: 2_000, interval: 10 });
            await settle();
        },
        async poll(ms = LESSONS_OPEN_POLL_MS): Promise<void> {
            await vi.advanceTimersByTimeAsync(ms);
            await settle();
        },
        async press(name: string): Promise<void> {
            await button(name).trigger('click');
            await settle();
        },
        async twice(name: string): Promise<void> {
            for (let i = 0; i < 2; i++) {
                await button(name).trigger('click');
                await settle();
            }
        },
        /** A key where the focus is. */
        async key(key: string, more: KeyboardEventInit = {}): Promise<void> {
            (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...more }));
            await settle();
        },
        async write(field: string, text: string): Promise<void> {
            await page().get(`[data-field="${field}"]`).setValue(text);
        },
        async open_fold(name: string): Promise<void> {
            const fold = page().get(`[data-fold="${name}"]`);
            (fold.element as HTMLDetailsElement).open = true;
            await fold.trigger('toggle');
            await settle();
        },
        acts: () => page().findAll('.card__foot .card__press[data-act]').map((one) => one.attributes('data-act')),
        /** The state and the lesson, or the title, of the open card. */
        shown: () => [card().attributes('data-stage'), card().get('#lesson-card-title').text()],
        at: () => page().get('.queue__at').text(),
        squares: () => page().findAll('[data-square]').map((one) => one.attributes('data-square')),
        told: () => page().get('.lessons__told [role=status]').text(),
        text: () => section().text(),
        close(): void {
            view?.unmount();
            vi.useRealTimers();
            vi.clearAllMocks();
        },
    };
}
export type Page = ReturnType<typeof lessons_page>;
export const focused = (): HTMLElement => document.activeElement as HTMLElement;
