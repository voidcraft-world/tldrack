// Which picture is `[Image #3]`. An agent CLI draws a pasted picture as that text and nothing more,
// so this strip shows each picture of the session's prompts under the number its CLI gave it.
//
// The pairing is the bridge's, read from the conversation's own record: owned by
// bridge/tldrack/session_images.py. This file draws what `GET /session-images` lists and decides
// nothing. A DRAFT is an upload whose prompt is not sent yet: it has no number until the CLI gives
// it one. A bridge without the route answers 404, and the strip stays out of the page.
function create_image_strip(root, session, on_change) {
    const VISIBLE_POLL_MS = 3000;
    const HIDDEN_POLL_MS = 15000;
    const MORE_POLL_MS = 400;       // the record is not read to its end yet: ask again soon
    const ABSENT_POLL_MS = 60000;   // no such route on this bridge: look again after a restart's worth
    const SENT_ID = /^[a-f0-9]{24}$/;
    const DRAFT_ID = /^draft-[a-f0-9]{16}$/;
    const query = `session=${encodeURIComponent(session)}`;
    const file_url = (id) => `/session-images/file?${query}&id=${encodeURIComponent(id)}`;
    let drawn = null;   // what the strip shows, as text: redrawn only when it changes
    let count = 0;
    let shown = true;   // false while the pane shows its other face

    const dialog = document.createElement('dialog');
    dialog.className = 'shot-view';
    dialog.setAttribute('aria-label', 'Prompt image');
    const caption = document.createElement('strong');
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = 'Close ✕';
    close.addEventListener('click', () => dialog.close());
    const bar = document.createElement('div');
    bar.className = 'shot-view__bar';
    bar.append(caption, close);
    const large = document.createElement('img');
    large.alt = '';
    dialog.append(bar, large);
    document.body.append(dialog);
    dialog.addEventListener('close', () => large.removeAttribute('src'));
    // A press on the backdrop closes it; a press on the picture does not.
    dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });

    const clock = (at) => (typeof at === 'number'
        ? new Date(at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '');
    const size = (bytes) => (typeof bytes === 'number' ? `${Math.max(1, Math.ceil(bytes / 1024))} KB` : '');

    function thumb(image, name, note, draft) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = draft ? 'shot shot--draft' : 'shot';
        const about = [name, note, size(image.bytes), clock(image.at)].filter(Boolean).join(' · ');
        button.title = about;
        button.setAttribute('aria-label', `Enlarge ${name}`);
        const picture = document.createElement('img');
        picture.src = file_url(image.id);
        picture.alt = '';
        picture.loading = 'lazy';
        picture.decoding = 'async';
        const label = document.createElement('span');
        label.textContent = name;
        button.append(picture, label);
        button.addEventListener('click', () => {
            caption.textContent = about;
            large.src = file_url(image.id);
            large.alt = name;
            dialog.showModal();
        });
        return button;
    }

    function draw(data) {
        const images = (Array.isArray(data.images) ? data.images : []).filter((image) => image && SENT_ID.test(image.id));
        const drafts = (Array.isArray(data.drafts) ? data.drafts : []).filter((draft) => draft && DRAFT_ID.test(draft.id));
        const next = JSON.stringify([images, drafts]);
        if (next === drawn) return;
        drawn = next;
        count = images.length + drafts.length;
        root.replaceChildren();
        if (count) {
            const head = document.createElement('h2');
            head.textContent = `Prompt images · ${count}`;
            const strip = document.createElement('div');
            strip.className = 'shots';
            let prompt = null;
            for (const image of images) {
                // One time per prompt: Codex starts its numbers again in every prompt, so the time tells
                // two `#1` apart.
                if (image.at !== prompt) {
                    prompt = image.at;
                    const time = document.createElement('small');
                    time.className = 'shot-time';
                    time.textContent = clock(image.at);
                    if (time.textContent) strip.append(time);
                }
                const numbered = Number.isInteger(image.n);
                strip.append(thumb(image, numbered ? `#${image.n}` : 'IMAGE',
                    numbered ? `[Image #${image.n}] in the prompt` : 'the CLI gave it no number', false));
            }
            for (const draft of drafts) {
                strip.append(thumb(draft, 'DRAFT', 'not sent yet: the CLI numbers it when its prompt is sent', true));
            }
            root.append(head, strip);
            strip.scrollTop = strip.scrollHeight;   // the newest are last
        }
        root.hidden = !shown || !count;
        on_change();
    }

    async function poll() {
        let wait = document.hidden ? HIDDEN_POLL_MS : VISIBLE_POLL_MS;
        try {
            const response = await fetch(`/session-images?${query}`);
            if (response.ok) {
                const data = await response.json();
                draw(data);
                if (data.more) wait = MORE_POLL_MS;
            } else if (response.status === 404) {
                wait = ABSENT_POLL_MS;
            }
        } catch {
            // The canvas's own poll already says BRIDGE UNREACHABLE.
        }
        setTimeout(poll, wait);
    }

    function set_shown(value) {
        shown = value;
        root.hidden = !shown || !count;
        if (!shown && dialog.open) dialog.close();
    }

    return { start: poll, count: () => count, set_shown };
}
