// The HTTP rack starts these six clients together. One dynamic import keeps them
// off the first paint and lets them share a single request and compression dictionary.
// The findings page takes the same file for the tab it shows (`findings-page/SectionTab.vue`), so it stays one chunk.
export { create_findings_owner } from './findings-client.ts';
export { create_lessons_owner } from './lessons-client.ts';
export { create_review_owner } from './review-client.ts';
export { create_memory_owner } from './shared-memory-client.ts';
export { create_script_runs_owner } from './script-runs-client.ts';
export { create_trial_arms_owner } from './trial-arms-client.ts';
