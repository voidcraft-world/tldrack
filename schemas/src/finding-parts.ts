/**
 * The parts of the findings wire that another wire is built of: how text, a link, an id and a page are held to their limits.
 * `findings.ts` exports all of it and owns the rules around it: see the note there. It is a module of its own because the
 * project map loads its wire before anything is drawn, and must not load the findings and the shared memory with it.
 */
import { z } from 'zod';

export const FINDING_LINK_MAX = 2048;
/** Characters in a refusal's message. */
export const FINDING_ERROR_MAX = 500;

/** A retry id: shell-safe, and long enough that a producer does not reuse one by accident. */
export const FINDING_SUBMISSION_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{7,79}$/;
/** An id the bridge stamps and this file does not interpret: a turn, an audit. */
export const FINDING_STAMP_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
/** What was looked at: a git commit, or the digest of a report or an artifact. */
export const FINDING_REVISION_RE = /^(?:[0-9a-f]{40}|sha256:[0-9a-f]{64})$/;
/**
 * A link the page may offer to open: https, a host with no user or password before it, then printable ASCII without
 * quotes, angle brackets, backslash or backtick. Text around it is never searched for more links.
 */
export const FINDING_LINK_RE = /^https:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?(?:[/?#][!#-&(-;=?-[\]-_a-~]*)?$/;

const utf8 = new TextEncoder();
export const NOT_BLANK_RE = /[^ \t\r\n]/;
export const LONE_SURROGATE_RE = /\p{Surrogate}/u;

/** Text someone wrote: not blank, valid Unicode, at most `max` UTF-8 bytes. Any other character is allowed, so whoever draws it escapes it. */
export function finding_text_schema(max: number) {
  // The length check first: a character is at least one byte, so a huge string is refused before it is encoded.
  return z
    .string()
    .max(max)
    .refine((text) => NOT_BLANK_RE.test(text), 'blank text')
    .refine((text) => !LONE_SURROGATE_RE.test(text), 'text is valid Unicode (no lone surrogates)')
    .refine((text) => utf8.encode(text).length <= max, `at most ${max} bytes of UTF-8`);
}

export const finding_submission_id_schema = z.string().regex(FINDING_SUBMISSION_ID_RE);
export const finding_link_schema = z.string().max(FINDING_LINK_MAX).regex(FINDING_LINK_RE);

/** Newest first, and a cursor that is exactly the last item: the rule every paged read here and in reviews.ts shares. */
export function finding_paged(numbers: readonly number[], next_before: number | null): boolean {
  return numbers.every((n, i) => i === 0 || n < numbers[i - 1]!) && (next_before === null || next_before === numbers.at(-1));
}
