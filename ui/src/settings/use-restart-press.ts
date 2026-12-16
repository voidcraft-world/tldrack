/**
 * RESTART BRIDGE as one press, for every card that offers it: the head of PLUGINS, and a SETUP
 * check whose fix ends in a restart. One owner, so the two cards cannot differ in how the press is
 * armed, what it asks, or what a refusal turns the button into.
 *
 * The rules are pure and live with the PLUGINS tab's data (`plugin-rows.ts`: `restart_door`,
 * `restart_label`, `restart_tip`, `refusal_words`); the restart itself is the bridge's (`POST
 * /update`, action `restart`: owned by `bridge/tldrack/update.py`). This file only holds the
 * state between them: the shared update view, the arm, and the bridge's no to this card's press.
 *
 * TWO PRESSES. The first arms (`armed`), the second asks the bridge. The arm is the card's own
 * latch, handed in, so a card has one armed button at a time; a restart that can no longer be
 * pressed (a run started, the bridge can only be restarted by hand) drops its arm.
 *
 * A REFUSAL STANDS UNTIL THE NEXT PRESS OR THE NEXT PROCESS (`refused`). A bridge that predates the
 * action answers 400; the card then shows the command (`door` is `command`). A new `boot_id` is a
 * new bridge, and the old answer no longer describes it.
 */
import { computed, ref, watch, type ComputedRef, type Ref, type ShallowRef } from 'vue';

import { armed_note } from './armed-notes.ts';
import type { StatusNote } from './status-notes.ts';
import type { ArmedAction } from '../composables/useArmedAction.ts';
import { in_flight, type UpdateState } from '../update/update-status.ts';
import { useUpdateStatus } from '../update/useUpdateStatus.ts';
import {
    SO_SWITCHES_APPLY,
    refusal_words,
    restart_consequence,
    restart_door,
    restart_label,
    restart_tip,
    type RestartDoor,
} from './plugin-rows.ts';

/** The restart's key in a card's arm, and its action word on the wire. */
export const RESTART = 'restart';

export interface RestartPress {
    /** The shared update view: what the press came to is read from it. */
    state: Readonly<ShallowRef<UpdateState>>;
    /** A check, an update or a restart is going: nothing else may be pressed. */
    flying: ComputedRef<boolean>;
    /** A button, the command to copy, or nothing yet. */
    door: ComputedRef<RestartDoor>;
    armed: ComputedRef<boolean>;
    label: ComputedRef<string>;
    /** The button's title. */
    tip: ComputedRef<string>;
    /** What the second press does, for the card's armed line. */
    consequence: string;
    /** The bridge's no to this card's own press, as the sentence to show; null otherwise. */
    refused: Ref<string | null>;
    /** One press of the button: arms, or fires when armed. */
    press: () => void;
}

export interface RestartPressOptions {
    /** The card's own arm. */
    arm: ArmedAction;
    /** The bridge gave the card no load state (`plugin-rows.ts` `load_unsaid`): the command, never a button. */
    unsaid?: () => boolean;
    /** What the restart is for on this card, to finish "Restarts the bridge in place, …". */
    so_that?: string;
}

export function use_restart_press(options: RestartPressOptions): RestartPress {
    const { arm } = options;
    const so_that = options.so_that ?? SO_SWITCHES_APPLY;
    const update = useUpdateStatus();
    const state = update.state;
    const refused = ref<string | null>(null);

    const flying = computed(() => in_flight(state.value));
    const door = computed(() => restart_door(state.value, refused.value, options.unsaid?.() ?? false));
    const armed = computed(() => arm.armed.value === RESTART);
    const label = computed(() => restart_label(state.value, armed.value));
    const tip = computed(() => restart_tip(flying.value, armed.value, so_that));

    function fire(): void {
        refused.value = null;
        void update.press(RESTART).then(() => {
            // A press the bridge refused started nothing (`update-status.ts` `after_reply`), and its sentence is the press's answer.
            const now = state.value;
            refused.value =
                now.run === null && now.finished === null && now.press_error !== null
                    ? refusal_words(now.press_status, now.press_error)
                    : null;
        });
    }

    // An armed restart must not outlive a button that can be pressed.
    watch(
        () => door.value === 'button' && !flying.value,
        (pressable) => {
            if (!pressable && armed.value) arm.disarm();
        }
    );
    // A new process is a new answer: a refusal from the one before it no longer describes this bridge.
    watch(
        () => state.value.view?.boot_id ?? null,
        () => {
            refused.value = null;
        }
    );

    return {
        state,
        flying,
        door,
        armed,
        label,
        tip,
        consequence: restart_consequence(so_that),
        refused,
        press: () => arm.press(RESTART, fire),
    };
}

/** A restart always gets the same explanation. Each tab names its own remaining actions. */
export function use_armed_line(arm: ArmedAction, restart: RestartPress, describe: (key: string) => StatusNote | undefined) {
    return computed<StatusNote[]>(() => {
        const key = arm.armed.value;
        if (key === null) return [];
        const note = key === RESTART ? armed_note(restart.label.value, restart.consequence) : describe(key);
        return note ? [note] : [];
    });
}
