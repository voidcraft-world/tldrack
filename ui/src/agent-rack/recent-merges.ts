import type { LeadRun } from './lead-client.ts';

/** Verification can precede close. Neither step order nor PR number says which merge was seen last. */
export function recent_merges(run: LeadRun) {
    const merges = run.steps.flatMap(({ kind, title, step_id, merge_proof }) => {
        if (kind !== 'change' || !merge_proof) return [];
        const { url, at } = merge_proof;
        return [{ title: title || step_id, url, at }];
    });
    merges.sort((a, b) => (b.at ?? 0) - (a.at ?? 0));
    const seen = new Set<string>();
    return merges.filter(({ url }) => {
        const key = url.toLowerCase();
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
}
