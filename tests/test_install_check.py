"""scripts/install_check.py: the scratch project, the module of every export, and the problem lines.

    uvx --from pytest==9.2.0 pytest -q tests/test_install_check.py

No test here reaches the registry: `run` is replaced by a fake that "installs" a local tarball by
extracting it, and reports the build tools' exit codes as each test sets them. The real install is the
`release-install` workflow's.
"""

from __future__ import annotations

import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import install_check  # noqa: E402
import pack  # noqa: E402
from install_check import Package  # noqa: E402

TOOLS = dict.fromkeys(install_check.TOOLS, "^1.0.0")  # invented ranges


def tarball(path: Path, manifest: dict, files: dict[str, str]) -> Path:
    """An npm-shaped tarball: every member under `package/`, the manifest among them."""
    with tarfile.open(path, "w:gz") as tar:
        for name, text in {"package.json": json.dumps(manifest), **files}.items():
            data = text.encode()
            info = tarfile.TarInfo(f"package/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def invented_release(directory: Path, version: str = "0.1.0", ui_exports: dict | None = None) -> Path:
    """Both tarballs of an invented release, as `pack.py` would leave them in `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    tarball(
        directory / pack.asset_name("schemas", version),
        {"name": "@tldrack/schemas", "version": version, "exports": {"./*.ts": "./src/*.ts", "./*": "./src/*.ts"}},
        {"src/lamp.ts": "export const LAMP = 1;\n", "src/deep/wick.ts": "export const WICK = 2;\n"},
    )
    exports = ui_exports or {
        "./package.json": "./package.json",
        "./shelf/Shelf.vue": "./src/shelf/Shelf.vue",
        "./shelf/shelf.css": "./src/shelf/shelf.css",
        "./shelf/count.ts": "./src/shelf/count.ts",
    }
    tarball(
        directory / pack.asset_name("ui", version),
        {
            "name": "@tldrack/ui",
            "version": version,
            "exports": exports,
            "dependencies": {"@tldrack/schemas": pack.asset_url("schemas", version)},
        },
        {
            "src/shelf/Shelf.vue": "<template><p>shelf</p></template>\n",
            "src/shelf/shelf.css": "p { margin: 0; }\n",
            "src/shelf/count.ts": "export const COUNT = 3;\n",
        },
    )
    return directory


@pytest.fixture
def fake_tools(monkeypatch):
    """`run` without a registry: `npm install` extracts each `file:` dependency into node_modules, and
    each build tool exits with the code (and output) `codes` holds for it. Records every command."""
    calls: list[list[str]] = []
    codes: dict[str, tuple[int, str]] = {}

    def run(args, cwd):
        calls.append(list(args))
        if args[:2] == ["npm", "install"]:
            if "npm install" in codes:
                return codes["npm install"]
            deps = json.loads((cwd / "package.json").read_text())["dependencies"]
            for name, spec in deps.items():
                target = cwd / "node_modules" / name
                with tarfile.open(spec.removeprefix("file:")) as tar:
                    for member in tar.getmembers():
                        out = target / member.name.split("/", 1)[1]
                        out.parent.mkdir(parents=True, exist_ok=True)
                        out.write_bytes(tar.extractfile(member).read())
            return 0, ""
        tool = "vite build" if "vite" in args else "vue-tsc"
        return codes.get(tool, (0, ""))

    monkeypatch.setattr(install_check, "run", run)
    return calls, codes


# --- The module of every export -------------------------------------------------------------------


def test_the_entry_imports_every_exports_key_of_an_invented_manifest():
    ui = Package(
        {
            "name": "@tldrack/ui",
            "exports": {
                "./package.json": "./package.json",
                "./a/Pane.vue": "./src/a/Pane.vue",
                "./a/pane.ts": "./src/a/pane.ts",
                "./a/pane.css": "./src/a/pane.css",
                "./b": {"types": "./src/b.ts", "import": "./src/b.ts"},
                "./private/*": None,
            },
        },
        frozenset({"package.json", "src/a/Pane.vue", "src/a/pane.ts", "src/a/pane.css", "src/b.ts"}),
    )
    source = install_check.entry_source([ui])
    for specifier in ("@tldrack/ui/package.json", "@tldrack/ui/a/Pane.vue", "@tldrack/ui/a/pane.ts", "@tldrack/ui/b"):
        assert f'from "{specifier}";' in source
    assert 'import "@tldrack/ui/a/pane.css";' in source  # a stylesheet: a side effect, never bound
    assert "private" not in source.split("\n", 2)[2]  # a blocked key imports nothing
    assert "export const modules: readonly unknown[] = [m0, m1, m2, m3];" in source


def test_a_pattern_key_is_one_import_per_file_it_matches():
    schemas = Package(
        {"name": "@tldrack/schemas", "exports": {"./*.ts": "./src/*.ts", "./*": "./src/*.ts"}},
        frozenset({"package.json", "src/lamp.ts", "src/deep/wick.ts", "src/notes.md"}),
    )
    entries, problems = install_check.export_entries(schemas)
    assert problems == []
    assert sorted(spec for _, spec in entries) == [
        "@tldrack/schemas/deep/wick",
        "@tldrack/schemas/deep/wick.ts",
        "@tldrack/schemas/lamp",
        "@tldrack/schemas/lamp.ts",
    ]


def test_a_key_whose_file_is_absent_is_a_problem_and_left_out_of_the_module():
    ui = Package(
        {"name": "@tldrack/ui", "exports": {"./here.ts": "./src/here.ts", "./gone.ts": "./src/gone.ts", "./none/*": "./x/*.ts"}},
        frozenset({"src/here.ts"}),
    )
    entries, problems = install_check.export_entries(ui)
    assert entries == [("./here.ts", "@tldrack/ui/here.ts")]
    assert problems == [
        "@tldrack/ui: exports './gone.ts' names ./src/gone.ts, which the package does not hold",
        "@tldrack/ui: exports './none/*' names ./x/*.ts, which matches no file the package holds",
    ]
    assert "gone" not in install_check.entry_source([ui])


# --- The project ------------------------------------------------------------------------------------


def test_a_local_project_overrides_schemas_with_the_local_tarball(tmp_path):
    specs = install_check.local_specs(invented_release(tmp_path / "rel"))
    install_check.scratch_project(specs, tmp_path / "proj", TOOLS)
    manifest = json.loads((tmp_path / "proj" / "package.json").read_text())
    assert manifest["dependencies"]["@tldrack/schemas"] == f"file:{(tmp_path / 'rel' / 'tldrack-schemas-0.1.0.tgz').resolve()}"
    # ui pins schemas to the release URL; the override is what makes the tree take the local one.
    assert manifest["overrides"]["@tldrack/schemas"] == "$@tldrack/schemas"
    assert manifest["devDependencies"] == TOOLS
    assert (tmp_path / "proj" / "vite.config.mjs").is_file() and (tmp_path / "proj" / "tsconfig.json").is_file()


def test_a_released_project_has_no_override_and_the_release_urls():
    manifest = install_check.project_manifest(install_check.released_specs("0.2.0-rc.1"), TOOLS)
    assert "overrides" not in manifest
    assert manifest["dependencies"]["@tldrack/ui"] == pack.asset_url("ui", "0.2.0-rc.1")


def test_the_tools_are_the_ranges_ui_names_and_a_missing_one_is_refused():
    ui = {"dependencies": {"vue": "^3.5.0"}, "devDependencies": {"vite": "^8.0.0", "vue-tsc": "^3.0.0", "typescript": "^6.0.0"}}
    with pytest.raises(install_check.CheckError, match="@vitejs/plugin-vue"):
        install_check.tool_specs(ui)
    ui["devDependencies"]["@vitejs/plugin-vue"] = "^6.0.0"
    assert install_check.tool_specs(ui)["vue"] == "^3.5.0"
    # The tree's own ui names every one, or the workflow would refuse before installing anything.
    assert set(install_check.tool_specs(json.loads(install_check.UI_MANIFEST.read_text()))) == set(install_check.TOOLS)


def test_a_directory_must_hold_one_tarball_per_package_at_one_version(tmp_path):
    with pytest.raises(install_check.CheckError, match="want one tldrack-schemas"):
        install_check.local_specs(tmp_path)
    rel = invented_release(tmp_path / "rel")
    (rel / pack.asset_name("ui", "0.1.0")).rename(rel / pack.asset_name("ui", "0.1.1"))
    with pytest.raises(install_check.CheckError, match="different versions"):
        install_check.local_specs(rel)


# --- The check --------------------------------------------------------------------------------------


def test_a_clean_release_has_no_problems_and_every_export_reaches_the_module(tmp_path, fake_tools):
    calls, _ = fake_tools
    specs = install_check.local_specs(invented_release(tmp_path / "rel"))
    assert install_check.check(specs, tmp_path / "proj") == []
    assert [c[:2] for c in calls] == [["npm", "install"], ["npx", "--no-install"], ["npx", "--no-install"]]
    assert "--ignore-scripts" in calls[0]
    entry = (tmp_path / "proj" / install_check.ENTRY).read_text()
    assert 'from "@tldrack/ui/shelf/Shelf.vue";' in entry and 'from "@tldrack/schemas/deep/wick";' in entry


def test_a_tarball_that_lacks_an_exported_file_yields_a_problem_naming_the_key(tmp_path, fake_tools):
    exports = {"./shelf/count.ts": "./src/shelf/count.ts", "./shelf/lost.ts": "./src/shelf/lost.ts"}
    specs = install_check.local_specs(invented_release(tmp_path / "rel", ui_exports=exports))
    assert install_check.check(specs, tmp_path / "proj") == [
        "@tldrack/ui: exports './shelf/lost.ts' names ./src/shelf/lost.ts, which the package does not hold"
    ]


def test_each_failed_tool_is_its_own_problem_lines(tmp_path, fake_tools):
    _, codes = fake_tools
    codes["vue-tsc"] = (
        2,
        "node_modules/@tldrack/ui/src/shelf/count.ts(1,8): error TS7016: Could not find a declaration file for module 'lamp'.\n"
        "Found 1 error.\n",
    )
    codes["vite build"] = (1, 'vite v8\nbuilding for production...\n[vite]: Rollup failed to resolve import "lamp"\n')
    problems = install_check.check(install_check.local_specs(invented_release(tmp_path / "rel")), tmp_path / "proj")
    assert problems == [
        'vite build: exit 1: vite v8 | building for production... | [vite]: Rollup failed to resolve import "lamp"',
        "vue-tsc: node_modules/@tldrack/ui/src/shelf/count.ts(1,8): error TS7016: Could not find a declaration file for module 'lamp'.",
    ]  # one line per `error TS`: the count after them says nothing new


def test_a_failed_install_stops_the_check(tmp_path, fake_tools):
    calls, codes = fake_tools
    codes["npm install"] = (1, "npm error code E404\nnpm error 404 Not Found\n")
    problems = install_check.check(install_check.released_specs("0.1.0"), tmp_path / "proj")
    assert problems == ["npm install: npm error code E404", "npm install: npm error 404 Not Found"]
    assert len(calls) == 1


def test_main_needs_exactly_one_source(capsys):
    for argv in ([], ["somewhere", "--released", "0.1.0"]):
        with pytest.raises(SystemExit) as exit_:
            install_check.main(argv)
        assert exit_.value.code == 2
    assert install_check.main(["--released", "not-a-version"]) == 2
    assert "not a release version" in capsys.readouterr().out


def test_tool_output_reads_relative_to_the_project(tmp_path):
    code, output = install_check.run([sys.executable, "-c", "import os; print(os.getcwd() + '/x.ts: oops')"], tmp_path)
    assert (code, output.strip()) == (0, "x.ts: oops")
