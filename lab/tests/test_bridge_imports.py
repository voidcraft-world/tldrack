"""The pure laya_bridge modules import in THIS venv, which has no bridge SDK.

The rule's owner is plugins/laya/README.md § Pure modules; the plugin's tests/test_purity.py
proves it from the other side (an AST walk). This side runs a fresh interpreter, so nothing another
test imported can make a broken module look fine.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from laya_lab import siblings

PACKAGE = siblings.REPO / "plugins" / "laya" / "laya_bridge"
#: The modules allowed to import `voidcraft_world_bridge`; every other module must be pure.
SDK = {"guard", "runtime", "plugin"}
LISTED = {
    "rows",
    "agreement",
    "files",
    "paths",
    "wire",
    "ledger",
    "landing",
    "review_surfaces",
    "review_log",
    "label_budget",
    "review_data",
    "review",
    "lab_files",
    "lab_jobs",
    "ops",
}


def pure_modules() -> list[str]:
    return sorted(path.stem for path in PACKAGE.glob("*.py") if path.stem not in SDK | {"__init__"})


def test_this_venv_has_no_bridge_sdk():
    assert importlib.util.find_spec("voidcraft_world_bridge") is None


def test_every_pure_module_imports_without_the_sdk():
    modules = pure_modules()
    assert set(modules) >= LISTED
    script = (
        "import json, sys\n"
        "from laya_lab import siblings\n"
        f"for name in {modules!r}:\n"
        "    __import__('laya_bridge.' + name)\n"
        "print(json.dumps({'sdk': 'voidcraft_world_bridge' in sys.modules, "
        "'torch': 'torch' in sys.modules}))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60, cwd=str(siblings.REPO / "lab")
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == {"sdk": False, "torch": False}


#: Read only by the half of a command that runs again in the bridge's own venv (`claude_voter.py` and
#: `open_work_data.py`, each beside its import).
BRIDGE_VENV = {"tldrack.claude_cli"}


def rack_modules() -> list[str]:
    """Every `tldrack` module laya-lab imports, at the top of a file or inside a function."""
    found = set()
    for path in (siblings.REPO / "lab" / "laya_lab").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                found |= {name.name for name in node.names if name.name.split(".")[0] == "tldrack"}
            elif isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").split(".")[0] == "tldrack":
                inner = {f"{node.module}.{name.name}" for name in node.names}
                found |= {str(node.module), *filter(is_module, inner)}
    return sorted(found)


def is_module(name: str) -> bool:
    place = siblings.REPO / "bridge" / Path(*name.split("."))
    return place.with_suffix(".py").is_file() or (place / "__init__.py").is_file()


def test_every_rack_module_the_lab_reads_imports_without_the_sdk():
    """The lab imports a few of the rack's modules for a rule each owns. One that comes to import the bridge core, itself
    or through another, breaks the lab command that reads it: each is tried alone, in a fresh interpreter."""
    modules = [name for name in rack_modules() if name not in BRIDGE_VENV]
    assert {"tldrack.open_work", "tldrack.ledger.addressee", "tldrack.ledger.store"} <= set(modules)
    script = "import importlib, sys\nfrom laya_lab import siblings\nimportlib.import_module(sys.argv[1])\n"
    runs = {
        name: subprocess.Popen(
            [sys.executable, "-c", script, name], stderr=subprocess.PIPE, text=True, cwd=str(siblings.REPO / "lab")
        )
        for name in modules
    }
    failed = {name: run.communicate(timeout=60)[1].strip().splitlines()[-1:] for name, run in runs.items()}
    assert {name: why for name, why in failed.items() if runs[name].returncode} == {}
