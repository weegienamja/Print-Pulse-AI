"""Evaluate Obico's optional operator-installed ONNX weights on the home collector."""

import asyncio
import hashlib
import io
from functools import lru_cache

import numpy as np
from PIL import Image

MODEL_SHA256 = "0a6ebd8e30dbf6a450c50f9c0a5406f04ba7eb1c99fd5996e888c78bb383b9aa"


def model_file(home):
    return home / "detector" / "spaghetti.onnx"


@lru_cache(maxsize=1)
def load_model(path, modified):
    import onnxruntime as ort

    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError("Unexpected detector model digest")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(
        str(path), sess_options=options, providers=["CPUExecutionProvider"]
    )


def score(home, data):
    path = model_file(home)
    model = load_model(path, path.stat().st_mtime_ns)
    inp = model.get_inputs()[0]
    height, width = inp.shape[-2:]
    with Image.open(io.BytesIO(data)) as im:
        if im.format != "JPEG" or im.width * im.height > 4_000_000:
            raise ValueError("Invalid inspection image")
        rgb = im.convert("RGB").resize((width, height), Image.Resampling.BILINEAR)
        tensor = np.asarray(rgb, dtype=np.float32).transpose(2, 0, 1)[None] / 255
    scores = model.run([model.get_outputs()[1].name], {inp.name: tensor})[0]
    value = float(np.max(scores))
    if not 0 <= value <= 1:
        raise ValueError("Invalid detector confidence")
    return value


async def inspect(client, base, home, key):
    url = base + "/relay/media/detection/" + key
    async with client.get(url, allow_redirects=False) as res:
        res.raise_for_status()
        if not res.content_length or not 0 < res.content_length <= 1024**2:
            raise ValueError("Invalid detector frame length")
        data = await res.read()
    confidence = await asyncio.to_thread(score, home, data)
    async with client.post(
        url, json={"confidence": confidence}, allow_redirects=False
    ) as res:
        res.raise_for_status()
