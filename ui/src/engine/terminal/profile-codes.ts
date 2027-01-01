type Account = { id: string; kind: string; paused?: boolean };

export function ordered_profiles<T extends Account>(profiles: readonly T[], order?: readonly string[]): readonly T[] {
    if (!order?.length) return profiles;
    const rank = new Map(order.map((id, index) => [id, index]));
    return [...profiles].sort((a, b) => (rank.get(a.id) ?? order.length) - (rank.get(b.id) ?? order.length));
}

/** A pause or resume can reach the rack before the next snapshot. */
export function is_profile_paused(profile: Account, paused?: readonly string[]): boolean {
    return paused?.includes(profile.id) ?? profile.paused === true;
}

/** Number the launcher first, then paused accounts so their existing sessions still have
 *  distinct codes. Keep display order within each group. After P9 come PA…PZ, then Q1. */
export function profile_codes(profiles: readonly Account[], paused?: readonly string[]): Map<string, string> {
    const active: string[] = [];
    const inactive: string[] = [];
    for (const profile of profiles) {
        if (profile.kind === 'shell') continue;
        const group = is_profile_paused(profile, paused) ? inactive : active;
        group.push(profile.id);
    }

    const suffixes = '123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ';
    const prefixes = 'PQRSTUVWXYZABCDEFGHIJKLMNO0123456789';
    const codes = new Map<string, string>();
    for (const [index, id] of active.concat(inactive).entries()) {
        const prefix = prefixes[Math.floor(index / suffixes.length)];
        if (!prefix) break;
        codes.set(id, prefix + suffixes[index % suffixes.length]);
    }
    return codes;
}
