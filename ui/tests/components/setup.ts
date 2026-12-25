import { enableAutoUnmount } from '@vue/test-utils';
import { afterEach } from 'vitest';

// jsdom has none, and every browser does. A test that reads sizes stubs its own over it.
globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
};

enableAutoUnmount(afterEach);
// A draft is kept per browser, and one file's tests share theirs.
afterEach(() => localStorage.clear());
