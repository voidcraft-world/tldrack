/**
 * A rack section that exists only while one bridge switch is on (`findings-client.ts`, `lessons-client.ts`): the switch,
 * the section's own browser, and the page being come back to, held together. What the switch says, and when it is
 * reread: owned by `feature-switch.ts` — see the note there. What the section asks, and when, stays its browser's own.
 *
 * Off, or not read yet: no view, no request, and a press does nothing. The switch coming on asks at once; going off
 * forgets everything held.
 *
 * Free of the DOM until it is started, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { create_feature_switch } from './feature-switch.ts';
import { watch_page_return } from './page-return.ts';
import type { BaseUrl, PollerIoDeps } from './worktree-client.ts';

export interface SectionOwnerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
}

/** The one thing the transport holds of a section. */
export interface SectionOwner<View> {
    /** Undefined while the switch is not on, so no section is drawn. */
    view: () => View | undefined;
    /** A press, as the section's own command parser reads it; anything else, or a press while off, does nothing. */
    act: (value: unknown) => void;
    dispose: () => void;
}

export interface SectionBrowserDeps extends SectionOwnerDeps {
    /** The page is on screen. Read before every request, and before an answer is used. */
    visible: () => boolean;
    /** The switch is on. Read before every request. */
    enabled: () => boolean;
    /** A read failed: the switch is worth rereading. */
    on_failure: () => void;
}

export interface SectionBrowser<View, Command> {
    view: () => View;
    act: (command: Command) => void;
    /** Ask now, dropping any answer still out: the switch came on, or the operator came back. */
    refresh: () => void;
    /** Fold, forget everything and stop asking: the switch went off. */
    reset: () => void;
    dispose: () => void;
}

export interface SwitchedSection<View, Command> {
    /** The switch's key in `GET /features`. */
    key: string;
    parse: (value: unknown) => Command | null;
    create_browser: (deps: SectionBrowserDeps) => SectionBrowser<View, Command>;
}

/** The switch and the section together, started. */
export function create_switched_section<View, Command>(
    deps: SectionOwnerDeps,
    { key, parse, create_browser }: SwitchedSection<View, Command>
): SectionOwner<View> {
    const visible = deps.visible ?? (() => !document.hidden);
    const on = (): boolean => section_switch.state() === true;
    const section_switch = create_feature_switch({
        ...deps,
        key,
        on_change: () => {
            if (on()) browser.refresh();
            else browser.reset();
            deps.on_change();
        },
        wanted: visible,
    });
    const browser = create_browser({
        ...deps,
        visible,
        enabled: on,
        on_failure: () => void section_switch.tick(),
    });
    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how !== 'visible') return;
        void section_switch.tick();
        if (on()) browser.refresh();
    });
    section_switch.start();
    return {
        view: () => (on() ? browser.view() : undefined),
        act: (value) => {
            const command = parse(value);
            if (command !== null && on()) browser.act(command);
        },
        dispose: () => {
            stop_return();
            section_switch.stop();
            browser.dispose();
        },
    };
}
