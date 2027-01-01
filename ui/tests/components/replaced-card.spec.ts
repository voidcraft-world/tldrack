/** Every card that the rack draws by itself, under one contract (`use-settled.ts`): what it shows can be replaced while a finger is on
 *  its way, and that press never reaches the new one. A new such card fails the first test until it stands in `CARDS`. */
import { readdirSync, readFileSync } from 'node:fs';
import { mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import LeadDecisionsCard from '../../src/agent-rack/LeadDecisionsCard.vue';
import PlanCard from '../../src/agent-rack/PlanCard.vue';
import SettingsRequestCard from '../../src/agent-rack/SettingsRequestCard.vue';

beforeEach(() => {
    vi.useFakeTimers();
    HTMLDialogElement.prototype.close = vi.fn();
});
afterEach(() => void vi.useRealTimers());

const plan = (key: string) => ({
    kind: 'unread', title: key, done: 1, owed: 4, run: null, reviewed: null, completed_at: null, offers_completed: true, failed: false,
    plan: { key, path: `/work/${key}.html`, synced_at: 1, has_page: false },
});
const decision = (key: string) => ({
    key, source: 'lead', session: 'vc-1', run_id: 'R1', title: key, detail: '', options: ['Yes', 'No'], opened_at: 1, defer_until: null,
    deferred: false, blocking: true, assumption: null, state: 'open', steps: [],
});
const run = { id: 'R1', title: 'Run', state: 'open', lead_session: 'vc-1', lead_live: true, profile: null, plan_path: null, created_at: 1, steps: [], decisions: [] };
const asked = (id: string) => ({
    request: {
        id, session: 'vc-3', lineage: 'l', reason: id, state: 'open', created_at: 1, expires_at: 2, closed_at: null, settled: false, restart_due: false,
        lines: [{
            key: id, seen: false, asked: true, gone: false, now: false, title: id, does: '', cost: '', marks: [], applies: 'now', pending: false,
            scope: 'bridge', client: null, device: null, outcome: null, note: null,
        }],
    },
    pressing: null, problem: null,
});

type Card = { component: object; props: (name: string) => object; press: string; says: RegExp; /** Presses that only choose come first. */ first?: RegExp };
const CARDS: Record<string, Card | { none: string }> = {
    'PlanCard.vue': { component: PlanCard, props: (name) => ({ card: plan(name), origin: 'http://x.test' }), press: 'complete', says: /^MARK COMPLETE$/ },
    'LeadDecisionsCard.vue': {
        component: LeadDecisionsCard, props: (name) => ({ run, decisions: [decision(name)], frozen: false }), press: 'decide', says: /confirm/i, first: /^1$/,
    },
    'SettingsRequestCard.vue': {
        component: SettingsRequestCard, props: (name) => ({ view: { client: null, requests: [asked(name)] }, restart_href: '#' }), press: 'press',
        says: /^Turn on/,
    },
    'PlanPick.vue': { none: 'its one button opens a page' },
};

test('every card that the rack draws by itself is held to the contract', () => {
    const directory = `${process.cwd()}/src/agent-rack/`;
    const cards = readdirSync(directory).filter((file) => file.endsWith('.vue') && readFileSync(directory + file, 'utf8').includes("import './rack-card.css'"));
    expect(cards.sort()).toEqual(Object.keys(CARDS).sort());
});

for (const [name, card] of Object.entries(CARDS)) {
    if ('none' in card) continue;
    test(`${name}: a press on its way to one card does not reach the card that replaced it`, async () => {
        const view: VueWrapper = mount(card.component, { props: card.props('old') as never, attachTo: document.body });
        const button = (says: RegExp) => view.findAll('button').find((each) => says.test(each.text()));
        const press = async (): Promise<void> => {
            await button(card.says)?.trigger('click');
        };
        const choose = async (): Promise<void> => {
            vi.advanceTimersByTime(1_000);
            await view.vm.$nextTick();
            if (card.first) await button(card.first)!.trigger('click');
        };
        const sent = () => view.emitted(card.press) ?? [];
        await choose();
        await view.setProps(card.props('new') as never);
        await press();
        expect(sent()).toEqual([]);
        // It is held for a moment only, and then it names what it shows.
        await choose();
        await press();
        expect(sent()).toHaveLength(1);
        expect(JSON.stringify(sent())).toContain('new');
        view.unmount();
    });
}
