import type { LaunchDirectory } from '@tldrack/schemas/launch-directories.ts';
import { cohort_label_for, directory_name, type RackSession } from './multi-terminal-layout.ts';
import { path_contains, same_dir } from './path-containment.ts';

/** One sign per project, even when a linked checkout is the only session left.
 * A display name is editable and need not match the folder. If two checkouts under
 * one heading disagree, keep the shared heading in text. */
export function directory_icons(sessions: readonly RackSession[], directories?: readonly LaunchDirectory[]): Map<string, string> {
    const icons = new Map<string, string>();
    if (!directories?.some((row) => row.icon)) return icons;
    const roots = [...directories].sort((a, b) => b.path.length - a.path.length);
    const match_path = (path: string) => roots.find((row) => same_dir(row.path, path));
    const choices = new Map<string, LaunchDirectory | null>();
    for (const entry of sessions) {
        const project = cohort_label_for(entry);
        if (!project) continue;
        // The heading follows the session's cwd. Its tools can be working in another repository's tree.
        const { cwd, work_tree: tree } = entry;
        let match = cwd
            ? roots.find((row) => same_dir(row.path, cwd) || (directory_name(row.path) === entry.repo && path_contains(row.path, cwd)))
            : undefined;
        if (!match && tree && (entry.repo ? directory_name(tree.main) === entry.repo : tree.by === 'cwd'))
            match = match_path(tree.path) ?? match_path(tree.main);
        if (!match && entry.repo && (!cwd || (entry.island && !tree))) {
            const named = roots.filter((row) => directory_name(row.path) === entry.repo);
            if (named.length === 1) match = named[0];
        }
        if (!match) continue;
        choices.set(project, choices.has(project) && choices.get(project) !== match ? null : match);
    }
    for (const [project, row] of choices) if (row?.icon) icons.set(project, row.icon);
    return icons;
}
