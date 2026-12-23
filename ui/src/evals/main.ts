// `evals.html`: the eval results, as one static page. It reads no bridge and no network: the
// results file is in the bundle (`results-source.ts`).
import './evals.css';

import { createApp } from 'vue';
import EvalsPage from './EvalsPage.vue';
import { load_results } from './results-source.ts';

// `?theme=light|dark` stamps a theme over the OS setting: how the README figures are taken in
// both. Without it the page follows the OS.
const theme = new URLSearchParams(window.location.search).get('theme');
if (theme === 'light' || theme === 'dark') document.documentElement.dataset.theme = theme;

createApp(EvalsPage, load_results()).mount('#app');

// Keep the optional study and its schema off the first screen. The single-file export
// inlines this import and the figure writer scrolls to the study before taking pictures.
if (!import.meta.env.EVALS_BENCH_ONLY) {
    const study = document.createElement('div');
    study.id = 'ev-study';
    const page = document.querySelector('main.ev-page');
    if (!page) throw new Error('Missing EVALS page');
    const offset = page.querySelectorAll('[data-figure]').length;
    page.append(study);
    const show_study = async () => {
        const { default: StudySection } = await import('./StudySection.vue');
        createApp(StudySection, { offset }).mount(study);
    };
    if ('IntersectionObserver' in window) {
        const observer = new IntersectionObserver(
            ([entry]) => {
                if (!entry.isIntersecting) return;
                observer.disconnect();
                void show_study();
            },
            { rootMargin: '800px' }
        );
        observer.observe(study);
    } else {
        void show_study();
    }
}
