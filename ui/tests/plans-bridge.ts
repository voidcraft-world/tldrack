/**
 * A bridge's `GET /plans` over the plans a test holds, for the unit and the component tests of the PLANS page: every plan whole, the
 * light list and one plan by its key. A plan's revision moves when the test changes the plan. The bridge's own answers, which
 * these follow: `answers` in `schemas/tests/fixtures/plan-vectors.json`.
 */
import { PLAN_DETAIL_FORMAT, PLAN_LIST_FORMAT } from '@tldrack/schemas/plan.ts';

export type Mirrored = Record<string, any>;

export function plans_bridge(plans: () => readonly Mirrored[]) {
    const seen = new Map<string, { text: string; at: number }>();
    /** What was asked since the last time this was read: `list`, or a plan's key. */
    let asked: string[] = [];
    /** `old`: a bridge that knows no smaller answer. `down`: it does not answer; `bodies_down`: not for one plan. `forgot`: gone
     *  from the bridge, though the last list had them. */
    const now = { old: false, down: false, bodies_down: false, forgot: new Set<string>() };
    let waiting: (() => void)[] | null = null;

    function revision(plan: Mirrored): string {
        const text = JSON.stringify(plan);
        const before = seen.get(plan.key);
        if (before?.text !== text) seen.set(plan.key, { text, at: (before?.at ?? 0) + 1 });
        return `${plan.key}-${seen.get(plan.key)!.at}`;
    }
    function row({ plan, view, ...rest }: Mirrored): Mirrored {
        return { directory: rest.path.slice(0, rest.path.lastIndexOf('/')), completed_at: null, ...rest, title: plan.title, progress: view.progress };
    }
    function answer(query: URLSearchParams): Mirrored {
        const [key, known] = [query.get('key'), query.get('known')];
        if (now.old) return { plans: plans() };
        if (key) {
            const plan = now.forgot.has(key) ? undefined : plans().find((one) => one.key === key);
            const told = { format: PLAN_DETAIL_FORMAT, key, revision: plan ? revision(plan) : null };
            return plan && known === told.revision ? { ...told, unchanged: true } : { ...told, plan: plan ?? null };
        }
        const rows = plans().map((plan) => ({ ...row(plan), revision: revision(plan) }));
        const whole = { format: PLAN_LIST_FORMAT, revision: `${rows.length}:${rows.reduce((sum, one) => sum + seen.get((one as Mirrored).key)!.at, 0)}` };
        return known === whole.revision ? { ...whole, unchanged: true } : { ...whole, plans: rows };
    }

    return {
        now,
        asked: () => {
            const said = asked;
            asked = [];
            return said;
        },
        /** Each answer is made as it is when it is asked for, and from now on one for a single plan waits for `release`. */
        hold: () => (waiting = []),
        /** Let the held answer number `at` go, or every one from now on. */
        release: (at?: number) => {
            const held = waiting ?? [];
            if (at === undefined) waiting = null;
            for (const go of at === undefined ? held : [held[at]!]) go();
        },
        respond: async (input: Parameters<typeof fetch>[0]): Promise<Response> => {
            const { searchParams } = new URL(String(input), 'http://bridge');
            const key = searchParams.get('key');
            asked.push(key ?? 'list');
            if (now.down || (key && now.bodies_down)) return new Response(null, { status: 503 });
            const text = JSON.stringify(answer(searchParams));
            if (key && waiting) await new Promise<void>((resolve) => waiting!.push(resolve));
            return new Response(text, { headers: { 'Content-Type': 'application/json' } });
        },
    };
}
