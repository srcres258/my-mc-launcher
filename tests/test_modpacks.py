import hashlib
import json
import stat
import zipfile
from pathlib import Path

import pytest

from my_mc_launcher.errors import ConfigurationError
from my_mc_launcher.modpacks import read_mrpack, verify_file_hashes


def _hashes(data: bytes) -> dict[str, str]:
    return {"sha512": hashlib.sha512(data).hexdigest()}


def _write_pack(path: Path, manifest: dict, entries: dict[str, bytes] | None = None) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("modrinth.index.json", json.dumps(manifest))
        for name, data in (entries or {}).items():
            archive.writestr(name, data)


def _manifest(*, files=None, dependencies=None) -> dict:
    return {
        "formatVersion": 1,
        "name": "Synthetic Fabric Pack",
        "versionId": "synthetic-1",
        "dependencies": dependencies
        or {"minecraft": "1.21.1", "fabric-loader": "0.16.9"},
        "files": files
        if files is not None
        else [
            {
                "path": "mods/example.jar",
                "hashes": _hashes(b"example"),
                "downloads": ["https://cdn.example.test/example.jar"],
            }
        ],
    }


def test_read_mrpack_validates_fabric_manifest_and_overrides(tmp_path):
    pack = tmp_path / "pack.mrpack"
    _write_pack(
        pack,
        _manifest(
            files=[
                {
                    "path": "mods/example.jar",
                    "hashes": _hashes(b"example"),
                    "downloads": ["https://cdn.example.test/example.jar"],
                },
                {
                    "path": "mods/optional.jar",
                    "env": {"client": "optional"},
                    "hashes": _hashes(b"optional"),
                    "downloads": ["https://cdn.example.test/optional.jar"],
                },
                {
                    "path": "mods/server-only.jar",
                    "env": {"client": "unsupported"},
                },
            ]
        ),
        {
            "overrides/config/example.txt": b"override",
            "client-overrides/resourcepacks/pack.zip": b"client override",
        },
    )

    manifest = read_mrpack(pack)

    assert manifest.name == "Synthetic Fabric Pack"
    assert manifest.minecraft_version == "1.21.1"
    assert manifest.fabric_loader_version == "0.16.9"
    assert [item.path.as_posix() for item in manifest.files] == ["mods/example.jar"]
    assert [item.path.as_posix() for item in manifest.overrides] == [
        "config/example.txt"
    ]
    assert [item.path.as_posix() for item in manifest.client_overrides] == [
        "resourcepacks/pack.zip"
    ]

    with_optional = read_mrpack(pack, include_optional=True)
    assert [item.path.as_posix() for item in with_optional.files] == [
        "mods/example.jar",
        "mods/optional.jar",
    ]


def test_read_mrpack_rejects_unsafe_or_untrusted_manifest_data(tmp_path):
    cases = [
        (
            "path traversal",
            _manifest(
                files=[
                    {
                        "path": "../outside.jar",
                        "hashes": _hashes(b"x"),
                        "downloads": ["https://cdn.example.test/x"],
                    }
                ]
            ),
            "unsafe relative path",
        ),
        (
            "non-https download",
            _manifest(
                files=[
                    {
                        "path": "mods/example.jar",
                        "hashes": _hashes(b"x"),
                        "downloads": ["http://cdn.example.test/x"],
                    }
                ]
            ),
            "HTTPS",
        ),
        (
            "unsupported loader",
            _manifest(dependencies={"minecraft": "1.21.1", "quilt-loader": "0.27.0"}),
            "fabric-loader",
        ),
        (
            "non-exact loader",
            _manifest(
                dependencies={"minecraft": "1.21.1", "fabric-loader": ">=0.16.0"}
            ),
            "exact version",
        ),
    ]
    for name, manifest, match in cases:
        pack = tmp_path / f"{name}.mrpack"
        _write_pack(pack, manifest)
        with pytest.raises(ConfigurationError, match=match):
            read_mrpack(pack)


def test_read_mrpack_rejects_bad_suffix_missing_manifest_and_zip_symlink(tmp_path):
    bad_suffix = tmp_path / "pack.zip"
    _write_pack(bad_suffix, _manifest())
    with pytest.raises(ConfigurationError, match="lowercase .mrpack"):
        read_mrpack(bad_suffix)

    missing_manifest = tmp_path / "missing.mrpack"
    with zipfile.ZipFile(missing_manifest, "w") as archive:
        archive.writestr("overrides/file.txt", b"data")
    with pytest.raises(ConfigurationError, match="modrinth.index.json"):
        read_mrpack(missing_manifest)

    symlink_pack = tmp_path / "symlink.mrpack"
    with zipfile.ZipFile(symlink_pack, "w") as archive:
        archive.writestr("modrinth.index.json", json.dumps(_manifest()))
        link = zipfile.ZipInfo("overrides/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, "outside")
    with pytest.raises(ConfigurationError, match="symlink"):
        read_mrpack(symlink_pack)


def test_verify_file_hashes_accepts_matching_and_rejects_mismatched_data(tmp_path):
    payload = tmp_path / "download.jar"
    payload.write_bytes(b"synthetic payload")
    expected = _hashes(payload.read_bytes())

    verify_file_hashes(payload, expected)
    with pytest.raises(ConfigurationError, match="hash mismatch"):
        verify_file_hashes(payload, {"sha512": "0" * 128})

    payload.write_text("changed", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="hash mismatch"):
        verify_file_hashes(payload, expected)
