import { enableAutoUnmount } from '@vue/test-utils';
import { afterEach } from 'vitest';

enableAutoUnmount(afterEach);
// A draft is kept per browser, and one file's tests share theirs.
afterEach(() => localStorage.clear());
