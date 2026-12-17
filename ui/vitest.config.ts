import { defineConfig } from 'vitest/config';
import build from './vite.config.ts';

export default defineConfig({
    ...build,
    test: {
        maxWorkers: 2, // Bound the number of isolated DOMs loaded at once.
        // The node:test suites run separately, including the sealed browser journeys.
        include: ['tests/components/**/*.spec.ts'],
        environment: 'jsdom',
        setupFiles: ['tests/components/setup.ts'],
        coverage: {
            provider: 'v8',
            include: ['src/**/*.vue'],
            reporter: ['json-summary'],
        },
    },
});
