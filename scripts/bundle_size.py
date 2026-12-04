"""The gzip bytes each page of the rack loads first, held to a baseline that only goes down.

A page is one input of `ui/vite.config.ts`. What it loads first is what its built HTML names before any
script runs: its entry script, its `modulepreload` links and its stylesheets, each file counted once.
A chunk only a dynamic `import()` reaches is not counted: it costs nothing until it is asked for. `total`
is every file of `dist/`. Each is gzipped at level 9 with no timestamp, so the same bytes always give
the same number.

The tolerance (a dependency bump moves bytes a little) and the grain: owned by `docs/TESTING.md`
§ Numbers — see the note there. The baseline's shape and its flags: owned by `scripts/ratchet.py` — see
the note there. Measure a `dist/` built from this checkout, never the one the live rack serves.

The output is Markdown, so CI appends it to the run summary as it is.

    npm run build                                  # in ui/, first
    python3 scripts/bundle_size.py --check         # every page against the baseline (exit 1 on a rise)
    python3 scripts/bundle_size.py --tighten       # bank every drop into the baseline
    python3 scripts/bundle_size.py --record        # write today's bytes as they are (a rise too: say why in the commit)
"""

from __future__ import annotations

import argparse
import gzip
import re
import sys
from collections.abc import Mapping, Sequence
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import ROOT  # noqa: E402
from ratchet import add_flags, compare, load, report, save, tighten  # noqa: E402

BASELINE = ROOT / "tests" / "size-baseline.json"
CONFIG = ROOT / "ui" / "vite.config.ts"
DIST = ROOT / "ui" / "dist"
TOTAL = "total"
#: How far bytes may rise before they count: owned by docs/TESTING.md § Numbers — see the note there.
TOLERANCE = 0.02
SLACK = 2048
#: One page of the build's input: `name: page('file.html')`.
PAGE = re.compile(r"^\s*(?P<name>[A-Za-z_][\w-]*)\s*:\s*page\(\s*['\"](?P<file>[^'\"]+\.html)['\"]\s*\)", re.MULTILINE)


def pages(config: str) -> dict[str, str]:
    """`{page: html file}` for every page the vite config builds, in its order."""
    found = {match["name"]: match["file"] for match in PAGE.finditer(config)}
    if not found:
        raise ValueError("the vite config names no page")
    return found


class _FirstLoads(HTMLParser):
    """Every file a page's HTML loads before a script runs, in order, once each."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        named = {key: value or "" for key, value in attrs}
        rel = set(named.get("rel", "").lower().split())
        if tag == "script" and named.get("src"):
            self._add(named["src"])
        elif tag == "link" and rel & {"modulepreload", "stylesheet"} and named.get("href"):
            self._add(named["href"])

    def _add(self, url: str) -> None:
        if url not in self.found:
            self.found.append(url)


def first_loads(html: str) -> list[str]:
    """The URLs a page loads first, as its HTML writes them."""
    parser = _FirstLoads()
    parser.feed(html)
    parser.close()
    return parser.found


def gzip_size(data: bytes) -> int:
    return len(gzip.compress(data, compresslevel=9, mtime=0))


def measure(dist: Path, page_files: Mapping[str, str] | None = None) -> dict[str, int]:
    """`{page: gzip bytes of what it loads first}` and `total`, the gzip bytes of every file of `dist`.

    A page whose HTML is missing, or which names a file `dist` does not hold, is an error: a number
    measured without it would be a drop nobody made."""
    dist = dist.resolve()
    page_files = pages(CONFIG.read_text()) if page_files is None else page_files
    sizes: dict[str, int] = {}
    cache: dict[Path, int] = {}
    for name, file in page_files.items():
        html = dist / file
        if not html.is_file():
            raise FileNotFoundError(f"{name}: {file} is not in {dist}: build the page first")
        loaded = set()
        for url in first_loads(html.read_text()):
            parts = urlsplit(url)
            if parts.scheme or parts.netloc:
                raise ValueError(f"{name}: loads {url} from elsewhere, which this count cannot see")
            path = (dist / parts.path.lstrip("/") if parts.path.startswith("/") else html.parent / parts.path).resolve()
            if dist not in path.parents or not path.is_file():
                raise FileNotFoundError(f"{name}: loads {url}, which is not a file of {dist}")
            loaded.add(path)
        sizes[name] = sum(cache.setdefault(path, gzip_size(path.read_bytes())) for path in loaded)
    sizes[TOTAL] = sum(gzip_size(path.read_bytes()) for path in sorted(dist.rglob("*")) if path.is_file())
    return sizes


def summary(sizes: Mapping[str, int], baseline: Mapping[str, float], risen: Sequence[str], dropped: Sequence[str]) -> str:
    """The run summary in Markdown: each page against its baseline, and what rose past the tolerance."""
    lines = [
        "### Bundle size: gzip bytes each page loads first",
        "",
        "| page | bytes | baseline | change | |",
        "|---|--:|--:|--:|---|",
    ]
    for name, size in sizes.items():
        allowed = baseline.get(name)
        change = "new" if allowed is None else f"{size - allowed:+,.0f}"
        mark = "risen" if name in risen else ""
        lines.append(f"| {name} | {size:,} | {'' if allowed is None else f'{allowed:,.0f}'} | {change} | {mark} |")
    said = report(
        risen, dropped, sizes, baseline, name="bundle_size", unit="bytes", keys="pages", tolerance=TOLERANCE, slack=SLACK
    )
    if said:
        lines += ["", "**Against the baseline**", "", "```", said, "```"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dist", type=Path, default=DIST, help="the built ui to measure (default: this checkout's ui/dist)")
    parser.add_argument("--check", action="store_true", help="exit 1 when a page rises past the tolerance")
    add_flags(parser)
    args = parser.parse_args(argv)
    try:
        sizes = measure(args.dist)
    except (OSError, ValueError) as error:
        print(f"bundle_size: {error}", file=sys.stderr)
        return 2
    baseline = load(BASELINE)
    risen, dropped = compare(sizes, baseline, tolerance=TOLERANCE, slack=SLACK)
    if args.tighten or args.record:
        baseline = dict(sizes) if args.record else tighten(sizes, baseline)
        save(BASELINE, baseline)
        print(f"bundle_size: baseline holds {len(baseline)} numbers, each page and the total\n")
        risen, dropped = compare(sizes, baseline, tolerance=TOLERANCE, slack=SLACK)
    print(summary(sizes, baseline, risen, [] if args.tighten else dropped))
    return 1 if args.check and risen else 0


if __name__ == "__main__":
    sys.exit(main())
