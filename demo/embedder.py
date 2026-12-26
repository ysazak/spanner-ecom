"""Local text embeddings: all-MiniLM-L6-v2 (384 dimensions), ONNX build published by Chroma."""
import hashlib
import os
import tarfile
import threading
from pathlib import Path

import numpy as np
import onnxruntime as ort
import requests
from tokenizers import Tokenizer

URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
SHA256 = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
MODEL_DIR = Path(os.environ.get("MODEL_DIR", Path.home() / ".cache" / "spanner-ecom-demo"))
FILES = ("onnx/model.onnx", "onnx/tokenizer.json")


def _ensure_model():
    if all((MODEL_DIR / f).exists() for f in FILES):
        return
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print("Downloading the embedding model (83 MB)...", flush=True)
    archive = MODEL_DIR / "onnx.tar.gz"
    digest = hashlib.sha256()
    with requests.get(URL, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(archive, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                digest.update(chunk)
    if digest.hexdigest() != SHA256:
        archive.unlink()
        raise RuntimeError("The downloaded model has the wrong checksum.")
    with tarfile.open(archive) as t:
        for name in FILES:
            t.extract(name, MODEL_DIR, filter="data")
    archive.unlink()


class Embedder:
    def __init__(self):
        _ensure_model()
        self._lock = threading.Lock()
        self._tok = Tokenizer.from_file(str(MODEL_DIR / FILES[1]))
        self._tok.enable_truncation(max_length=256)
        self._tok.enable_padding(pad_id=0, pad_token="[PAD]")
        self._model = ort.InferenceSession(
            str(MODEL_DIR / FILES[0]), providers=["CPUExecutionProvider"])

    def embed(self, texts):
        with self._lock:
            enc = self._tok.encode_batch(texts)
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        out = self._model.run(None, {
            "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
        m = mask[..., None].astype(np.float32)
        v = (out * m).sum(1) / np.clip(m.sum(1), 1e-9, None)
        return v / np.clip(np.linalg.norm(v, axis=1, keepdims=True), 1e-12, None)
