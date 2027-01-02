/**
 * The Code page's reads from the `code-map` plugin. Which repositories and files it answers for: owned by
 * `plugins/code-map/code_map/plugin.py` and `paths.py` — see the notes there.
 */
import { z } from 'zod';

export const CODE_MAP_ROUTE = '/plugin/code-map';

export const CODE_KINDS = ['source', 'doc', 'config', 'data', 'asset', 'other'] as const;
export type CodeKind = (typeof CODE_KINDS)[number];

const count_schema = z.number().int().nonnegative();

export const code_repos_schema = z.object({ repos: z.array(z.object({ id: z.string().min(1), name: z.string() })) });

export const code_file_schema = z.object({
    path: z.string().min(1),
    bytes: count_schema,
    /** Null: not text, or too large to count. */
    lines: count_schema.nullable(),
    kind: z.enum(CODE_KINDS),
    lang: z.string(),
    /** Third-party, generated or built: counted apart. */
    vendored: z.boolean(),
    /** Differs from HEAD. */
    modified: z.boolean(),
});

export const code_state_schema = z.object({
    repo: z.string(),
    name: z.string(),
    /** Null on a detached HEAD. */
    branch: z.string().nullable(),
    /** Null before the first commit. */
    sha: z.string().nullable(),
    files: z.array(code_file_schema),
    scan_ms: count_schema,
});

export const code_text_schema = z.object({
    path: z.string(),
    from: count_schema,
    lines: z.array(z.string()),
    total_lines: count_schema,
    /** The file is longer than the plugin reads, so `total_lines` is a floor. */
    truncated: z.boolean(),
});

export type CodeRepo = z.infer<typeof code_repos_schema>['repos'][number];
export type CodeFile = z.infer<typeof code_file_schema>;
export type CodeState = z.infer<typeof code_state_schema>;
export type CodeText = z.infer<typeof code_text_schema>;

export const code_search_schema = z.strictObject({
    version: z.literal(1),
    repo: z.string().min(1),
    rows: z.array(z.strictObject({ path: z.string().min(1), line: z.int().positive(), text: z.string().max(240) })).max(20),
    cut: z.boolean(),
    embedded: z.int().min(0).max(128).optional(),
});
export type CodeSearchResult = z.infer<typeof code_search_schema>;
