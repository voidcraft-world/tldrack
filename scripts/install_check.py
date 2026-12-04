"""Install both release tarballs into an empty project, then build it and type-check it.

    python3 scripts/install_check.py dist/release/           # the tarballs scripts/pack.py wrote there
    python3 scripts/install_check.py --released 0.1.0        # the published release, from its own URLs
    python3 scripts/install_check.py dist/release/ --out /tmp/x   # keep the project, to look inside

`scripts/check_archive.py` reads what a tarball holds. Nothing there proves a consumer can use it: that
every `exports` key names a file the tarball carries, that the dependencies it declares are enough to
build what it exports, and that what it exports type-checks outside this tree. This script is that
consumer. It writes a project that depends on nothing but the two packages and the tools a Vue host
builds with, and one module that imports every key of both packages' `exports`, then runs:

1. `npm install`, lifecycle scripts off: a consumer's install, from the tarballs alone.
2. Every `exports` key against the installed package: a target the package does not hold is a problem
   naming the key, and that key is left out of the module so the next two steps judge the rest.
3. `vite build` of the module. Node does not strip types from a file under `node_modules` (it refuses
   with ERR_UNSUPPORTED_NODE_MODULES_TYPE_STRIPPING), so "it imports" means a bundler resolves and
   transforms every file, `.vue` and `.ts` alike, and every bare import they make resolves to a
   dependency the package declares.
4. `vue-tsc --noEmit`. TypeScript checks a `.ts` source under `node_modules` like the project's own (only
   a `.d.ts` is skipped by `skipLibCheck`), so a type the package needs from a package it does not
   declare is a problem here.

Every problem is one line. The tool versions are the ranges `ui/package.json` names, so the consumer
builds with what the rack itself builds with.

Local mode. `scripts/pack.py` stamps ui's dependency on `@tldrack/schemas` with the release's URL
(`pack.stamp_manifest`), which does not exist before the release is published, and may name an older
release that does. So the project carries an `overrides` entry that points every `@tldrack/schemas` in
the tree at the local tarball. `--released` writes no override: the URLs ui pins are the ones a consumer
really gets. Stdlib only; it drives `npm` and `npx`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pack  # noqa: E402  (a sibling script, stdlib only)

ROOT = Path(__file__).resolve().parents[1]
UI_MANIFEST = ROOT / "ui" / "package.json"
#: What a Vue host builds and type-checks with; each at the range `ui/package.json` names. The Vue plugin
#: is the one vite needs to read a `.vue` file at all.
TOOLS = ("vite", "@vitejs/plugin-vue", "vue", "typescript", "vue-tsc")
ENTRY = "entry.ts"
#: An `exports` target imported for its bindings, so TypeScript resolves and checks it. Anything else
#: (a stylesheet) is imported for its side effect, which a bundler resolves and TypeScript does not type.
MODULE_SUFFIXES = (".ts", ".mts", ".js", ".mjs", ".vue", ".json")
#: Lines of a failed tool's output kept in its one problem line, when no line says `error`.
TAIL = 3
TS_ERROR_RE = re.compile(r"error TS\d+:")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class CheckError(Exception):
    """The check cannot run as asked (no tarballs, a bad version); the message says what to change."""


@dataclass(frozen=True)
class Package:
    """One installed or packed package: its manifest, and every file it holds, relative to its root."""

    manifest: dict
    files: frozenset[str]

    @property
    def name(self) -> str:
        return str(self.manifest.get("name", "?"))


# --- Pure: exports, the project, the module -------------------------------------------------------


def _targets(value: object) -> list[str]:
    """Every path an `exports` value can resolve to: a string, or the leaves of a conditions object.
    `null` (a key a package blocks) has none."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _targets(v)]
    if isinstance(value, list):
        return [t for v in value for t in _targets(v)]
    return []


def _exports(manifest: dict) -> dict[str, object]:
    """`exports` as a map of subpath keys. A bare string or a conditions object is the `.` key."""
    exports = manifest.get("exports")
    if exports is None:
        return {}
    if isinstance(exports, dict) and all(k.startswith(".") for k in exports):
        return dict(exports)
    return {".": exports}


def _specifier(name: str, key: str) -> str:
    return name if key == "." else f"{name}/{key[2:]}"


def export_entries(package: Package) -> tuple[list[tuple[str, str]], list[str]]:
    """`(key, specifier)` for every `exports` key whose targets the package holds, and a problem line for
    each one it does not. A pattern key (`./*`) is one entry per file it matches, each named for the key."""
    entries: list[tuple[str, str]] = []
    problems: list[str] = []
    for key, value in _exports(package.manifest).items():
        targets = [t for t in _targets(value) if t.startswith("./")]
        if value is None:
            continue
        if not targets:
            problems.append(f"{package.name}: exports {key!r} names no file")
            continue
        if "*" not in key:
            absent = [t for t in targets if t[2:] not in package.files]
            if absent:
                problems.append(f"{package.name}: exports {key!r} names {', '.join(absent)}, which the package does not hold")
            else:
                entries.append((key, _specifier(package.name, key)))
            continue
        # A pattern: `*` in the target matches any run of characters, `/` included, and is the same
        # text in the key. Expanded through the first target; a conditions object's others follow it.
        head, _, tail = targets[0][2:].partition("*")
        stars = sorted(f[len(head) : len(f) - len(tail)] for f in package.files if f.startswith(head) and f.endswith(tail))
        stars = [s for s in stars if s]  # `*` matches one character at least
        if not stars:
            problems.append(f"{package.name}: exports {key!r} names {targets[0]}, which matches no file the package holds")
        entries += [(key, _specifier(package.name, key.replace("*", star))) for star in stars]
    return entries, problems


def entry_source(packages: Iterable[Package]) -> str:
    """One module that imports every `exports` key of every package the tarball holds a target for,
    `.vue` and `.ts` alike. A module is bound and used, so neither the bundler nor TypeScript can drop it;
    anything else is a side-effect import."""
    lines = ["// Written by scripts/install_check.py: every `exports` key of the packages under test.", ""]
    bound: list[str] = []
    for package in packages:
        for key, specifier in export_entries(package)[0]:
            lines.append(f"// {package.name} exports {key!r}")
            if PurePosixPath(specifier).suffix in MODULE_SUFFIXES or "." not in PurePosixPath(specifier).name:
                binding = f"m{len(bound)}"
                bound.append(binding)
                lines.append(f"import * as {binding} from {json.dumps(specifier)};")
            else:
                lines.append(f"import {json.dumps(specifier)};")
    lines += ["", f"export const modules: readonly unknown[] = [{', '.join(bound)}];", ""]
    return "\n".join(lines)


def tool_specs(ui_manifest: dict) -> dict[str, str]:
    """`TOOLS` at the ranges the ui manifest names, from its dependencies or its devDependencies."""
    named = {**(ui_manifest.get("dependencies") or {}), **(ui_manifest.get("devDependencies") or {})}
    missing = [tool for tool in TOOLS if tool not in named]
    if missing:
        raise CheckError(f"ui/package.json names no version of {', '.join(missing)}")
    return {tool: named[tool] for tool in TOOLS}


def project_manifest(specs: Mapping[str, str], tools: Mapping[str, str]) -> dict:
    """The scratch project's `package.json`. A `file:` spec is a local tarball, and overrides every copy
    of that package in the tree (module docstring, local mode); a URL spec is the release, untouched."""
    manifest: dict = {
        "name": "tldrack-install-check",
        "private": True,
        "type": "module",
        "dependencies": dict(specs),
        "devDependencies": {tool: spec for tool, spec in tools.items() if tool not in specs},
    }
    # `$<name>`: the direct dependency's own spec. npm refuses an override that differs from it.
    overrides = {name: f"${name}" for name, spec in specs.items() if spec.startswith("file:")}
    if overrides:
        manifest["overrides"] = overrides
    return manifest


TSCONFIG = {
    "compilerOptions": {
        "target": "ES2023",
        "module": "ESNext",
        "moduleResolution": "bundler",
        "lib": ["ES2023", "DOM", "DOM.Iterable"],
        "strict": True,
        "noEmit": True,
        "skipLibCheck": True,
        "resolveJsonModule": True,
        "allowImportingTsExtensions": True,
        "isolatedModules": True,
        "types": ["vite/client"],
    },
    "include": [ENTRY],
}
VITE_CONFIG = """\
// Written by scripts/install_check.py: a library build of the one module, so every import resolves.
import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vite';

export default defineConfig({
    plugins: [vue()],
    logLevel: 'warn',
    build: {
        target: 'es2023',
        outDir: 'dist',
        emptyOutDir: true,
        lib: { entry: 'entry.ts', formats: ['es'], fileName: 'entry' },
    },
});
"""


def scratch_project(specs: Mapping[str, str], out: Path, tools: Mapping[str, str] | None = None) -> Path:
    """An empty project in `out` that depends on `specs` (package name to a `file:` tarball or a URL),
    with the build tools as devDependencies. Writes everything but the module, which needs the packages
    installed to know their files. Returns `out`."""
    out.mkdir(parents=True, exist_ok=True)
    tools = tools if tools is not None else tool_specs(json.loads(UI_MANIFEST.read_text()))
    (out / "package.json").write_text(json.dumps(project_manifest(specs, tools), indent=2) + "\n")
    (out / "tsconfig.json").write_text(json.dumps(TSCONFIG, indent=2) + "\n")
    (out / "vite.config.mjs").write_text(VITE_CONFIG)
    return out


def local_specs(directory: Path) -> dict[str, str]:
    """One `file:` spec per package of the release, from the tarballs `pack.py` wrote into `directory`."""
    specs: dict[str, str] = {}
    versions: set[str] = set()
    for package in pack.PACKAGES:
        found = sorted(directory.glob(f"tldrack-{package.directory}-*.tgz"))
        if len(found) != 1:
            names = ", ".join(p.name for p in found) or "none"
            raise CheckError(f"{directory}: want one tldrack-{package.directory}-*.tgz, found {names}")
        versions.add(found[0].name[len(f"tldrack-{package.directory}-") : -len(".tgz")])
        specs[package.name] = f"file:{found[0].resolve()}"
    if len(versions) != 1:
        raise CheckError(f"{directory}: the tarballs are at different versions: {', '.join(sorted(versions))}")
    return specs


def released_specs(version: str) -> dict[str, str]:
    """The release's own URLs, as a consumer pins them."""
    pack.parse_version(version)  # raises on a malformed one
    return {package.name: pack.asset_url(package.directory, version) for package in pack.PACKAGES}


# --- Impure: reading packages, running tools -----------------------------------------------------


def read_tarball(path: Path) -> Package:
    """A packed tarball, read without extracting it."""
    with tarfile.open(path) as tar:
        files = {m.name.split("/", 1)[1] for m in tar.getmembers() if m.isfile() and "/" in m.name}
        member = tar.extractfile("package/package.json")
        manifest = json.loads(member.read()) if member else {}
    return Package(manifest, frozenset(files))


def read_installed(directory: Path) -> Package:
    """A package as npm installed it. Its own `node_modules`, if npm nested one, is not its files."""
    files = frozenset(
        p.relative_to(directory).as_posix()
        for p in directory.rglob("*")
        if p.is_file() and "node_modules" not in p.relative_to(directory).parts
    )
    return Package(json.loads((directory / "package.json").read_text()), files)


def run(args: Sequence[str], cwd: Path) -> tuple[int, str]:
    """One tool, its exit code and its output, stdout and stderr together and without colour."""
    proc = subprocess.run(
        list(args),
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "NO_COLOR": "1", "FORCE_COLOR": "0"},
    )
    # Paths read from the project, as the tool printed them inside it: the log stays short, and holds no
    # directory of the machine it ran on.
    output = ANSI_RE.sub("", (proc.stdout or "") + (proc.stderr or ""))
    here = str(Path(cwd).resolve())
    return proc.returncode, output.replace(f"{here}{os.sep}", "").replace(here, ".")


def tool_problems(step: str, code: int, output: str) -> list[str]:
    """A failed tool's output as problem lines: one per `error TS` line, else one per line that says
    error, else its last lines joined. A tool that exits 0 has none."""
    if code == 0:
        return []
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    found = [line for line in lines if TS_ERROR_RE.search(line)] or [line for line in lines if "error" in line.lower()]
    return [f"{step}: {line}" for line in found] or [f"{step}: exit {code}: {' | '.join(lines[-TAIL:]) or 'no output'}"]


def check(specs: Mapping[str, str], out: Path) -> list[str]:
    """Install `specs` into a scratch project in `out`, then build and type-check every export. Every
    problem as one line; [] = a consumer can use both packages."""
    scratch_project(specs, out)
    code, output = run(["npm", "install", "--no-audit", "--no-fund", "--ignore-scripts"], out)
    if code:
        return tool_problems("npm install", code, output)
    packages = [read_installed(out / "node_modules" / name) for name in specs]
    problems = [line for package in packages for line in export_entries(package)[1]]
    (out / ENTRY).write_text(entry_source(packages))
    problems += tool_problems("vite build", *run(["npx", "--no-install", "vite", "build"], out))
    problems += tool_problems("vue-tsc", *run(["npx", "--no-install", "vue-tsc", "--noEmit", "-p", "."], out))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="install_check.py", description=__doc__.splitlines()[0])
    parser.add_argument("directory", nargs="?", type=Path, help="where scripts/pack.py wrote the tarballs")
    parser.add_argument("--released", metavar="X.Y.Z", help="check the published release instead, from its URLs")
    parser.add_argument("--out", type=Path, help="write the project here and keep it (default: a temporary directory)")
    args = parser.parse_args(argv)
    if (args.directory is None) == (args.released is None):
        parser.error("give a directory of tarballs or --released X.Y.Z, not both")
    try:
        specs = released_specs(args.released) if args.released else local_specs(args.directory)
        if args.out:
            problems = check(specs, args.out.resolve())
        else:
            with tempfile.TemporaryDirectory(prefix="tldrack-install-") as scratch:
                problems = check(specs, Path(scratch))
    except (CheckError, pack.PackError) as err:
        print(f"✗ {err}")
        return 2
    what = f"v{args.released}" if args.released else ", ".join(Path(s).name for s in specs.values())
    print(f"{'✗' if problems else '✓'} install {what}: {len(problems)} problem(s)")
    for problem in problems:
        print(f"  {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
