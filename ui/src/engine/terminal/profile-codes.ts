/** Assign before filtering paused or unavailable accounts. No usage or launch preference
 *  affects the order. After P9 come PA…PZ, then Q1. Shells have their own terminal mark. */
export function profile_codes(profiles: readonly { id: string; kind: string }[]): Map<string, string> {
    const suffixes = '123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ';
    const prefixes = 'PQRSTUVWXYZABCDEFGHIJKLMNO0123456789';
    const codes = new Map<string, string>();
    let index = 0;
    for (const profile of profiles) {
        if (profile.kind === 'shell') continue;
        const prefix = prefixes[Math.floor(index / suffixes.length)];
        if (!prefix) break;
        codes.set(profile.id, prefix + suffixes[index % suffixes.length]);
        index++;
    }
    return codes;
}
