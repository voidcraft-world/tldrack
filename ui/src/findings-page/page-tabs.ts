/**
 * The findings page's tabs, the switch each one needs, and what the page shows for an address. Pure, so it runs under
 * bare `node --test`.
 *
 * THE HASH IS THE DEEP LINK. `findings.html#lessons` opens LESSONS, which is how the rack points at one section. Four more
 * open FINDINGS on something in it, an id and nothing else: a finding (`finding_in_hash`), and of reviews the list, one report or
 * what of one session can be reviewed (`reviews_in_hash`). REVIEWS was a tab of its own once, and `agent-rack/findings-window.ts`
 * and every link that was copied still name it: those addresses go on working.
 *
 * A SECTION THAT IS OFF HAS NO TAB. An address that names one says so and names its switch: another section in its place
 * would look like the answer to the link. An address that names nothing this page knows is the first tab that is on.
 *
 * FINDINGS NEEDS EITHER OF TWO. Problems are kept by Shared memory, and a report is read there without it: a review outlives the
 * place its defects are saved in, and its SAVE AGAIN is what puts them there.
 */

/**
 * A switch of `bridge/tldrack/features.py`: its key, and its title on the Settings page. Written here and not imported
 * from the sections' own clients, which would put those clients in this page's first load. `findings-page-tabs.test.ts`
 * holds them to the bridge's.
 */
export interface SectionSwitch {
    key: string;
    title: string;
}
const PROJECT_MAP: SectionSwitch = { key: 'project_map', title: 'Project map' };
export const SHARED_MEMORY: SectionSwitch = { key: 'shared_memory', title: 'Shared memory' };
const LEAD_LESSONS: SectionSwitch = { key: 'lead_lessons', title: 'LEAD lessons' };
export const ADVERSARIAL_REVIEW: SectionSwitch = { key: 'adversarial_review', title: 'Adversarial review' };
const SCRIPT_RUNNER: SectionSwitch = { key: 'script_runner', title: 'Script runner' };
const SESSION_TELL: SectionSwitch = { key: 'session_tell', title: 'Session messages' };
/** Shared memory stays the first: `agent-rack/review-counts.ts` takes its key from there. */
export const SECTION_SWITCHES: readonly SectionSwitch[] = [
    SHARED_MEMORY,
    PROJECT_MAP,
    LEAD_LESSONS,
    ADVERSARIAL_REVIEW,
    SCRIPT_RUNNER,
    SESSION_TELL,
];

/** A tab is there while any of the switches it `needs` is on. */
export const PAGE_TABS = [
    {
        id: 'findings',
        label: 'FINDINGS',
        needs: [SHARED_MEMORY, ADVERSARIAL_REVIEW],
        about: 'Bugs that agents and reviews found, for you to decide.',
    },
    {
        id: 'ideas',
        label: 'IDEAS',
        needs: [PROJECT_MAP],
        about: 'Questions pinned on the project map and drafts waiting for your decision.',
    },
    {
        id: 'lessons',
        label: 'LESSONS',
        needs: [LEAD_LESSONS],
        about: 'What finished LEAD runs and reported problems taught, for you to keep or drop.',
    },
    { id: 'memory', label: 'MEMORY', needs: [SHARED_MEMORY], about: 'The notes that the rack’s agents share.' },
    { id: 'script-runs', label: 'SCRIPT RUNS', needs: [SCRIPT_RUNNER], about: 'The scripts that coordinators ran lately.' },
    { id: 'messages', label: 'MESSAGES', needs: [SESSION_TELL], about: 'What your sessions told each other.' },
] as const;

export type PageTab = (typeof PAGE_TABS)[number];
export type PageTabId = PageTab['id'];

/** What the client of reviews is told: read one report, or show what of one session can be reviewed, which starts nothing. */
export type ReviewAsk = { do: 'read'; id: string } | { do: 'open'; lineage: string };
/** And what the page itself does: `list` opens the reviews there are. */
export type ReviewsAsk = ReviewAsk | { do: 'list' };

/** `#review=audit-…` and `#review-of=<lineage>`, or null for any other hash. The two shapes are
 *  spelled out here so that no schema is in this page's first load, and a test holds them to what the client takes
 *  (`agent-rack/review-client.ts` `parse_reviews_command`): one that it refused would leave the report shut. */
export function review_in_hash(hash: string): ReviewAsk | null {
    const [, id, lineage] = /^#(?:review=(audit-[\da-f]{12})|review-of=([\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}))$/.exec(hash) ?? [];
    if (id) return { do: 'read', id };
    return lineage ? { do: 'open', lineage } : null;
}

/** That, and `#reviews` for the list of them. */
export const reviews_in_hash = (hash: string): ReviewsAsk | null =>
    hash.toLowerCase() === '#reviews' ? { do: 'list' } : review_in_hash(hash);

/** `#finding=f-…` → that finding. A test holds the shape to `schemas/src/findings.ts` `FINDING_ID_RE`. */
export const finding_in_hash = (hash: string): string | null => /^#finding=(f-[\da-f]{12})$/.exec(hash)?.[1] ?? null;

/** `location.hash` → the tab it names, on or off, or null. */
export function tab_in_hash(hash: string): PageTabId | null {
    if (hash.startsWith('#ideas/')) return 'ideas';
    if (reviews_in_hash(hash) !== null || finding_in_hash(hash) !== null) return 'findings';
    const name = hash.replace(/^#/, '').toLowerCase();
    return PAGE_TABS.find((tab) => tab.id === name)?.id ?? null;
}

/** The tabs that have a switch on, in the page's order. */
export function tabs_on(on: readonly string[]): PageTab[] {
    return PAGE_TABS.filter((tab) => tab.needs.some(({ key }) => on.includes(key)));
}

/** What the page shows: a section, the section that was asked for and is off, or null when every section is off. */
export interface PageView {
    tab: PageTab;
    off: boolean;
}

export function page_view(wanted: PageTabId | null, on: readonly string[]): PageView | null {
    const tabs = tabs_on(on);
    const tab = PAGE_TABS.find((candidate) => candidate.id === wanted) ?? tabs[0];
    return tab ? { tab, off: !tabs.includes(tab) } : null;
}
