import { onBeforeUnmount, ref, shallowRef, watch, type Ref } from 'vue';
import type { MapTreeReply } from '@tldrack/schemas/project-map.ts';
import type { MapTriedArea, MapTriedRow } from '@tldrack/schemas/map-tried.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { on_local_access_change } from '../engine/terminal/local-network-gate.ts';
import { use_section_switches } from '../findings-page/section-switches.ts';
import { send_map } from './client.ts';
import { same_selection } from './selection.ts';

const switches = ['project_map', 'shared_memory', 'adversarial_review', 'lead_lessons'];

async function read_tried({ page }: MapTreeReply, signal: AbortSignal) {
    const { MAP_TRIED_OPS, map_tried_request_schema, map_tried_reply_schema } = await import('@tldrack/schemas/map-tried.ts');
    signal.throwIfAborted();
    const request = map_tried_request_schema.safeParse({ op: 'tried', ...page.selection, rev: page.rev });
    if (!request.success) return;
    const reply = map_tried_reply_schema.safeParse(await send_map(request.data, MAP_TRIED_OPS.tried === 'operator', signal));
    if (!reply.success || reply.data.rev !== page.rev || !same_selection(reply.data.selection, page.selection)) return;

    const sources = new Map(page.sources.map((source) => [source.id, source]));
    const by_source = new Map<string, MapTriedRow[]>();
    for (const row of reply.data.rows) {
        const kind = sources.get(row.about)?.locator.kind;
        if (kind !== 'step' && kind !== 'run') return;
        if (row.citations.some(({ source }) => source !== null && !sources.has(source))) return;
        const rows = by_source.get(row.about) ?? [];
        rows.push(row);
        by_source.set(row.about, rows);
    }
    return { by_source, sources, coverage: reply.data.coverage, cut: reply.data.cut };
}

// A finding can come through a review, and a lesson through a finding. On a switch change discard the whole answer
// and let the bridge decide what remains visible (bridge/tldrack/project_map/visibility.py).
export function use_tried(tree: Ref<MapTreeReply | undefined>) {
    const tried = shallowRef<Awaited<ReturnType<typeof read_tried>>>();
    const { on, asked } = use_section_switches((path) => bridge_origin() + path, switches);
    const access = ref(true);
    const stop = on_local_access_change((state) => {
        access.value = state === 'open';
    });
    onBeforeUnmount(stop);
    watch(
        [tree, on, asked, access],
        async ([path, enabled, ready, allowed], _, cleanup) => {
            if (!path || !allowed || !ready || (enabled && !enabled.includes('project_map')) || document.hidden) return;
            const pending = new AbortController();
            cleanup(() => {
                pending.abort();
                tried.value = undefined;
            });
            try {
                const answer = await read_tried(path, pending.signal);
                if (!pending.signal.aborted && !document.hidden) tried.value = answer;
            } catch {
                // An older bridge, a refusal or a failed read leaves the path alone.
            }
        },
        { flush: 'post' }
    );
    return tried;
}

export function tried_coverage({ kind, reason }: MapTriedArea): string {
    const words = {
        limit: 'partial · limit reached',
        older_unread: 'older entries not checked',
        none_recorded: 'none recorded',
        removed: 'removed',
        off: 'off',
        no_scoped_read: 'cannot check this project alone',
        unproven_scope: 'project match unconfirmed',
        unreadable: 'could not read',
        not_checked: 'not checked',
    };
    return kind + 's · ' + (reason ? words[reason] : 'checked');
}
