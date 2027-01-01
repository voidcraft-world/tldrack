import { z } from 'zod';

// PNG signature and IHDR through both dimensions (80 × 80). Size limit owned by bridge/tldrack/launch_directories.py.
export const DIRECTORY_ICON_SIZE = 80;
export const directory_icon_schema = z.string().max(40960)
    .regex(/^data:image\/png;base64,iVBORw0KGgoAAAANSUhEUgAAAFAAAABQ[A-Za-z0-9+/]+={0,2}$/);

const path_schema = z.string().min(1).max(4096).refine((path) => !/[\x00-\x1f\x7f]/.test(path));
export const launch_directory_schema = z.object({
    label: z.string().trim().min(1).max(40),
    path: path_schema,
    icon: directory_icon_schema.optional(),
});
export const launch_directories_schema = z.object({
    directories: z.array(launch_directory_schema).min(1).max(16),
    default_path: path_schema,
    bridge_path: path_schema,
}).refine((state) => state.directories.some((entry) => entry.path === state.default_path));

export type LaunchDirectory = z.infer<typeof launch_directory_schema>;
export type LaunchDirectories = z.infer<typeof launch_directories_schema>;
