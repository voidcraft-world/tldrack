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
const study = document.getElementById('ev-study');
if (!study) throw new Error('Missing study container');
async function show_study(study: HTMLElement) {
    const { default: StudySection } = await import('./StudySection.vue');
    createApp(StudySection, { offset: Number(study.dataset.offset) }).mount(study);
}
if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver(
        ([entry]) => {
            if (!entry.isIntersecting) return;
            observer.disconnect();
            void show_study(study);
        },
        { rootMargin: '800px' }
    );
    observer.observe(study);
} else {
    void show_study(study);
}
