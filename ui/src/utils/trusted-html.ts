/**
 * `prose_html` accepts only HTML already sanitized by these callers:
 * - `laya-review/agent-markdown.ts` uses its private DOMPurify allowlist for messages.
 * - `agent-rack-diagram/AgentRackDiagram.vue` uses `render_prose_fragment`, which
 *   inserts Mermaid SVG after sanitizing the prose. A second pass would strip it.
 *
 * `markdown-sanitize.test.ts` checks this list in both directions. Hosts enforcing
 * Trusted Types must allow the `tldrack-sanitized` policy. The browser enforces
 * use of a named policy at the sink. The callers own sanitization.
 */

/**
 * Escape a value for interpolation into an HTML string. The one owner.
 *
 * `"` is escaped as well as the three structural characters, so the result is
 * safe inside a double-quoted attribute and not only in text position.
 */
export function escape_html(text: string): string {
    return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

type PolicyLike = { createHTML: (input: string) => unknown };

function make_policy(): PolicyLike | null {
    const name = 'tldrack-sanitized';
    const factory = (globalThis as { trustedTypes?: { createPolicy: (n: string, r: PolicyLike) => PolicyLike } }).trustedTypes;
    if (!factory) return null;
    try {
        return factory.createPolicy(name, { createHTML: (input: string) => input });
    } catch (error) {
        // A duplicate name, or a name missing from the CSP allowlist. Neither is
        // worth breaking the page over: without a policy these fall back to
        // returning the string, which is exactly today's behaviour.
        console.warn(`[trusted-html] could not create the "${name}" policy:`, error);
        return null;
    }
}

let prose_policy: PolicyLike | null | undefined;

/** DOM typings take a string. Browsers with Trusted Types receive the policy's TrustedHTML object. */
export function prose_html(sanitized: string): SanitizedProse {
    if (prose_policy === undefined) prose_policy = make_policy();
    return (prose_policy ? prose_policy.createHTML(sanitized) : sanitized) as SanitizedProse;
}

/** Only the two prose renderers above can supply the directive's value. */
export type SanitizedProse = string & { readonly __sanitized_prose: unique symbol };

export const vSanitizedProse: import('vue').FunctionDirective<HTMLElement, SanitizedProse | undefined> = (element, { value, oldValue }) => {
    if (value === oldValue) return;
    if (value === undefined) element.replaceChildren();
    else element.innerHTML = value;
};
