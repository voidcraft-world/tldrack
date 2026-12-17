"""Check package boundaries, shared wire formats and release surfaces without importing project code.

The inventory is consumed by verify.py. The explicit archive mode runs after pack.py,
while both the staged tarballs and the matching Vite build are available.
"""

from __future__ import annotations

import argparse
import ast
import graphlib
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
from importlib.util import resolve_name
from pathlib import Path

from scan_tables import BAD, GOOD, Report

ROOT = Path(__file__).resolve().parents[1]
API = "tests/schema-api-baseline.json"
WIRE = "android/app/src/main/java/world/voidcraft/tldrack/laya/LayaWire.kt"
SCHEMA = "schemas/src/laya-review.ts"
PLUGIN = "plugins/laya/laya_bridge/"
Rows = list[tuple[str, str]]

# Training reads review data, scheduling rules and the bridge's CLI profiles directly.
LAB_IMPORTS = {"plugins/laya", "plugins/coordinator", "bridge"}


def imports(tree: ast.AST, package: str, eager: bool = True):
    """Only import-time edges form cycles. Even deferred imports must respect boundaries."""
    if isinstance(tree, ast.Import):
        for item in tree.names:
            yield item.name, tree.lineno, eager
    elif isinstance(tree, ast.ImportFrom):
        base = resolve_name("." * tree.level + (tree.module or ""), package)
        for item in tree.names:
            yield base + "." + item.name, tree.lineno, eager
    elif (
        isinstance(tree, ast.If)
        and isinstance(tree.test, (ast.Name, ast.Attribute))
        and ast.unparse(tree.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING")
    ):
        for node in tree.body:
            yield from imports(node, package, False)
        for node in tree.orelse:
            yield from imports(node, package, eager)
    else:
        eager = eager and not isinstance(tree, (ast.FunctionDef, ast.AsyncFunctionDef))
        for child in ast.iter_child_nodes(tree):
            yield from imports(child, package, eager)


def python_graph(root: Path, files: set[str]) -> tuple[Rows, Rows]:
    """Each Python project has its own import root. Plugins expose their host interface via bridge_plugin.py."""
    locations = {}
    owners = {}
    for name in sorted(files):
        path = Path(name)
        if path.suffix != ".py" or path.parts[0] not in ("bridge", "plugins", "lab") or "tests" in path.parts:
            continue
        split = 2 if path.parts[0] == "plugins" else 1
        owner = "/".join(path.parts[:split])
        module = ".".join(path.with_suffix("").parts[split:]).removesuffix(".__init__")
        if "." not in module and path.name != "__init__.py":
            module = owner + "/" + module  # One bridge_plugin entry point per plugin.
        else:
            owners[module.split(".")[0]] = owner
        if module in locations:
            raise ValueError(f"Ambiguous Python import {module} in {name} and {locations[module][0]}")
        locations[module] = (name, owner)
    boundaries = []
    graph = {module: set() for module in locations}
    for module, (name, owner) in locations.items():
        package = module if name.endswith("/__init__.py") else module.rpartition(".")[0]
        tree = ast.parse((root / name).read_text(), filename=name)
        for target, line, eager in imports(tree, package):
            pieces = target.split(".")
            other = owners.get(pieces[0], "")
            if "tests" in pieces or pieces[0] in ("pytest", "conftest"):
                boundaries.append((f"{name}:{line}", f"Production imports test code · {target}"))
            elif pieces[0] == "plugins" or (other and other != owner and not (owner == "lab" and other in LAB_IMPORTS)):
                boundaries.append((f"{name}:{line}", f"Direct dependency across package boundaries · {target}"))
            dest = target if target in graph else target.rpartition(".")[0]
            if module in {"tldrack.models", "tldrack.lead.models", "tldrack.lead.service"} and (
                dest == "tldrack.main" or dest.endswith((".cli", "_cli"))
            ):
                boundaries.append((f"{name}:{line}", f"Model or service depends on an entry point · {target}"))
            if eager and dest in graph and dest != module:
                graph[module].add(dest)

    # Remove one edge per witness to surface independent cycles without enumerating every possible path.
    cycles = []
    while True:
        try:
            graphlib.TopologicalSorter({k: sorted(v) for k, v in graph.items()}).prepare()
            break
        except graphlib.CycleError as exc:
            path = list(reversed(exc.args[1]))
            cycles.append((locations[path[0]][0], " → ".join(path)))
            graph[path[0]].remove(path[1])
    return boundaries, cycles


def python_fields(tree: ast.Module, name: str):
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    call = next(n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_body")
    required = ast.literal_eval(call.args[1])
    optional = next((ast.literal_eval(k.value) for k in call.keywords if k.arg == "optional"), ())
    return {**dict.fromkeys(required, True), **dict.fromkeys(optional, False)}


def extract(pattern: str, source: str) -> str:
    found = re.search(pattern, source, flags=re.DOTALL)
    if not found:
        raise ValueError("unrecognized contract declaration")
    return found[1]


def wire_contracts(root: Path) -> Rows:
    """Review requests are strict. Android may omit optional fields the desktop uses."""
    rows = []
    kt = re.sub(r"/\*.*?\*/|//[^\n]*", "", (root / WIRE).read_text(), flags=re.DOTALL)
    ts = re.sub(r"//[^\n]*", "", (root / SCHEMA).read_text())
    for enum, declaration, module, constant in (
        ("Band", r"REVIEW_BANDS\s*=\s*", "review_data", "BANDS"),
        ("Needs", r"REVIEW_NEEDS\s*=\s*", "review_log", "NEEDS"),
        ("ReviewAnswer", r"reviewAnswerSchema\s*=\s*z\.enum\(", "review_log", "ANSWERS"),
    ):
        source = PLUGIN + module + ".py"
        try:
            values = set(ast.literal_eval(extract(r"\bconst\s+" + declaration + r"(\[[^\]]*\])", ts)))
            server = set(ast.literal_eval(extract(r"\b" + constant + r"\s*=\s*(\([^)]*\))", (root / source).read_text())))
            android = set(re.findall(r"\w+", extract(r"enum\s+class\s+" + enum + r"\s*\{([^}]*)\}", kt)))
            for location, actual in ((source, server), (WIRE, android)):
                if actual != values:
                    rows.append((location, f"{enum} differs from {SCHEMA} · {', '.join(sorted(values ^ actual))}"))
        except (ValueError, SyntaxError):
            rows.append((SCHEMA, f"Cannot read {enum} across Python, Kotlin and TypeScript"))

    handler = PLUGIN + "review.py"
    service = ast.parse((root / handler).read_text())
    for action in ("Answer", "Undo"):
        request = action + "Request"
        try:
            body = extract(r"\bconst\s+review" + request + r"Schema\s*=\s*z\.strictObject\(\{([^}]*)\}", ts)
            zod = dict(re.findall(r"(\w+)\s*:\s*([^,]+)", body))
            schema = {key: ".optional()" not in kind for key, kind in zod.items()}
            if python_fields(service, action.lower()) != schema:
                rows.append((handler, f"{request} required or optional fields differ from {SCHEMA}"))
            fields = extract(r"data\s+class\s+" + request + r"\s*\(([^)]*)\)", kt)
            android = dict(re.findall(r"val\s+(\w+)\s*:\s*(\w+\??)", fields))
            missing = {key for key, required in schema.items() if required} - android.keys()
            for key in sorted(missing | (android.keys() - schema.keys())):
                rows.append((WIRE, f"{request}.{key} · {'missing' if key in missing else 'unexpected'}"))
            types = {
                "layaReviewSurfaceSchema": "String",
                "reviewAnswerSchema": "ReviewAnswer",
                "reviewNeedsSchema": "Needs",
                "z.boolean()": "Boolean",
                "z.string()": "String",
            }
            for key, kind in android.items():
                for prefix, expected in types.items():
                    if zod.get(key, "").startswith(prefix) and kind.rstrip("?") != expected:
                        rows.append((WIRE, f"{request}.{key} should have type {expected}"))
                if schema.get(key) and kind.endswith("?"):
                    rows.append((WIRE, f"{request}.{key} is required but nullable"))
        except (ValueError, SyntaxError, StopIteration, IndexError):
            rows.append((SCHEMA, f"Cannot read {request} across Python, Kotlin and TypeScript"))
    return rows


def api_snapshot(root: Path) -> dict[str, str] | None:
    """Hash the compiler's comment-free declaration output per public module and pin the export map."""
    tsc = root.resolve() / "schemas/node_modules/.bin/tsc"
    if not tsc.is_file() or not shutil.which("node"):
        return None
    with tempfile.TemporaryDirectory(prefix="schema-api-") as out:
        subprocess.run(
            [
                str(tsc),
                "--project",
                "schemas",
                "--noEmit",
                "false",
                "--declaration",
                "--emitDeclarationOnly",
                "--removeComments",
                "--outDir",
                out,
            ],
            check=True,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
        )
        files = {
            "schemas/" + str(path.relative_to(out)).removesuffix(".d.ts") + ".ts": path.read_text()
            for path in (Path(out) / "src").rglob("*.d.ts")
        }
    if not files:
        raise ValueError("No public declarations emitted by the schema compiler")
    manifest = "schemas/package.json"
    files[manifest] = json.dumps(json.loads((root / manifest).read_text())["exports"], sort_keys=True)
    return {name: hashlib.sha256(body.encode()).hexdigest() for name, body in files.items()}


def api_changes(root: Path) -> Rows | None:
    current = api_snapshot(root)
    if current is None:
        return None
    previous = json.loads((root / API).read_text())
    rows = [(name, "New public module") for name in current.keys() - previous.keys()]
    rows += [(name, "Removed public module") for name in previous.keys() - current.keys()]
    rows += [(name, "Public API changed") for name in current.keys() & previous.keys() if current[name] != previous[name]]
    return sorted(rows)


def tracked(root: Path) -> set[str]:
    output = subprocess.check_output(["git", "ls-files", "-z"], cwd=root, text=True)
    return {
        name
        for name in output.split("\0")
        if name and (root / name).is_file() and (root / name).resolve() == (root / name).absolute()
    }


def release_contents(root: Path, files: set[str], archives: Path | None = None) -> Rows:
    """Compare packed members to the tracked source and the exact UI build, including hashed asset names."""
    rows = []
    for package in ("schemas", "ui"):
        manifest = f"{package}/package.json"
        declared = set(json.loads((root / manifest).read_text())["files"])
        expected = {"src"}
        if package == "ui":
            expected.add("dist")
            expected.update(Path(path).name for path in files if Path(path).parent == Path("ui") and path.endswith(".html"))
        for item in sorted(expected ^ declared):
            rows.append((manifest, f"{'Missing' if item in expected else 'Unexpected'} release entry · {item}"))
        if archives is None:
            continue
        paths = sorted(archives.glob(f"tldrack-{package}-*.tgz"))
        if not paths:
            rows.append((package, "Missing tarball"))
            continue
        members = {"LICENSE", "NOTICE", "README.md", "package.json"}
        members.update(item for item in expected if item.endswith(".html"))
        members.update(p.removeprefix(package + "/") for p in files if p.startswith(package + "/src/"))
        if package == "ui":
            members.update(str(p.relative_to(root / package)) for p in (root / "ui/dist").rglob("*") if p.is_file())
            members.update("dist/" + item for item in expected if item.endswith(".html"))
        for path in paths:
            try:
                with tarfile.open(path) as tar:
                    actual = {m.name for m in tar if m.isfile()}
            except tarfile.ReadError:
                rows.append((path.name, "Cannot read archive"))
                continue
            wanted = {"package/" + member for member in members}
            for member in sorted(wanted ^ actual):
                rows.append((path.name, f"{'Missing' if member in wanted else 'Unexpected'} · {member}"))
    return rows


def inventory(root: Path) -> dict[str, Rows | None]:
    files = tracked(root)
    boundaries, cycles = python_graph(root, files)
    artifacts = root / "dist/release"
    return {
        "Python boundaries": boundaries,
        "Python import cycles": cycles,
        "Laya wire contracts": wire_contracts(root),
        "Schema API": api_changes(root),
        "Release contents": release_contents(root, files, artifacts if any(artifacts.glob("*.tgz")) else None),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--archives", type=Path, help="compare both release packages with the just-built checkout")
    mode.add_argument("--record-api", action="store_true", help="accept reviewed changes to the public schema declarations")
    args = parser.parse_args()
    report = Report()
    if args.record_api:
        snapshot = api_snapshot(ROOT)
        if snapshot is None:
            parser.error("Install schema dependencies with npm ci --prefix schemas --ignore-scripts")
        (ROOT / API).write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n")
        report.line(f"Recorded {len(snapshot)} API entries in {API}", GOOD)
        return 0
    rows = release_contents(ROOT, tracked(ROOT), args.archives)
    if rows:
        report.table("Release contents", ("Package", "Drift"), rows, style=BAD)
    else:
        report.table("Release contents", ("Packages", "Status"), [("schemas + ui", "Matched the source and build")], style=GOOD)
    return int(bool(rows))


if __name__ == "__main__":
    raise SystemExit(main())
