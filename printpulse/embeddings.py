"""Pinned MiniLM encoder. Inference is local; only explicit setup downloads model files."""
import hashlib
import os
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

import numpy as np
from .storage import data_root

REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
MODEL = "all-MiniLM-L6-v2:" + REVISION[:7]
FILES = {
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",  # Public model SHA-256. gitleaks:allow
    "onnx/model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
}


def folder(home):
    return home / "models" / "minilm-751bff3"


def valid(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def install(home):
    dest = folder(home)
    dest.mkdir(parents=True, exist_ok=True)
    for remote, checksum in FILES.items():
        path = dest / Path(remote).name
        if valid(path, checksum):
            continue
        with tempfile.NamedTemporaryFile(dir=dest, delete=False) as tmp:
            name = Path(tmp.name)
        try:
            url = "https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/" + REVISION + "/" + remote
            with urllib.request.urlopen(url, timeout=60) as response, name.open("wb") as stream:
                while piece := response.read(256*1024):
                    stream.write(piece)
            if not valid(name, checksum):
                raise ValueError("The embedding model download failed integrity verification.")
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)
    encoder.cache_clear()


@lru_cache(maxsize=2)
def encoder(home):
    dest = folder(home)
    if not all(valid(dest / Path(name).name, digest) for name,digest in FILES.items()):
        return None
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(str(dest / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(dest / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"])
    return tokenizer, session


def embed(engine, texts):
    tokenizer, session = engine
    rows = tokenizer.encode_batch(texts)
    ids = np.asarray([r.ids for r in rows], dtype=np.int64)
    mask = np.asarray([r.attention_mask for r in rows], dtype=np.int64)
    inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
    vectors = session.run(None, {i.name: inputs[i.name] for i in session.get_inputs()})[0]
    pooled = (vectors * mask[:,:,None]).sum(axis=1) / np.maximum(mask.sum(axis=1,keepdims=True),1)
    return (pooled / np.maximum(np.linalg.norm(pooled,axis=1,keepdims=True),1e-9)).astype("<f4")


if __name__ == "__main__":
    install(data_root())
    print("Local MiniLM model verified. Restart PrintPulse to index the guides.")
