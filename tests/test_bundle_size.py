"""scripts/bundle_size.py: what a page loads first, over an invented `dist/`.

uvx --from pytest==9.2.0 pytest -q tests/test_bundle_size.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bundle_size
from bundle_size import TOTAL, first_loads, gzip_size, measure, pages, summary
from ratchet import compare, load

GARDEN = """<!doctype html>
<html>
  <head>
    <script type="module" crossorigin src="./assets/garden-a1.js"></script>
    <link rel="modulepreload" crossorigin href="./assets/shared-b2.js">
    <link rel="modulepreload" crossorigin href="./assets/shared-b2.js">
    <link rel="stylesheet" crossorigin href="./assets/garden-c3.css">
    <link rel="icon" href="./favicon.svg">
  </head>
  <body><div id="app"></div></body>
</html>
"""
SHED = """<!doctype html>
<html><head>
<script type="module" crossorigin src="./assets/shed-d4.js"></script>
<link rel="modulepreload" crossorigin href="./assets/shared-b2.js">
</head><body></body></html>
"""


def write(path: Path, text: str) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return text.encode()


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    write(root / "garden.html", GARDEN)
    write(root / "shed.html", SHED)
    write(root / "favicon.svg", "<svg/>")
    write(root / "assets" / "garden-a1.js", "import './shared-b2.js'; console.log('garden');\n" * 40)
    write(root / "assets" / "shared-b2.js", "export const shared = 'trowel';\n" * 25)
    write(root / "assets" / "garden-c3.css", "body { color: green; }\n" * 15)
    write(root / "assets" / "shed-d4.js", "console.log('shed');\n" * 10)
    write(root / "assets" / "lazy-e5.js", "export const later = 'only on demand';\n" * 300)
    return root


def size_of(*paths: Path) -> int:
    return sum(gzip_size(path.read_bytes()) for path in paths)


def test_first_loads_reads_the_entry_its_preloads_and_its_stylesheet_once_each():
    assert first_loads(GARDEN) == ["./assets/garden-a1.js", "./assets/shared-b2.js", "./assets/garden-c3.css"]


def test_measure_counts_what_each_page_loads_first_and_ignores_a_chunk_no_page_loads_first(dist: Path):
    sizes = measure(dist, {"garden": "garden.html", "shed": "shed.html"})
    assets = dist / "assets"
    assert sizes["garden"] == size_of(assets / "garden-a1.js", assets / "shared-b2.js", assets / "garden-c3.css")
    assert sizes["shed"] == size_of(assets / "shed-d4.js", assets / "shared-b2.js")
    assert sizes[TOTAL] == size_of(*(path for path in dist.rglob("*") if path.is_file()))
    (assets / "lazy-e5.js").write_text("export const later = 'grown';\n" * 3000)
    grown = measure(dist, {"garden": "garden.html", "shed": "shed.html"})
    assert (grown["garden"], grown["shed"]) == (sizes["garden"], sizes["shed"])
    assert grown[TOTAL] > sizes[TOTAL]


def test_the_same_bytes_always_measure_the_same(dist: Path):
    assert measure(dist, {"garden": "garden.html"}) == measure(dist, {"garden": "garden.html"})


def test_a_page_the_build_did_not_make_is_an_error(dist: Path):
    with pytest.raises(FileNotFoundError, match="porch"):
        measure(dist, {"porch": "porch.html"})


def test_a_file_the_page_names_but_dist_lacks_is_an_error(dist: Path):
    (dist / "assets" / "shared-b2.js").unlink()
    with pytest.raises(FileNotFoundError, match="shared-b2.js"):
        measure(dist, {"garden": "garden.html"})


@pytest.mark.parametrize("url", ["https://example.test/main.js", "//example.test/main.js"])
def test_remote_assets_cannot_disappear_from_the_total(dist, url):
    write(dist / "garden.html", f'<script src="{url}"></script>')
    with pytest.raises(ValueError, match="from elsewhere"):
        measure(dist, {"garden": "garden.html"})


def test_even_an_existing_asset_must_be_inside_the_build(dist):
    write(dist.parent / "outside.js", "export default 1")
    write(dist / "garden.html", '<script src="../outside.js"></script>')
    with pytest.raises(FileNotFoundError, match="not a file of"):
        measure(dist, {"garden": "garden.html"})


def test_pages_reads_every_input_of_the_vite_config_in_order():
    config = """
        rollupOptions: {
            input: {
                garden: page('garden.html'),
                shed: page("shed.html"),
            },
        },
    """
    assert pages(config) == {"garden": "garden.html", "shed": "shed.html"}


def test_the_racks_config_builds_its_pages():
    assert list(pages(bundle_size.CONFIG.read_text())) == [
        "index",
        "review",
        "diagram",
        "office",
        "evals",
        "settings",
        "training",
        "plans",
        "map",
        "playbooks",
        "findings",
        "decisions",
        "stats",
        "code_map",
    ]


def test_a_rise_past_the_tolerance_is_marked_and_one_within_it_is_not():
    baseline = {"garden": 100_000, "shed": 10_000, TOTAL: 500_000}
    sizes = {"garden": 103_000, "shed": 11_500, TOTAL: 501_000}
    risen, dropped = compare(sizes, baseline, tolerance=bundle_size.TOLERANCE, slack=bundle_size.SLACK)
    assert risen == ["garden"]
    text = summary(sizes, baseline, risen, dropped)
    assert "| garden | 103,000 | 100,000 | +3,000 | risen |" in text
    assert "| shed | 11,500 | 10,000 | +1,500 |  |" in text
    assert "garden: 103000 bytes, the baseline allows 100000 (+2% or +2048 bytes)" in text


def test_the_baseline_holds_every_page_and_the_total():
    baseline = load(bundle_size.BASELINE)
    assert set(baseline) == {*pages(bundle_size.CONFIG.read_text()), TOTAL}
