import { onUnmounted, provide, shallowRef, type InjectionKey } from 'vue';
import type { Target } from './erase-client.ts';

export interface Choice {
    target: Target;
    label: string;
    words: string;
}
export const ERASE: InjectionKey<(choices: Choice[]) => void> = Symbol('erase');

export function erase_page(reset: (project: string) => void) {
    const choices = shallowRef<Choice[]>();
    const notice = shallowRef('');
    const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('tldrack:map-erase') : null;
    if (channel)
        channel.onmessage = ({ data }) => {
            if (typeof data === 'string') {
                if (choices.value?.[0]?.target.project === data) choices.value = undefined;
                reset(data);
            }
        };
    onUnmounted(() => channel?.close());
    provide(ERASE, (fields) => {
        notice.value = '';
        choices.value = fields;
    });
    function erased(project: string, message?: string) {
        choices.value = message === undefined ? [] : undefined;
        notice.value = message ?? '';
        channel?.postMessage(project);
        reset(project);
    }
    return { choices, notice, erased };
}

// Format only rendered words, including the scene's accessible labels. Keep the exact bridge
// value in the model: editing an unrelated field must not save a display label over a marker.
const marker = /\[erased (\d{4}-\d\d-\d\d) \d\d:\d\d UTC #\d+(?:\.\d+)?\]/g;
export const shown = (text: string) => text.replace(marker, 'Erased · $1');
export const is_marker = (text: string) => text.replace(marker, '').trim() === '';

export function show_markers(root: HTMLElement) {
    const attributes = ['title', 'aria-label'];
    function visit(node: Node) {
        if (node instanceof Text) {
            const text = shown(node.data);
            if (text !== node.data) node.data = text;
        } else if (node instanceof Element) {
            for (const name of attributes) {
                const value = node.getAttribute(name);
                if (!value) continue;
                const label = shown(value);
                if (value !== label) node.setAttribute(name, label);
            }
            for (const child of node.childNodes) visit(child);
        }
    }
    const observer = new MutationObserver((changes) => {
        for (const change of changes) {
            if (change.type === 'childList') change.addedNodes.forEach(visit);
            else visit(change.target);
        }
    });
    observer.observe(root, { subtree: true, childList: true, characterData: true, attributeFilter: attributes });
    return observer;
}
