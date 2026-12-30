/**
 * Mermaid 13 includes upstream tracking codes and a catalog of icon names that collide with
 * the archive privacy check. Keep the diagnostic text and replacement advice. The rack supplies
 * no ZenUML artwork, so let annotations use their text badges instead of empty icon slots.
 */
export function mermaid_metadata(source: string, id: string): string | null {
    if (id.endsWith('/@mermaid-js/core/dist/config/generated/keys.js')) {
        return source.replace(/("reason":\s*"[^"\n]+?) \([A-Z][A-Z0-9-]*\)(\.")/g, '$1$2');
    }
    if (id.endsWith('/@mermaid-js/diagram-zenuml/dist/render/icons/reserved.js')) {
        return source.replace(/const RESERVED_ICON_NAMES = new Set\(\[[^\]]*\]\);/, 'const RESERVED_ICON_NAMES = new Set();');
    }
    return null;
}
