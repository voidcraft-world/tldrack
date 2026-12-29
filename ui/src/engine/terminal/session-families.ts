import type { PlaybookGroup } from '@tldrack/schemas/playbook-session.ts';
import type { RackInput, RackSession } from './multi-terminal-layout.ts';

export interface SessionNode {
    id: string;
    entry: RackSession;
    /** No session is behind this node: its parent is closed, or it is the head of a playbook's sessions (`playbook_group`
     *  on its `entry`). */
    missing: boolean;
    children: SessionNode[];
    count: number;
    attention: number;
    plan_handoff?: true;
    rank: number;
}

/** A node with no session behind it, for its children to stand under. */
function context_node(id: string, entry: Partial<RackSession>): SessionNode {
    return {
        id,
        missing: true,
        children: [],
        count: 0,
        attention: 0,
        rank: Number.MAX_SAFE_INTEGER,
        entry: { session: id, state: 'unknown', live: false, ...entry },
    };
}

/** What a playbook's head says beside its title: how far its run is, in the chip a plan has. */
function group_progress({ title, run }: PlaybookGroup): Pick<RackSession, 'progress'> {
    return run?.total ? { progress: { source: 'plan', done: run.done, total: run.total, current: null, title } } : {};
}

/** One forest for list and graph. Missing parents get a context node; cycles
 * are cut deterministically and duplicate identities never steal children.
 * Family urgency is recursive, so a grandchild can lift its entire family.
 *
 * A PLAYBOOK HAS NO SESSION OF ITS OWN: the engine starts its steps, and a chat about it is started from its board. So all of
 * them stand under a head the page makes (`playbook:P-…`), and each keeps its place while the others come and go. One that
 * another session started stays under that session.
 */
export function session_families(
    sessions: readonly RackSession[],
    rank: (entry: RackSession) => number,
    handoffs?: Pick<RackInput, 'lead' | 'plans'>
): SessionNode[] {
    const nodes = new Map<string, SessionNode>();
    const by_identity = new Map<string, SessionNode>();
    const duplicate_ids = new Set<string>();
    for (const entry of [...sessions].sort((a, b) => a.session.localeCompare(b.session))) {
        const id = entry.lineage?.id ?? `session:${entry.session}`;
        const node: SessionNode = {
            id,
            entry,
            missing: false,
            children: [],
            count: 1,
            attention: Number(entry.live && entry.state === 'attention'),
            rank: rank(entry),
        };
        if (nodes.has(id)) {
            duplicate_ids.add(id);
            node.id = `session:${entry.session}`;
        }
        nodes.set(node.id, node);
        if (entry.lineage) by_identity.set(id, node);
    }
    for (const id of duplicate_ids) by_identity.delete(id);
    const parents = new Map<string, string>();
    // Resolve only the original sessions. The loop can insert missing parents.
    const sessions_by_id = Array.from(nodes.values());
    for (const node of sessions_by_id) {
        const parent_id = node.entry.lineage?.parent_id;
        if (!parent_id || parent_id === node.id || duplicate_ids.has(parent_id)) continue;
        let parent = by_identity.get(parent_id);
        if (!parent) {
            parent = nodes.get(`missing:${parent_id}`);
            if (!parent) {
                parent = context_node(`missing:${parent_id}`, {
                    auto_name: node.entry.lineage?.parent_name ?? 'Parent session',
                    repo: node.entry.repo,
                    cwd: node.entry.cwd,
                });
                nodes.set(parent.id, parent);
            }
        }
        let ancestor: string | undefined = parent.id;
        while (ancestor && ancestor !== node.id) ancestor = parents.get(ancestor);
        if (ancestor === node.id) continue;
        parents.set(node.id, parent.id);
        parent.children.push(node);
    }
    for (const node of sessions_by_id) {
        const group = node.entry.playbook_group;
        if (!group || parents.has(node.id)) continue;
        const id = `playbook:${group.playbook}`;
        let head = nodes.get(id);
        if (!head) {
            const { repo, cwd } = node.entry;
            head = context_node(id, { auto_name: group.title, repo, cwd, playbook_group: group, ...group_progress(group) });
            nodes.set(id, head);
        }
        parents.set(node.id, id);
        head.children.push(node);
    }
    // Only the list shows a handoff. Join two live roots for this render, leaving the coordinator's
    // real lineage intact so closing the planner never leaves a 'parent closed' row. A coordinator
    // also pushes the plan, so neither the first nor the latest follower identifies its planner.
    if (handoffs?.plans && handoffs.lead) {
        for (const lead of sessions_by_id) {
            const run_id = lead.entry.lead?.run;
            if (!run_id || !lead.entry.live || parents.has(lead.id)) continue;
            const run = handoffs.lead.runs.find((r) => r.id === run_id);
            if (!run?.plan_key || run.state !== 'open' || !run.lead_live || run.lead_session !== lead.entry.session) continue;
            const plan = handoffs.plans.plans.find((p) => p.key === run.plan_key);
            const planners = plan?.followers.map((id) => by_identity.get(id)).filter((node) => node?.entry.lineage?.purpose === 'plan');
            const planner = planners?.length === 1 ? planners[0] : undefined;
            if (!planner || parents.has(planner.id) || planner.children.length) continue;
            const author = planner.entry;
            if (!author.live || author.lead || author.worker || author.paused || lead.entry.paused) continue;
            planner.plan_handoff = true;
            parents.set(lead.id, planner.id);
            planner.children.push(lead);
        }
    }
    const compare = (a: SessionNode, b: SessionNode): number => a.rank - b.rank || a.entry.session.localeCompare(b.entry.session);
    const fold = (node: SessionNode): void => {
        for (const child of node.children) {
            fold(child);
            node.count += child.count;
            node.attention += child.attention;
            node.rank = Math.min(node.rank, child.rank);
        }
        node.children.sort(compare);
    };
    const roots = [...nodes.values()].filter((node) => !parents.has(node.id));
    roots.forEach(fold);
    return roots.sort(compare);
}

export interface FamilyPosition {
    node: SessionNode;
    depth: number;
    ancestors: string[];
}

export function flatten_family(root: SessionNode): FamilyPosition[] {
    const result: FamilyPosition[] = [];
    const visit = (node: SessionNode, ancestors: string[]): void => {
        result.push({ node, depth: ancestors.length, ancestors });
        for (const child of node.children) visit(child, [...ancestors, node.id]);
    };
    visit(root, []);
    return result;
}

/** Soft row budget: never cut a family in half, and always show the first. */
export function visible_families(roots: SessionNode[], limit: number): SessionNode[] {
    const shown: SessionNode[] = [];
    let count = 0;
    for (const root of roots) {
        if (count >= Math.max(1, limit)) break;
        shown.push(root);
        count += root.count;
    }
    return shown;
}
