import { readFileSync } from 'node:fs';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { ReviewCapability, ReviewDetailReply, ReviewOffer, ReviewReport, ReviewStatus } from '@tldrack/schemas/reviews.ts';
import AgentRackComponent from '../../src/agent-rack/AgentRackComponent.vue';
import AgentRackWindow from '../../src/agent-rack/AgentRackWindow.vue';
import ReviewLine from '../../src/agent-rack/ReviewLine.vue';
import ReviewPanel from '../../src/agent-rack/ReviewPanel.vue';
import SessionInspector from '../../src/agent-rack/SessionInspector.vue';
import type { OfferedTarget, ReviewsPanel, ReviewsSource, ReviewsView } from '../../src/agent-rack/review-client.ts';
import type { RackPayload, RackTransport } from '../../src/agent-rack/rack-transport.ts';
import { set_office_enabled } from '../../src/composables/useRackPrefs.ts';

// The schemas' own invented audits, offers and capability.
const fixture = JSON.parse(readFileSync('../schemas/tests/fixtures/reviews.json', 'utf8')) as {
    audits: Record<string, ReviewDetailReply & { review: ReviewStatus }>;
    capability: { reply: ReviewCapability }[];
    offers: { reply: ReviewOffer }[];
};
const [can, no_login] = fixture.capability.map(({ reply }) => ({ status: 'ready', capability: reply }) as const);
const [ready, narrow, busy, branched, merged, busy_open] = fixture.offers.map(({ reply }) => reply);
const { clean, running, unsaved, partly_saved, stale, source_gone, missing_proof, cancelled } = fixture.audits;
const lineage = running!.review.target.lineage;
const sources = { [lineage]: { session: 's1', label: 'Rename board' } };

const folded: ReviewsView = { capability: can!, recent: [], panel: null, outcome: null };
const list: ReviewsPanel['list'] = { status: 'ready', reviews: [], more: false, more_loading: false };
const opened = (panel: Partial<ReviewsPanel> = {}, more: Partial<ReviewsView> = {}): ReviewsView => ({
    ...folded,
    panel: { source: null, list, report: null, ...panel },
    ...more,
});
function targets_of(offer: ReviewOffer, latest: string | null = null, review: ReviewStatus | null = null): OfferedTarget[] {
    const whole = { includes: null, leaves_out: null, latest, review };
    const pulls = (offer.pulls ?? []).map(({ target, tasks }) => ({ target, tasks, ...whole }));
    if (offer.state === 'none') return pulls;
    const branch = offer.branch ? [{ target: offer.branch.target, tasks: offer.branch.tasks, ...whole }] : [];
    if (offer.state === 'ready') return [...pulls, ...branch, { target: offer.target, tasks: offer.tasks, ...whole }];
    return [...pulls, ...branch, ...offer.choices.map((choice) => ({ ...choice, tasks: null, latest, review }))];
}
const asking = (offer: ReviewOffer | null, more: Partial<ReviewsSource> = {}): Partial<ReviewsPanel> => ({
    source: { lineage, asked: 1, status: 'ready', offer, targets: offer ? targets_of(offer) : [], ...more },
});
const reading = (audit: { review: ReviewStatus; report: ReviewReport | null }): Partial<ReviewsPanel> => ({
    report: { id: audit.review.id, status: 'ready', review: audit.review, report: audit.report },
});

const panel = (reviews: ReviewsView, more = {}) => mount(ReviewPanel, { props: { reviews, sources, ...more }, attachTo: document.body });
type Panel = ReturnType<typeof panel>;
const button = (view: { findAll: Panel['findAll'] }, text: string) => view.findAll('button').find((one) => one.text() === text);
const settle = () => new Promise((resolve) => setTimeout(resolve));

// ── the section ─────────────────────────────────────────────────────────────

test('the scope, the model and the extra usage are all on screen before START, which sends the target as offered', async () => {
    const view = panel(opened(asking(ready!)));
    expect(view.get('.reviews__title').text()).toContain('Rename board');
    expect(view.get('.reviews__scope').text()).toContain('The whole finished turn · commit c0c0c0c0c0 · 2 claims to check');
    expect(view.text()).toContain('at most 5 turns, 3:00 minutes and $2.00 at list price');
    expect(view.findAll('select option').map((one) => one.text())).toEqual(['sonnet', 'opus']);
    expect((view.get('select').element as HTMLSelectElement).value).toBe('opus');
    await view.get('select').setValue('sonnet');
    await button(view, 'START REVIEW')!.trigger('click');
    const target = ready!.state === 'ready' ? ready!.target : null;
    expect(view.emitted('act')).toEqual([[{ do: 'send', action: { action: 'start', target, model: 'sonnet' } }]]);
    await view.setProps({ reviews: opened(asking(ready!), { outcome: { action: 'start', target: lineage, status: 'sending' } }) });
    expect(button(view, 'START REVIEW')!.attributes('disabled')).toBeDefined();
});

test('a narrower part is never picked for the operator, and a pick does not carry over to the next offer', async () => {
    const view = panel(opened(asking(narrow!)));
    expect(view.text()).toContain('Another session works in the same checkout');
    expect(view.text()).toContain('Leaves out: Every file change.');
    expect(view.findAll('input[type=radio]').every((one) => !(one.element as HTMLInputElement).checked)).toBe(true);
    expect(button(view, 'START REVIEW')!.attributes('disabled')).toBeDefined();
    await view.findAll('input[type=radio]')[1]!.setValue();
    await button(view, 'START REVIEW')!.trigger('click');
    const part = narrow!.state === 'narrow' ? narrow!.choices[1]!.target : null;
    expect(view.emitted('act')).toEqual([[{ do: 'send', action: { action: 'start', target: part, model: 'opus' } }]]);
    await view.setProps({ reviews: opened(asking(narrow!, { asked: 2 })) });
    expect(button(view, 'START REVIEW')!.attributes('disabled')).toBeDefined();
});

test('a branch is picked when the panel opens, with what is sent and left out of it above START; the last turn is one press away', async () => {
    const offer = branched as ReviewOffer & { state: 'ready' };
    const branch = offer.branch!;
    const view = panel(opened(asking(offer)));
    const picks = () => view.findAll<HTMLInputElement>('input[name=review-scope]').map((one) => one.element.checked);
    expect(picks()).toEqual([true, false]);
    expect(view.text()).toContain('fix/label: 3 commits and 5 changed files since main');
    expect(view.get('.reviews__scope').text()).toContain('The whole branch');
    expect(view.get('.reviews__scope').text()).toContain('1 claim to check');
    const left = view.get('.reviews__left');
    expect(left.text()).toContain('src/big.ts: too large');
    expect(left.text()).toContain('scratch.ts: not known to be this session’s');
    expect((left.element as HTMLDetailsElement).open).toBe(true);
    const start = button(view, 'START REVIEW')!;
    expect(left.element.compareDocumentPosition(start.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await start.trigger('click');
    await view.findAll('input[name=review-scope]')[1]!.setValue();
    expect(view.get('.reviews__scope').text()).toContain('The whole finished turn');
    expect(view.find('.reviews__left').exists()).toBe(false);
    await start.trigger('click');
    const sent = (target: object) => [{ do: 'send', action: { action: 'start', target, model: 'opus' } }];
    expect(view.emitted('act')).toEqual([sent(branch.target), sent(offer.target)]);
    await view.findAll('input[name=review-scope]')[0]!.setValue();
    expect(view.get('.reviews__scope').text()).toContain('The whole branch');
    await view.findAll('input[name=review-scope]')[1]!.setValue();
    await view.setProps({ reviews: opened(asking(offer, { asked: 2 })) });
    expect(picks()).toEqual([true, false]);
    await view.setProps({ reviews: opened(asking({ ...offer, branch: { ...branch, commits: 0, files: 1, leaves_out: [] } }, { asked: 2 })) });
    expect(view.text()).toContain('fix/label: no commit yet and 1 changed file since main');
    expect(view.find('.reviews__left').exists()).toBe(false);
});

test('a long list of what a branch leaves out is folded, with its count', () => {
    const offer = branched as ReviewOffer & { state: 'ready' };
    const leaves_out = Array.from({ length: 7 }, (_, i) => ({ kind: 'change' as const, label: `src/${i}.ts`, reason: 'too_large' as const }));
    const left = panel(opened(asking({ ...offer, branch: { ...offer.branch!, leaves_out } }))).get('.reviews__left');
    expect((left.element as HTMLDetailsElement).open).toBe(false);
    expect(left.get('summary').text()).toBe('Left out · 7');
});

test('beside a branch, each part of a last turn is a choice of its own, and none is picked', async () => {
    const parts = narrow as ReviewOffer & { state: 'narrow' };
    const { target, ...branch } = (branched as ReviewOffer & { state: 'ready' }).branch!;
    const offer: ReviewOffer = { ...parts, branch: { ...branch, target: { ...parts.choices[0]!.target, scope: 'branch', revision: target.revision } } };
    const view = panel(opened(asking(offer)));
    expect(view.findAll<HTMLInputElement>('input[name=review-scope]').map((one) => one.element.checked)).toEqual([true, false, false]);
    expect(view.text()).toContain('Another session works in the same checkout');
    expect(button(view, 'START REVIEW')!.attributes('disabled')).toBeUndefined();
    await view.findAll('input[name=review-scope]')[2]!.setValue();
    await button(view, 'START REVIEW')!.trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'send', action: { action: 'start', target: parts.choices[1]!.target, model: 'opus' } }]]);
});

test('a merged pull request is picked when its session is back on a shared checkout, and one closed unmerged never is', async () => {
    const offer = merged as ReviewOffer & { state: 'narrow' };
    const view = panel(opened(asking(offer)));
    const choices = view.findAll('.reviews__choice');
    expect(choices.map((one) => (one.get('input').element as HTMLInputElement).checked)).toEqual([true, false, false]);
    expect(choices[0]!.text()).toContain('#12 Keep the label on a rename');
    expect(choices[0]!.text()).toContain('merged into main · 3 commits · 5 changed files · 12 checks passed');
    expect(choices[1]!.text()).toContain('closed, never merged · 1 commit · 1 changed file · no checks');
    expect(view.text()).toContain('Not offered: #9 (its commits are not in this session’s checkout).');
    expect(view.get('.reviews__scope').text()).toContain('Pull request #12 · commit d1d1d1d1d1 · 3 claims to check');
    expect(view.get('.reviews__left').text()).toContain('docs/BIG.md: too large');
    await button(view, 'START REVIEW')!.trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'send', action: { action: 'start', target: offer.pulls![0]!.target, model: 'opus' } }]]);
    const linked = offer.pulls!.map((pull) => ({ ...pull, made: false }));
    await view.setProps({ reviews: opened(asking({ ...offer, pulls: linked }, { asked: 2 })) });
    expect(button(view, 'START REVIEW')!.attributes('disabled')).toBeDefined();
});

test('an open pull request can be reviewed while the session works, and says which checks failed', async () => {
    const view = panel(opened(asking(busy_open!)));
    expect(view.text()).not.toContain('Its turn is not over.');
    expect(view.get('.reviews__scope').text()).toContain('Pull request #15');
    await button(view, 'START REVIEW')!.trigger('click');
    expect(view.emitted('act')).toHaveLength(1);
    const two = { ...busy_open!, pulls: [...busy_open!.pulls!, merged!.pulls![1]!] } as ReviewOffer;
    await view.setProps({ reviews: opened(asking(two)) });
    expect(view.text()).toContain('open, into main · 3 commits · 5 changed files · 1 check failed · 2 checks not done · 8 checks passed');
});

test('a branch comes before a pull request only while it holds work that the pull request does not', async () => {
    const { branch, ...rest } = branched as ReviewOffer & { state: 'ready' };
    const pulls = merged!.pulls!.slice(0, 1);
    const picked = (view: Panel) => view.get('.reviews__choice--on').text();
    const view = panel(opened(asking({ ...rest, branch: branch!, pulls })));
    expect(picked(view)).toContain('The whole branch');
    const at_head = { ...branch!, target: { ...branch!.target, revision: pulls[0]!.target.revision } };
    await view.setProps({ reviews: opened(asking({ ...rest, branch: at_head, pulls }, { asked: 2 })) });
    expect(picked(view)).toContain('#12');
});

test('a bridge that cannot run one says why in words, with no START anywhere', async () => {
    const view = panel(opened(asking(ready!), { capability: no_login! }));
    expect(view.text()).toContain('Reviews cannot run here: no login has been added.');
    expect(button(view, 'START REVIEW')).toBeUndefined();
    expect(view.find('select').exists()).toBe(false);
    await view.setProps({ reviews: opened(asking(busy!), { capability: no_login! }) });
    expect(view.text()).toContain('Its turn is not over.');
    expect(view.text()).toContain('no login has been added');
    await view.setProps({ reviews: opened({}, { capability: no_login! }) });
    expect(view.text()).toContain('no login has been added');
});

test('work that has a review shows it in place of START', async () => {
    const source = asking(ready!, { targets: targets_of(ready!, running!.review.id, running!.review) });
    const view = panel(opened(source));
    expect(button(view, 'START REVIEW')).toBeUndefined();
    await button(view, 'CANCEL')!.trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'send', action: { action: 'cancel', id: running!.review.id } }]]);
    await view.setProps({ reviews: opened(asking(ready!, { targets: targets_of(ready!, running!.review.id) })) });
    expect(view.text()).toContain('already has a review');
    expect(button(view, 'START REVIEW')).toBeUndefined();
});

test('loading, offline and an older bridge each say which they are; the presses around an offer ask again', async () => {
    const view = panel(opened(asking(null, { status: 'loading' }), { capability: { status: 'loading' } }));
    expect(view.text()).toContain('reading what can be reviewed');
    expect(button(view, 'CHECK AGAIN')!.attributes('disabled')).toBeDefined();
    const failed = { ...list, status: 'failed' as const, error: 'the bridge did not answer', reviews: [clean!.review] };
    await view.setProps({ reviews: opened({ ...asking(null, { status: 'failed', error: 'the bridge did not answer' }), list: failed }) });
    expect(view.findAll('[role=status]').map((one) => one.text()).join(' ')).toContain('Could not read reviews: the bridge did not answer');
    expect(view.findAll('.reviews__open')).toHaveLength(1);
    await button(view, 'CHECK AGAIN')!.trigger('click');
    await button(view, 'EVERY SESSION')!.trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'open', lineage }], [{ do: 'open' }]]);
    await view.setProps({ reviews: opened({}, { capability: { status: 'missing' } }) });
    expect(view.text()).toContain('This bridge has no reviews');
});

test('the history outlives its sessions: a closed one keeps its name and its report', async () => {
    const reviews = [running!.review, stale!.review, partly_saved!.review].map((review, i) => ({ ...review, id: `audit-00000000001${i}`, seq: 9 - i }));
    const view = panel({ ...folded, recent: reviews }, { sources: {} });
    expect(view.get('.reviews__head').text()).toContain('1 running');
    expect(view.text()).not.toContain('rs-dev-a');
    await view.get('.reviews__head').trigger('click');
    await view.setProps({ reviews: opened({ list: { ...list, reviews, more: true } }) });
    const rows = view.findAll('.reviews__open').map((one) => one.text());
    expect(rows[0]).toContain('rs-dev-a (closed)');
    expect(rows[1]).toContain('out of date');
    expect(rows[2]).toContain('1 defect not saved to FINDINGS');
    await view.findAll('.reviews__open')[1]!.trigger('click');
    await button(view, 'MORE')!.trigger('click');
    await view.get('.reviews__head').trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'open' }], [{ do: 'read', id: reviews[1]!.id }], [{ do: 'more' }], [{ do: 'fold' }]]);
});

test('a report shows its defects, its claims, its evidence and what it used, and saves again without a rerun', async () => {
    const view = panel(opened(reading(partly_saved!)), { has_findings: true });
    const { concerns, coverage, evidence, omissions } = partly_saved!.report!;
    for (const { description, impact, example, next_check, location } of concerns) {
        for (const said of [description, impact, example, next_check, location]) expect(view.text()).toContain(said);
    }
    expect(view.findAll('[data-task]').map((one) => one.text().split(' ')[0])).toEqual(coverage.map(() => '✗Refuted'));
    expect(view.findAll('.reviews__evidence')).toHaveLength(evidence.length);
    expect(view.text()).toContain(`${omissions[0]!.label}: not known to be this session’s`);
    expect(view.text()).toContain('claude-opus-5-6 · 5,200 tokens in');
    expect(view.text()).toContain('attempt 3');
    expect(view.get('[data-concern=concern-1]').text()).toContain('Saved to FINDINGS as f-000000000001, beside an earlier report of it');
    expect(view.get('[data-concern=concern-2]').text()).toContain('the findings store is full');
    expect(view.get('[data-concern=concern-3]').text()).not.toContain('FINDINGS');
    await button(view, 'OPEN FINDING')!.trigger('click');
    expect(view.emitted('show_finding')).toEqual([['f-000000000001']]);
    await view.get('[data-act=retry_save]').trigger('click');
    await button(view, 'RUN AGAIN')!.trigger('click');
    await view.get('.reviews__source').trigger('click');
    const { id } = partly_saved!.review;
    expect(view.emitted('act')).toEqual([
        [{ do: 'send', action: { action: 'retry_save', id } }],
        [{ do: 'send', action: { action: 'rerun', id, model: 'opus' } }],
    ]);
    expect(view.emitted('select')).toEqual([['s1']]);
    await view.setProps({ reviews: opened(reading(unsaved!)) });
    expect(view.text()).toContain('Shared memory is off');
});

test('a report opens with its answer, a defect stands open and everything else is one press away', async () => {
    const view = panel(opened(reading(partly_saved!)));
    const open = (selector: string) => view.findAll<HTMLDetailsElement>(selector).map((one) => one.element.open);
    expect(view.get('.reviews__verdict--bad').text()).toContain('2 defects found');
    expect(open('.reviews__card--defect')).toEqual([true, true]);
    expect([...open('.reviews__card--improvement'), ...open('.reviews__claim'), ...open('.reviews__fold')]).not.toContain(true);
    await view.setProps({ reviews: opened(reading(missing_proof!)) });
    expect(view.get('.reviews__verdict--unsure').text()).toContain('No defect found, but not all proven');
    expect(view.find('.reviews__card').attributes('open')).toBeUndefined();
    await view.setProps({ reviews: opened(reading(clean!)) });
    expect(view.get('.reviews__verdict--good').text()).toContain('No defect found');
    await view.setProps({ reviews: opened(reading(cancelled!)) });
    expect(view.find('.reviews__verdict').exists()).toBe(false);
    expect(open('.reviews__made')).toEqual([true]);
});

test('a long description is headed by its first sentence, and none of it is lost', () => {
    const [first, ...rest] = unsaved!.report!.concerns;
    const long = `A renamed board loses its label, e.g. on a reload. ${'The copy is made before the label is read. '.repeat(5)}`.trim();
    const view = panel(opened(reading({ ...unsaved!, report: { ...unsaved!.report!, concerns: [{ ...first!, description: long }, ...rest] } })));
    const card = view.get('[data-concern=concern-1]');
    expect(card.get('.reviews__head-text').text()).toBe('A renamed board loses its label, e.g. on a reload.');
    expect(`${card.get('.reviews__head-text').text()} ${card.get('.reviews__text').text()}`).toBe(long);
});

test('stale, a source that is gone, short of proof, unknown usage and no report are each said', async () => {
    const view = panel(opened(reading(stale!)));
    expect(view.text()).toContain('Out of date: it reviewed commit c0c0c0c0c0');
    expect(button(view, 'RUN AGAIN')).toBeUndefined();
    await button(view, 'REVIEW CURRENT WORK')!.trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'open', lineage }]]);
    await view.setProps({ reviews: opened(reading(source_gone!)), sources: {} });
    expect(view.text()).toContain('is not known');
    expect(button(view, 'REVIEW CURRENT WORK')).toBeUndefined();
    await view.setProps({ reviews: opened(reading(missing_proof!)) });
    expect(view.text()).toMatch(/\d of \d claims? not proven/);
    expect(view.text()).toContain('MISSING PROOF · 1');
    await view.setProps({ reviews: opened(reading(cancelled!)) });
    expect(view.text()).toContain('unknown: a model was called and did not report it');
    expect(view.text()).toContain('It ended without a report.');
    await view.setProps({ reviews: opened(reading({ review: clean!.review, report: null })) });
    expect(view.text()).toContain('reading its report');
    const failed = { id: clean!.review.id, status: 'failed' as const, error: 'offline', review: clean!.review, report: clean!.report };
    await view.setProps({ reviews: opened({ report: failed }) });
    expect(view.text()).toContain('Could not reread it: offline');
    await view.setProps({ reviews: opened({ report: { ...failed, review: null, report: null } }) });
    expect(view.text()).toContain('Could not read it: offline');
    await view.setProps({ reviews: opened({ report: { ...failed, status: 'gone', review: null, report: null } }) });
    expect(view.text()).toContain('not in the store');
});

test('markup in any text of a review stays text', () => {
    const hostile = '<img src=x onerror="alert(1)"><a href="javascript:alert(1)">go</a>';
    const { review, report } = unsaved!;
    const bad: ReviewReport = {
        ...report!,
        tasks: report!.tasks.map((task) => ({ ...task, text: hostile })),
        evidence: report!.evidence.map((item) => ({ ...item, label: hostile, excerpt: hostile })),
        omissions: report!.omissions.map((item) => ({ ...item, label: hostile })),
        coverage: report!.coverage.map((entry) => ({ ...entry, checked: hostile })),
        concerns: report!.concerns.map((concern) => ({
            ...concern, location: hostile, description: hostile, impact: hostile, example: hostile, next_check: hostile,
        })),
    };
    const view = panel(opened(reading({ review: { ...review, label: hostile }, report: bad })), { sources: {} });
    expect(view.find('img, a').exists()).toBe(false);
    expect(view.text().split(hostile).length - 1).toBeGreaterThan(20);
});

test('focus follows a press into what it opened and back to its row, and a poll moves none', async () => {
    const reviews = [partly_saved!.review];
    const view = panel(opened({ list: { ...list, reviews } }));
    await view.setProps({ reviews: opened({ list: { ...list, reviews }, ...asking(null, { status: 'loading' }) }) });
    await settle();
    expect(document.activeElement?.className).toContain('reviews__title');
    (document.activeElement as HTMLElement).blur();
    await view.setProps({ reviews: opened({ list: { ...list, reviews }, ...asking(ready!) }) });
    await settle();
    expect(document.activeElement).toBe(document.body);
    await view.setProps({ reviews: opened({ list: { ...list, reviews }, ...asking(ready!), ...reading(partly_saved!) }) });
    await settle();
    expect(document.activeElement?.className).toContain('reviews__title');
    await button(view, '← BACK')!.trigger('click');
    await view.setProps({ reviews: opened({ list: { ...list, reviews }, ...asking(ready!) }) });
    await settle();
    expect((document.activeElement as HTMLElement).dataset.review).toBe(reviews[0]!.id);
});

test('a line counts a running review up, says what came of its own press only, and stops when it ends', async () => {
    vi.useFakeTimers({ now: (running!.review.sent_at! + 5) * 1000 });
    const other = { action: 'cancel', target: 'audit-00000000000f', status: 'refused', error: 'no' } as const;
    const view = mount(ReviewLine, { props: { review: running!.review, outcome: other } });
    expect(view.text()).toContain('Running · 0:05');
    expect(view.find('[role=status]').exists()).toBe(false);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(view.text()).toContain('Running · 1:05');
    await view.setProps({ outcome: { ...other, target: running!.review.id } });
    expect(view.get('[role=status]').text()).toBe('Not cancelled: no.');
    await view.setProps({ review: unsaved!.review, outcome: null });
    expect(vi.getTimerCount()).toBe(0);
    expect(view.text()).toContain('2 confirmed defects');
    expect(button(view, 'CANCEL')).toBeUndefined();
    await button(view, 'REPORT')!.trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'read', id: unsaved!.review.id }]]);
    vi.useRealTimers();
});

// ── every place REVIEW is offered ───────────────────────────────────────────

const listeners = new Set<(payload: RackPayload) => void>();
const send = vi.fn<RackTransport['send']>();
const transport = {
    send,
    dispose: vi.fn(),
    subscribe(listener: (payload: RackPayload) => void) {
        listeners.add(listener);
        return () => listeners.delete(listener);
    },
};
vi.mock('../../src/agent-rack/rack-http-transport.ts', () => ({ create_http_transport: () => transport }));

const other_lineage = 'b0b0b0b0-0000-4000-8000-00000000000b';
const rack_payload = (more: Partial<RackPayload> = {}): RackPayload => ({
    focused: 's2',
    max_sessions: 8,
    reachable: true,
    summary: 'agents',
    sessions: [
        { session: 's1', live: true, state: 'free', repo: 'project', lineage: { id: lineage } },
        { session: 's2', live: true, state: 'busy', repo: 'project', lineage: { id: other_lineage } },
    ],
    profiles: [],
    reviews: folded,
    ...more,
});
async function deliver(more: Partial<RackPayload> = {}): Promise<void> {
    for (const listener of listeners) listener(rack_payload(more));
    await flushPromises();
    await vi.dynamicImportSettled();
    await flushPromises();
}
/** Every address of the findings page that a press opened, by its hash. */
const open = vi.fn((_address: string, _name: string) => null);
const hashes = () =>
    open.mock.calls.map(([address, name]) => {
        const { pathname, hash } = new URL(address);
        expect([pathname, name]).toEqual(['/findings.html', 'tldrack-findings']);
        return hash;
    });
const sent = () => send.mock.calls.filter(([action]) => action !== 'metric');

beforeEach(() => {
    set_office_enabled(false);
    vi.stubGlobal('open', open);
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 404 })));
    vi.stubGlobal('matchMedia', (media: string) => ({ matches: false, media, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    HTMLElement.prototype.scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
});
afterEach(() => {
    listeners.clear();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
});

test('REVIEW on a finished row opens the findings page on that session, selects nothing and starts nothing', async () => {
    const view = mount(AgentRackComponent, { props: { transport } });
    await deliver();
    const presses = view.findAll('.row__btn--review');
    expect(presses).toHaveLength(1);
    expect(presses[0]!.element.tagName).toBe('BUTTON');
    await presses[0]!.trigger('click');
    expect(hashes()).toEqual([`#review-of=${lineage}`]);
    expect(sent()).toEqual([]);
    await deliver({ reviews: undefined });
    expect(view.find('.row__btn--review').exists()).toBe(false);
    expect(view.find('.reviews').exists()).toBe(false);
});

test('a row shows its review while it is about that work, by lineage and never by name', async () => {
    const view = mount(AgentRackComponent, { props: { transport } });
    await deliver({ reviews: { ...folded, recent: [running!.review] } });
    await button(view.get('.row .review-line'), 'CANCEL')!.trigger('click');
    expect(sent()).toEqual([['reviews', undefined, JSON.stringify({ do: 'send', action: { action: 'cancel', id: running!.review.id } })]]);
    await deliver({ reviews: { ...folded, recent: [stale!.review] } });
    expect(view.find('.row .review-line').exists()).toBe(false);
    const { sessions } = rack_payload();
    const namesake = [{ ...sessions[0]!, lineage: { id: 'd0d0d0d0-0000-4000-8000-00000000000d' } }];
    await deliver({ sessions: namesake, reviews: { ...folded, recent: [running!.review] } });
    expect(view.find('.row .review-line').exists()).toBe(false);
    expect(hashes()).toEqual([]);
    await deliver({ reviews: { ...folded, recent: [clean!.review] } });
    await view.get('.row .review-line').findAll('button').at(-1)!.trigger('click');
    expect(hashes()).toEqual([`#review=${clean!.review.id}`]);
    expect(sent()).toHaveLength(1);
});

test('the focused session’s band and Inspect ask by the same lineage, whatever takes the focus next', async () => {
    const view = mount(AgentRackWindow, {
        props: { remote: { bridge_origin: 'https://rack.example', ttyd_origin: 'https://terminal.example' } } as never,
        attachTo: document.body,
    });
    const diagnostics = { mode: 'explain', ended: ['gone'] } as unknown as RackPayload['diagnostics'];
    await deliver({ focused: 's1', diagnostics });
    const band = () => view.findAll('.inspect-trigger');
    expect(view.findAll('.inspect-band')).toHaveLength(1);
    expect(band().map((entry) => entry.text())).toEqual(['Inspect →', 'Review →']);
    await band()[1]!.trigger('click');
    expect(hashes()).toEqual([`#review-of=${lineage}`]);
    await deliver({ focused: 's1', diagnostics, reviews: { ...folded, capability: no_login! } });
    expect(band()[1]!.text()).toBe('Review: cannot run yet →');
    // Named as its row is, and by its tmux name only until it has one.
    const { sessions } = rack_payload();
    expect(view.get('.inspect-band__name').text()).toBe('s1');
    await deliver({ focused: 's1', diagnostics, sessions: sessions.map((row) => ({ ...row, auto_name: `named-${row.session}` })) });
    expect(view.get('.inspect-band__name').text()).toBe('named-s1');
    expect(band()[0]!.attributes('title')).toContain('named-s1');

    send.mockClear();
    await band()[0]!.trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    const inspector = view.getComponent(SessionInspector);
    await deliver({ focused: 's2', diagnostics });
    inspector.vm.$emit('review', 's1');
    await flushPromises();
    expect(hashes().at(-1)).toBe(`#review-of=${lineage}`);
    view.getComponent(SessionInspector).vm.$emit('act_review', { do: 'read', id: clean!.review.id });
    await flushPromises();
    expect(hashes().at(-1)).toBe(`#review=${clean!.review.id}`);
    view.getComponent(SessionInspector).vm.$emit('act_review', { do: 'open' });
    expect(hashes().at(-1)).toBe('#reviews');
    expect(open).toHaveBeenCalledTimes(4);
    expect(sent()).toEqual([]);
});

test('Inspect shows the inspected session’s review, and an ended one points at every review', async () => {
    const data = { session: 's1', state: 'free', reason: 'r', recording: false, frames: [], evidence: [], incidents: [], recent_sessions: [] };
    vi.stubGlobal('fetch', vi.fn(async () => Response.json(data)));
    const { sessions, profiles } = rack_payload();
    const view = mount(SessionInspector, {
        props: { origin: 'https://rack.example', initial: 's1', sessions, profiles, ended: ['gone'], reviews: { ...folded, recent: [running!.review] } },
    });
    await flushPromises();
    await button(view, 'CANCEL')!.trigger('click');
    await view.findAll('.incident')[0]!.trigger('click');
    expect(view.emitted('act_review')).toEqual([[{ do: 'send', action: { action: 'cancel', id: running!.review.id } }]]);
    expect(view.emitted('review')).toEqual([['s1']]);
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ error: 'Expired' }, { status: 404 })));
    await view.get('select').setValue('gone');
    await flushPromises();
    expect(view.get('[role=alert]').text()).toBe('Expired');
    expect(view.find('.review-line').exists()).toBe(false);
    await view.findAll('.incident')[0]!.trigger('click');
    expect(view.emitted('act_review')!.at(-1)).toEqual([{ do: 'open' }]);
});
