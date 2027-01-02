import json
from pathlib import Path
from types import SimpleNamespace

from bridge_plugin import PLUGIN_NAME, create_plugin
from code_map.paths import MAX_COLS
from conftest import git

FIXTURE = Path(__file__).resolve().parents[3] / "schemas/tests/fixtures/code-map.json"


def opened(context):
    plugin = create_plugin(context)
    return plugin, plugin.handle_get("/repos", {})[1]["repos"]


def test_it_mounts_read_only(repo, context_for):
    plugin, _ = opened(context_for(repo))
    assert plugin.name == PLUGIN_NAME == "code-map"
    assert plugin.routes() == [f"/plugin/code-map/{route}" for route in ("repos", "state", "file", "search")]
    assert plugin.handle_get("/nope", {})[0] == 404 and plugin.handle_post("/state", {}, None)[0] == 405


def test_the_repositories_are_the_saved_directories(repo, tmp_path, context_for):
    (tmp_path / "plain").mkdir()
    _, repos = opened(context_for(repo, repo / "src", tmp_path / "plain", tmp_path / "missing"))
    assert [row["name"] for row in repos] == ["Saved garden"], "one row a repository; a plain folder has none"
    _, repos = opened(context_for(repo / "src"))
    assert [row["name"] for row in repos] == ["garden"]
    _, repos = opened(SimpleNamespace(start_dir=str(repo)))
    assert [row["name"] for row in repos] == ["garden"], "a host with no saved list"


def test_only_a_saved_repository_answers(repo, context_for):
    saved = [{"label": "Garden", "path": str(repo)}]
    plugin, [row] = opened(SimpleNamespace(start_dir="", saved_directories=lambda: saved))
    asked = {"repo": [row["id"]]}
    assert plugin.handle_get("/state", asked)[0] == 200
    for other in ({}, {"repo": [str(repo)]}, {"repo": ["0" * 12]}):
        assert plugin.handle_get("/state", other)[0] == 400
    saved.clear()
    assert plugin.handle_get("/state", asked)[0] == 400
    assert plugin.handle_get("/file", {**asked, "path": ["src/a.ts"]})[0] == 400, "taken off Settings, it stops at once"


def test_a_scan_is_kept_until_a_refresh(repo, context_for):
    plugin, [row] = opened(context_for(repo))

    def count(**query):
        return len(plugin.handle_get("/state", {"repo": [row["id"]], **query})[1]["files"])

    before = count()
    git(repo, "add", "untracked.ts")
    assert count() == before
    assert count(refresh=["1"]) == before + 1


def test_a_file_is_read_in_windows(repo, context_for):
    plugin, [row] = opened(context_for(repo))

    def read(path, **query):
        return plugin.handle_get("/file", {"repo": [row["id"]], "path": [path], **query})[1]

    whole = read("src/a.ts")
    assert (whole["from"], whole["lines"], whole["total_lines"], whole["truncated"]) == (
        0,
        ["one", "two", "three", "four"],
        4,
        False,
    )
    assert read("src/a.ts", **{"from": ["1"], "count": ["2"]})["lines"] == ["two", "three"]
    assert read("src/a.ts", **{"from": ["9"], "count": ["x"]})["lines"] == []
    tabs = read("src/tabs.ts")["lines"]
    assert tabs[0] == "    indented" and len(tabs[1]) == MAX_COLS


def test_a_file_outside_the_tracked_text_is_refused(repo, context_for):
    plugin, [row] = opened(context_for(repo))
    for path in (
        "",
        "untracked.ts",
        ".env",
        "pic.png",
        "src/link.ts",
        "../outside.ts",
        str(repo / "src/a.ts"),
        "src/../src/a.ts",
    ):
        status, body = plugin.handle_get("/file", {"repo": [row["id"]], "path": [path]})
        assert status == 400, path
        assert str(repo) not in body["error"]


def test_a_file_swapped_for_a_link_after_the_scan_is_refused(repo, tmp_path, context_for):
    plugin, [row] = opened(context_for(repo))
    plugin.handle_get("/state", {"repo": [row["id"]]})
    (repo / "src/a.ts").unlink()
    (repo / "src/a.ts").symlink_to(tmp_path / "outside.ts")
    assert plugin.handle_get("/file", {"repo": [row["id"]], "path": ["src/a.ts"]})[0] == 400


def test_the_answers_have_the_shape_the_page_reads(repo, context_for):
    fixture = json.loads(FIXTURE.read_text())
    plugin, [row] = opened(context_for(repo))
    asked = {"repo": [row["id"]], "path": ["src/a.ts"]}
    for route in ("repos", "state", "file"):
        assert plugin.handle_get(f"/{route}", asked)[1].keys() == fixture[route].keys()
    assert row.keys() == fixture["repos"]["repos"][0].keys()
    state = plugin.handle_get("/state", asked)[1]
    assert state["files"][0].keys() == fixture["state"]["files"][0].keys()


def test_search_only_returns_saved_tracked_text(repo, context_for):
    context = context_for(repo)
    plugin, [row] = opened(context)
    asked = {"repo": [row["id"]], "mode": ["definition"], "q": ["fold"]}
    assert plugin.handle_get("/search", asked)[0] == 503

    def search(root, query, definitions, semantic):
        assert (root, query, definitions) == (str(repo), "fold", not semantic)
        return {
            "rows": [{"path": name, "line": 2, "text": "fold"} for name in ("src/a.ts", "untracked.ts", ".env")],
            "cut": False,
            **({"embedded": 3} if semantic else {}),
        }

    context.code_lookup = search
    plugin, _ = opened(context)
    assert plugin.handle_get("/search", asked) == (
        200,
        {"version": 1, "repo": row["id"], "rows": [{"path": "src/a.ts", "line": 2, "text": "fold"}], "cut": False},
    )
    assert plugin.handle_get("/search", {**asked, "mode": ["semantic"]})[1]["embedded"] == 3
    for bad in ({"q": ["\n"]}, {"mode": ["all"]}, {"repo": ["bad"]}, {"root": [str(repo)]}, {"q": ["a", "b"]}):
        assert plugin.handle_get("/search", {**asked, **bad})[0] == 400
    plugin._lookup = lambda *_: (_ for _ in ()).throw(ValueError("sensitive"))
    assert plugin.handle_get("/search", asked) == (500, {"error": "Could not search this checkout"})
    plugin._lookup = search
    assert plugin.handle_get("/search", asked)[0] == 200
