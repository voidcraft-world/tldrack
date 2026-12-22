// What the operator has picked or typed on a canvas and not sent yet, kept in this browser.
//
// WHY. Answers to several questions are held in the page until SEND, and the page does not live that
// long: the rack reloads, a bridge restart remounts its frame, and the agent may rewrite the canvas
// while the operator is still choosing. Each of those cleared every answer.
//
// A draft belongs to the QUESTION, not to the canvas's revision: its key is the whole block, so a
// rewrite that leaves a question as it was keeps its answer, and one that changes a word of it or of
// its options starts empty. A canvas's drafts go once its answers reach the agent, or after a week.
//
// With storage blocked or full the drafts last as long as the page, which still covers a redraw.
function create_draft_store(open_storage, now = Date.now) {
    const KEY = 'tldrack:canvas-drafts';
    const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
    const MAX_CANVASES = 20;
    const plain = (value) => (value && typeof value === 'object' && !Array.isArray(value) ? value : {});
    let blocked = null;

    /** Every canvas's drafts: `{ canvas: { at, answers: { question: answer } } }`, newest first. */
    function load() {
        if (blocked) return blocked;
        try {
            const rows = Object.entries(plain(JSON.parse(open_storage().getItem(KEY) || '{}')))
                .filter(([, row]) => now() - plain(row).at < MAX_AGE_MS)
                .sort(([, a], [, b]) => b.at - a.at);
            return Object.fromEntries(rows.slice(0, MAX_CANVASES));
        } catch {
            return {};
        }
    }

    function save(canvases) {
        try {
            open_storage().setItem(KEY, JSON.stringify(canvases));
            blocked = null;
        } catch {
            blocked = canvases;
        }
    }

    return {
        read(canvas) {
            return plain(plain(load()[canvas]).answers);
        },
        keep(canvas, answers) {
            save({ ...load(), [canvas]: { at: now(), answers } });
        },
        forget(canvas) {
            const { [canvas]: gone, ...rest } = load();
            if (gone) save(rest);
        },
    };
}
