import { shown } from './erase-page.ts';

// v-model owns the value sent back. Keep a marker intact until the operator actually edits the field.
function show_marker(field: HTMLInputElement | HTMLTextAreaElement) {
    const text = shown(field.value);
    if (field.value !== text) field.value = text;
}

export const vMarker = { mounted: show_marker, updated: show_marker };
