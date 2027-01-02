"""One CPU search in the private model environment. Input and output use pipes, only scores come back."""

from __future__ import annotations

import hashlib
import json
import sys
from importlib import import_module
from pathlib import Path

REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
FILES = {
    "tokenizer.json": (466247, "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"),
    "onnx/model_qint8_arm64.onnx": (23026053, "4278337fd0ff3c68bfb6291042cad8ab363e1d9fbc43dcb499fe91c871902474"),
}
MAX_PASSAGES = 128
CHARS = 640


def verified(name: str, data: bytes) -> bytes:
    size, digest = FILES[name]
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("incorrect model file")
    return data


def load(name: str) -> bytes:
    with Path(Path(name).name).open("rb") as handle:
        return verified(name, handle.read(FILES[name][0] + 1))


def score(texts: list[str]) -> list[float]:
    np = import_module("numpy")
    ort = import_module("onnxruntime")
    ort.disable_telemetry_events()
    tokenizer = import_module("tokenizers").Tokenizer.from_buffer(load("tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    model = ort.InferenceSession(load("onnx/model_qint8_arm64.onnx"), options, providers=["CPUExecutionProvider"])
    # Keep the query in a batch of its own. Dynamic quantization depends on the other rows in a batch.
    vectors = np.empty((len(texts), 384), dtype=np.float32)
    order = sorted(range(1, len(texts)), key=lambda i: len(texts[i]))
    for indices in [[0], *[order[i : i + 16] for i in range(0, len(order), 16)]]:
        tokens = tokenizer.encode_batch([texts[i] for i in indices])
        feeds = {
            key: np.asarray([getattr(row, field) for row in tokens], dtype=np.int64)
            for key, field in (("input_ids", "ids"), ("attention_mask", "attention_mask"), ("token_type_ids", "type_ids"))
        }
        states = model.run(None, feeds)[0]
        mask = feeds["attention_mask"][:, :, None].astype(np.float32)
        pooled = (states * mask).sum(axis=1) / mask.sum(axis=1)
        vectors[indices] = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
    return (vectors[1:] @ vectors[0]).clip(-1, 1).tolist()


if __name__ == "__main__":
    lines = sys.stdin.buffer.read().decode("utf-8").split("\n")
    if not 2 <= len(lines) <= MAX_PASSAGES + 1 or not all(0 < len(line) <= CHARS for line in lines):
        raise SystemExit(2)
    print(json.dumps(score(lines), allow_nan=False))
