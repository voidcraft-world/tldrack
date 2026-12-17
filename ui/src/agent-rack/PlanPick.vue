<script setup lang="ts">
/**
 * The plan slot for a lead that has no plan yet: one line, and the door to the PLANS page.
 *
 * A coordinator started from the rack opens by asking for a plan. This is where the operator
 * finds one: PLANS lists every plan the rack knows, starts a lead on one, and asks a session to write
 * or convert one. It is drawn only for a lead with no run, in the canvas pane, and it goes the moment
 * the run starts and the PLAN card (`PlanCard.vue`) takes the slot. Any other row with no plan gets
 * nothing: never an empty box. Placement: owned by `AgentRackComponent.vue` — see the note there.
 */
import './rack-card.css';
import { PLANS_PAGE } from '../config/pages.ts';

function open_plans(): void {
    window.open(new URL(PLANS_PAGE, window.location.href).href, 'tldrack-plans');
}
</script>

<template>
    <section class="pick rack-card" aria-label="This coordinator has no plan yet" @click.stop>
        <span class="pick__tag fui-techtext">PLAN</span>
        <span class="pick__words">none yet</span>
        <button
            type="button"
            class="pick__btn"
            title="Open PLANS: every plan the rack knows. Copy one's path for this coordinator, or ask a session to write or convert one"
            @click.stop="open_plans"
        >
            PICK OR IMPORT ONE ↗
        </button>
    </section>
</template>

<style scoped>
.pick {
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 8px;
    color: var(--rack-muted, #b5bdc6);
}
.pick__tag {
    font-size: 0.68rem;
    letter-spacing: 0.12em;
}
.pick__btn {
    min-height: 24px;
    padding: 0 8px;
    color: var(--color-accent-green, #93ffd4);
    background: none;
    border: 1px solid rgba(244, 247, 255, 0.22);
    border-radius: 3px;
    cursor: pointer;
    font:
        0.72rem ui-monospace,
        'SF Mono',
        Menlo,
        monospace;
    letter-spacing: 0.06em;
}
.pick__btn:hover {
    border-color: rgba(244, 247, 255, 0.5);
}
@media (pointer: coarse) {
    .pick__btn {
        min-height: 44px;
        padding: 0 12px;
    }
}
</style>
