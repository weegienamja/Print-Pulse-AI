"""Create small shaded orthographic previews directly from STL triangle geometry."""

import io
import re
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def triangles(data):
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else 0
    if 1 <= count <= 320000 and len(data) == 84 + 50 * count:
        layout = np.dtype(
            [("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")]
        )
        mesh = np.frombuffer(data, dtype=layout, count=count, offset=84)[
            "vertices"
        ].astype(float)
    else:
        if (
            not data.lstrip().lower().startswith(b"solid")
            or b"endsolid" not in data[-1024:].lower()
        ):
            raise ValueError("Choose a binary or ASCII STL.")
        points = re.findall(
            rb"(?im)^\s*vertex[ \t]+([^\s]+)[ \t]+([^\s]+)[ \t]+([^\s]+)[ \t]*\r?$",
            data,
        )
        if not points or len(points) % 3 or len(points) > 960000:
            raise ValueError("The STL has incomplete geometry.")
        mesh = np.asarray(points, dtype=float).reshape(-1, 3, 3)
    if not np.isfinite(mesh).all() or np.abs(mesh).max() > 1e8:
        raise ValueError("The STL contains invalid coordinates.")
    return mesh


def preview(data):
    mesh = triangles(data)
    lo, hi = mesh.min(axis=(0, 1)), mesh.max(axis=(0, 1))
    size = hi - lo
    normals = np.cross(mesh[:, 1] - mesh[:, 0], mesh[:, 2] - mesh[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    keep = lengths > 0
    if not keep.any():
        raise ValueError("The STL has no visible faces.")
    mesh, normals = mesh[keep], normals[keep] / lengths[keep, None]
    eye = (
        np.array([0.46, -0.74, 0.53])
        if size[2] > max(size[:2]) * 0.18
        else np.array([0.17, -0.47, 0.86])
    )
    eye /= np.linalg.norm(eye)
    right = np.cross([0, 0, 1], eye)
    right /= np.linalg.norm(right)
    up = np.cross(eye, right)
    plane = np.stack((right, -up), axis=1)
    projected = (mesh - lo) @ plane
    xy0, xy1 = projected.min(axis=(0, 1)), projected.max(axis=(0, 1))
    extent = xy1 - xy0
    width, height = 1024, 768
    scale = min(
        width * 0.84 / max(extent[0], 1e-8), height * 0.79 / max(extent[1], 1e-8)
    )
    scaled = (
        ((projected - (xy0 + xy1) / 2) * scale + [width / 2, height * 0.49])
        .round()
        .astype(np.int32)
    )
    depth = mesh.mean(axis=1) @ eye
    light = np.array([-0.48, -0.42, 0.77])
    normals = np.where((normals @ eye < 0)[:, None], -normals, normals)
    shade = np.clip(
        0.41
        + 0.46 * np.maximum(0, normals @ light)
        + 0.10 * np.maximum(0, normals[:, 2]),
        0.34,
        1,
    )
    colors = (
        np.asarray([73, 153, 166]) * shade[:, None] + np.asarray([20, 27, 32])
    ).astype(np.uint8)
    image = Image.new("RGB", (width, height), (230, 239, 239))
    shadow = Image.new("L", image.size)
    footprint = max(14, extent[0] * scale * 0.44)
    floor = min(height * 0.94, height * 0.49 + extent[1] * scale * 0.5 + 8)
    ImageDraw.Draw(shadow).ellipse(
        (width / 2 - footprint, floor - 15, width / 2 + footprint, floor + 12), fill=62
    )
    image.paste(
        (81, 107, 112),
        (0, 0, width, height),
        shadow.filter(ImageFilter.GaussianBlur(17)),
    )
    draw = ImageDraw.Draw(image)
    coords = scaled.reshape(-1, 6).tolist()
    palette = [tuple(v) for v in colors.tolist()]
    for i in np.argsort(depth, kind="stable"):
        draw.polygon(coords[i], fill=palette[i])
    image.thumbnail((640, 480), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "WEBP", quality=87, method=4)
    return out.getvalue(), [round(float(v), 2) for v in size], len(mesh)
