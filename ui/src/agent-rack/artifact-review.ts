/**
 * The operator's review of one artifact: the notes not sent yet, and the two writes that carry a review to the
 * canvas plugin. The screen is `ArtifactPreview.vue`.
 *
 * WHAT COMES FROM THE FRAME IS THE ARTIFACT'S WORD. `parse_viewer_message` reads the viewer's messages, and a
 * place in one was read inside the artifact's sandbox (`plugins/agent-canvas/agent_canvas/artifact_page.py`
 * § POINTING AND CHANGES). It can start a card and fill its quote; it can never write a note or send one.
 *
 * WHEN A NOTE GOES. Only once the plugin took it (typed, or kept in its own queue): a refused send leaves the
 * text here, the only copy. Closing the preview, a reload and another window keep it.
 */
import { z } from 'zod';
import { post_bridge_json } from '../laya-review/bridge-post.ts';
import { make_draft_store } from './draft-store.ts';

/** The plugin's own limits (`comments.py`), held here too so a card never grows past what it will take. */
export const NOTE_MAX = 4000;
export const MAX_NOTES = 40;
export const REVIEW_DRAFTS_KEY = 'tldrack:artifact-comments';
const MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000;
const TIMEOUT_MS = 15_000;
const MESSAGE_CHARS = 200;

const percent = z.number().min(0).max(100);
/** Page text as it can be seen: `comments.py` `_visible` drops the same characters, so the card shows what SEND sends. */
const page_text = (max: number) =>
    z
        .string()
        .max(max)
        .transform((text) => text.replace(/\s+/g, ' ').replace(/\p{C}/gu, '').trim());
const place_schema = z.object({
    kind: z.enum(['page', 'element', 'text', 'spot']),
    quote: page_text(1000).optional(),
    tag: z.string().max(40).optional(),
    path: z.string().max(1000).optional(),
    heading: page_text(400).optional(),
    x: percent.optional(),
    y: percent.optional(),
    line: z.number().int().min(1).optional(),
});
const note_schema = z.object({
    id: z.string().min(1).max(64),
    note: z.string().max(NOTE_MAX),
    place: place_schema,
    revision: z.string().regex(/^[a-f0-9]{64}$/),
});
const draft_schema = z.object({ notes: z.array(note_schema).min(1).max(MAX_NOTES), at: z.number() });
const viewer_schema = z.discriminatedUnion('type', [
    z.object({
        type: z.literal('artifact-viewer'),
        revision: z.string().regex(/^[a-f0-9]{64}$/),
        view: z.enum(['now', 'changes', 'before']),
        can_point: z.boolean(),
        pointing: z.boolean(),
    }),
    z.object({ type: z.literal('artifact-pick'), place: place_schema }),
]);
const sent_schema = z.object({ delivered: z.boolean(), reason: z.string().max(MESSAGE_CHARS).optional() });

export type ArtifactPlace = z.infer<typeof place_schema>;
export type ArtifactNote = z.infer<typeof note_schema>;
export type ViewerMessage = z.infer<typeof viewer_schema>;

export interface ArtifactAddress {
    origin: string;
    key: string;
    id: string;
}
export type SendResult = { ok: true; delivered: boolean; reason: string } | { ok: false; message: string };

/** Called only for a message whose source is the preview's own frame. */
export function parse_viewer_message(raw: unknown): ViewerMessage | null {
    const parsed = viewer_schema.safeParse(raw);
    return parsed.success ? parsed.data : null;
}

/** The place in a few words, for the card's head. */
export function place_label(place: ArtifactPlace): string {
    if (place.kind === 'page') return 'Whole file';
    const quote = place.quote?.replace(/\s+/g, ' ').trim();
    const line = place.line === undefined ? '' : `Line ${place.line}`;
    if (quote) return line ? `${line}: ${quote}` : quote;
    if (line) return line;
    if (place.x !== undefined && place.y !== undefined) return `Spot ${Math.round(place.x)}% across, ${Math.round(place.y)}% down`;
    return place.tag ? `<${place.tag}>` : 'A part with no text';
}

const store = make_draft_store(REVIEW_DRAFTS_KEY, draft_schema, 50, MAX_AGE_MS);
const draft_key = ({ origin, key, id }: ArtifactAddress): string => `${origin.replace(/\/+$/, '')} ${key} ${id}`;

export function read_notes(address: ArtifactAddress): ArtifactNote[] {
    return store.read()[draft_key(address)]?.notes ?? [];
}

export function save_notes(address: ArtifactAddress, notes: readonly ArtifactNote[], now = Date.now()): void {
    store.put(draft_key(address), notes.length ? { notes: [...notes], at: now } : null, now);
}

function post(address: ArtifactAddress, route: string, body: Record<string, unknown>) {
    const url = new URL(`/plugin/agent-canvas/artifacts/${route}`, address.origin).href;
    return post_bridge_json(url, { key: address.key, id: address.id, ...body }, TIMEOUT_MS, MESSAGE_CHARS);
}

/** Tell the shelf which versions to keep. Best effort: without it the preview works and CHANGES is not offered. */
export async function tell_seen(address: ArtifactAddress, revision: string, base: string | null): Promise<void> {
    await post(address, 'seen', { revision, base });
}

/** `revision` is the version on screen; a note written on another one says so. */
export async function send_notes(address: ArtifactAddress, revision: string, notes: readonly ArtifactNote[]): Promise<SendResult> {
    const body = notes.map(({ note, place, revision: written_on }) => ({ note, place, older: written_on !== revision }));
    const result = await post(address, 'comment', { revision, notes: body });
    const parsed = sent_schema.safeParse(result.body);
    if (!result.ok || !parsed.success) return { ok: false, message: result.ok ? 'the bridge gave no readable answer' : result.message };
    return { ok: true, delivered: parsed.data.delivered, reason: parsed.data.reason ?? '' };
}
