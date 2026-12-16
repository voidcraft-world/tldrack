import { z } from 'zod';

const artifact_schema = z.object({
    id: z.string().regex(/^[a-f0-9]{24}$/),
    revision: z.string().regex(/^[a-f0-9]{64}$/),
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
export type CanvasArtifacts = z.infer<typeof shelf_schema>;

/** Called only after the canvas frame's source, origin and focused session have matched. */
export function parse_canvas_artifacts(raw: unknown): CanvasArtifacts | null {
    const parsed = shelf_schema.safeParse(raw);
    return parsed.success ? parsed.data : null;
}

export function artifact_viewer_url(origin: string, key: string, artifact: CanvasArtifact): string {
    const url = new URL('/plugin/agent-canvas/artifact', origin);
    url.search = new URLSearchParams({ key, id: artifact.id, revision: artifact.revision }).toString();
    return url.href;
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
