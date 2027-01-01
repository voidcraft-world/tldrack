/** A text that another page of the rack has for NEW PLAN's box. It is taken once, by the page that opens in this same tab, and is never in an
 *  address. Nothing is sent for it: the operator reads it there, changes it and presses as for any other request. */
const BRIEF_KEY = 'tldrack:new-plan-brief';

/** False: this browser keeps nothing, so the text has to be copied. */
export function leave_brief(text: string): boolean {
    try {
        sessionStorage.setItem(BRIEF_KEY, text);
        return true;
    } catch {
        return false;
    }
}

export function take_brief(): string | null {
    try {
        const text = sessionStorage.getItem(BRIEF_KEY);
        sessionStorage.removeItem(BRIEF_KEY);
        return text;
    } catch {
        return null;
    }
}
