/**
 * The session's artifact shelf as the canvas page reports it, and the addresses of its previews.
 *
 * WHAT CHANGES COMPARES WITH. "What changed since I looked" needs two versions, and an agent may write ten between
 * two looks. `seen` is the version the operator last had on screen; `base` is the one CHANGES compares with:
 *
 * - Opening a file compares it with `seen`. Opened again with nothing new, it keeps the comparison it had.
 * - A preview left open follows new versions, and keeps comparing with the one it was opened against, or with the
 *   first one it showed.
 * - Sending comments on a version makes that version the base, so the next one shows what the comments did.
 *
 * The shelf keeps the versions this names and drops the rest: owned by
 * plugins/agent-canvas/agent_canvas/artifacts.py — see the note there.
 */
import { z } from 'zod';

const revision_schema = z.string().regex(/^[a-f0-9]{64}$/);
const comments_schema = z.object({
    state: z.enum(['queued', 'sent', 'dropped']),
    count: z.number().int().min(1),
    at: z.number(),
    reason: z.string().max(1024).optional(),
});
const artifact_schema = z.object({
    id: z.string().regex(/^[a-f0-9]{24}$/),
    revision: revision_schema,
    seen: revision_schema.optional(),
    base: revision_schema.optional(),
    comments: comments_schema.nullish(),
    name: z.string().min(1).max(512),
    path: z.string().max(2048),
    bytes: z
        .number()
        .int()
        .min(0)
        .max(8 * 1024 * 1024),
    error: z.string().max(1024).optional(),
});
const shelf_schema = z
    .object({
        key: z
            .string()
            .regex(/^[0-9]{1,6}-[0-9]{1,12}$/)
            .nullable(),
        artifacts: z.array(artifact_schema).max(32),
        error: z.string().max(1024).nullable(),
    })
    .refine((shelf) => shelf.key !== null || shelf.artifacts.length === 0);

export type CanvasArtifact = z.infer<typeof artifact_schema>;
export type CommentStatus = z.infer<typeof comments_schema>;
export type CanvasArtifacts = z.infer<typeof shelf_schema>;

/** Called only after the canvas frame's source, origin and focused session have matched. */
export function parse_canvas_artifacts(raw: unknown): CanvasArtifacts | null {
    const parsed = shelf_schema.safeParse(raw);
    return parsed.success ? parsed.data : null;
}

export function artifact_viewer_url(origin: string, key: string, artifact: Pick<CanvasArtifact, 'id' | 'revision'>): string {
    const url = new URL('/plugin/agent-canvas/artifact', origin);
    url.search = new URLSearchParams({ key, id: artifact.id, revision: artifact.revision }).toString();
    return url.href;
}

/** The same page with CHANGES against `base`. Never the opened mark's key: the mark is about one version. */
export function artifact_changes_url(url: string, base: string | null): string {
    return base ? `${url}&base=${base}` : url;
}

/** The base for a file the operator opens now (§ WHAT CHANGES COMPARES WITH). */
export function base_on_open({ revision, seen, base }: CanvasArtifact): string | null {
    return seen && seen !== revision ? seen : (base ?? null);
}

/** The viewer URL identifies one bridge, session, file and content revision without the file's
 *  name or path. Keep only recent opens across all sessions. Stored strings are compared, never followed. */
export const OPENED_ARTIFACTS_KEY = 'tldrack:opened-artifacts';
const MAX_OPENED = 512;

export function read_opened_artifacts(raw: string | null): Set<string> {
    try {
        const urls: unknown = JSON.parse(raw ?? '[]');
        if (Array.isArray(urls)) {
            return new Set(urls.slice(-MAX_OPENED).filter((url): url is string => typeof url === 'string' && url.length <= 2048));
        }
    } catch {
        /* Ignore damaged history. */
    }
    return new Set();
}

export function remember_artifact(opened: ReadonlySet<string>, url: string): Set<string> {
    const next = new Set(opened);
    next.delete(url);
    next.add(url);
    return new Set([...next].slice(-MAX_OPENED));
}
