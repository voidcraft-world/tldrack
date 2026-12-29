"""Output ownership, snapshots and preview isolation, without a browser or tmux."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_canvas.artifacts import ArtifactStore, MAX_FILE_BYTES, MAX_ARTIFACTS, read_bounded
from agent_canvas.artifact_page import build_artifact_page, ARTIFACT_CSP, VIEWER_CSP

KEY = "7-1760000000"
OTHER = "8-1760000000"


def test_nonregular_reads_identify_source_or_saved_artifact(canvas_root, tmp_path):
    source = tmp_path / "pipe.txt"
    os.mkfifo(source)
    with pytest.raises(ValueError, match="artifact source must be a regular file"):
        ArtifactStore().register(KEY, tmp_path, str(source))
    with pytest.raises(ValueError, match="saved artifact must be a regular file"):
        read_bounded(source, MAX_FILE_BYTES)


def test_snapshot_survives_source_deletion_and_restart(canvas_root, tmp_path):
    source = tmp_path / "proposal.html"
    source.write_text("<h1>First</h1>")
    store = ArtifactStore()
    row = store.register(KEY, tmp_path, str(source))
    source.unlink()
    assert ArtifactStore().read(KEY, row["id"])[1] == b"<h1>First</h1>"
    assert store.list(OTHER) == []
    with pytest.raises(FileNotFoundError):
        store.read(OTHER, row["id"])


def test_revisions_replace_one_file_and_unchanged_write_is_idempotent(canvas_root, tmp_path):
    source = tmp_path / "out.html"
    source.write_text("one")
    store = ArtifactStore()
    first = store.register(KEY, tmp_path, str(source))
    assert store.register(KEY, tmp_path, str(source)) == first
    source.write_text("two")
    second = store.register(KEY, tmp_path, str(source))
    assert first["id"] == second["id"] and first["revision"] != second["revision"]
    assert store.list(KEY) == [second]
    assert store.read(KEY, first["id"])[1] == b"two"
    assert len(list(store.directory(KEY).glob("*.bin"))) == 1


def _versions(store):
    return {path.name.split("-")[1].removesuffix(".bin") for path in store.directory(KEY).glob("*.bin")}


def test_the_versions_the_operator_knows_are_kept_and_no_others(canvas_root, tmp_path):
    source = tmp_path / "out.html"
    store = ArtifactStore()

    def write(text):
        source.write_text(text)
        return store.register(KEY, tmp_path, str(source))["revision"]

    first = write("one")
    artifact_id = store.list(KEY)[0]["id"]
    store.mark(KEY, artifact_id, first)
    write("two")
    third = write("three")
    assert _versions(store) == {first, third}
    assert store.read(KEY, artifact_id, first)[1] == b"one"
    assert store.read(KEY, artifact_id)[0]["revision"] == third
    # Opened: CHANGES now compares with the first, and the next write keeps both.
    store.mark(KEY, artifact_id, third, first)
    fourth = write("four")
    assert _versions(ArtifactStore()) == {first, third, fourth}
    store.mark(KEY, artifact_id, fourth, third)
    assert _versions(store) == {third, fourth}
    with pytest.raises(FileNotFoundError):
        store.read(KEY, artifact_id, first)
    # A page that named a version already replaced changes nothing it can still use.
    assert store.mark(KEY, artifact_id, first, first)["seen"] == fourth
    assert _versions(store) == {third, fourth}
    assert "base" not in store.mark(KEY, artifact_id, fourth, first)


@pytest.mark.parametrize("bad", ["../../index", "", None, 7, "A" * 64])
def test_a_pointer_is_a_kept_revision_and_nothing_else(canvas_root, tmp_path, bad):
    source = tmp_path / "out.html"
    source.write_text("one")
    store = ArtifactStore()
    row = store.register(KEY, tmp_path, str(source))
    with pytest.raises(ValueError, match="invalid artifact revision"):
        store.mark(KEY, row["id"], bad)
    index = store.directory(KEY) / "index.json"
    index.write_text(json.dumps([{**row, "seen": bad}]))
    with pytest.raises(ValueError, match="invalid artifact entry"):
        store.list(KEY)


def test_source_boundary_rejects_traversal_hidden_and_symlinks(canvas_root, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "private.html"
    outside.write_text("private")
    (workspace / "linked.html").symlink_to(outside)
    (workspace / "linked-dir").symlink_to(tmp_path, target_is_directory=True)
    (workspace / ".hidden.html").write_text("secret")
    store = ArtifactStore()
    for path in [str(outside), "../private.html", "linked.html", "linked-dir/private.html", ".hidden.html"]:
        with pytest.raises((ValueError, OSError)):
            store.register(KEY, workspace, path)
    assert store.list(KEY) == []


def test_output_types_and_limits(canvas_root, tmp_path):
    source = tmp_path / "too-big.html"
    with source.open("wb") as stream:
        stream.truncate(MAX_FILE_BYTES + 1)
    store = ArtifactStore()
    with pytest.raises(ValueError, match="8 MiB"):
        store.register(KEY, tmp_path, str(source))
    source = tmp_path / "script.py"
    source.write_text("print(1)")
    with pytest.raises(ValueError, match="supported artifacts"):
        store.register(KEY, tmp_path, str(source))
    for number in range(MAX_ARTIFACTS):
        source = tmp_path / f"{number}.txt"
        source.write_text("output")
        store.register(KEY, tmp_path, str(source))
    source = tmp_path / "overflow.txt"
    source.write_text("output")
    with pytest.raises(ValueError, match="full"):
        store.register(KEY, tmp_path, str(source))

    original = store.list(KEY)[-1]
    existing = tmp_path / original["path"]
    existing.write_text("revised")
    updated = store.register(KEY, tmp_path, str(existing))
    assert len(store.list(KEY)) == MAX_ARTIFACTS
    assert updated["id"] == original["id"]
    assert store.read(KEY, original["id"])[1] == b"revised"


def test_missing_or_modified_snapshot_is_not_served(canvas_root, tmp_path):
    source = tmp_path / "out.html"
    source.write_text("good")
    store = ArtifactStore()
    row = store.register(KEY, tmp_path, str(source))
    saved = store.directory(KEY) / f"{row['id']}-{row['revision']}.bin"
    saved.write_text("tampered")
    with pytest.raises(ValueError, match="content check"):
        store.read(KEY, row["id"])
    saved.unlink()
    assert "error" in store.list(KEY)[0]
    saved.symlink_to(source)
    with pytest.raises(OSError):
        store.read(KEY, row["id"])
    store.register(KEY, tmp_path, str(source))
    assert store.read(KEY, row["id"])[1] == b"good"


def test_store_symlink_and_bad_identifiers_are_refused(canvas_root, tmp_path):
    (canvas_root / "artifacts").symlink_to(tmp_path, target_is_directory=True)
    store = ArtifactStore()
    for key in ["../outside", KEY]:
        with pytest.raises(ValueError):
            store.list(key)
    with pytest.raises(ValueError, match="invalid artifact id"):
        store.read(KEY, "../private")


def test_viewer_never_interpolates_untrusted_markup_or_names():
    evil = "</script><script>parent.evil()</script>"
    page = build_artifact_page({"name": evil, "mime": "text/html"}, evil.encode())
    assert evil not in page
    assert page.count("<script>") == 1
    script = (Path(__file__).parents[1] / "agent_canvas/assets/artifact-viewer.js").read_text()
    assert "setAttribute('sandbox', 'allow-scripts')" in script
    assert "allow-same-origin" not in script
    assert "connect-src 'none'" in ARTIFACT_CSP
    assert "frame-src 'none'" in ARTIFACT_CSP
    assert "form-action 'none'" in ARTIFACT_CSP


def test_a_link_inside_the_page_stays_in_the_page():
    script = (Path(__file__).parents[1] / "agent_canvas/assets/artifact-viewer.js").read_text()
    assert """frame.srcdoc = '<!doctype html><base href="about:srcdoc">""" in script
    # The sandbox inherits the viewer's policy: either one refusing the base would undo it. Nothing wider is admitted.
    for policy in (ARTIFACT_CSP, VIEWER_CSP):
        assert [part.strip() for part in policy.split(";") if "base-uri" in part] == ["base-uri about:"]


def test_viewer_saves_only_clicked_images_from_its_own_sandbox():
    viewer = Path(__file__).parents[1] / "agent_canvas/assets/artifact-viewer.js"
    assert "allow-downloads" not in viewer.read_text()
    node = shutil.which("node")
    if not node:
        pytest.skip("needs node on PATH")
    harness = Path(__file__).parent / "fixtures/viewer-save-harness.cjs"
    result = subprocess.run([node, str(harness), str(viewer)], capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr.strip()
    played = json.loads(result.stdout)
    batch = [f"batch-{i}.png" for i in range(31)]
    live = [f"live-{i}.png" for i in range(32)]
    big = [f"big-{i}.png" for i in range(4)]
    assert played["saved"] == ["My Chart_.png", "sheet-web.webp", "image.jpg", "slow.png", *batch, *live, *big]
    replies = {reply["id"]: reply for reply in played["replies"]}
    assert "stranger" not in replies
    assert [replies[id]["ok"] for id in ("png", "webp", "jpeg")] == [True, True, True]
    assert replies["html"]["error"] == "only PNG, JPEG and WebP images can be saved"
    assert replies["text"]["error"] == "no image bytes were sent"
    assert replies["huge"]["error"] == "the image is larger than 16 MiB"
    for refused in ("no-click", "stranger-click", "past-minute"):
        assert replies[refused]["error"] == "saving needs a click: press the button again"
    for refused in ("past-budget", "same-minute-click", "live-flood", "live-bytes"):
        assert replies[refused]["error"] == "this click has saved its limit: press the button again in a minute"


def test_the_older_version_travels_encoded_and_only_when_there_is_one():
    row = {"name": "a.html", "mime": "text/html", "revision": "b" * 64}
    assert "data-base" not in build_artifact_page(row, b"now")
    page = build_artifact_page(row, b"now", b"</body><script>older_page()</script>")
    assert 'data-base="' in page and "older_page()" not in page
    assert page.count("<script>") == 1


def test_changes_pair_what_was_reworded_and_keep_reading_order():
    node = shutil.which("node")
    if not node:
        pytest.skip("needs node on PATH")
    harness = Path(__file__).parent / "fixtures/artifact-diff-harness.cjs"
    script = Path(__file__).parents[1] / "agent_canvas/assets/artifact-diff.js"
    result = subprocess.run([node, str(harness), str(script)], capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr.strip()
