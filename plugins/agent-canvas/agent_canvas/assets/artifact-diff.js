// What changed between two versions of an artifact, as lists. Pure: no page and no messages, so
// tests/fixtures/artifact-diff-harness.cjs runs it as it is. The viewer (artifact-viewer.js) shows the result.
const artifact_diff = (() => {
    'use strict';
    // Myers' greedy diff keeps one row per edit, so its memory grows with the square of the edits. Two
    // versions further apart than this are shown as one replaced by the other, which is what they are.
    const MAX_EDITS = 1500;
    const PAIR_RUN = 200;
    const PAIR_LIKENESS = 0.4;

    /** `[{op: 'same'|'gone'|'new', a, b}]` in reading order; `a` and `b` are indexes into the two lists. */
    function diff(a, b) {
        let head = 0;
        while (head < a.length && head < b.length && a[head] === b[head]) head += 1;
        let tail = 0;
        while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail += 1;
        const steps = [];
        for (let i = 0; i < head; i += 1) steps.push({ op: 'same', a: i, b: i });
        const middle = edits(a.slice(head, a.length - tail), b.slice(head, b.length - tail));
        for (const step of middle) steps.push({ op: step.op, a: step.a + head, b: step.b + head });
        for (let i = tail; i > 0; i -= 1) steps.push({ op: 'same', a: a.length - i, b: b.length - i });
        return steps;
    }

    function replaced(a, b) {
        return [...a.map((_, i) => ({ op: 'gone', a: i, b: 0 })), ...b.map((_, i) => ({ op: 'new', a: a.length, b: i }))];
    }

    function edits(a, b) {
        if (!a.length || !b.length) return replaced(a, b);
        const max = Math.min(a.length + b.length, MAX_EDITS);
        const zero = max + 1;
        const reach = new Int32Array(2 * max + 3);
        const trace = [];
        const goes_down = (row, at, k, d) => k === -d || (k !== d && row[at + k - 1] < row[at + k + 1]);
        for (let d = 0; d <= max; d += 1) {
            trace.push(reach.slice(zero - d - 1, zero + d + 2));
            for (let k = -d; k <= d; k += 2) {
                let x = goes_down(reach, zero, k, d) ? reach[zero + k + 1] : reach[zero + k - 1] + 1;
                while (x < a.length && x - k < b.length && a[x] === b[x - k]) x += 1;
                reach[zero + k] = x;
                if (x >= a.length && x - k >= b.length) return walk_back(a, b, trace, goes_down);
            }
        }
        return replaced(a, b);
    }

    function walk_back(a, b, trace, goes_down) {
        const steps = [];
        let x = a.length;
        let y = b.length;
        for (let d = trace.length - 1; d >= 0; d -= 1) {
            const at = d + 1;
            const k = x - y;
            const from_k = goes_down(trace[d], at, k, d) ? k + 1 : k - 1;
            const from_x = d ? trace[d][at + from_k] : 0;
            const from_y = d ? from_x - from_k : 0;
            while (x > from_x && y > from_y) steps.push({ op: 'same', a: --x, b: --y });
            if (d) steps.push(x === from_x ? { op: 'new', a: x, b: --y } : { op: 'gone', a: --x, b: y });
        }
        return steps.reverse();
    }

    const word_set = text => new Set(text.toLowerCase().match(/[\p{L}\p{N}_]+/gu) || []);
    function likeness(a, b) {
        if (!a.size || !b.size) return 0;
        let shared = 0;
        for (const word of a) if (b.has(word)) shared += 1;
        return (2 * shared) / (a.size + b.size);
    }

    /** Which of the `gone` run each of the `fresh` run replaces. As many as there were pair in order, so a table
     *  cell that went from 10 to 12 is a change; otherwise two pair when they share enough words. */
    function pair_run(gone, fresh, before, after) {
        if (gone.length === fresh.length) return new Map(fresh.map((b, i) => [b, gone[i]]));
        const pairs = new Map();
        if (gone.length > PAIR_RUN || fresh.length > PAIR_RUN) return pairs;
        const words = gone.map(a => word_set(before[a]));
        let from = 0;
        for (const b of fresh) {
            const wanted = word_set(after[b]);
            const at = words.findIndex((had, i) => i >= from && likeness(had, wanted) >= PAIR_LIKENESS);
            if (at < 0) continue;
            pairs.set(b, gone[at]);
            from = at + 1;
        }
        return pairs;
    }

    /** `[{kind: 'same'|'changed'|'added'|'removed', a?, b?}]` for two lists of texts, in reading order. */
    function changes(before, after) {
        const found = [];
        let gone = [];
        let fresh = [];
        const settle = () => {
            const pairs = pair_run(gone, fresh, before, after);
            let next = 0;
            const drop_until = a => {
                while (next < gone.length && gone[next] < a) found.push({ kind: 'removed', a: gone[next++] });
            };
            for (const b of fresh) {
                const a = pairs.get(b);
                if (a === undefined) {
                    found.push({ kind: 'added', b });
                    continue;
                }
                drop_until(a);
                next += 1;
                found.push({ kind: 'changed', a, b });
            }
            drop_until(Infinity);
            gone = [];
            fresh = [];
        };
        for (const step of diff(before, after)) {
            if (step.op === 'gone') gone.push(step.a);
            else if (step.op === 'new') fresh.push(step.b);
            else {
                if (gone.length || fresh.length) settle();
                found.push({ kind: 'same', a: step.a, b: step.b });
            }
        }
        if (gone.length || fresh.length) settle();
        return found;
    }

    /** One changed text as `[{op, text}]`, word by word. */
    function words(before, after) {
        const split = text => text.match(/[\p{L}\p{N}_]+|\s+|[^\p{L}\p{N}_\s]/gu) || [];
        const a = split(before);
        const b = split(after);
        const parts = [];
        for (const step of diff(a, b)) {
            const text = step.op === 'gone' ? a[step.a] : b[step.b];
            const last = parts.at(-1);
            if (last?.op === step.op) last.text += text;
            else parts.push({ op: step.op, text });
        }
        return parts;
    }

    return { changes, words };
})();
