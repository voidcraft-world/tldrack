import { flushPromises, mount } from '@vue/test-utils';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import CodeMapPage from '../../src/code-map/CodeMapPage.vue';
import CodeTreemap from '../../src/code-map/CodeTreemap.vue';
import { build_tree } from '../../src/code-map/code-map-model.ts';
import { bridge_read, type BridgeResult } from '../../src/settings/bridge-call.ts';

vi.mock('../../src/settings/bridge-call.ts', async (original) => ({
    ...(await original<typeof import('../../src/settings/bridge-call.ts')>()),
    bridge_read: vi.fn(),
}));

const fixture = JSON.parse(readFileSync(resolve(__dirname, '../../../schemas/tests/fixtures/code-map.json'), 'utf8'));
const two = { repos: [...fixture.repos.repos, { id: 'ffff', name: 'orchard' }] };
const ok = (data: unknown) => ({ ok: true, data }) as BridgeResult<unknown>;
const fail = (kind: 'missing' | 'refused', error = '') => ({ ok: false, kind, status: 0, error, body: null }) as BridgeResult<unknown>;
const asked = (): string[] => vi.mocked(bridge_read).mock.calls.map(([path]) => path.replace('/plugin/code-map/', ''));

let answers: Record<string, () => BridgeResult<unknown>>;
let resized: (w: number, h: number) => void;
const pen = { measureText: () => ({ width: 7 }), fillText: vi.fn(), fillRect: vi.fn(), strokeRect: vi.fn(), setTransform: vi.fn() };

beforeEach(() => {
    window.history.replaceState(null, '', '#');
    answers = { repos: () => ok(two), state: () => ok(fixture.state), file: () => ok(fixture.file) };
    vi.mocked(bridge_read).mockImplementation(async (path: string) => answers[/code-map\/(\w+)/.exec(path)![1]]());
    vi.stubGlobal(
        'ResizeObserver',
        class {
            constructor(heard: (entries: unknown[]) => void) {
                resized = (width, height) => heard([{ contentRect: { width, height } }]);
            }
            observe() {}
            disconnect() {}
        }
    );
    vi.stubGlobal('requestAnimationFrame', (run: () => void) => (run(), 1));
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(pen as never);
});
afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.resetAllMocks();
    document.body.innerHTML = '';
});

async function open() {
    const page = mount(CodeMapPage, { attachTo: document.body });
    await flushPromises();
    const press = async (name: string) => {
        await page
            .findAll('button')
            .find((button) => button.text().startsWith(name))!
            .trigger('click');
        await flushPromises();
    };
    return {
        page,
        press,
        total: () => page.get('.cm-sum strong').text(),
        rows: () => page.findAll('.cm-rows li span').map((row) => row.text()),
    };
}

test('it opens the first repository on its code alone', async () => {
    const { page, press, total, rows } = await open();
    expect(asked()).toEqual(['repos', 'state?repo=0123456789ab']);
    expect(total()).toBe('450 lines');
    expect(page.get('.cm-sum').text()).toContain('1 changed');
    expect(rows()).toEqual(['src/']);
    await press('Docs');
    expect(total()).toBe('530 lines');
    await press('Docs');
    await press('Code');
    expect(page.text()).toContain('Nothing here to count');
    page.unmount();
});

test('a directory fills the page, Back leaves it, and its path line goes up', async () => {
    const { page, press, total, rows } = await open();
    await press('src/');
    await press('beds/');
    expect(total()).toBe('400 lines');
    expect(rows()).toEqual(['rose.ts', 'fern.py']);
    expect(window.location.hash).toContain('dir=src%2Fbeds');
    await press('garden');
    expect(total()).toBe('450 lines');
    window.history.replaceState(null, '', '#repo=0123456789ab&dir=src/beds');
    window.dispatchEvent(new PopStateEvent('popstate'));
    await flushPromises();
    expect(total()).toBe('400 lines');
    page.unmount();
});

test('a language or a search narrows the count and lists the files that match', async () => {
    const { page, press, total, rows } = await open();
    await press('Python');
    expect(total()).toBe('100 lines');
    expect(rows()).toEqual(['src/beds/fern.py']);
    await press('Python');
    await page.get('input').setValue('main');
    expect(rows()).toEqual(['src/main.ts']);
    expect(page.get('.cm-sum').text()).toContain('1 file ');
    expect(page.get('.cm-sum').text()).not.toContain('changed');
    await page.get('input').setValue('nothing like it');
    expect(page.text()).toContain('No file matches');
    page.unmount();
});

test('a file opens over the drawing, reads on, and Escape closes it', async () => {
    answers.file = () => ok({ ...fixture.file, total_lines: 5 });
    const { page, press } = await open();
    await press('src/');
    await press('main.ts');
    expect(page.get('[role=dialog]').text()).toContain('import { rose }');
    answers.file = () => ok({ ...fixture.file, from: 3, lines: ['a', 'b'], total_lines: 5 });
    await press('NEXT 2 LINES');
    expect(asked().at(-1)).toContain('from=3');
    expect(page.findAll('.cm-text li').length).toBe(5);
    await page.get('[role=dialog]').trigger('keydown', { key: 'Escape' });
    expect(page.find('[role=dialog]').exists()).toBe(false);
    expect(page.get('.cm-sum nav').text()).toContain('src');
    answers.file = () => fail('refused', 'not a tracked file');
    await press('main.ts');
    expect(page.get('[role=alert]').text()).toBe('not a tracked file');
    page.unmount();
});

test('another repository is read when it is picked, and REFRESH scans again', async () => {
    const { page, press } = await open();
    await page.get('select').setValue('ffff');
    await flushPromises();
    expect(asked().at(-1)).toBe('state?repo=ffff');
    await press('REFRESH');
    expect(asked().at(-1)).toBe('state?repo=ffff&refresh=1');
    page.unmount();
});

test('it says what is missing, and where to fix it', async () => {
    answers.repos = () => fail('missing');
    const off = await open();
    expect(off.page.get('[role=alert] a').attributes('href')).toContain('settings.html#plugins');
    off.page.unmount();
    answers.repos = () => ok({ repos: [] });
    const none = await open();
    expect(none.page.get('.fui-callout a').attributes('href')).toContain('settings.html#directories');
    none.page.unmount();
    answers = { ...answers, repos: () => ok(two), state: () => fail('refused', 'git could not list this repository’s files') };
    const broken = await open();
    expect(broken.page.get('[role=alert]').text()).toContain('git could not list');
    broken.page.unmount();
});

test('the drawing names what is under the pointer and opens it', async () => {
    const dir = build_tree(fixture.state.files, new Set(['source' as const]));
    const map = mount(CodeTreemap, { props: { dir, lit: (leaf) => leaf.name !== 'fern.py' } });
    resized(800, 600);
    await flushPromises();
    expect(pen.fillText.mock.calls.map(([text]) => text)).toEqual(expect.arrayContaining(['src/', 'beds/', 'rose.ts']));
    expect(pen.strokeRect).toHaveBeenCalledTimes(1); // the one file that changed
    const at = (type: string, x: number, y: number) => {
        const event = new MouseEvent(type);
        Object.defineProperties(event, { offsetX: { value: x }, offsetY: { value: y } });
        map.get('canvas').element.dispatchEvent(event);
    };
    at('mousemove', 5, 5);
    await flushPromises();
    expect(map.get('.cm-tip').text()).toContain('450 lines in 3 files');
    at('mousemove', 300, 300);
    await flushPromises();
    expect(map.get('.cm-tip').text()).toContain('src/beds/rose.ts');
    at('click', 300, 300);
    expect(map.emitted('open')![0][0]).toMatchObject({ kind: 'file', path: 'src/beds/rose.ts' });
    await map.get('canvas').trigger('mouseleave');
    expect(map.find('.cm-tip').exists()).toBe(false);
    map.unmount();
});

test('searches the saved checkout on submit and jumps directly to a definition beyond the first window', async () => {
    const { page } = await open();
    answers.search = () =>
        ok({ repo: fixture.state.repo, cut: true, rows: [{ path: 'src/main.ts', line: 3010, text: 'function rose()' }] });
    const form = page.get('.cm-lookup');
    await form.get('input[type="search"]').setValue('rose');
    await form.get('input[type="checkbox"]').setValue(true);
    expect(asked()).toHaveLength(2);
    await form.trigger('submit');
    await flushPromises();
    expect(asked().at(-1)).toContain('q=rose&mode=definition');
    expect(form.text()).toContain('partial results');
    answers.file = () => ok({ ...fixture.file, from: 3002, lines: [...Array(7).fill(''), 'function rose()'], total_lines: 3010 });
    await form.get('li button').trigger('click');
    await flushPromises();
    expect(asked().at(-1)).toContain('from=3002');
    expect(page.get('mark').text()).toBe('function rose()');
    answers.file = () => ok({ ...fixture.file, from: 2002, lines: Array(1000).fill(''), total_lines: 3010 });
    await page.get('.cm-text button').trigger('click');
    await flushPromises();
    expect(asked().at(-1)).toContain('from=2002');
    expect(page.get('mark').text()).toBe('function rose()');
    await form.get('input[type="search"]').setValue('other');
    expect(form.find('li').exists()).toBe(false);
    page.unmount();
});

test('a search hit never highlights a different file or a line that has disappeared', async () => {
    const { page, press } = await open();
    const form = page.get('.cm-lookup');
    const rows = [{ path: 'src/main.ts', line: 7, text: 'rose()' }];
    await form.get('input[type="search"]').setValue('rose');
    answers.search = () => ok({ repo: 'ffff', cut: false, rows });
    await press('FIND');
    expect(form.get('[role=alert]').text()).toContain('repository changed');
    expect(form.find('li').exists()).toBe(false);
    answers.search = () => ok({ repo: fixture.state.repo, cut: false, rows });
    await press('FIND');
    answers.file = () => ok({ ...fixture.file, path: 'src/beds/rose.ts' });
    await press('src/main.ts:7');
    expect(page.get('[role=dialog] [role=alert]').text()).toContain('file changed');
    expect(page.find('.cm-text li').exists()).toBe(false);
    await press('CLOSE');
    answers.file = () => ok(fixture.file);
    await press('src/main.ts:7');
    expect(page.get('[role=dialog] [role=alert]').text()).toContain('line is no longer available');
    expect(page.find('mark').exists()).toBe(false);
    page.unmount();
});

test('semantic search sends an explicit mode and distinguishes local ranking from fallback', async () => {
    const { page, press } = await open();
    const form = page.get('.cm-lookup');
    await form.get('input[type="search"]').setValue('flower');
    const [definition, semantic] = form.findAll('input[type="checkbox"]');
    await semantic!.setValue(true);
    expect(definition!.attributes('disabled')).toBeDefined();
    answers.search = () => ok({ repo: fixture.state.repo, cut: false, rows: [], embedded: 12 });
    await press('FIND');
    expect(asked().at(-1)).toContain('mode=semantic');
    expect(form.text()).toContain('MiniLM compared 12 passages locally');
    answers.search = () => ok({ repo: fixture.state.repo, cut: false, rows: [], embedded: 0 });
    await press('FIND');
    expect(form.text()).toContain('keyword results');
    page.unmount();
});
