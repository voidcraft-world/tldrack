/**
 * MESSAGES over a scripted bridge: what each row says of the exchange that the bridge's own test replays, and what the tab says
 * when there is nothing, when the switch is off and when no answer comes. When it asks: `section-tab.spec.ts`.
 */
import { readFileSync } from 'node:fs';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { TELL_TEXT_SHOWN_MAX, TELLS_SHOWN_MAX, type SessionTell, type SessionTellsReply } from '@tldrack/schemas/session-tells.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import MessagesTab from '../../src/findings-page/MessagesTab.vue';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));

const { steps } = JSON.parse(readFileSync('../schemas/tests/fixtures/session-tells-exchange.json', 'utf8')) as {
    steps: { get?: true; status: number; reply: SessionTellsReply }[];
};
const [LOG, OFF, TAKEN_BACK] = steps.filter((step) => step.get && step.status === 200).map(({ reply }) => reply) as [SessionTellsReply, SessionTellsReply, SessionTellsReply];
const SENT_AT = LOG.tells[0]!.at;
const tell = (more: Partial<SessionTell> = {}): SessionTell => ({ ...LOG.tells.at(-1)!, ...more });

let answer: () => Response;
let page: VueWrapper;
const says = (reply: SessionTellsReply) => (answer = () => Response.json(reply));
const fails = (status: number) => (answer = () => Response.json({}, { status }));
beforeEach(() => {
    vi.useFakeTimers({ now: (SENT_AT + 180) * 1000 });
    vi.mocked(local_fetch).mockImplementation(async () => answer());
});
afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
});
async function open(): Promise<void> {
    page = mount(MessagesTab, { attachTo: document.body });
    await flushPromises();
}
async function next_read(): Promise<void> {
    await vi.advanceTimersByTimeAsync(5_000);
    await flushPromises();
}
const row = (id: string) => page.get(`[data-tell="${id}"]`);
const words = (selector: string) => page.get(selector).text().replace(/\s+/g, ' ');

test('each message says what became of it, who told whom, when, and why it has not arrived', async () => {
    const dropped = TAKEN_BACK.tells.find(({ state }) => state === 'dropped')!;
    says({ ...LOG, tells: [...LOG.tells, tell({ ...dropped, id: 'M-99' })] });
    await open();
    const said = page.findAll('[data-tell]').map((one) => [
        one.attributes('data-tell'), one.get('.message__state').text().match(/^[A-Z][a-z]+/)![0], one.find('.message__reason').exists() ? one.get('.message__reason').text() : null,
    ]);
    const WORDS = { queued: 'Waiting', delivered: 'Delivered', dropped: 'Dropped', refused: 'Refused' };
    expect(said).toEqual([...LOG.tells.map(({ id, state, reason }) => [id, WORDS[state], reason]), ['M-99', 'Dropped', dropped.reason]]);
    expect(new Set(said.map(([, word]) => word))).toEqual(new Set(Object.values(WORDS)));
    expect(row('M-1').get('.message__ends').text()).toBe('rs-dev-a →to rs-dev-b'); // the arrow is drawn, and `to` is read out
    expect(row('M-1').get('.message__text').text()).toBe('The dev server moved to port 5180.');
    expect(row('M-1').get('time').text()).toBe('3m');
    expect(row('M-1').get('time').attributes('datetime')).toBe(new Date(SENT_AT * 1000).toISOString());
    // A sign is never the only word for anything.
    expect(page.findAll('.message__state svg').every((icon) => icon.attributes('aria-hidden') === 'true')).toBe(true);
    await vi.advanceTimersByTimeAsync(60_000);
    await flushPromises();
    expect(row('M-1').get('time').text()).toBe('4m'); // the same answer, a minute later
});

test('a refusal that came again is one row with its count, which is read out too', async () => {
    says({ enabled: true, tells: [tell({ id: 'M-7', state: 'refused', reason: 'why', times: 3 }), tell()] });
    await open();
    expect(row('M-7').get('.message__times [aria-hidden]').text()).toBe('×3');
    expect(row('M-7').get('.message__times .message__unseen').text()).toBe('3 times');
    expect(row('M-1').find('.message__times').exists()).toBe(false);
});

test('an end is shown as the rack calls it, with its tmux name to copy from the title', async () => {
    says({ enabled: true, tells: [tell({ from: 'rs-dev-a', from_name: 'port map', to: 'rs-dev-b' })] });
    await open();
    const [from, to] = row('M-1').findAll('.message__ends b');
    expect([from.text(), from.attributes('title')]).toEqual(['port map', 'rs-dev-a']);
    expect([to.text(), to.attributes('title')]).toEqual(['rs-dev-b', 'rs-dev-b']);
});

test('a long message opens where it is, stays open through the next reads, and says where it was cut', async () => {
    const long = vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(function (this: HTMLElement) {
        return this.textContent!.includes('Step 1') ? 400 : 20;
    });
    vi.spyOn(window, 'getComputedStyle').mockReturnValue({ fontSize: '15px' } as CSSStyleDeclaration);
    says({ enabled: true, tells: [tell({ id: 'M-8', text: 'Step 1\n'.padEnd(TELL_TEXT_SHOWN_MAX, 'x'), truncated: true }), tell()] });
    await open();
    expect(long).toHaveBeenCalled();
    expect(row('M-1').find('button').exists()).toBe(false); // it is whole
    const more = row('M-8').get('button');
    expect([more.attributes('aria-expanded'), more.attributes('aria-label')]).toEqual(['false', 'Whole message from rs-dev-a to rs-dev-b']);
    expect(row('M-8').find('.message__text--cut').exists()).toBe(true);
    expect(row('M-8').find('.message__cut').exists()).toBe(false);
    await more.trigger('click');
    says({ enabled: true, tells: [tell({ id: 'M-9' }), ...LOG.tells.slice(0, 1), tell({ id: 'M-8', text: 'Step 1\n'.padEnd(TELL_TEXT_SHOWN_MAX, 'x'), truncated: true })] });
    await next_read();
    expect(page.findAll('[data-tell]')).toHaveLength(3);
    expect(row('M-8').get('button').attributes('aria-expanded')).toBe('true');
    expect(row('M-8').find('.message__text--cut').exists()).toBe(false);
    expect(row('M-8').get('.message__cut').text()).toMatch(/^Only the first 4.?000 characters\.$/);
    await row('M-8').get('button').trigger('click');
    expect(row('M-8').find('.message__text--cut').exists()).toBe(true);
});

test('what a session wrote is text, never markup', async () => {
    const wrote = '<img src=x onerror=alert(1)> <a href="javascript:alert(1)">press</a>';
    says({ enabled: true, tells: [tell({ text: wrote, from: '<b>one</b>', state: 'dropped', reason: '<i>why</i>' })] });
    await open();
    expect(page.get('.message__text').text()).toBe(wrote);
    expect(page.get('.message__ends b').text()).toBe('<b>one</b>');
    expect(page.get('.message__reason').text()).toBe('<i>why</i>');
    expect(page.findAll('img, a, i')).toHaveLength(0);
});

test('nothing sent, and a full page, each say so', async () => {
    says({ enabled: true, tells: [] });
    await open();
    expect(words('[role=status]')).toBe('No messages yet.');
    says({ enabled: true, tells: Array.from({ length: TELLS_SHOWN_MAX }, (_, i) => tell({ id: `M-${i + 1}` })) });
    await next_read();
    expect(page.find('[role=status]').exists()).toBe(false);
    expect(words('.messages__line')).toBe('The newest 100.');
});

test('switched off, it tells the page once, and is back when the bridge says so', async () => {
    says(OFF);
    await open();
    await next_read();
    expect(page.emitted('gone')).toHaveLength(1);
    expect(words('[role=status]')).toBe('Session messages is off.');
    says(LOG);
    await next_read();
    expect(page.findAll('[data-tell]')).toHaveLength(LOG.tells.length);
});

test('no answer is said at once, and with a list on screen after the second', async () => {
    let arrive!: (answer: Response) => void;
    vi.mocked(local_fetch).mockImplementationOnce(() => new Promise((answered) => (arrive = answered)));
    await open();
    expect(words('[role=status]')).toBe('reading…');
    arrive(Response.json({}, { status: 500 }));
    await flushPromises();
    expect(words('[role=alert]')).toBe('The messages cannot be read. Trying again.');
    says(LOG);
    await next_read();
    expect(page.find('[role=alert]').exists()).toBe(false);
    fails(503);
    await next_read();
    expect(page.find('[role=alert]').exists()).toBe(false); // a bridge that restarts misses one
    await next_read();
    expect(page.find('[role=alert]').exists()).toBe(true);
    expect(page.findAll('[data-tell]')).toHaveLength(LOG.tells.length);
    answer = () => Response.json({ enabled: true, tells: [{ id: 'M-1' }] }); // not what the schema says: no answer either
    await next_read();
    expect(page.find('[role=alert]').exists()).toBe(true);
    fails(404);
    await next_read();
    expect(words('[role=status]')).toBe('This bridge is older and has no messages.');
    expect(page.find('[data-tell]').exists()).toBe(false);
});
