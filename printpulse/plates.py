"""Read sliced toolpaths and filament metadata without executing printer instructions."""

import math
import re
from contextlib import contextmanager
from zipfile import ZipFile

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
AXIS = re.compile(r"([XYZE])(" + NUMBER + r")", re.I)
META = re.compile(
    r"^;\s*(filament_type|filament_colour|filament_color|filament used \[g\]|filament_used_g|printer_model)\s*[:=]\s*(.*)",
    re.I,
)


@contextmanager
def gcode(path, name):
    if name.lower().endswith(".3mf"):
        with ZipFile(path) as archive:
            members = [
                m
                for m in archive.infolist()
                if re.fullmatch(r"Metadata/plate_\d+\.gcode", m.filename, re.I)
            ]
            if len(members) != 1:
                raise ValueError("Export a single sliced plate for the queue.")
            with archive.open(members[0]) as stream:
                yield stream
    else:
        with path.open("rb") as stream:
            yield stream


def preview(path, name):
    x = y = z = e = 0.0
    relative = False
    relative_e = False
    layer = 0
    layers = {}
    tool = 0
    used = set()
    metadata = {}
    with gcode(path, name) as stream:
        while raw := stream.readline(32769):
            if len(raw) > 32768:
                if not raw.startswith(b";"):
                    raise ValueError("Unsupported long G-code command.")
                while raw and not raw.endswith(b"\n"):
                    raw = stream.readline(32769)
                continue
            text = raw.decode("utf8", "replace").strip()
            meta = META.match(text)
            if meta:
                metadata[meta[1].lower()] = [
                    v.strip().strip('"')[:80] for v in re.split("[;,]", meta[2])[:32]
                ]
            if text in (";LAYER_CHANGE", "; CHANGE_LAYER") or re.match(
                r"^;LAYER:\d+$", text
            ):
                layer += 1
            code = text.partition(";")[0].strip().upper()
            cmd = code.split(maxsplit=1)[0] if code else ""
            if cmd in ("G90", "G91"):
                relative = cmd == "G91"
            elif cmd in ("M82", "M83"):
                relative_e = cmd == "M83"
            elif re.fullmatch(r"T\d{1,2}", cmd):
                tool = int(cmd[1:])
            elif cmd in ("G0", "G1", "G92"):
                axes = {k: float(v) for k, v in AXIS.findall(code)}
                if any(not math.isfinite(v) or abs(v) > 1e9 for v in axes.values()):
                    raise ValueError("Invalid sliced coordinates.")
                if cmd == "G92":
                    x, y, z, e = [axes.get(k, v) for k, v in zip("XYZE", (x, y, z, e))]
                    continue
                nx, ny, nz = [
                    axes.get(k, 0) + v if relative else axes.get(k, v)
                    for k, v in zip("XYZ", (x, y, z))
                ]
                ne = e + axes.get("E", 0) if relative_e else axes.get("E", e)
                if ne > e and (nx != x or ny != y):
                    used.add(tool)
                    # Uniform memory bound for very tall or densely tessellated plates.
                    if layer in layers or len(layers) < 400:
                        outline = layers.setdefault(layer, [])
                        if len(outline) < 180:
                            outline.append([round(v, 2) for v in (x, y, nx, ny)])
                x, y, z, e = nx, ny, nz, ne
    materials = metadata.get("filament_type", [])
    colours = metadata.get("filament_colour", metadata.get("filament_color", []))
    weights = metadata.get("filament used [g]", metadata.get("filament_used_g", []))
    slots = []
    for i in sorted(used or range(len(materials))):
        grams = weights[i] if i < len(weights) else ""
        slots.append(
            dict(
                index=i,
                material=materials[i] if i < len(materials) else "",
                colour=colours[i] if i < len(colours) else "",
                grams=float(grams)
                if re.fullmatch(r"\d{1,6}(?:\.\d{1,6})?", grams)
                else None,
            )
        )
    return dict(
        layers=[dict(layer=i, segments=p) for i, p in layers.items()],
        tools=slots,
        machine=(metadata.get("printer_model") or [""])[0],
        layer_count=layer or None,
    )


def preflight(db, device, plate):
    import json

    actual = {
        r[0]: json.loads(r[1])
        for r in db.execute(
            "SELECT metric,value FROM latest WHERE device=? AND metric LIKE 'ace.%.slot.%.%' AND quality='observed'",
            (device,),
        )
    }
    warnings = []
    if plate["machine"] and "kobra s1" not in plate["machine"].lower():
        warnings.append("Slicer profile names a different printer: " + plate["machine"])
    for t in plate["tools"]:
        index = t["index"]
        matches = [
            k.rsplit(".", 1)[0] for k in actual if k.endswith(f".slot.{index}.material")
        ]
        if len(matches) != 1 or not t["material"]:
            warnings.append(
                f"Tool {index}: verify the spool assignment at the printer."
            )
            continue
        prefix = matches[0]
        if str(actual[prefix + ".material"]).casefold() != t["material"].casefold():
            warnings.append(
                f"Tool {index}: plate requests {t['material']}, ACE reports {actual[prefix + '.material']}."
            )
        if (
            t["colour"]
            and str(actual.get(prefix + ".colour", "")).lower()
            != t["colour"][:7].lower()
        ):
            warnings.append(f"Tool {index}: verify the requested colour {t['colour']}.")
        spool = db.execute(
            "SELECT grams FROM workshop_spools WHERE device=? AND slot=?",
            (device, prefix),
        ).fetchone()
        if spool and t["grams"] is not None and spool[0] < t["grams"]:
            warnings.append(
                f"Tool {index}: the assigned spool has less filament than the slice estimate."
            )
    return warnings
