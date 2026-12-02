"""Build an initial private library from a curated JSON plan and original project files."""

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from printpulse.library import catalog
from printpulse.mesh_preview import preview


def stable(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()[:32]


def inside(base, name):
    path = (base / name).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError(f"Missing or invalid file: {name}")
    return path


def build(source, output, plan, cover_root):
    if output.exists() and any(output.iterdir()):
        raise ValueError("Choose an empty staging directory for this initial import.")
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    images = output / "previews"
    images.mkdir()
    copied = {}
    rendered = {}
    seen = set()
    with catalog(output) as db:
        for group in plan:
            title = group.get("title")
            collection = group["collection"]
            mid = stable(collection + "/" + title) if title else None
            if mid:
                db.execute(
                    "INSERT INTO models(id,collection,title) VALUES(?,?,?)",
                    (mid, collection, title),
                )
            for entry in group["files"]:
                name = entry["source"]
                if name in seen:
                    raise ValueError(f"File listed twice: {name}")
                seen.add(name)
                path = inside(source, name)
                local = Path(entry.get("destination", name))
                dest = (output / "originals" / local).resolve()
                if not dest.is_relative_to(output / "originals"):
                    raise ValueError("Invalid destination.")
                dest.parent.mkdir(parents=True, exist_ok=True)
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if digest in copied:
                    os.link(copied[digest], dest)
                else:
                    dest.write_bytes(data)
                    copied[digest] = dest
                image = dims = facets = None
                if path.suffix.lower() == ".stl":
                    if digest not in rendered:
                        jpg, sizes, count = preview(data)
                        rel = "previews/" + digest + ".webp"
                        (output / rel).write_bytes(jpg)
                        rendered[digest] = (rel, json.dumps(sizes), count)
                    image, dims, facets = rendered[digest]
                db.execute(
                    "INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        stable(name),
                        mid,
                        collection,
                        path.name,
                        entry.get("folder", ""),
                        dest.relative_to(output).as_posix(),
                        len(data),
                        digest,
                        image,
                        dims,
                        facets,
                    ),
                )
            if mid:
                spec = group["cover"]
                src = inside(
                    cover_root if spec.get("external") else source, spec["path"]
                )
                with Image.open(src) as original:
                    im = ImageOps.exif_transpose(original).convert("RGB")
                    if crop := spec.get("crop"):
                        im = im.crop(
                            tuple(
                                round(n * s)
                                for n, s in zip(
                                    crop, [im.width, im.height, im.width, im.height]
                                )
                            )
                        )
                    im.thumbnail((1280, 1000), Image.Resampling.LANCZOS)
                    rel = "previews/cover-" + mid + ".webp"
                    im.save(output / rel, "WEBP", quality=90)
                db.execute(
                    "UPDATE models SET cover=?,cover_kind=? WHERE id=?",
                    (rel, spec["kind"], mid),
                )
        print(
            "Imported",
            len(seen),
            "files across",
            db.execute("SELECT count(*) FROM models").fetchone()[0],
            "models.",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("source", "plan", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    build(
        args.source.resolve(),
        args.output.resolve(),
        json.loads(args.plan.read_text(encoding="utf8")),
        args.plan.resolve().parent,
    )
