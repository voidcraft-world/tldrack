<template>
    <p class="st-card__about">Pause a profile to hide it from Launch and Auto. Existing sessions stay available.</p>
    <p v-if="order.length > 1" class="st-card__about">
        Drag profiles into order or choose a position. Active profiles get the first numbers. Auto and the default stay the same.
    </p>
    <p v-if="error || availability?.error" role="alert">{{ error || availability?.error }}</p>
    <p v-if="!profiles.length" role="status">{{ loading ? 'Reading profiles…' : 'No launch profiles available.' }}</p>
    <section v-else class="fui-panel st-card" v-on="reorder.events">
        <div v-for="profile in profiles" :key="profile.id" :class="['st-account', reorder.marker(profile.id)]">
            <select
                v-if="order.length > 1 && order.includes(profile.id)"
                :data-setting="`profile.${profile.id}.position`"
                :aria-label="`Display position for ${profile.label}`"
                :value="order.indexOf(profile.id) + 1"
                :disabled="!can_move"
                @change="choose_position(profile.id, $event)"
            >
                <option v-for="position in order.length" :key="position" :value="position">Position {{ position }}</option>
            </select>
            <div class="st-info" :data-profile-id="can_move && order.includes(profile.id) ? profile.id : undefined">
                <strong
                    ><span v-if="codes.has(profile.id)">{{ codes.get(profile.id) }} · </span>{{ profile.label }}</strong
                >
                <span class="st-badge">{{ paused(profile) ? 'Paused' : !profile.cli_found ? 'CLI missing' : 'Active' }}</span>
                <p>
                    {{ profile.kind }} · {{ weekly(profile) }} <span v-if="profile.model_label">· {{ profile.model_label }}</span>
                </p>
            </div>
            <button v-if="['claude', 'codex'].includes(profile.kind)" class="board-btn" @click="emit('models', profile.id)">Model</button>
            <button
                class="board-btn"
                :data-setting="`profile.${profile.id}.paused`"
                :disabled="loading || !availability || !!availability.error || !!bridge.down.value"
                @click="save({ profile: profile.id, paused: !paused(profile) })"
            >
                {{ paused(profile) ? 'Resume' : 'Pause' }}
            </button>
        </div>
    </section>
    <div class="st-sample">
        <strong>Available for launch</strong>
        <div class="st-picks">
            <span v-for="profile in available" :key="profile.id" class="st-badge">{{ profile.label }}</span>
            <span v-if="!available.length">No active profiles with an installed CLI.</span>
        </div>
    </div>
    <button class="board-btn" :disabled="loading" @click="load">Refresh profiles</button>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import { use_profile_drag } from '../agent-rack/use-profile-drag.ts';
import { is_profile_paused, ordered_profiles, profile_codes } from '../engine/terminal/profile-codes.ts';
import { z } from 'zod';
import { profile_availability_schema } from '../agent-rack/profile-availability-client.ts';
import { bridge_read, bridge_write } from './bridge-call.ts';
import { use_reload } from './page-bridge.ts';

const account = z.object({
    id: z.string().regex(/^[a-z0-9][a-z0-9-]{0,31}$/),
    label: z.string().max(10),
    kind: z.string().max(32),
    paused: z.boolean().optional(),
    cli_found: z.boolean(),
    model_label: z.string().nullish(),
    standing: z.object({ state: z.string() }).nullish(),
    usage: z.object({ seven_day: z.object({ used_percentage: z.number().nullish() }).nullish() }).nullish(),
});
type ProfileInfo = z.infer<typeof account>;

const emit = defineEmits<{ models: [id: string] }>();
const accounts = ref<ProfileInfo[]>([]);
const availability = ref<z.infer<typeof profile_availability_schema>>();
const order = computed(() => availability.value?.order ?? []);
const profiles = computed(() => ordered_profiles(accounts.value, order.value));
const codes = computed(() => profile_codes(profiles.value, availability.value?.paused));
const loading = ref(false);
const error = ref('');
const route = '/profile-availability';
const bridge = use_reload(() => void load());
const available = computed(() => profiles.value.filter((profile) => profile.cli_found && !paused(profile)));

const can_move = computed(() => order.value.length > 1 && !loading.value && !availability.value?.error && !bridge.down.value);
const reorder = use_profile_drag(
    () => order.value,
    (from, to) => {
        if (can_move.value) void save({ profile: from, position: order.value.indexOf(to) + 1 });
    }
);
function choose_position(id: string, event: Event): void {
    const select = event.target as HTMLSelectElement;
    const position = Number(select.value);
    select.value = String(order.value.indexOf(id) + 1);
    void save({ profile: id, position });
}
function paused(profile: ProfileInfo): boolean {
    return is_profile_paused(profile, availability.value?.paused);
}
function weekly(profile: ProfileInfo): string {
    if (profile.standing?.state === 'out') return 'Account unavailable';
    const used = profile.usage?.seven_day?.used_percentage;
    return used == null ? 'Weekly usage unavailable' : Math.round(used) + '% used this week';
}
async function load(): Promise<void> {
    if (loading.value) return;
    loading.value = true;
    const [snapshot, state] = await Promise.all([
        bridge_read('/snapshot', z.object({ profiles: z.array(account) }), 'launch profiles'),
        bridge_read(route, profile_availability_schema, 'profile availability'),
    ]);
    bridge.note(!snapshot.ok && snapshot.kind === 'unreachable' ? snapshot : state);
    loading.value = false;
    if (snapshot.ok) accounts.value = snapshot.data.profiles;
    availability.value = state.ok && snapshot.ok ? state.data : undefined;
    error.value = !snapshot.ok ? snapshot.error : !state.ok ? state.error : '';
}
async function save(body: { profile: string; paused: boolean } | { profile: string; position: number }): Promise<void> {
    if (loading.value) return;
    loading.value = true;
    const result = bridge.note(await bridge_write(route, body, profile_availability_schema, 'profile availability'));
    if (result.ok) availability.value = result.data;
    error.value = result.ok ? '' : result.error;
    loading.value = false;
}
</script>

<style scoped>
.st-info[data-profile-id] {
    cursor: grab;
    user-select: none;
    touch-action: none;
}
.st-info[data-profile-id]::before {
    content: '⠿';
    margin-right: 6px;
    opacity: 0.65;
}
.profile-dragging {
    opacity: 0.5;
}
.profile-before {
    box-shadow: inset 0 3px var(--color-accent-green, #93ffd4);
}
.profile-after {
    box-shadow: inset 0 -3px var(--color-accent-green, #93ffd4);
}
</style>
