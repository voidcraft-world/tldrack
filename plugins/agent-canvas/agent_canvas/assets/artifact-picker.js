// Runs INSIDE the artifact's sandbox, ahead of the artifact's own code, and shares its page. So nothing it says is
// trusted: what each message may do is owned by artifact_page.py § POINTING AND CHANGES — see the note there.
(() => {
    'use strict';
    document.currentScript?.remove();
    const viewer = window.parent;
    const tell = message => viewer.postMessage(message, '*');
    const HEADINGS = 'h1,h2,h3,h4,h5,h6';
    const PICTURES = new Set(['img', 'canvas', 'video', 'svg']);
    const SKIPPED = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'TITLE']);
    const MAX_BLOCKS = 5000;
    const MAX_TEXT = 4000;
    const MARKS = { changed: '#d99a00', added: '#1f9d63' };
    const flat = text => String(text ?? '').replace(/\s+/g, ' ').trim();

    let pointing = false;
    let blocks = [];
    let marked = [];
    let flash_timer = 0;
    const box = document.createElement('div');
    const cursor = document.createElement('style');
    cursor.textContent = '*{cursor:crosshair!important}';

    function frame_element(element, color) {
        const rect = element.getBoundingClientRect();
        box.style.cssText = `all:initial;position:fixed;z-index:2147483647;pointer-events:none;box-sizing:border-box;`
            + `left:${rect.left - 3}px;top:${rect.top - 3}px;width:${rect.width + 6}px;height:${rect.height + 6}px;`
            + `border:2px solid ${color};border-radius:3px;background:${color}22`;
        if (!box.isConnected) document.documentElement.append(box);
    }

    // ── places ──
    function path_of(element) {
        const parts = [];
        for (let node = element; node && node !== document.documentElement; node = node.parentElement) {
            if (node.id) {
                parts.unshift(`#${CSS.escape(node.id)}`);
                break;
            }
            const tag = node.localName;
            const twins = [...(node.parentElement?.children ?? [])].filter(other => other.localName === tag);
            parts.unshift(twins.length > 1 ? `${CSS.escape(tag)}:nth-of-type(${twins.indexOf(node) + 1})` : CSS.escape(tag));
        }
        return parts.join(' > ');
    }
    function heading_of(element) {
        if (element.closest(HEADINGS)) return '';
        let last = '';
        for (const heading of document.querySelectorAll(HEADINGS)) {
            if (!(heading.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING)) break;
            last = flat(heading.textContent);
        }
        return last;
    }
    function place_of(event, selected) {
        const target = event.target instanceof Element ? event.target : document.body;
        if (selected) {
            const common = getSelection().getRangeAt(0).commonAncestorContainer;
            const element = common instanceof Element ? common : common.parentElement ?? target;
            return { kind: 'text', quote: selected, tag: element.localName, path: path_of(element), heading: heading_of(element) };
        }
        if (target === document.documentElement || target === document.body) return { kind: 'page' };
        const element = target.closest('svg') ?? target;
        const named = element.getAttribute('alt') || element.getAttribute('aria-label') || element.getAttribute('placeholder');
        const words = element.localName === 'svg' && target.localName !== 'svg' ? flat(target.textContent) : '';
        const place = {
            kind: 'element', tag: element.localName, path: path_of(element), heading: heading_of(element),
            quote: words || flat(named || element.innerText),
        };
        if (PICTURES.has(element.localName)) {
            const rect = element.getBoundingClientRect();
            place.x = ((event.clientX - rect.left) / rect.width) * 100;
            place.y = ((event.clientY - rect.top) / rect.height) * 100;
        }
        return place;
    }

    // ── pointing ── While it is on, the page's own handlers get no press: a click picks, it never submits or follows.
    function set_pointing(on) {
        pointing = on;
        if (on) document.documentElement.append(cursor);
        else {
            cursor.remove();
            box.remove();
        }
    }
    function hover(event) {
        if (!pointing) return;
        event.stopImmediatePropagation();
        if (event.target instanceof Element) frame_element(event.target, '#2f7fd6');
    }
    function release(event) {
        if (!pointing) return;
        event.stopImmediatePropagation();
        if (event.button !== 0) return;
        const place = place_of(event, flat(getSelection()));
        getSelection()?.removeAllRanges();
        tell({ type: 'artifact-pick', place });
    }
    function swallow(event) {
        if (!pointing) return;
        event.stopImmediatePropagation();
        // A press keeps its default, or no text could be selected.
        if (!['pointerdown', 'mousedown', 'touchstart', 'pointerup', 'touchend'].includes(event.type)) event.preventDefault();
    }
    window.addEventListener('mousemove', hover, true);
    window.addEventListener('mouseup', release, true);
    for (const name of ['pointerdown', 'mousedown', 'touchstart', 'pointerup', 'touchend', 'click', 'dblclick', 'auxclick', 'submit', 'dragstart']) {
        window.addEventListener(name, swallow, { capture: true, passive: false });
    }
    window.addEventListener('keydown', event => {
        if (!pointing || event.key !== 'Escape') return;
        event.stopImmediatePropagation();
        tell({ type: 'artifact-point-end' });
    }, true);

    // ── the page as text, block by block ──
    function source_mark(image) {
        const source = image.getAttribute('src') || '';
        let hash = 0;
        for (let i = 0; i < source.length; i += 1) hash = (Math.imul(hash, 31) + source.charCodeAt(i)) | 0;
        return `${source.length}.${hash}`;
    }
    function block_of(node, known) {
        for (let element = node.parentElement; element; element = element.parentElement) {
            if (!known.has(element)) {
                const display = getComputedStyle(element).display;
                known.set(element, element.localName === 'text' || element === document.body || !/^(inline|contents|ruby)/.test(display));
            }
            if (known.get(element)) return element;
        }
        return document.body;
    }
    function read_blocks() {
        const found = [];
        const known = new Map();
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, node => {
            if (node === box || SKIPPED.has(node.nodeName.toUpperCase())) return NodeFilter.FILTER_REJECT;
            return node.nodeType === Node.TEXT_NODE || node.localName === 'img' ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
        });
        let last = null;
        while (walker.nextNode() && found.length < MAX_BLOCKS) {
            const node = walker.currentNode;
            if (node.nodeType === Node.ELEMENT_NODE) {
                last = null;
                found.push({ element: node, text: `[picture] ${flat(node.getAttribute('alt'))}`.trim(), mark: source_mark(node) });
                continue;
            }
            const element = block_of(node, known);
            if (last?.element === element) last.text += node.data;
            else if (node.data.trim()) found.push(last = { element, text: node.data, mark: '' });
        }
        for (const block of found) block.text = flat(block.text).slice(0, MAX_TEXT);
        blocks = found.map(block => block.element);
        return found.map(({ text, mark }) => ({ text, mark }));
    }
    function mark_blocks(marks) {
        for (const { element, value, priority } of marked) {
            if (value) element.style.setProperty('outline', value, priority);
            else element.style.removeProperty('outline');
        }
        marked = [];
        for (const { index, kind } of marks) {
            const element = blocks[index];
            if (!element || !MARKS[kind]) continue;
            marked.push({ element, value: element.style.getPropertyValue('outline'), priority: element.style.getPropertyPriority('outline') });
            element.style.setProperty('outline', `2px solid ${MARKS[kind]}`, 'important');
        }
    }
    function show(data) {
        let element = blocks[data.index];
        if (typeof data.path === 'string') {
            try {
                element = document.querySelector(data.path);
            } catch {
                element = null;
            }
        }
        if (!element) return;
        for (let fold = element.closest('details'); fold; fold = fold.parentElement?.closest('details')) fold.open = true;
        element.scrollIntoView({ block: 'center', behavior: 'instant' });
        frame_element(element, '#2f7fd6');
        clearTimeout(flash_timer);
        flash_timer = setTimeout(() => box.remove(), 1400);
    }

    window.addEventListener('message', event => {
        if (event.source !== viewer) return;
        const data = event.data;
        if (data?.type === 'artifact-point') set_pointing(data.on === true);
        else if (data?.type === 'artifact-read') tell({ type: 'artifact-text', request: data.request, blocks: read_blocks() });
        else if (data?.type === 'artifact-mark') mark_blocks(data.marks);
        else if (data?.type === 'artifact-show') show(data);
    });
})();
