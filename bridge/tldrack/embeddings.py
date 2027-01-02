"""The explicit setup command is the only downloader. Each search starts a fresh, offline MiniLM process."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import threading
from pathlib import Path

import click
from voidcraft_world_bridge.shape import typed

from tldrack import _minilm, paths

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
WHEELS = ("numpy==2.6.0", "onnxruntime==1.32.0", "tokenizers==0.22.2")
TIMEOUT = 8
_slot = threading.Lock()


def directory() -> Path:
    return paths.state_file("minilm-v1")


def _private(folder: Path) -> bool:
    found = folder.lstat()
    return stat.S_ISDIR(found.st_mode) and found.st_uid == os.geteuid() and stat.S_IMODE(found.st_mode) == 0o700


def _python(folder: Path) -> Path:
    return folder / "runtime" / "bin" / "python"


def scores(query: str, texts: list[str]) -> list[float] | None:
    """Bound CPU concurrency in the bridge. No shell, inherited credentials, user site, log or text in argv."""
    if not texts or len(texts) > _minilm.MAX_PASSAGES or not _slot.acquire(blocking=False):
        return None
    try:
        folder = directory()
        if not _private(folder):
            return None
        lines = [" ".join(value.split())[: _minilm.CHARS] for value in [query, *texts]]
        child = subprocess.run(
            [str(_python(folder)), "-I", "-B", str(Path(_minilm.__file__).resolve())],
            cwd=folder,
            input="\n".join(lines).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"TOKENIZERS_PARALLELISM": "false", "OPENBLAS_NUM_THREADS": "1", "HF_HUB_OFFLINE": "1"},
            timeout=TIMEOUT,
            check=True,
        )
        values = typed(json.loads(child.stdout), list, [])
        if len(values) == len(texts) and all(type(v) is float and -1 <= v <= 1 for v in values):
            return values
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        pass
    finally:
        _slot.release()
    return None


def _fetch(folder: Path, name: str) -> None:
    url = f"https://huggingface.co/{MODEL}/resolve/{_minilm.REVISION}/{name}"
    raw = subprocess.run(
        ["curl", "-qfsSL", "--proto", "=https", "--max-filesize", str(_minilm.FILES[name][0]), url],
        cwd=folder,
        stdout=subprocess.PIPE,
        timeout=150,
        check=True,
    ).stdout
    data = _minilm.verified(name, raw)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
        temp.write(data)
    os.replace(temp.name, folder / Path(name).name)


@click.group(name="embeddings")
def embeddings_group() -> None:
    """Prepare or check the optional CPU model for --semantic search."""


def _probe() -> None:
    result = scores("a puppy", ["a young dog", "a database migration"])
    if not result or result[0] <= result[1]:
        raise click.ClickException("MiniLM unavailable. Run tldrack embeddings setup to install or repair it.")
    click.echo(f"{MODEL} · 384 dimensions · local CPU check passed")


@embeddings_group.command(name="status")
def status_command() -> None:
    """Test the installed model on two sample phrases, offline."""
    _probe()


@embeddings_group.command(name="setup")
def setup_command() -> None:
    """Download the MiniLM embedding model and install a separate Python 3.12 runtime using uv."""
    folder = directory()
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _private(folder):
            raise click.ClickException("the model directory must be private, owned by you and mode 0700")
        for name in _minilm.FILES:
            click.echo(f"Checking {name}")
            target = folder / Path(name).name
            if target.is_file() and not target.is_symlink() and target.stat().st_size == _minilm.FILES[name][0]:
                try:
                    _minilm.verified(name, target.read_bytes())
                    continue
                except ValueError:
                    pass
            _fetch(folder, name)
        uv = ["uv", "--no-config", "--no-progress"]
        if not _python(folder).is_file():
            subprocess.run([*uv, "venv", "--python", "3.12", "runtime"], cwd=folder, timeout=180, check=True)
        subprocess.run(
            [*uv, "pip", "install", "--python", str(_python(folder)), "--only-binary", ":all:", *WHEELS],
            cwd=folder,
            timeout=180,
            check=True,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise click.ClickException(f"MiniLM setup failed ({type(error).__name__}). Check curl, uv and network access.") from None
    _probe()
