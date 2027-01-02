// The tldrack plan page. Stamped into every plan file by `tldrack plan draw`: edit it here, never in a plan.
//
// It draws the whole page from the JSON block and nothing else, so the page cannot disagree with the
// plan. What a plan is and every rule: owned by bridge/tldrack/plan_doc.py — see the note there.
// `plan_waves` and `step_status` are that file's `waves` and `step_status`, and
// bridge/tests/test_plan_page.py runs both against one plan.
//
// Everything is built as DOM nodes and text. Nothing here sets HTML, so a plan's words are never markup.
(() => {
    const MARKS = { done: '✓', doing: '◐', ready: '▶', waiting: '·', dropped: '✕' };
    const WORDS = { done: 'done', doing: 'doing', ready: 'ready', waiting: 'waiting', dropped: 'dropped' };
    const SETTLED = ['done', 'dropped'];
    const HUES = 8;
    const THEMES = ['auto', 'light', 'dark'];

    function el(tag, class_name, text) {
        const node = document.createElement(tag);
        if (class_name) node.className = class_name;
        if (text !== undefined && text !== null) node.textContent = String(text);
        return node;
    }

    function add(parent, ...children) {
        for (const child of children) if (child) parent.append(child);
        return parent;
    }

    // ── the plan's own arithmetic (twins of plan_doc.py) ────────────────────

    function plan_waves(steps) {
        const after = new Map(steps.map((step) => [step.id, step.after || []]));
        const wave = new Map();
        const depth = (id, seen) => {
            if (!wave.has(id)) {
                const deps = (after.get(id) || []).filter((dep) => after.has(dep) && !seen.includes(dep));
                wave.set(id, 1 + Math.max(0, ...deps.map((dep) => depth(dep, [...seen, id]))));
            }
            return wave.get(id);
        };
        for (const id of after.keys()) depth(id, []);
        return wave;
    }

    function waits_on(step, state_of) {
        return (step.after || []).filter((dep) => !SETTLED.includes(state_of.get(dep)));
    }

    function step_status(step, state_of) {
        if (step.state !== 'todo') return step.state;
        return waits_on(step, state_of).length > 0 ? 'waiting' : 'ready';
    }

    // ── a small Markdown subset, as nodes ───────────────────────────────────

    const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|\[([^\]]+)\]\(((?:https?:\/\/|#)[^\s)]+)\)/g;

    // A link's href, held to INLINE's three openings again (so a wider INLINE never lets `javascript:`
    // through) and with `"`, `<` and `>` percent-encoded: what the browser's URL parser does to them in a
    // path, query or fragment anyway, so the link goes where it did, and no markup character is left.
    const URL_ESCAPES = { '"': '%22', '<': '%3C', '>': '%3E' };

    function link_href(target) {
        const href = /^(?:https?:\/\/|#)/.test(target) ? target : '#';
        return href.replace(/[<>"]/g, (char) => URL_ESCAPES[char]);
    }

    function inline_into(parent, text) {
        let at = 0;
        for (const match of text.matchAll(INLINE)) {
            if (match.index > at) parent.append(text.slice(at, match.index));
            if (match[1]) parent.append(el('code', '', match[1].slice(1, -1)));
            else if (match[2]) parent.append(el('strong', '', match[2].slice(2, -2)));
            else {
                const link = el('a', '', match[3]);
                link.setAttribute('href', link_href(match[4]));
                if (!match[4].startsWith('#')) {
                    link.setAttribute('target', '_blank');
                    link.setAttribute('rel', 'noopener noreferrer');
                }
                parent.append(link);
            }
            at = match.index + match[0].length;
        }
        if (at < text.length) parent.append(text.slice(at));
        return parent;
    }

    function table_cells(line) {
        const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '');
        return trimmed.split(/(?<!\\)\|/).map((cell) => cell.trim().replaceAll('\\|', '|'));
    }

    const LIST_ITEM = /^(\s*)([-*]|\d+[.)])\s+(.*)$/;
    const TABLE_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

    function is_block_start(line, next) {
        return line.startsWith('```') || /^#{1,6}\s/.test(line) || LIST_ITEM.test(line)
            || (line.trim().startsWith('|') && next !== undefined && TABLE_RULE.test(next));
    }

    function markdown_block(text) {
        const out = el('div', 'md');
        const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
        let at = 0;
        while (at < lines.length) {
            const line = lines[at];
            if (!line.trim()) {
                at += 1;
            } else if (line.startsWith('```')) {
                const body = [];
                at += 1;
                while (at < lines.length && !lines[at].startsWith('```')) body.push(lines[at++]);
                at += 1;
                add(out, add(el('pre'), el('code', '', body.join('\n'))));
            } else if (/^#{1,6}\s/.test(line)) {
                const level = line.match(/^#+/)[0].length;
                add(out, inline_into(el(level <= 2 ? 'h3' : 'h4'), line.replace(/^#+\s+/, '')));
                at += 1;
            } else if (line.trim().startsWith('|') && TABLE_RULE.test(lines[at + 1] || '')) {
                const table = el('table');
                const head = add(el('tr'), ...table_cells(line).map((cell) => inline_into(el('th'), cell)));
                add(table, add(el('thead'), head));
                const body = el('tbody');
                at += 2;
                while (at < lines.length && lines[at].trim().startsWith('|')) {
                    add(body, add(el('tr'), ...table_cells(lines[at]).map((cell) => inline_into(el('td'), cell))));
                    at += 1;
                }
                add(out, add(table, body));
            } else if (LIST_ITEM.test(line)) {
                const base = line.match(LIST_ITEM)[1].length;
                const list = el(/^\s*\d/.test(line) ? 'ol' : 'ul');
                let item = null;
                let inner = null;
                while (at < lines.length && lines[at].trim()) {
                    const match = lines[at].match(LIST_ITEM);
                    if (match && match[1].length <= base) {
                        item = inline_into(el('li'), match[3]);
                        inner = null;
                        list.append(item);
                    } else if (match && item) {
                        if (!inner) {
                            inner = el(/^\d/.test(match[2]) ? 'ol' : 'ul');
                            item.append(inner);
                        }
                        inner.append(inline_into(el('li'), match[3]));
                    } else if (item) {
                        inline_into(item, ` ${lines[at].trim()}`);
                    }
                    at += 1;
                }
                add(out, list);
            } else {
                const body = [line.trim()];
                at += 1;
                while (at < lines.length && lines[at].trim() && !is_block_start(lines[at], lines[at + 1])) body.push(lines[at++].trim());
                add(out, inline_into(el('p'), body.join(' ')));
            }
        }
        return out;
    }

    // ── the page ────────────────────────────────────────────────────────────

    function step_anchor(id) {
        return `step-${String(id).replace(/[^A-Za-z0-9]+/g, '-')}`;
    }

    function draw(plan, root) {
        const steps = plan.steps;
        const state_of = new Map(steps.map((step) => [step.id, step.state]));
        const wave_of = plan_waves(steps);
        const status_of = new Map(steps.map((step) => [step.id, step_status(step, state_of)]));
        const model_index = new Map(plan.models.map((model, index) => [model.id, index]));
        const model_label = (id) => (plan.models.find((model) => model.id === id) || {}).label || id;
        const hue = (node, model) => node.style.setProperty('--m', `var(--m${(model_index.get(model) || 0) % HUES})`);

        function chip(step, inline) {
            const status = status_of.get(step.id);
            const node = el('a', `chip chip--${status}${inline ? ' chip--inline' : ''}`);
            node.setAttribute('href', `#${step_anchor(step.id)}`);
            node.dataset.step = step.id;
            node.dataset.wave = String(wave_of.get(step.id));
            node.dataset.status = status;
            const waits = waits_on(step, state_of);
            node.title = [`${step.id} · ${step.title}`, model_label(step.model), WORDS[status], waits.length ? `after ${waits.join(', ')}` : '']
                .filter(Boolean).join(' · ');
            hue(node, step.model);
            return add(node, el('span', 'chip__mark', MARKS[status]), el('b', '', step.id), ' ', el('span', 'chip__title', step.title));
        }

        const count = { done: 0, doing: 0, ready: 0, waiting: 0, dropped: 0 };
        for (const status of status_of.values()) count[status] += 1;
        const owed = steps.length - count.dropped;

        // The head: title, the count, the bar.
        const theme = el('button', 'plan__theme', 'THEME: AUTO');
        theme.type = 'button';
        let theme_at = 0;
        theme.addEventListener('click', () => {
            theme_at = (theme_at + 1) % THEMES.length;
            if (THEMES[theme_at] === 'auto') document.documentElement.removeAttribute('data-theme');
            else document.documentElement.setAttribute('data-theme', THEMES[theme_at]);
            theme.textContent = `THEME: ${THEMES[theme_at].toUpperCase()}`;
        });
        const heading = add(el('div', 'plan__title'), el('h1', '', plan.title), plan.summary ? inline_into(el('p', 'plan__summary'), plan.summary) : null);
        add(root, add(el('header', 'plan__head'), heading, theme));
        const run = plan.run || {};
        const runs_with = [
            run.base ? `Lands on ${run.base}` : '',
            run.parallel ? `${run.parallel} ${run.parallel === 1 ? 'worker' : 'workers'} at most` : '',
        ].filter(Boolean).join(' · ');
        if (runs_with) add(root, el('p', 'note', runs_with));
        const stat = (value, label) => add(el('div', 'stat'), el('b', '', value), el('span', '', label));
        add(root, add(
            el('div', 'plan__stats'),
            stat(`${count.done} / ${owed}`, 'done'),
            stat(count.doing, 'doing'),
            stat(count.ready, 'ready'),
            stat(count.waiting, 'waiting'),
            count.dropped ? stat(count.dropped, 'dropped') : null,
        ));
        const bar = el('div', 'plan__bar');
        bar.setAttribute('role', 'img');
        bar.setAttribute('aria-label', `${count.done} of ${owed} steps done`);
        for (const step of steps) {
            const seg = el('span', `seg seg--${status_of.get(step.id)}`);
            seg.title = `${step.id} · ${WORDS[status_of.get(step.id)]}`;
            bar.append(seg);
        }
        add(root, bar);

        // What can start now.
        const ready = steps.filter((step) => status_of.get(step.id) === 'ready');
        if (ready.length > 0) add(root, add(el('div', 'plan__ready'), el('b', '', 'Ready now'), ...ready.map((step) => chip(step, true))));

        // The chart: phases down, waves across.
        const last_wave = Math.max(1, ...wave_of.values());
        const chart = el('div', 'chart');
        chart.style.gridTemplateColumns = `minmax(130px, 190px) repeat(${last_wave}, minmax(150px, 1fr))`;
        chart.append(el('div', 'chart__corner'));
        for (let wave = 1; wave <= last_wave; wave += 1) {
            const in_wave = steps.filter((step) => wave_of.get(step.id) === wave).length;
            add(chart, add(el('div', 'chart__wave', `Wave ${wave}`), el('span', '', `${in_wave} ${in_wave === 1 ? 'step' : 'steps'}`)));
        }
        for (const phase of plan.phases) {
            const rows = steps.filter((step) => step.phase === phase.id);
            if (rows.length === 0) continue;
            add(chart, add(el('div', 'chart__phase'), el('b', '', `Phase ${phase.id}`), el('span', '', phase.title)));
            for (let wave = 1; wave <= last_wave; wave += 1) {
                add(chart, add(el('div', 'chart__cell'), ...rows.filter((step) => wave_of.get(step.id) === wave).map((step) => chip(step, false))));
            }
        }
        const legend = el('div', 'legend');
        for (const model of plan.models) {
            const swatch = el('span', 'swatch');
            hue(swatch, model.id);
            add(legend, add(el('span', 'legend__item'), swatch, el('span', '', model.use ? `${model.label || model.id}: ${model.use}` : model.label || model.id)));
        }
        add(legend, el('span', 'legend__item', Object.keys(MARKS).map((status) => `${MARKS[status]} ${WORDS[status]}`).join('   ')));
        add(
            root,
            el('h2', '', 'The chart'),
            el('p', 'note', 'Phases run down and waves run across. Every step in one wave can run at the same time: a step sits one wave past the last step it follows.'),
            add(el('div', 'scroll'), chart),
            legend,
        );

        // Every step, under its phase.
        add(root, el('h2', '', 'Steps'));
        for (const phase of plan.phases) {
            const rows = steps.filter((step) => step.phase === phase.id);
            if (rows.length === 0) continue;
            add(root, el('h3', '', `Phase ${phase.id} · ${phase.title}`), phase.delivers ? el('p', 'note', phase.delivers) : null);
            for (const step of rows) add(root, step_card(step));
        }

        function step_refs(ids) {
            const line = el('span');
            ids.forEach((id, index) => {
                if (index > 0) line.append(', ');
                const link = el('a', '', id);
                link.setAttribute('href', `#${step_anchor(id)}`);
                line.append(link);
                if (state_of.has(id)) line.append(` (${state_of.get(id)})`);
            });
            return line;
        }

        function step_card(step) {
            const status = status_of.get(step.id);
            const card = el('article', `step step--${status}`);
            card.id = step_anchor(step.id);
            hue(card, step.model);
            add(card, add(el('h4', 'step__title'), el('span', 'chip__mark', MARKS[status]), `${step.id} · ${step.title}`));
            const model_tag = el('span', 'tag tag--model', model_label(step.model));
            hue(model_tag, step.model);
            add(card, add(
                el('div', 'step__tags'),
                el('span', `tag tag--${status}`, WORDS[status]),
                model_tag,
                step.size ? el('span', 'tag', `size ${step.size}`) : null,
                el('span', 'tag', `wave ${wave_of.get(step.id)}`),
                step.gate === 'operator' ? el('span', 'tag tag--gate', 'with the operator') : null,
                step.risk ? el('span', 'tag tag--risk', `risk ${step.risk}`) : null,
            ));
            const rows = el('dl', 'step__rows');
            const row = (label, value) => add(rows, el('dt', '', label), add(el('dd'), value));
            if (step.state === 'done' && step.done) row('Done', el('span', '', [step.done.at, step.done.note].filter(Boolean).join(' · ')));
            if (step.state === 'doing' && step.claim) row('Held by', el('span', '', [step.claim.by, step.claim.at].filter(Boolean).join(' · ')));
            if ((step.after || []).length > 0) row('After', step_refs(step.after));
            const next = steps.filter((other) => (other.after || []).includes(step.id)).map((other) => other.id);
            if (next.length > 0) row('Unblocks', step_refs(next));
            // A bare path is code; a phrase with quoted code in it is text.
            const file_item = (path) => (path.includes('`') ? inline_into(el('li'), path) : add(el('li'), el('code', '', path)));
            if ((step.files || []).length > 0) row('Files', add(el('ul'), ...step.files.map(file_item)));
            if (step.change) row('Change', markdown_block(step.change));
            if (step.test) row('Test', markdown_block(step.test));
            if (step.done_when) row('Done when', markdown_block(step.done_when));
            if (step.checks?.length) {
                const runs = [...(step.done?.evidence?.runs || [])];
                const check_item = (check) => {
                    const run = check.kind === 'github' ? runs.shift() : null;
                    const label = check.kind === 'github' ? 'GitHub Actions' : 'File';
                    const target = el('code', '', check.name || check.path);
                    const expected = check.kind === 'contains' ? JSON.stringify(check.text) : '';
                    return add(el('li'), label + ' ', target, expected ? ' contains ' + expected : '', run ? ' · run ' + run : '');
                };
                row('Checks', add(el('ul'), ...step.checks.map(check_item)));
                if (step.done?.evidence) row('Passed at', el('code', '', step.done.evidence.revision));
            }
            if (step.notes) row('Notes', markdown_block(step.notes));
            return add(card, rows);
        }

        if (plan.rules) add(root, el('h2', '', 'Rules for every step'), markdown_block(plan.rules));
        for (const section of plan.sections || []) {
            const title = el('h2', '', section.title);
            title.id = section.id;
            add(root, title, markdown_block(section.markdown));
        }
        add(root, add(
            el('footer', 'plan__foot'),
            'A tldrack plan. The JSON block in this file is the plan, and this page is drawn from it. Change it with ',
            el('code', '', 'tldrack plan'),
            ` (claim, done, draw). Format ${plan.format}.`,
        ));
    }

    const root = document.getElementById('tldrack-plan-root');
    const block = document.getElementById('tldrack-plan');
    if (!root || !block) return;
    try {
        draw(JSON.parse(block.textContent), root);
    } catch (error) {
        root.replaceChildren(add(
            el('div', 'plan__error'),
            el('strong', '', 'This plan cannot be drawn. '),
            `${error && error.message ? error.message : error}. Run `,
            el('code', '', 'tldrack plan check'),
            ' on this file.',
        ));
    }
})();
