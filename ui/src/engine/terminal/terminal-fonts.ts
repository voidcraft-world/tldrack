/**
 * The typefaces the rack brings itself, and which offered typefaces this machine can draw.
 *
 * HOW A BUNDLED FACE REACHES A TERMINAL. ttyd's page is a separate document on another port, so the
 * rack's own `@font-face` rules (styles/mono-fonts.css) mean nothing there. The build gives each of
 * those files a FIXED name, `fonts/<slug>-<weight>.woff2` (`font_file_name`, from vite.config.ts), the
 * bridge serves it with the rest of the page, and the script in ttyd's page loads the family its URL names
 * (`WEB_FONTS` in bridge/tldrack/index_patch.py; test_index_patch.py holds the two lists equal).
 *
 * LATIN FILES ONLY. A glyph they lack (box drawing, ✓, an arrow) falls through the stack to Menlo,
 * and the cells stay aligned because xterm places every glyph on its own grid.
 *
 * AN INSTALLED FACE is one the rack may not ship (Expressway: its web licence is paid, and this
 * repository is public). It is offered only where the browser finds it.
 *
 * Import-free, and it touches `document` only when called: `node --test` loads it directly.
 */

/** Families the build ships. The slug is the family in lower case, spaces as dashes. */
export const BUNDLED_TERMINAL_FONTS = ['JetBrains Mono', 'IBM Plex Mono', 'Atkinson Hyperlegible Mono'] as const;

/** The built name of a bundled face's file, or null for any other asset. 700 is the terminal's bold. */
export function font_file_name(names: readonly string[]): string | null {
    for (const name of names) {
        const found = /^(.+)-latin-(400|700)-normal\.woff2$/.exec(name);
        const slug = found?.[1];
        if (slug && BUNDLED_TERMINAL_FONTS.some((family) => family.toLowerCase().replaceAll(' ', '-') === slug)) {
            return `fonts/${slug}-${found[2]}.woff2`;
        }
    }
    return null;
}

/**
 * Whether this browser can draw any of `families`. `document.fonts.check` cannot say: it answers
 * true for a family nobody has. So a proportional family is measured against bare `monospace`,
 * which is what it falls back to when it is absent: the same width means it is not there.
 */
export function is_proportional_font_installed(families: readonly string[]): boolean {
    if (typeof document === 'undefined' || !document.body) return false;
    const probe = document.createElement('span');
    probe.textContent = 'iiiiiiiiWWWW';
    probe.style.cssText = 'position:absolute;visibility:hidden;white-space:pre;font-size:64px;font-family:monospace';
    document.body.append(probe);
    const absent = probe.offsetWidth;
    const found = families.some((family) => {
        probe.style.fontFamily = `"${family}", monospace`;
        return probe.offsetWidth !== absent;
    });
    probe.remove();
    return found;
}
