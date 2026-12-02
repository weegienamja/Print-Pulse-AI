import io
import secrets
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from printpulse import identity, library, mesh_preview
from printpulse.web import make_app


def stl():
    return bytes(80) + struct.pack("<I12fH", 1, 0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 5, 0, 0)


def test_preview_uses_geometry():
    raw, sizes, count = mesh_preview.preview(stl())
    assert sizes == [10, 5, 0] and count == 1
    with Image.open(io.BytesIO(raw)) as im:
        assert (
            im.format == "WEBP"
            and im.width == 640
            and len(im.getcolors(640 * 480)) > 10
        )
    with pytest.raises(ValueError):
        mesh_preview.preview(bytes(120))


def test_owner_library_upload_replay_photo_download_and_slicer_guard(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("PRINTPULSE_PUBLIC_HOST", "fixture.example")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("PRINTPULSE_LIBRARY_DIR", str(tmp_path / "volume"))
    (tmp_path / "collector").write_text(secrets.token_urlsafe(48))
    with TestClient(make_app(tmp_path), base_url="https://fixture.example") as pc:
        password = secrets.token_hex(16)
        identity.sign_in(tmp_path, "tester", password, True)
        assert pc.get("/api/library").status_code == 401
        assert pc.post(
            "/api/account/login", json={"username": "tester", "password": password}
        ).is_success
        assert pc.get("/api/library").json()["models"] == []
        params = dict(name="Bracket.stl", collection="Desk", title="Cable bracket")
        raw = stl()
        result = pc.put("/api/library/parts", params=params, content=raw).json()
        assert pc.put("/api/library/parts", params=params, content=raw).json() == result
        assert (
            pc.put(
                "/api/library/parts",
                params={**params, "name": "bad.stl"},
                content=b"bad",
            ).status_code
            == 422
        )
        assert (
            pc.put(
                "/api/library/parts",
                params={**params, "name": "../bad.stl"},
                content=raw,
            ).status_code
            == 422
        )
        idx = pc.get("/api/library").json()
        assert idx["files"] == 1 and idx["models"][0]["parts"] == 1
        url = "/api/library/models/" + result["model"]
        file = "/api/library/files/" + result["id"]
        detail = pc.get(url).json()
        assert detail["cover_kind"] == "Part preview" and detail["files"][0][
            "dimensions"
        ] == [10, 5, 0]
        assert pc.get(file + "/preview").content == pc.get(url + "/cover").content
        assert pc.get(file + "/download/Bracket.stl").content == raw
        assert pc.get(file + "/download/different.stl").status_code == 404
        assert pc.post(file + "/prepare/missing", json={}).status_code == 409
        img = io.BytesIO()
        Image.new("RGB", (32, 24), "blue").save(img, "PNG")
        assert pc.put(url + "/cover", content=img.getvalue()).is_success
        assert pc.get(url).json()["cover_kind"] == "Finished print photo"
        assert pc.get(file + "/preview").content != pc.get(url + "/cover").content
        pc.cookies.clear()
        for resource in (
            url,
            url + "/cover",
            file + "/preview",
            file + "/download/Bracket.stl",
        ):
            assert pc.get(resource).status_code == 401
        assert pc.put(url + "/cover", content=img.getvalue()).status_code == 401


def test_catalog_rejects_path_outside_volume(tmp_path):
    from fastapi import HTTPException

    outside = tmp_path / "elsewhere.txt"
    outside.write_text("outside")
    root = tmp_path / "library"
    root.mkdir()
    with pytest.raises(HTTPException):
        library.stored(root, "../elsewhere.txt")
