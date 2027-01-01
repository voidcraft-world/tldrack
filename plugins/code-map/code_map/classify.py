"""PURE: a repository path → what kind of file it is, and in what language.

  kind   source | doc | config | data | asset | other
         The first three are TEXT: counted in lines and readable on the page. The rest are only sized.
  lang   the tile's colour and its row in the key.

`is_vendored` is the third answer. Git's own list already leaves out node_modules and every virtual
environment; a tree still carries copied third-party code and built output, which the page counts
apart.

`.env` and `.npmrc` are `other` on purpose: one that is tracked may hold a credential, so it is sized
and never read.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import PurePosixPath

KIND_SOURCE = "source"
KIND_DOC = "doc"
KIND_CONFIG = "config"
KIND_DATA = "data"
KIND_ASSET = "asset"
KIND_OTHER = "other"

#: Kinds the plugin reads as text — counted for lines and servable via /file.
TEXT_KINDS = frozenset({KIND_SOURCE, KIND_DOC, KIND_CONFIG})

#: suffix (lower-case) → (kind, lang)
_BY_SUFFIX: dict[str, tuple[str, str]] = {
    ".ts": (KIND_SOURCE, "ts"),
    ".tsx": (KIND_SOURCE, "ts"),
    ".mts": (KIND_SOURCE, "ts"),
    ".cts": (KIND_SOURCE, "ts"),
    ".d.ts": (KIND_SOURCE, "ts"),
    ".js": (KIND_SOURCE, "js"),
    ".mjs": (KIND_SOURCE, "js"),
    ".cjs": (KIND_SOURCE, "js"),
    ".vue": (KIND_SOURCE, "vue"),
    ".py": (KIND_SOURCE, "py"),
    ".pyi": (KIND_SOURCE, "py"),
    ".swift": (KIND_SOURCE, "swift"),
    ".kt": (KIND_SOURCE, "kotlin"),
    ".kts": (KIND_SOURCE, "kotlin"),
    ".java": (KIND_SOURCE, "java"),
    ".frag": (KIND_SOURCE, "glsl"),
    ".vert": (KIND_SOURCE, "glsl"),
    ".glsl": (KIND_SOURCE, "glsl"),
    ".wgsl": (KIND_SOURCE, "wgsl"),
    ".html": (KIND_SOURCE, "html"),
    ".htm": (KIND_SOURCE, "html"),
    ".css": (KIND_SOURCE, "css"),
    ".scss": (KIND_SOURCE, "css"),
    ".sass": (KIND_SOURCE, "css"),
    ".sh": (KIND_SOURCE, "sh"),
    ".zsh": (KIND_SOURCE, "sh"),
    ".bash": (KIND_SOURCE, "sh"),
    ".sql": (KIND_SOURCE, "sql"),
    ".rs": (KIND_SOURCE, "rust"),
    ".go": (KIND_SOURCE, "go"),
    ".c": (KIND_SOURCE, "c"),
    ".h": (KIND_SOURCE, "c"),
    ".cpp": (KIND_SOURCE, "cpp"),
    ".m": (KIND_SOURCE, "objc"),
    ".cc": (KIND_SOURCE, "cpp"),
    ".hpp": (KIND_SOURCE, "cpp"),
    ".cs": (KIND_SOURCE, "csharp"),
    ".rb": (KIND_SOURCE, "ruby"),
    ".php": (KIND_SOURCE, "php"),
    ".jsx": (KIND_SOURCE, "js"),
    ".svelte": (KIND_SOURCE, "svelte"),
    ".lua": (KIND_SOURCE, "lua"),
    ".ex": (KIND_SOURCE, "elixir"),
    ".exs": (KIND_SOURCE, "elixir"),
    ".scala": (KIND_SOURCE, "scala"),
    ".dart": (KIND_SOURCE, "dart"),
    ".zig": (KIND_SOURCE, "zig"),
    ".md": (KIND_DOC, "md"),
    ".mdx": (KIND_DOC, "md"),
    ".txt": (KIND_DOC, "txt"),
    ".rst": (KIND_DOC, "rst"),
    ".json": (KIND_CONFIG, "json"),
    ".jsonc": (KIND_CONFIG, "json"),
    ".json5": (KIND_CONFIG, "json"),
    ".toml": (KIND_CONFIG, "toml"),
    ".yml": (KIND_CONFIG, "yaml"),
    ".yaml": (KIND_CONFIG, "yaml"),
    ".xml": (KIND_CONFIG, "xml"),
    ".plist": (KIND_CONFIG, "xml"),
    ".ini": (KIND_CONFIG, "ini"),
    ".cfg": (KIND_CONFIG, "ini"),
    ".properties": (KIND_CONFIG, "properties"),
    ".gradle": (KIND_CONFIG, "gradle"),
    ".pro": (KIND_CONFIG, "properties"),
    ".entitlements": (KIND_CONFIG, "xml"),
    ".xcconfig": (KIND_CONFIG, "ini"),
    ".csv": (KIND_DATA, "csv"),
    ".tsv": (KIND_DATA, "csv"),
    ".sha256": (KIND_DATA, "hash"),
    ".lock": (KIND_DATA, "lock"),
    ".ics": (KIND_DATA, "ics"),
    ".ndjson": (KIND_DATA, "json"),
    ".png": (KIND_ASSET, "png"),
    ".jpg": (KIND_ASSET, "jpg"),
    ".jpeg": (KIND_ASSET, "jpg"),
    ".webp": (KIND_ASSET, "webp"),
    ".gif": (KIND_ASSET, "gif"),
    ".ico": (KIND_ASSET, "ico"),
    ".svg": (KIND_ASSET, "svg"),
    ".avif": (KIND_ASSET, "avif"),
    ".bmp": (KIND_ASSET, "bmp"),
    ".mp4": (KIND_ASSET, "video"),
    ".webm": (KIND_ASSET, "video"),
    ".mov": (KIND_ASSET, "video"),
    ".mp3": (KIND_ASSET, "audio"),
    ".wav": (KIND_ASSET, "audio"),
    ".ogg": (KIND_ASSET, "audio"),
    ".woff": (KIND_ASSET, "font"),
    ".woff2": (KIND_ASSET, "font"),
    ".ttf": (KIND_ASSET, "font"),
    ".otf": (KIND_ASSET, "font"),
    ".spz": (KIND_ASSET, "splat"),
    ".ply": (KIND_ASSET, "splat"),
    ".splat": (KIND_ASSET, "splat"),
    ".glb": (KIND_ASSET, "model"),
    ".gltf": (KIND_ASSET, "model"),
    ".obj": (KIND_ASSET, "model"),
    ".pdf": (KIND_ASSET, "pdf"),
    ".zip": (KIND_ASSET, "archive"),
    ".gz": (KIND_ASSET, "archive"),
    ".jar": (KIND_ASSET, "archive"),
    ".keystore": (KIND_ASSET, "binary"),
    ".bin": (KIND_ASSET, "binary"),
}

#: Whole basenames with no useful suffix.
_BY_BASENAME: dict[str, tuple[str, str]] = {
    ".gitignore": (KIND_CONFIG, "git"),
    ".gitattributes": (KIND_CONFIG, "git"),
    ".gitmodules": (KIND_CONFIG, "git"),
    ".dockerignore": (KIND_CONFIG, "docker"),
    ".nvmrc": (KIND_CONFIG, "txt"),
    ".python-version": (KIND_CONFIG, "txt"),
    ".editorconfig": (KIND_CONFIG, "ini"),
    ".prettierrc": (KIND_CONFIG, "json"),
    ".eslintrc": (KIND_CONFIG, "json"),
    "Dockerfile": (KIND_CONFIG, "docker"),
    "Makefile": (KIND_CONFIG, "make"),
    "Package.swift": (KIND_SOURCE, "swift"),
    "Package.resolved": (KIND_DATA, "lock"),
    "LICENSE": (KIND_DOC, "txt"),
    "LICENSES": (KIND_DOC, "txt"),
    "CODEOWNERS": (KIND_CONFIG, "txt"),
    "package-lock.json": (KIND_DATA, "lock"),
    "uv.lock": (KIND_DATA, "lock"),
    "yarn.lock": (KIND_DATA, "lock"),
    "pnpm-lock.yaml": (KIND_DATA, "lock"),
    "gradlew": (KIND_SOURCE, "sh"),
}

#: A path with any of these as a directory is copied third-party code, built output or a static payload.
VENDORED_SEGMENTS = frozenset({"vendor", "vendored", "third_party", "third-party", "node_modules", "generated", "public", "dist"})


def classify(path: str) -> tuple[str, str]:
    """`(kind, lang)` for a repo-relative posix path."""
    name = PurePosixPath(path).name
    hit = _BY_BASENAME.get(name)
    if hit is not None:
        return hit
    lower = name.lower()
    # `.d.ts` before `.ts` — longest suffix first.
    for suffix in _double_suffixes(lower):
        hit = _BY_SUFFIX.get(suffix)
        if hit is not None:
            return hit
    return KIND_OTHER, "other"


def _double_suffixes(lower_name: str) -> Iterator[str]:
    parts = lower_name.split(".")
    if len(parts) >= 3:
        yield "." + ".".join(parts[-2:])
    if len(parts) >= 2:
        yield "." + parts[-1]


def is_vendored(path: str) -> bool:
    return any(segment in VENDORED_SEGMENTS for segment in PurePosixPath(path).parts[:-1])


def is_text_kind(kind: str) -> bool:
    return kind in TEXT_KINDS
