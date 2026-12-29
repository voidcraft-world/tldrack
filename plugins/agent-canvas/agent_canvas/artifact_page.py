"""A trusted viewer around an opaque-origin sandbox, never raw output on the bridge.

Only base64 payload bytes enter the wrapper. HTML gets a network-denying CSP
before its first byte and runs without same-origin, forms, popups or top navigation.
The viewer itself makes no requests. Download is an explicit user gesture.

Output HTML cannot download: its sandbox has no `allow-downloads`, so a page's own export button
saves nothing. A page that made a picture hands it up instead:

    parent.postMessage({type: "artifact-save", id, name, bytes: ArrayBuffer}, "*", [bytes])

and the viewer answers `{type: "artifact-save-result", id, ok, name | error}`. The viewer saves it
only when the message came from its own sandbox, the bytes are a PNG, JPEG or WebP by their first
bytes and at most 16 MiB, and a click stands behind it. The file name is rebuilt from safe
characters and the extension from the bytes, and the saved blob is untyped like the Download
link's. So a page still cannot save a script, a document or a file nobody clicked for. Adding
`allow-downloads` would allow all three.

A click is the browser's own report (`navigator.userActivation`; a click inside the sandbox counts),
and it lasts about five seconds. Chrome can take longer than that to encode one large PNG, and a
"save every figure" button sends many files. So the viewer holds a click it has seen for one minute,
32 saves and 64 MiB, and a page's button sends `{type: "artifact-save-click"}` in its click handler,
before it starts encoding, for the viewer to see the click while it is live. That allowance is set
once a minute and never topped up inside it, by a new click or by a save, so a page cannot turn one
click into an endless run of files.

── POINTING AND CHANGES ───────────────────────────────────────────────────
Three pages talk by `postMessage`, each only to the next one, and each takes a message only from the window it
expects: the rack page, this viewer inside it, and the artifact's sandbox inside that. The sandbox's end is
`assets/artifact-picker.js`, put in ahead of the artifact's first byte. It shares a page with the artifact, so the
artifact can say anything the picker can. That is why it says so little:

- rack to viewer: `artifact-point {on}`, and `artifact-show {path | line}` to scroll to a place;
- viewer to rack: `artifact-viewer {revision, view, can_point, pointing}` on load and at each change, and
  `artifact-pick {place}`, the thing the operator pressed;
- sandbox to viewer: `artifact-pick`, `artifact-point-end` (Escape) and `artifact-text {request, blocks}`.

A pick is passed on only while pointing is on and the browser reports a real press, cut to known fields. It starts a
comment in the rack and no more: the operator writes the note there and presses SEND there, and neither the viewer
nor the artifact can do either (`comments.py` § WHOSE WORDS ARE WHOSE). A viewer in its own tab has no rack around
it, so it shows CHANGES and has no pointing.

CHANGES compares what the two versions SAY: each is run in its own sandbox and read block by block, so a page that
draws itself with script compares like one that does not, and a reformatted source is no change. Style and script
are not compared; BEFORE shows the old version for those. A text file is compared line by line.
"""

from __future__ import annotations

import base64
import html
import json
from pathlib import Path

# A `srcdoc` page resolves its links against the page around it, so `#part` would open this viewer again inside the
# sandbox. The viewer therefore starts the output with `<base href="about:srcdoc">`, which makes `#part` a place in the
# page. The sandbox inherits the viewer's policy, so both admit an `about:` base, and no address a request could go to.
# The first base wins: one the output carries changes nothing.
ARTIFACT_CSP = (
    "default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; "
    "img-src data: blob:; font-src data:; connect-src 'none'; frame-src 'none'; "
    "form-action 'none'; base-uri about:"
)
VIEWER_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; frame-src blob: data: 'self'; connect-src 'none'; "
    "form-action 'none'; base-uri about:"
)


_STYLE = """html,body{height:100%;margin:0;background:#2d3035;color:#edf0f3;font:13px system-ui}
body{display:flex;flex-direction:column}
header{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;padding:10px 14px;border-bottom:1px solid #4b5057}
#name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}a{color:#a5ddc9}small{color:#b5bdc6}
main{flex:1;min-height:0;display:flex;position:relative}
.pane{flex:1;min-width:0;min-height:0;box-sizing:border-box;border:0;overflow:auto}iframe.pane{background:#fff}
.away{visibility:hidden;position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
pre{margin:0;padding:16px;white-space:pre-wrap;overflow-wrap:anywhere}
img{max-width:100%;height:auto;display:block;margin:auto}p{margin:0;padding:12px 14px}
.pointing,.pointing img{cursor:crosshair}
[hidden]{display:none!important}
#views{display:flex}
#views button{min-height:28px;padding:0 10px;border:1px solid #6b727b;background:none;color:#cfd5db;font:600 11px ui-monospace,monospace}
#views button+button{border-left:0}#views button[aria-pressed=true]{background:#a5ddc9;color:#1c2320}
button{cursor:pointer}button:focus-visible{outline:2px solid #a5ddc9;outline-offset:2px}
ins{background:#1f5c41;color:#e3fff1;text-decoration:none}del{background:#6b2f36;color:#ffe3e5}
.changes{width:300px;flex:none;overflow:auto;border-right:1px solid #4b5057}
.changes ol{list-style:none;margin:0;padding:0}
.changes li>*{display:block;box-sizing:border-box;width:100%;padding:8px 14px;border:0;border-top:1px solid #4b5057;background:none;
color:inherit;font:inherit;text-align:left;overflow-wrap:anywhere}
.changes li>button:hover{background:#3a3e44}.changes small{display:block;margin-bottom:3px;font:600 10px ui-monospace,monospace}
.lines{font:12px/1.6 ui-monospace,monospace}.lines>div{display:flex;padding:0 14px}
.lines small{flex:none;width:6em;white-space:pre;text-align:right;padding-right:1em;user-select:none}
.lines span{white-space:pre-wrap;overflow-wrap:anywhere;min-width:0}
.lines .gone{background:#3f2a2e}.lines .new{background:#24392f}.lines .fold{color:#b5bdc6;background:#363a40;margin:4px 0}
@media(max-width:700px){main{flex-direction:column}.changes{width:auto;max-height:40%;border-right:0;border-bottom:1px solid #4b5057}}
@media(pointer:coarse){#views button{min-height:44px}}"""


def _script(name: str) -> str:
    return (Path(__file__).parent / "assets" / name).read_text(encoding="utf-8")


def _encoded(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def build_artifact_page(row: dict, data: bytes, base: bytes | None = None) -> str:
    """The viewer of one version; `base` is the older one CHANGES and BEFORE show."""
    # Metadata is encoded too: no filename can close the wrapper's script element.
    metadata = {"name": row["name"], "mime": row["mime"], "revision": row.get("revision", "")}
    older = f' data-base="{_encoded(base)}"' if base is not None else ""
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{html.escape(VIEWER_CSP, quote=True)}">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Artifact preview</title>
<style>{_STYLE}</style></head><body data-payload="{_encoded(data)}"{older}
 data-metadata="{_encoded(json.dumps(metadata).encode())}" data-picker="{_encoded(_script("artifact-picker.js").encode())}"
 data-policy="{html.escape(ARTIFACT_CSP, quote=True)}">
<header><span id="name"></span><span id="views" role="group" aria-label="Version" hidden></span><a id="download">Download</a></header>
<small style="padding:6px 14px">Saved copy · self-contained preview · external resources blocked</small>
<main id="preview"></main><script>{_script("artifact-diff.js")}
{_script("artifact-viewer.js")}</script></body></html>'''
