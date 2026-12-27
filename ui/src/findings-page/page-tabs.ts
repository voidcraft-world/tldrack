/**
 * The findings page's tabs, the switch each one needs, and what the page shows for an address. Pure, so it runs under
 * bare `node --test`.
 *
 * THE HASH IS THE DEEP LINK. `findings.html#lessons` opens LESSONS, which is how the rack points at one section.
 *
 * A SECTION THAT IS OFF HAS NO TAB. An address that names one says so and names its switch: another section in its place
 * would look like the answer to the link. An address that names nothing this page knows is the first tab that is on.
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
const SHARED_MEMORY: SectionSwitch = { key: 'shared_memory', title: 'Shared memory' };
const LEAD_LESSONS: SectionSwitch = { key: 'lead_lessons', title: 'LEAD lessons' };
const ADVERSARIAL_REVIEW: SectionSwitch = { key: 'adversarial_review', title: 'Adversarial review' };
const SCRIPT_RUNNER: SectionSwitch = { key: 'script_runner', title: 'Script runner' };
export const SECTION_SWITCHES: readonly SectionSwitch[] = [SHARED_MEMORY, LEAD_LESSONS, ADVERSARIAL_REVIEW, SCRIPT_RUNNER];

export const PAGE_TABS = [
    { id: 'findings', label: 'FINDINGS', needs: SHARED_MEMORY, about: 'Bugs that agents found outside their own task, for you to decide.' },
    { id: 'lessons', label: 'LESSONS', needs: LEAD_LESSONS, about: 'What finished LEAD runs taught, for you to keep or drop.' },
    { id: 'reviews', label: 'REVIEWS', needs: ADVERSARIAL_REVIEW, about: 'Reports from a second model that tried to prove work wrong.' },
    { id: 'memory', label: 'MEMORY', needs: SHARED_MEMORY, about: 'The notes that the rack’s agents share.' },
    { id: 'trial', label: 'TRIAL', needs: SCRIPT_RUNNER, about: 'Sessions with the script runner beside sessions without it.' },
    { id: 'script-runs', label: 'SCRIPT RUNS', needs: SCRIPT_RUNNER, about: 'The scripts that sessions ran lately.' },
] as const;

export type PageTab = (typeof PAGE_TABS)[number];
export type PageTabId = PageTab['id'];

/** `location.hash` → the tab it names, on or off, or null. */
export function tab_in_hash(hash: string): PageTabId | null {
    const name = hash.replace(/^#/, '').toLowerCase();
    return PAGE_TABS.find((tab) => tab.id === name)?.id ?? null;
}

/** The tabs whose switch is on, in the page's order. */
export function tabs_on(on: readonly string[]): PageTab[] {
    return PAGE_TABS.filter((tab) => on.includes(tab.needs.key));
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
