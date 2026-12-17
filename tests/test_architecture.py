"""Planted import, wire, API and tarball regressions for the architecture inventory."""

import json
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import architecture as checks


def put(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def test_relative_and_absolute_cycles_exclude_lazy_edges(tmp_path):
    modules = {
        "bridge/tldrack/one.py": "from . import two\n",
        "bridge/tldrack/two.py": "from .lead import three\n",
        "bridge/tldrack/lead/three.py": "from tldrack.one import method\n",
        "bridge/tldrack/lead/other.py": "raise AssertionError('never imported')",
    }
    for path, text in modules.items():
        put(tmp_path, path, text)
    boundaries, cycles = checks.python_graph(tmp_path, set(modules))
    assert not boundaries and len(cycles) == 1
    assert set(cycles[0][1].split(" → ")) == {"tldrack.one", "tldrack.two", "tldrack.lead.three"}
    for block in ("if TYPE_CHECKING:", "if typing.TYPE_CHECKING:", "def deferred():", "async def later():"):
        put(tmp_path, "bridge/tldrack/lead/three.py", block + "\n    from ..one import method")
        assert checks.python_graph(tmp_path, set(modules)) == ([], [])


def test_plugin_and_model_boundaries_even_for_local_imports(tmp_path):
    modules = {
        "bridge/tldrack/main.py": "",
        "bridge/tldrack/lead/models.py": "from .. import main\nfrom .cli import run",
        "bridge/tldrack/tests/test_case.py": "import pytest",
        "plugins/one/first/service.py": "def run():\n    from second import service\n    from tests import helper",
        "plugins/two/second/service.py": "import tldrack.main",
        "plugins/laya/laya_bridge/review.py": "",
        "lab/laya_lab/train.py": "from laya_bridge import review\nimport tldrack.main",
    }
    for path, text in modules.items():
        put(tmp_path, path, text)
    boundaries, _ = checks.python_graph(tmp_path, set(modules))
    assert [path for path, _ in boundaries] == [
        "bridge/tldrack/lead/models.py:1",
        "bridge/tldrack/lead/models.py:2",
        "plugins/one/first/service.py:2",
        "plugins/one/first/service.py:3",
        "plugins/two/second/service.py:1",
    ]


@pytest.mark.parametrize(
    ("file", "before", "after", "expected"),
    [
        (checks.WIRE, "done, reply, open", "done, open", "Band"),
        (checks.WIRE, "val reference_open: Boolean,", "val reference_open: String,", "reference_open"),
        (checks.WIRE, "val answer_id: String)", "val old_id: String)", "UndoRequest.answer_id"),
        (checks.PLUGIN + "review_log.py", '"agree", "flip", "skip"', '"agree", "skip"', "ReviewAnswer"),
        (checks.PLUGIN + "review.py", 'optional=("needs", "wave")', 'optional=("needs",)', "AnswerRequest"),
        (checks.SCHEMA, "wave: z.boolean().optional()", "wave: z.boolean()", "UndoRequest"),
    ],
)
def test_wire_drift(tmp_path, file, before, after, expected):
    put(
        tmp_path,
        checks.WIRE,
        """
        enum class Band { done, reply, open }
        enum class Needs { read }
        enum class ReviewAnswer { agree, flip, skip }
        data class AnswerRequest(val reference_open: Boolean, val needs: Needs? = null)
        data class UndoRequest(val answer_id: String)
    """,
    )
    put(
        tmp_path,
        checks.SCHEMA,
        """
        const REVIEW_BANDS = ['done', 'reply', 'open']
        const REVIEW_NEEDS = ['read']
        const reviewAnswerSchema = z.enum(['agree', 'flip', 'skip'])
        const reviewAnswerRequestSchema = z.strictObject({
            reference_open: z.boolean(), needs: reviewNeedsSchema.optional(), wave: z.array(textKey).optional()
        })
        const reviewUndoRequestSchema = z.strictObject({ answer_id: z.string(), wave: z.boolean().optional() })
    """,
    )
    put(tmp_path, checks.PLUGIN + "review_log.py", 'ANSWERS = ("agree", "flip", "skip")\nNEEDS = ("read",)')
    put(tmp_path, checks.PLUGIN + "review_data.py", 'BANDS = ("done", "reply", "open")')
    put(
        tmp_path,
        checks.PLUGIN + "review.py",
        """
def answer(body): return _body(body, ("reference_open",), optional=("needs", "wave"))
def undo(body): return _body(body, ("answer_id",), optional=("wave",))
    """,
    )
    assert not checks.wire_contracts(tmp_path)
    target = tmp_path / file
    assert before in target.read_text()
    target.write_text(target.read_text().replace(before, after))
    assert any(expected in reason for _, reason in checks.wire_contracts(tmp_path))


def test_schema_api_changes(tmp_path, monkeypatch):
    assert checks.api_changes(tmp_path) is None
    put(tmp_path, checks.API, json.dumps({"one": "v1", "two": "v1", "three": "v1"}))
    monkeypatch.setattr(checks, "api_snapshot", lambda root: {"two": "v2", "three": "v1", "four": "v1"})
    assert set(checks.api_changes(tmp_path)) == {
        ("one", "Removed public module"),
        ("two", "Public API changed"),
        ("four", "New public module"),
    }


def test_schema_snapshot_uses_the_compiler_output_and_export_map(tmp_path, monkeypatch):
    put(tmp_path, "schemas/node_modules/.bin/tsc", "")
    put(tmp_path, "schemas/package.json", '{"exports": {"./*": "./src/*.ts"}}')
    monkeypatch.setattr(checks.shutil, "which", lambda name: name)

    def emit(argv, **kwargs):
        assert kwargs["check"] and "--removeComments" in argv and "--emitDeclarationOnly" in argv
        out = Path(argv[argv.index("--outDir") + 1])
        put(out, "src/one.d.ts", "export declare const foo: number")
        put(out, "tests/one.d.ts", "export {}")

    monkeypatch.setattr(checks.subprocess, "run", emit)
    first = checks.api_snapshot(tmp_path)
    assert set(first) == {"schemas/src/one.ts", "schemas/package.json"}
    put(tmp_path, "schemas/package.json", '{"exports": {}}')
    put(tmp_path, checks.API, json.dumps(first))
    assert checks.api_changes(tmp_path) == [("schemas/package.json", "Public API changed")]


def test_contents_use_tracked_source_and_the_matching_build(tmp_path):
    put(tmp_path, "schemas/package.json", '{"files": ["src"]}')
    put(tmp_path, "ui/package.json", '{"files": ["src", "dist", "index.html"]}')
    put(tmp_path, "ui/dist/assets/app.js", "")
    source = {"schemas/src/schema.ts", "ui/src/main.ts", "ui/index.html"}
    assert not checks.release_contents(tmp_path, source)
    assert len(checks.release_contents(tmp_path, source, tmp_path)) == 2
    for package, entries in (
        ("schemas", ["src/schema.ts"]),
        ("ui", ["src/main.ts", "index.html", "dist/index.html", "dist/assets/app.js"]),
    ):
        with tarfile.open(tmp_path / f"tldrack-{package}-1.tgz", "w:gz") as archive:
            for name in [*entries, "LICENSE", "NOTICE", "README.md", "package.json"]:
                archive.addfile(tarfile.TarInfo(f"package/{name}"))
    assert not checks.release_contents(tmp_path, source, tmp_path)
    put(tmp_path, "schemas/package.json", '{"files": ["src", "tests"]}')
    source.remove("schemas/src/schema.ts")
    put(tmp_path, "ui/dist/assets/more.js", "")
    findings = checks.release_contents(tmp_path, source, tmp_path)
    assert len(findings) == 3
    assert "Unexpected release entry · tests" in findings[0][1]
    assert "Unexpected · package/src/schema.ts" in findings[1][1]
    assert "Missing · package/dist/assets/more.js" in findings[2][1]
    put(tmp_path, "tldrack-schemas-1.tgz", "invalid")
    assert ("tldrack-schemas-1.tgz", "Cannot read archive") in checks.release_contents(tmp_path, source, tmp_path)
