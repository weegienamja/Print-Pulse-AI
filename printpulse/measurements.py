"""Bounded image and accelerometer imports for a single print."""

import csv
import io
import math

from fastapi import HTTPException
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError


async def body(request, limit):
    payload = bytearray()
    async for block in request.stream():
        if len(payload) + len(block) > limit:
            raise HTTPException(413, "File exceeds the import limit.")
        payload.extend(block)
    return bytes(payload)


def jpeg(data, size=1280):
    try:
        with Image.open(io.BytesIO(data)) as image:
            if (
                image.format not in ("JPEG", "PNG", "WEBP")
                or image.width * image.height > 16_000_000
            ):
                raise ValueError()
            image.thumbnail((size, size))
            output = io.BytesIO()
            ImageOps.exif_transpose(image).convert("RGB").save(
                output, "JPEG", quality=82
            )
            return output.getvalue()
    except (ValueError, OSError, Image.DecompressionBombError, UnidentifiedImageError):
        raise HTTPException(
            422, "Choose a valid JPEG, PNG or WebP under 16 megapixels."
        ) from None


def resonance(data):
    try:
        lines = data.decode("utf-8-sig").splitlines()
        start = next(
            i
            for i, line in enumerate(lines)
            if line.lstrip("# ").lower().startswith(("freq,", "time,"))
        )
        reader = csv.DictReader(
            [
                lines[start].lstrip("# ").lower(),
                *(s for s in lines[start + 1 :] if s.strip() and not s.startswith("#")),
            ],
            skipinitialspace=True,
        )
        spectrum = "freq" in reader.fieldnames
        names = (
            ["freq", "psd_x", "psd_y", "psd_z"]
            if spectrum
            else ["time", "accel_x", "accel_y", "accel_z"]
        )
        values = np.array([[float(r[k]) for k in names] for r in reader], dtype=float)
        if (
            not 8 <= len(values) <= 200000
            or not np.isfinite(values).all()
            or np.any(np.diff(values[:, 0]) <= 0)
        ):
            raise ValueError()
        if spectrum:
            hz, power = values[:, 0], values[:, 1:]
            if (power < 0).any():
                raise ValueError()
        else:
            t = values[:, 0]
            dt = (t[-1] - t[0]) / (len(t) - 1)
            n = min(2048, len(t))
            if dt <= 0 or np.max(np.diff(t)) > 5 * dt:
                raise ValueError()
            sample_time = np.linspace(t[0], t[-1], len(t))
            series = np.column_stack(
                [np.interp(sample_time, t, v) for v in values[:, 1:].T]
            )
            win = np.hanning(n)[:, None]
            total = np.zeros((n // 2 + 1, 3))
            windows = 0
            for i in range(0, len(t) - n + 1, max(1, n // 2)):
                section = series[i : i + n]
                total += (
                    np.abs(np.fft.rfft((section - section.mean(axis=0)) * win, axis=0))
                    ** 2
                )
                windows += 1
            hz = np.fft.rfftfreq(n, dt)
            power = total / max(1, windows)
        mask = (hz >= 5) & (hz <= 250)
        hz, power = hz[mask], power[mask]
        if len(hz) < 2 or not np.any(power > 0) or not np.isfinite(power).all():
            raise ValueError()
        peaks = {
            k: round(float(hz[np.argmax(power[:, i])]), 2)
            if power[:, i].max() > 0
            else None
            for i, k in enumerate("XYZ")
        }
        points = []
        for bins in np.array_split(np.arange(len(hz)), min(200, len(hz))):
            i = bins[np.argmax(power[bins].sum(axis=1))]
            points.append([round(float(hz[i]), 2), *map(float, power[i])])
        return dict(
            source="Klipper PSD" if spectrum else "accelerometer samples",
            peaks=peaks,
            points=points,
        )
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        StopIteration,
        UnicodeError,
        csv.Error,
    ):
        raise HTTPException(
            422,
            "Use Klipper frequency/PSD CSV or time,accel_x,accel_y,accel_z samples.",
        ) from None
