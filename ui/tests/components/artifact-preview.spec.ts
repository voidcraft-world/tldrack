import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import ArtifactPreview from '../../src/agent-rack/ArtifactPreview.vue';
import { REVIEW_DRAFTS_KEY } from '../../src/agent-rack/artifact-review.ts';

const [ONE, TWO, THREE] = ['b', 'c', 'd'].map((char) => char.repeat(64));
const file = { id: 'a'.repeat(24), revision: ONE, name: 'demo.html', path: 'demo.html', bytes: 8 };
const props = { file, shelf_key: '1-2', bridge_origin: location.origin };
let answer: () => Response;
let posts: { route: string; body: Record<string, unknown> }[];
let view: VueWrapper;

beforeEach(() => {
    localStorage.clear();
    posts = [];
    answer = () => Response.json({ delivered: true, queued: false });
    vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
        const route = new URL(url).pathname.split('/').pop() ?? '';
        posts.push({ route, body: JSON.parse(String(init.body)) });
        return route === 'comment' ? answer() : Response.json({});
    }));
});
afterEach(() => {
    view.unmount();
    vi.unstubAllGlobals();
});

function open(extra: Record<string, unknown> = {}): VueWrapper {
    view = mount(ArtifactPreview, { props: { ...props, file: { ...file, ...extra } }, attachTo: document.body });
    return view;
}
const frame = () => view.get('iframe').element as HTMLIFrameElement;
async function from_frame(data: unknown, source: unknown = frame().contentWindow): Promise<void> {
    window.dispatchEvent(new MessageEvent('message', { data, source: source as Window }));
    await flushPromises();
}
const ready = (revision = ONE, pointing = false) =>
    from_frame({ type: 'artifact-viewer', revision, view: 'now', can_point: true, pointing });
const pick = (quote: string) => from_frame({ type: 'artifact-pick', place: { kind: 'element', quote, path: 'p' } });
const button = (text: string) => view.findAll('button').find((item) => item.text().includes(text));
const comments = () => posts.filter(({ route }) => route === 'comment');

async function point_and_write(quote: string, note: string): Promise<void> {
    if (button('POINT')?.attributes('aria-pressed') !== 'true') await button('POINT')?.trigger('click');
    await pick(quote);
    await view.findAll('textarea').at(-1)?.setValue(note);
}

test('an older viewer that never answers previews without comments', () => {
    open();
    expect(button('POINT')).toBeUndefined();
    expect(button('COMMENT')).toBeUndefined();
});

test('only this preview\'s own frame can pick, and only while pointing', async () => {
    open();
    await ready();
    await pick('too early');
    expect(view.findAll('li')).toHaveLength(0);
    await button('POINT')?.trigger('click');
    await from_frame({ type: 'artifact-pick', place: { kind: 'page' } }, window);
    expect(view.findAll('li')).toHaveLength(0);
    await pick('here');
    expect(view.findAll('li')).toHaveLength(1);
    expect(document.activeElement).toBe(view.get('textarea').element);
    await pick('here');
    expect(view.findAll('li')).toHaveLength(1);
    expect(comments()).toHaveLength(0);
});

test('several notes go in one send, with the version they are about', async () => {
    open();
    await ready();
    await point_and_write('Title', 'Shorter');
    await point_and_write('Cost', 'Add tax');
    await pick('left empty');
    await button('SEND 2')?.trigger('click');
    await flushPromises();
    expect(comments()).toEqual([{ route: 'comment', body: { key: '1-2', id: file.id, revision: ONE, notes: [
        { note: 'Shorter', place: { kind: 'element', quote: 'Title', path: 'p' }, older: false },
        { note: 'Add tax', place: { kind: 'element', quote: 'Cost', path: 'p' }, older: false },
    ] } }]);
    expect(view.findAll('li')).toHaveLength(0);
    expect(view.get('[role=status]').text()).toBe('2 comments sent to the agent.');
    expect(localStorage.getItem(REVIEW_DRAFTS_KEY)).toBeNull();
});

test('a refused send keeps every word, also through a reopen', async () => {
    answer = () => Response.json({ error: 'the session that made this file is gone' }, { status: 410 });
    open();
    await ready();
    await point_and_write('Title', 'Shorter');
    await button('SEND 1')?.trigger('click');
    await flushPromises();
    expect(view.get('[role=alert]').text()).toContain('the session that made this file is gone');
    view.unmount();
    open({ revision: TWO, seen: ONE });
    await ready(TWO);
    expect(view.get('textarea').element.value).toBe('Shorter');
    expect(view.get('li').text()).toContain('Written on an older version');
});

test('the page holds still under a note, then compares the next version with the commented one', async () => {
    open({ seen: THREE });
    await ready();
    expect(frame().src).toContain(`base=${THREE}`);
    await point_and_write('Title', 'Shorter');
    await view.setProps({ file: { ...file, revision: TWO } });
    expect(frame().src).toContain(`revision=${ONE}`);
    expect(button('NEW VERSION')).toBeDefined();
    await button('SEND 1')?.trigger('click');
    await flushPromises();
    expect(frame().src).toContain(`revision=${TWO}`);
    expect(frame().src).toContain(`base=${ONE}`);
    await ready(TWO);
    expect(posts.at(-1)).toEqual({ route: 'seen', body: { key: '1-2', id: file.id, revision: TWO, base: ONE } });
    expect(view.emitted('shown')).toHaveLength(2);
});

test('a queued review says why it waits, then that it went', async () => {
    answer = () => Response.json({ delivered: false, queued: true, reason: 'agent is working' }, { status: 202 });
    open({ comments: { state: 'sent', count: 9, at: 1 } });
    await ready();
    expect(view.find('[role=status]').exists()).toBe(false);
    await point_and_write('Title', 'Shorter');
    await button('SEND 1')?.trigger('click');
    await flushPromises();
    await view.setProps({ file: { ...file, comments: { state: 'sent', count: 9, at: 1 } } });
    expect(view.get('[role=status]').text()).toContain('1 comment waiting: agent is working');
    await view.setProps({ file: { ...file, comments: { state: 'sent', count: 1, at: 2 } } });
    expect(view.get('[role=status]').text()).toBe('1 comment sent to the agent.');
});

test('POINT survives a page load, and Escape leaves it before it closes the preview', async () => {
    open();
    await ready();
    await button('POINT')?.trigger('click');
    const escape = new Event('cancel', { cancelable: true });
    (view.vm as unknown as { on_escape: (event: Event) => void }).on_escape(escape);
    await flushPromises();
    expect(escape.defaultPrevented).toBe(true);
    expect(button('POINT')?.attributes('aria-pressed')).toBe('false');
    await button('POINT')?.trigger('click');
    await ready(ONE, false);
    expect(button('POINT')?.attributes('aria-pressed')).toBe('false');
});
