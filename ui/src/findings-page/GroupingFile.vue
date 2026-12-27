<script setup lang="ts">
/**
 * A grouping file that the operator picked, above the list (`ProblemsTab.vue`): each group with its descriptions and what
 * would change, and one press that applies them. The format, what is refused and the order of sending: owned by
 * `grouping-file.ts` — see the notes there.
 *
 * NOTHING IS SENT BEFORE APPLY, AND THE FILE NEVER IS. It is read here, once, and is forgotten with this component. One mount
 * is one file.
 *
 * Every text here is from the file or from some session: interpolated, never bound as HTML. Only `SafeLink.vue` makes an
 * address.
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';

import type { FindingsCommand, FindingsOutcome } from '../agent-rack/findings-client.ts';
import { STATE_WORDS } from '../agent-rack/findings-view.ts';
import {
    GROUPING_FILE_MAX_BYTES,
    applied_line,
    apply_groups,
    check_grouping,
    read_grouping,
    type Applied,
    type CheckedGroup,
    type ReadGrouping,
} from './grouping-file.ts';
import { counted, fix_text, type Problem } from './problems-view.ts';
import SafeLink from './SafeLink.vue';

const props = defineProps<{
    file: File;
    problems: readonly Problem[];
    /** Every finding was read. Before that an id that is missing is not yet unknown. */
    whole: boolean;
    /** A press is out, from here or from elsewhere on the page. */
    sending: boolean;
    /** One press, until it is settled; null when it was not sent. */
    send: (command: FindingsCommand) => Promise<FindingsOutcome | null>;
}>();
const emit = defineEmits<{ close: [] }>();

let gone = false;
onBeforeUnmount(() => (gone = true));

const read = shallowRef<ReadGrouping | null>(null);
onMounted(async () => {
    if (props.file.size > GROUPING_FILE_MAX_BYTES) {
        read.value = { ok: false, error: 'This file is over 1 MB, which is too long for a grouping file.' };
        return;
    }
    try {
        read.value = read_grouping(await props.file.text());
    } catch {
        read.value = { ok: false, error: 'This file could not be read. Pick it again.' };
    }
});

const groups = computed(() => (read.value?.ok && props.whole ? check_grouping(read.value.groups, props.problems) : null));
const of_standing = (standing: CheckedGroup['standing']): CheckedGroup[] =>
    (groups.value ?? []).filter((group) => group.standing === standing);
const ready = computed(() => of_standing('ready'));
const refused = computed(() => of_standing('refused'));
const applied = computed(() => of_standing('applied'));
const rows_now = computed(() => ready.value.reduce((sum, { joins }) => sum + joins, 0));

/** The group being sent. */
const at = ref<number | null>(null);
const result = shallowRef<Applied | null>(null);
async function apply(): Promise<void> {
    if (at.value !== null || props.sending || groups.value === null) return;
    result.value = null;
    const send = async (command: FindingsCommand): Promise<FindingsOutcome | null> => (gone ? null : props.send(command));
    result.value = await apply_groups(groups.value, send, (number) => (at.value = number));
    at.value = null;
}

const STANDING = { ready: 'Not applied', applied: 'Applied', refused: 'Will not be applied' } as const;
const one_line = (text: string): string => text.replace(/\s+/g, ' ').slice(0, 300);
</script>

<template>
    <section class="grouping" aria-label="Grouping file">
        <header class="grouping__head">
            <h3 class="grouping__title">GROUPING FILE · {{ file.name }}</h3>
            <button type="button" class="rack-panel-action" data-act="close-file" :disabled="at !== null" @click="emit('close')">
                CLOSE
            </button>
        </header>

        <template v-if="read && !read.ok">
            <p class="grouping__note grouping__note--bad" role="alert">{{ read.error }}</p>
            <p class="grouping__note">
                It looks like this, and "fix" may be left out:
                <code>{"groups": [{"head": "f-…", "members": ["f-…", "f-…"], "fix": "https://…"}]}</code>
            </p>
        </template>
        <p v-else-if="!groups" class="grouping__note" role="status">
            {{ read ? 'Every finding has to be read before this file can be checked…' : 'reading the file…' }}
        </p>
        <template v-else>
            <div class="grouping__acts">
                <button
                    v-if="ready.length || at !== null"
                    type="button"
                    class="rack-panel-action grouping__apply"
                    data-act="apply"
                    :disabled="sending || at !== null"
                    @click="apply"
                >
                    APPLY {{ counted(ready.length, 'GROUP').toUpperCase() }}
                </button>
                <p class="grouping__note grouping__sum" role="status">
                    <template v-if="at !== null">Applying group {{ at }}…</template>
                    <template v-else>
                        <template v-if="ready.length">{{ counted(rows_now, 'row') }} would become {{ ready.length }}. </template>
                        <template v-if="applied.length && !result">{{ counted(applied.length, 'group') }} applied. </template>
                        <template v-if="refused.length">
                            {{ counted(refused.length, 'group') }} will not be applied:
                            {{ refused.map(({ number }) => number).join(', ') }}.
                        </template>
                    </template>
                </p>
            </div>
            <p v-if="result" class="grouping__note grouping__said" :class="{ 'grouping__note--warn': result.stopped }" role="status">
                {{ applied_line(result) }}
            </p>

            <ol class="grouping__groups">
                <li v-for="group in groups" :key="group.number" class="grouping__group" :data-group="group.number">
                    <!-- What is applied needs no more reading, and the rows that it made are below. -->
                    <details :open="group.standing !== 'applied'">
                        <summary class="grouping__name" :data-standing="group.standing">
                            GROUP {{ group.number }} · {{ STANDING[group.standing]
                            }}{{ group.standing === 'ready' && group.joins > 1 ? ` · ${group.joins} rows become one` : '' }}
                        </summary>
                        <p v-if="group.error" class="grouping__note grouping__note--bad">{{ group.error }}</p>
                        <ul class="grouping__rows">
                            <li v-for="row in group.rows" :key="row.id" class="grouping__row">
                                <span v-if="row.finding" class="grouping__line">{{ one_line(row.finding.description) }}</span>
                                <span class="grouping__meta" :class="{ 'grouping__note--bad': row.bad }">
                                    {{ row.id }} {{ row.says }}{{ row.finding ? ` · ${STATE_WORDS[row.finding.state]}` : '' }}
                                </span>
                            </li>
                            <li v-if="group.fix" class="grouping__row grouping__meta">
                                The fix <SafeLink :text="group.fix.ref" :label="fix_text(group.fix.ref)" /> {{ group.fix.says }}
                            </li>
                        </ul>
                    </details>
                </li>
            </ol>
        </template>
    </section>
</template>

<style scoped>
.grouping {
    margin: 8px 0 14px;
    padding: 10px 14px;
    border: 1px solid color-mix(in srgb, var(--fui-accent) 55%, transparent);
    border-radius: 4px;
    background: var(--rack-surface);
}
.grouping__head,
.grouping__acts {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 12px;
}
.grouping__head {
    justify-content: space-between;
}
.grouping__title,
.grouping__name {
    margin: 0;
    font-size: 1em;
    font-weight: 600;
    overflow-wrap: anywhere;
}
.grouping__name {
    cursor: pointer;
}
.grouping__apply {
    border-color: var(--fui-accent);
    color: var(--rack-text);
}
.grouping__note {
    margin: 6px 0;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.grouping__note--warn {
    color: var(--fui-warn);
}
.grouping__note--bad {
    color: var(--fui-bad, #ff7b72);
}
.grouping__groups,
.grouping__rows {
    margin: 0;
    padding: 0;
    list-style: none;
}
.grouping__group {
    padding: 10px 0;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.grouping__name[data-standing='applied'] {
    color: var(--color-accent-green, #93ffd4);
}
.grouping__name[data-standing='refused'] {
    color: var(--fui-bad, #ff7b72);
}
.grouping__row {
    padding: 4px 0 0 14px;
    overflow-wrap: anywhere;
}
.grouping__line {
    display: block;
    line-height: 1.4;
}
.grouping__meta {
    font-size: 0.85em;
}
.grouping__meta:not(.grouping__note--bad) {
    color: var(--rack-muted);
}
</style>
