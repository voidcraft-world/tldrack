/** Run `run` when the page has nothing better to do: the browser's own idea of that where it has one, and within
 *  `within_ms` either way. */
export function when_idle(run: () => void, within_ms = 1000): void {
    if (typeof requestIdleCallback === 'function') requestIdleCallback(run, { timeout: within_ms });
    else setTimeout(run, 0);
}
