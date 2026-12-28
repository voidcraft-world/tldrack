import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import type { ReviewCard, ReviewStats } from '@tldrack/schemas/laya-review.ts';
import { relock_local_access, unlock_local_access } from '../../src/engine/terminal/local-network-gate.ts';
import LayaReviewDeck from '../../src/laya-review/LayaReviewDeck.vue';
import { NO_THREADS } from '../../src/laya-review/turn-context.ts';
import { REVIEW_PREFS_KEY } from '../../src/laya-review/review-prefs.ts';

const surface = 'agent_open_work';
const generated_at = '2026-10-01T12:00:00Z';
const ok = { v: 1, ok: true, message: 'Saved' };
const agreement = { n: 0, basis: 'sample', kappa: null, agree_rate: null };
const stats: ReviewStats = {
    surface,
    label: 'Review',
    question: 'Is the work open?',
    to_review: 2,
    backlog: 0,
    reviewed: 0,
    agree: 0,
    flip: 0,
    skip: 0,
    last_answer_at: null,
    last_answer_id: null,
    by_stratum: {},
    kappa_min_pairs: 10,
    operator_vs_sonnet: agreement,
    operator_vs_laya: agreement,
    recall_est: { value: null, n_unflagged: 0, n_flagged: 0 },
    precision: { shown: 0, dismissed: 0, window_days: 7, value: null },
    sweep_ready: { open: 0, done: 0, rows: 0, ready: false, reason: null },
};

function written(key: string, text: string): ReviewCard {
    return {
        key,
        text,
        surface,
        item_id: surface + ':' + key,
        text_chars: text.length,
        truncated: false,
        golden: { case_id: key, expected: true, why: 'Awaiting input', request: 'Choose a name' },
        reference: { by: 'golden', open: true, why: 'Awaiting input' },
        stratum: 'golden',
        held_out: true,
        sonnet: null,
        laya: null,
        decision: null,
        answers: ['agree', 'flip', 'skip'],
    };
}
const one = written('golden:naming', 'Which branch name should I use?');
const two = written('golden:region', 'Choose a region.');
const answer = { answer_id: 'a_1234567812345678', key: one.key, answer: 'agree', open: true };
const queue = { ...ok, surface, generated_at, sources: {}, surfaces: [stats], cards: [one, two] };

afterEach(() => {
    vi.unstubAllGlobals();
    relock_local_access();
    localStorage.removeItem(REVIEW_PREFS_KEY);
});

function deck(routes: Record<string, () => Response | Promise<Response>> = {}) {
    const writes: { route: string; body: unknown }[] = [];
    const reads: URL[] = [];
    vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
        const url = new URL(input);
        const route = url.pathname.split('/').at(-1) ?? '';
        if (init?.body) writes.push({ route, body: JSON.parse(String(init.body)) });
        else reads.push(url);
        if (routes[route]) return routes[route]();
        if (route === 'threads') return Response.json(NO_THREADS);
        if (route === 'queue') return Response.json(queue);
        return Response.json({ error: 'Unknown route' }, { status: 404 });
    });
    unlock_local_access();
    const view = mount(LayaReviewDeck, { props: { embedded: true } });
    const button = (label: string) => {
        const match = view.findAll('button').find((b) => b.text().includes(label));
        if (!match) throw Error('Missing button ' + label + ' in ' + view.text().slice(0, 400));
        return match;
    };
    return { view, button, writes, reads };
}

test('a grade waits for confirmation and undo restores the card ahead of its successor', async () => {
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>((done) => {
        resolve = done;
    });
    const { view, button, writes } = deck({
        answer: () => pending,
        undo: () => Response.json({ ...ok, answer, stats, card: one }),
    });
    await flushPromises();
    expect(view.text()).toContain(one.golden?.request);
    expect(view.text()).toContain(one.text);
    expect(button('UNDO').element.disabled).toBe(true);
    await button('AGREE').trigger('click');
    expect(button('SKIP').element.disabled).toBe(true);
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyA', key: 'a' }));
    expect(view.text()).toContain(one.text);
    resolve(Response.json({ ...ok, answer, stats: null, card: null }));
    await flushPromises();
    expect(view.text()).toContain(two.text);
    expect(view.text()).not.toContain(one.text);
    await button('UNDO').trigger('click');
    await flushPromises();
    expect(view.text()).toContain(one.text);
    expect(button('UNDO').element.disabled).toBe(true);
    expect(writes).toEqual([
        { route: 'answer', body: { surface, key: one.key, answer: 'agree', reference_open: true } },
        { route: 'undo', body: { surface, answer_id: answer.answer_id } },
    ]);
});

test('a changed reference requires a second press with the new reference', async () => {
    const fresh = { ...one, reference: { ...one.reference, open: false, why: 'Name supplied' } };
    const { view, button, writes } = deck({
        answer: () =>
            Response.json(
                { ...ok, ok: false, code: 'reference_changed', message: 'Review again', error: 'Review again', card: fresh },
                { status: 409 }
            ),
    });
    await flushPromises();
    await button('AGREE').trigger('click');
    await flushPromises();
    expect(view.text()).toContain('Review again');
    expect(view.text()).toContain('Name supplied');
    expect(view.text()).not.toContain(two.text);
    expect(writes).toHaveLength(1);
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyA', key: 'a' }));
    await flushPromises();
    expect(writes.map((call) => call.body)).toEqual(
        [true, false].map((reference_open) => ({ surface, key: one.key, answer: 'agree', reference_open }))
    );
});

test('refresh preserves the visible card and device preferences without painting the host page', async () => {
    let cards = [one];
    const { view, button, writes } = deck({
        queue: () => Response.json({ ...queue, cards }),
        example: () => Response.json({ ...ok, key: one.key, great_example: true }),
        answer: () => Response.json({ ...ok, answer: null, card: null, stats: null }),
    });
    await flushPromises();
    expect(view.get('.lr-question').text()).toBe(stats.question);
    await button('EXPLAIN').trigger('click');
    await button('LIGHT').trigger('click');
    expect(view.classes()).toContain('lr--light');
    expect(document.documentElement.dataset.lrTheme).toBeUndefined();
    expect(JSON.parse(localStorage.getItem(REVIEW_PREFS_KEY) ?? '{}')).toMatchObject({ theme: 'light', explain: true });
    await button('GREAT EXAMPLE').trigger('click');
    await flushPromises();
    expect(button('GREAT EXAMPLE').attributes('aria-pressed')).toBe('true');
    cards = [two];
    await view.setProps({ refresh_token: 1 });
    await flushPromises();
    expect(view.text()).toContain(one.text);
    await button('SKIP').trigger('click');
    await flushPromises();
    expect(view.text()).toContain(two.text);
    expect(button('GREAT EXAMPLE').attributes('aria-pressed')).toBe('false');
    expect(writes[0]).toEqual({ route: 'example', body: { surface, key: one.key, great_example: true } });
});
test('a refused load recovers through the visible retry button', async () => {
    let fail = true;
    const { view, button, reads } = deck({
        queue: () =>
            fail
                ? Response.json(
                      { v: 1, ok: false, error: 'Storage unavailable', message: 'Storage unavailable', code: 'params_unavailable' },
                      { status: 503 }
                  )
                : Response.json(queue),
    });
    await flushPromises();
    expect(view.text()).toContain('Storage unavailable');
    expect(view.find('[aria-label="Answer"]').exists()).toBe(false);
    fail = false;
    await button('RETRY').trigger('click');
    await flushPromises();
    expect(view.text()).toContain(one.text);
    expect(view.text()).not.toContain('Storage unavailable');
    expect(reads.filter((url) => url.pathname.endsWith('/queue'))).toHaveLength(2);
});

function message(seq: number, role: string, text: string) {
    return { seq, role, text, ts: null };
}
const key = 'c'.repeat(16);
const decision_id = '20261001T120000-aaaaaaaaaaaa';
const request = message(2, 'human', 'Check the current branch');
const session = {
    file_id: 5,
    title: 'Branch check',
    session_id: '11111111-1111-4111-8111-111111111111',
    source: 'claude',
    profile: null,
    kind: 'main',
    cwd: null,
};
const turn = {
    status: 'linked',
    thread: session.session_id,
    conversation: session.session_id,
    file_id: session.file_id,
    closing_seq: 4,
    turn_idx: 1,
    human_ordinal: 2,
    woke_by: 'human',
    request,
    ask: request,
    closing_tail: 'On main.',
    closing_chars: 27,
};
const threads = {
    ...NO_THREADS,
    keys: { [key]: turn },
    decisions: { [decision_id]: turn },
    conversations: { [session.session_id]: session.session_id },
    threads: {
        [session.session_id]: {
            ...session,
            thread: session.session_id,
            first_user: message(0, 'human', 'Open the project'),
            started_at: null,
            last_ts: null,
            branch: 'main',
            human_turns: 2,
            resumed: 0,
        },
    },
};
const read = { request: request.text, facts: 'Read one file', reply: turn.closing_tail, closing_chars: turn.closing_chars };
const live = {
    ...one,
    surface,
    key,
    item_id: surface + ':' + key,
    golden: null,
    stratum: 'sample',
    text: 'Fitted model input',
    read,
    decision: { decision_id, at: generated_at, shown: true, reaction: null },
};
const page = {
    session,
    first_user: null,
    before: 2,
    after: null,
    indexed_at: null,
    messages: [request, message(3, 'agent', 'Checking status'), message(4, 'agent', 'No local changes. On main.')],
};

test('the conversation separates the scored reply, progress and earlier history from the model input', async () => {
    let earlier = false;
    const { view, button, reads } = deck({
        queue: () => Response.json({ ...queue, cards: [live] }),
        threads: () => Response.json(threads),
        conversation: () =>
            Response.json(
                earlier
                    ? { ...page, before: null, messages: [message(0, 'human', 'Open the project'), message(1, 'agent', 'Project loaded')] }
                    : page
            ),
    });
    await flushPromises();
    const prompt = view.get('[role="button"][aria-expanded]');
    await prompt.trigger('keydown', { key: 'Enter' });
    expect(prompt.attributes('aria-expanded')).toBe('true');
    await prompt.trigger('click');
    expect(prompt.attributes('aria-expanded')).toBe('false');
    const reader = view.get('[aria-label="This turn, in order"]');
    expect(reader.text()).toContain(request.text);
    expect(reader.text()).toContain('No local changes.');
    expect(reader.text()).not.toContain('Checking status');
    await button('in this turn').trigger('click');
    expect(reader.text()).toContain('Checking status');
    earlier = true;
    await button('earlier messages').trigger('click');
    await flushPromises();
    expect(reader.findAll('article .am').map((part) => part.text())).toEqual([
        'Open the project',
        'Project loaded',
        request.text,
        'Checking status',
        'No local changes. On main.',
    ]);
    expect(reads.filter((url) => url.pathname.endsWith('/conversation')).map((url) => url.searchParams.get('before'))).toEqual(['5', '2']);
    await button('What Laya read').trigger('click');
    expect(reader.get('pre').text()).toBe(live.text);
    await button('Conversation ·').trigger('click');
    expect(view.find('[aria-label="This turn, in order"]').exists()).toBe(false);
    expect(view.text()).toContain(read.facts);
    expect(view.text()).toContain(read.reply);
    expect(view.text()).not.toContain('No local changes.');
});

const recent_row = {
    key,
    decision_id,
    at: generated_at,
    subject: 'sample',
    conversation: session.session_id,
    p: 0.91,
    threshold: 0.8,
    done_threshold: 0.3,
    mark: 'open',
    band: 'open',
    model: 'laya',
    checkpoint: null,
    text: live.text,
    text_chars: live.text.length,
    read,
    stratum: 'sample',
    reference_open: true,
    operator: null,
};

test('a single session keeps the turn counts while the conversation title is pending', async () => {
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = vi.fn();
    try {
        const { view, button } = deck({
            recent: () => Response.json({ ...queue, stats, rows: [recent_row], summary: null }),
            threads: () => Response.json(NO_THREADS),
        });
        await flushPromises();
        await button('RECENT').trigger('click');
        await flushPromises();
        const bar = () => view.get('.rl-nav__head');
        expect(bar().text()).toContain('INDEXING');
        expect(bar().find('.lth-badge').exists()).toBe(true);
        await bar().get('button.lth-rack').trigger('click');
        await flushPromises();
        expect(bar().text()).toBe('1 turn · 1 to grade');
        expect(bar().find('.lth-badge').exists()).toBe(false);
    } finally {
        HTMLElement.prototype.scrollIntoView = original;
    }
});

test('two replies to one request keep separate grades through selection, revision and undo', async () => {
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = vi.fn();
    const second = {
        ...recent_row,
        decision_id: '20261001T120001-bbbbbbbbbbbb',
        at: '2026-10-01T12:00:01Z',
        key: 'd'.repeat(16),
        text: 'Checks completed',
    };
    const other = {
        ...recent_row,
        decision_id: '20261001T110000-cccccccccccc',
        at: '2026-10-01T11:00:00Z',
        key: 'e'.repeat(16),
        conversation: '22222222-2222-4222-8222-222222222222',
    };
    const replies = [
        { ...answer, key, needs: 'running' },
        { ...answer, answer_id: 'a_2222222222222222', key: second.key, needs: 'you' },
        { ...answer, answer_id: 'a_3333333333333333', key, answer: 'flip', open: false },
    ];
    const { view, button, writes } = deck({
        recent: () => Response.json({ ...queue, stats, rows: [second, recent_row, other], summary: null }),
        threads: () =>
            Response.json({
                ...threads,
                decisions: {
                    ...threads.decisions,
                    [second.decision_id]: { ...turn, closing_seq: 6, closing_tail: second.text, turn_idx: 2 },
                },
            }),
        conversation: () => Response.json({ ...page, messages: [...page.messages, message(6, 'agent', second.text)] }),
        answer: () => Response.json({ ...ok, card: null, stats: null, answer: replies.shift() }),
        undo: () => Response.json({ ...ok, card: null, stats: null, answer: null }),
    });
    const press = async (selector: string) => {
        await view.get(selector).trigger('click');
        await flushPromises();
    };
    try {
        await flushPromises();
        await button('RECENT').trigger('click');
        await flushPromises();
        expect(view.get('.rl-target').text()).toBe('Grade turn 1');
        expect(view.get('.rl-select').text()).toContain(second.text);
        expect(view.get('.lr-turn--on').text()).toContain(request.text);
        await press('button[data-verdict="running"]');
        expect(view.get('.rl-target').text()).toBe('Grade turn 2');
        expect(view.get('.rl-shared summary').text()).toBe('Same request as turn 1');
        expect(view.get('.rl-shared .lp').text()).toContain(request.text);
        expect(view.get('.rl-select').text()).toContain('RUNNING');
        await press('button[data-verdict="you"]');
        expect(view.get('.rl-progress').text()).toBe('2 of 2 reviewed');
        expect(view.get('.rl-end').text()).toContain('NEXT TO GRADE');
        await press('.rl-end button');
        expect(view.get('.lr-turn--on').attributes('data-id')).toBe(other.decision_id);
        await press('button[aria-label="Previous conversation"]');
        await press('.rl-select');
        expect(view.get('button[data-verdict="running"]').attributes('aria-pressed')).toBe('true');
        await press('button[data-verdict="done"]');
        expect(view.get('.lr-chip').text()).toContain('DONE');
        expect(view.get('.rl-select').text()).toContain('NEEDS YOU');
        await press('button.lr-undo');
        expect(view.get('.rl-progress').text()).toBe('1 of 2 reviewed');
        expect(view.get('.rl-target').text()).toBe('Grade turn 1');
        expect(view.get('.rl-select').text()).toContain('NEEDS YOU');
        expect(writes.filter((item) => item.route === 'undo').map((item) => item.body)).toEqual([
            { surface, answer_id: answer.answer_id },
            { surface, answer_id: 'a_3333333333333333' },
        ]);
    } finally {
        HTMLElement.prototype.scrollIntoView = original;
    }
});

test('recent grades, band filters and server-side sorting stay independent of the sampled deck', async () => {
    // jsdom has no layout viewport for the conversation cursor.
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = vi.fn();
    const first_prompt = threads.threads[session.session_id].first_user.text;
    const { view, button, writes, reads } = deck({
        threads: () => Response.json(threads),
        conversation: () => Response.json(page),
        recent: () => Response.json({ ...queue, stats, rows: [recent_row], summary: null }),
        'topic-labels': () =>
            Response.json({
                session: 'sample',
                shown: 'setup',
                aliases: [],
                label: null,
                named: { session: 'sample', name: 'setup', at: 20, model: null, request: first_prompt, request_chars: first_prompt.length },
            }),
        answer: () =>
            Response.json({ ...ok, card: null, stats: null, answer: { ...answer, key, answer: 'flip', open: false, needs: 'read' } }),
    });
    try {
        await flushPromises();
        await button('RECENT').trigger('click');
        await flushPromises();
        expect(view.text()).toContain('0 / 1 reviewed');
        expect(view.text()).toContain('Branch check');
        expect(view.find('.lr-question').exists()).toBe(false);
        await button('EXPLAIN').trigger('click');
        expect(view.get('.lr-question').text()).toContain('Is this turn done');
        await button('EXPLAIN').trigger('click');
        expect(view.find('.lr-question').exists()).toBe(false);
        await view.get('button.lth-rack').trigger('click');
        await flushPromises();
        expect(view.get('.rl-nav__head .lth-title').text()).toBe('Branch check');
        expect(view.find('.rl-nav__head .lth-badge').exists()).toBe(false);
        const name = view.get('[aria-label="Session name"]');
        expect(name.text()).toContain('FITS');
        expect(name.text()).not.toContain(first_prompt);
        expect(view.get('article.rl-conv').text()).toContain(first_prompt);
        expect(name.element.closest('details')).toBeNull();
        const filter = button('Unsure');
        await filter.trigger('click');
        expect(view.text()).toContain('No turn matches the filter');
        await filter.trigger('click');
        await flushPromises();
        await button('READ').trigger('click');
        await flushPromises();
        expect(writes).toContainEqual({ route: 'answer', body: { surface, key, reference_open: true, answer: 'flip', needs: 'read' } });
        expect(view.text()).toContain('1 / 1 reviewed');
        await button('EDGE').trigger('click');
        await flushPromises();
        await button('TO GRADE').trigger('click');
        await flushPromises();
        const recent = reads.filter((url) => url.pathname.endsWith('/recent')).at(-1);
        expect(recent?.searchParams.get('order')).toBe('edge');
        expect(recent?.searchParams.get('todo')).toBe('1');
        await button('DECK').trigger('click');
        expect(view.text()).toContain(one.text);
    } finally {
        HTMLElement.prototype.scrollIntoView = original;
    }
});
test('the grade shortcuts ignore modified keys and distinguish waiting on the operator from waiting on a job', async () => {
    const grades = { ...stats, three_way: { done: 0, read: 0, you: 0, running: 0, min: 10, deficit: null, lean: null } };
    const { view, button, writes } = deck({
        queue: () => Response.json({ ...queue, surfaces: [grades] }),
        answer: () => Response.json({ ...ok, answer: null, stats: null, card: null }),
    });
    await flushPromises();
    expect(view.find('.lr-question').exists()).toBe(false);
    await button('EXPLAIN').trigger('click');
    expect(view.get('.lr-question').text()).toContain('Is this turn done');
    expect(view.get('[aria-label="Answer"]').text()).toContain('NEEDS YOU');
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyN', key: 'n', ctrlKey: true }));
    expect(writes).toHaveLength(0);
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyN', key: 'n' }));
    await flushPromises();
    expect(view.text()).toContain(two.text);
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyR', key: 'r' }));
    await flushPromises();
    expect(writes.map((write) => write.body)).toEqual([
        { surface, key: one.key, reference_open: true, answer: 'agree', needs: 'you' },
        { surface, key: two.key, reference_open: true, answer: 'agree', needs: 'running' },
    ]);
});

const drawn = (key: string, text: string) => ({
    item_id: `${surface}:study:${key}`,
    key,
    surface,
    draw: 'main',
    text,
    text_chars: text.length,
    truncated: false,
    at: generated_at,
    needs: ['you', 'running', 'read'],
    read: null,
});
const claim = {
    item_id: `${surface}:signoff:case-1:asks_a_question`,
    surface,
    case_id: 'case-1',
    batch: 'batch-1',
    signal: 'asks_a_question',
    question: 'Does the message ask a question?',
    proposed: true,
    request: 'Prepare the invented report',
    text: 'Should the invented report go out today?',
};
const study_stats = (graded: number, answered = 0): ReviewStats => ({
    ...stats,
    study: { total: 200, graded, skipped: 0, remaining: 200 - graded, last_answer_id: null },
    signoff: {
        total: 40,
        answered,
        remaining: 40 - answered,
        last_answer_id: null,
        batches: [{ batch: 'batch-1', claims: 65, sample: 40, agreed: answered, flipped: 0, state: 'pending', bound: null }],
    },
});
const [first, second] = [drawn('00000000000000aa', 'The invented import is half done.'), drawn('00000000000000ab', 'All tests pass.')];

/** A bridge with an open study: the lane's cards on `stratum=study`, the deck's on every other ask. `counts` is what
 *  it says of the study now, moved by the presses a test answers. */
let counts = study_stats(37);
function study_deck(routes: Record<string, () => Response | Promise<Response>> = {}, over: object = {}) {
    counts = study_stats(37);
    let at: URL | null = null;
    const made = deck({
        queue: () => {
            const study = at?.searchParams.get('stratum') === 'study';
            const cards = study ? { cards: [], studies: [first, second], signoffs: [claim], ...over } : { cards: [one] };
            return Response.json({ ...queue, surfaces: [counts], ...cards });
        },
        ...routes,
    });
    const plain = globalThis.fetch;
    vi.stubGlobal('fetch', (input: string, init?: RequestInit) => {
        at = new URL(input);
        return plain(input, init);
    });
    return made;
}

test('the blind study deals a drawn turn with its text and answers and nothing any model said', async () => {
    const ref = { answer_id: 'a_00000000000000aa', key: first.key, draw: 'main', open: true, needs: 'running' };
    const { view, button, writes, reads } = study_deck({
        study: () => Response.json({ ...ok, study: ref, stats: (counts = study_stats(38)) }),
        undo: () =>
            Response.json({ ...ok, message: 'study grade undone', answer: null, card: null, stats: (counts = study_stats(37)) }),
    });
    await flushPromises();
    await button('BLIND STUDY').trigger('click');
    await flushPromises();
    expect(button('BLIND STUDY').text()).toContain('37 of 200');
    expect(reads.some((url) => url.searchParams.get('stratum') === 'study')).toBe(true);
    expect(view.text()).toContain(first.text);
    const lane = view.get('[aria-label="Blind study"]');
    expect(lane.text()).not.toMatch(/κ|LAYA \d|SONNET|FLAGGED|AGREE|0\.\d/);
    expect(view.find('[aria-label="Progress"]').exists()).toBe(false);
    expect(view.find('[aria-label="Labels so far"]').exists()).toBe(false);
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyR', key: 'r' }));
    await flushPromises();
    expect(view.text()).toContain(second.text);
    expect(view.text()).not.toContain(first.text);
    expect(button('BLIND STUDY').text()).toContain('38 of 200');
    await button('UNDO').trigger('click');
    await flushPromises();
    expect(view.text()).toContain(first.text);
    expect(writes).toEqual([
        { route: 'study', body: { surface, key: first.key, open: true, needs: 'running' } },
        { route: 'undo', body: { surface, answer_id: ref.answer_id } },
    ]);
});

test('a sign-off with no batch large enough says so and is not called finished', async () => {
    const { view, button } = study_deck({}, { studies: [], signoffs: [] });
    const batch = { batch: 'batch-1', claims: 65, sample: 0, agreed: 0, flipped: 0, state: 'short' as const, bound: null };
    counts = { ...counts, study: null, signoff: { total: 0, answered: 0, remaining: 0, last_answer_id: null, batches: [batch] } };
    await flushPromises();
    await button('BLIND STUDY').trigger('click');
    await flushPromises();
    const lane = view.get('[aria-label="Blind study"]');
    expect(lane.text()).toContain('NO BATCH CAN BE SIGNED OFF');
    expect(lane.text()).toContain('no batch has that many');
});

test('a drawn card that carries a verdict is never drawn', async () => {
    const { view, button } = study_deck({}, { studies: [{ ...first, laya: { p: 0.93 } }] });
    await flushPromises();
    await button('BLIND STUDY').trigger('click');
    await flushPromises();
    expect(view.text()).not.toContain(first.text);
    expect(view.text()).not.toContain('0.93');
    expect(view.text()).toContain('invalid laya response');
});

test('the sign-off asks one question of one text, and a changed label is asked again', async () => {
    let changed = true;
    const ref = { answer_id: 'a_00000000000000ac', case_id: claim.case_id, signal: claim.signal, proposed: true, answer: 'agree' };
    const { view, button, writes } = study_deck({
        signoff: () => {
            if (!changed) return Response.json({ ...ok, signoff: ref, stats: (counts = study_stats(37, 1)) });
            changed = false;
            const said = { ...ok, ok: false, code: 'claim_changed', message: 'The label changed', error: 'The label changed' };
            return Response.json({ ...said, signoff: null, stats: study_stats(37) }, { status: 409 });
        },
    });
    await flushPromises();
    await button('BLIND STUDY').trigger('click');
    await flushPromises();
    await button('SIGN-OFF').trigger('click');
    expect(view.text()).toContain(claim.question);
    expect(view.text()).toContain(claim.text);
    expect(view.text()).toContain(claim.request);
    await button('AGREE').trigger('click');
    await flushPromises();
    expect(view.text()).toContain('The label changed');
    expect(view.text()).toContain(claim.question);
    await button('AGREE').trigger('click');
    await flushPromises();
    expect(view.text()).toContain('batch-1: 1 of 40 agreed');
    const body = { surface, case_id: claim.case_id, signal: claim.signal, proposed: true, answer: 'agree' };
    expect(writes).toEqual([
        { route: 'signoff', body },
        { route: 'signoff', body },
    ]);
});

test('RECENT names the turns the study holds, without their marks and with no way to it', async () => {
    const held = [{ key: first.key, at: generated_at, subject: 'vc-7', conversation: null, graded: false }];
    const { view, button } = study_deck({
        recent: () => Response.json({ ...ok, surface, generated_at, sources: {}, rows: [], summary: null, stats: counts, held }),
    });
    await flushPromises();
    await button('RECENT').trigger('click');
    await flushPromises();
    expect(view.text()).toContain('Held for the blind study: 1 turn not listed here, 1 to grade');
    expect(view.text()).not.toContain(first.text);
    expect(view.get('.rl-held').findAll('button, a')).toHaveLength(0);
});

test('a study whose draw is not the one recorded says so, deals none of it and still deals the rest', async () => {
    const gone = { total: 0, graded: 0, skipped: 0, remaining: 0, last_answer_id: null, faults: [{ draw: 'main', code: 'lost' }] };
    const { view, button } = study_deck({}, { studies: [], surfaces: [{ ...counts, study: gone }] });
    await flushPromises();
    await button('BLIND STUDY').trigger('click');
    await flushPromises();
    const lane = view.get('[aria-label="Blind study"]');
    expect(lane.text()).toContain('A DRAW CANNOT BE TRUSTED');
    expect(lane.text()).toContain('Draw main: its file is gone');
    expect(lane.text()).not.toContain('GRADED');
    await button('SIGN-OFF').trigger('click');
    expect(lane.text()).toContain(claim.text);
    expect(lane.text()).not.toContain('CANNOT BE TRUSTED');
});
