import { inject, provide, reactive, type InjectionKey } from 'vue';
import type { MapIdeaDecision, MapRequestInput } from '@tldrack/schemas/project-map.ts';

export type IdeaPress =
    Extract<MapRequestInput, { op: 'edit' | 'decide' }> | (Extract<MapRequestInput, { op: 'pin' | 'propose' }> & { op: 'pin' });
export type IdeaAction = MapIdeaDecision | 'pin' | 'edit';
export interface Draft {
    action: IdeaAction;
    rev?: number;
    fields: Partial<Record<'title' | 'detail' | 'test' | 'owner' | 'reason' | 'revisit' | 'holds', string>>;
    sent?: IdeaPress;
}

// reset_details unmounts the entire path while hidden. Keep only the operator's inputs
// and any unacknowledged press in this page, never a cached record or source excerpt.
export const proposal_drafts = new Map<string, string>();
const key: InjectionKey<Map<string, Draft>> = Symbol('idea drafts');
export function provide_idea_drafts() {
    const drafts = reactive(new Map<string, Draft>());
    provide(key, drafts);
    return drafts;
}
export function use_idea_drafts() {
    return inject(key, () => reactive(new Map<string, Draft>()), true);
}
