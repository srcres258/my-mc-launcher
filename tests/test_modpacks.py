import hashlib
import json
import stat
import zipfile
from pathlib import Path

import pytest

from my_mc_launcher.errors import ConfigurationError
from my_mc_launcher.instances import create_instance, load_instance_config
from my_mc_launcher.modpacks import (
    install_modpack,
    read_mrpack,
    verify_file_hashes,
)
from my_mc_launcher.models import LauncherConfig
from my_mc_launcher.paths import instance_paths, resolve_runtime_paths


def _hashes(data: bytes) -> dict[str, str]:
    return {"sha512": hashlib.sha512(data).hexdigest()}


def _runtime_paths(tmp_path):
    return resolve_runtime_paths(
        {"HOME": str(tmp_path / "home")}, config=LauncherConfig()
    )


class _Response:
    def __init__(self, payload: bytes):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self, size=-1):
        if size == -1:
            payload, self._payload = self._payload, b""
            return payload
        payload, self._payload = self._payload[:size], self._payload[size:]
        return payload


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
            "overrides/": b"",
            "overrides/config/example.txt": b"override",
            "client-overrides/": b"",
            "client-overrides/resourcepacks/pack.zip": b"client override",
        },
    )

    manifest = read_mrpack(pack)

    assert manifest.name == "Synthetic Fabric Pack"
    assert manifest.minecraft_version == "1.21.1"
    assert manifest.loader.id == "fabric"
    assert manifest.loader.version == "0.16.9"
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


@pytest.mark.parametrize(
    ("dependency_key", "loader_id", "loader_version"),
    [
        ("forge", "forge", "1.21.4-54.0.12"),
        ("neoforge", "neoforge", "21.1.137"),
    ],
)
def test_read_mrpack_supports_forge_and_neoforge_dependencies(
    tmp_path, dependency_key, loader_id, loader_version
):
    pack = tmp_path / f"{loader_id}.mrpack"
    manifest_data = _manifest(
        dependencies={"minecraft": "1.21.1", dependency_key: loader_version}
    )
    manifest_data["game"] = "minecraft"
    _write_pack(pack, manifest_data)

    manifest = read_mrpack(pack)

    assert manifest.minecraft_version == "1.21.1"
    assert manifest.loader.id == loader_id
    assert manifest.loader.version == loader_version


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
            "unsupported loader dependency",
        ),
        (
            "non-exact loader",
            _manifest(
                dependencies={"minecraft": "1.21.1", "fabric-loader": ">=0.16.0"}
            ),
            "exact version",
        ),
        (
            "loader selector in manifest",
            _manifest(
                dependencies={"minecraft": "1.21.1", "neoforge": "stable"}
            ),
            "must be an exact version",
        ),
        (
            "conflicting loaders",
            _manifest(
                dependencies={
                    "minecraft": "1.21.1",
                    "forge": "54.0.12",
                    "neoforge": "21.1.137",
                }
            ),
            "conflicting loader dependencies",
        ),
        (
            "missing loader",
            _manifest(dependencies={"minecraft": "1.21.1"}),
            "exactly one",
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


def test_install_modpack_stages_downloads_overrides_and_loader_metadata(tmp_path):
    payload = b"downloaded mod"
    pack = tmp_path / "pack.mrpack"
    _write_pack(
        pack,
        _manifest(
            files=[
                {
                    "path": "mods/example.jar",
                    "hashes": _hashes(payload),
                    "downloads": ["https://cdn.example.test/example.jar"],
                }
            ]
        ),
        {
            "overrides/config/example.txt": b"override",
            "client-overrides/config/example.txt": b"client override",
        },
    )
    paths = _runtime_paths(tmp_path)
    calls = []
    progress = []

    def opener(url, *, timeout):
        calls.append((url, timeout))
        return _Response(payload)

    assert install_modpack(
        paths, pack, "fabric_pack", opener=opener, progress=progress.append
    ) == "fabric_pack"
    selected = instance_paths(paths, "fabric_pack")
    assert (selected.game_dir / "mods/example.jar").read_bytes() == payload
    assert (
        selected.game_dir / "config/example.txt"
    ).read_bytes() == b"client override"
    config = load_instance_config(selected.metadata_file)
    assert config is not None
    assert config.name == "Synthetic Fabric Pack"
    assert config.loader is not None
    assert config.loader.id == "fabric"
    assert config.loader.version == "0.16.9"
    assert calls == [("https://cdn.example.test/example.jar", 60)]
    assert any("Downloading client file 1/1" in message for message in progress)
    assert any("Verifying SHA-1/SHA-512" in message for message in progress)
    assert any("Writing fabric instance metadata" in message for message in progress)
    assert any("Finalizing staged instance" in message for message in progress)
    assert list(paths.instances_root.glob(".fabric_pack.mrpack.tmp-*")) == []


def test_install_modpack_writes_neoforge_metadata_and_loader_progress(tmp_path):
    pack = tmp_path / "neoforge.mrpack"
    _write_pack(
        pack,
        _manifest(
            dependencies={"minecraft": "1.21.1", "neoforge": "21.1.137"},
            files=[],
        ),
    )
    paths = _runtime_paths(tmp_path)
    progress = []

    assert (
        install_modpack(paths, pack, "neo_pack", progress=progress.append)
        == "neo_pack"
    )
    config = load_instance_config(instance_paths(paths, "neo_pack").metadata_file)
    assert config is not None and config.loader is not None
    assert (config.loader.id, config.loader.version) == ("neoforge", "21.1.137")
    assert any(
        "Validated 1.21.1 with neoforge loader 21.1.137" in item
        for item in progress
    )
    assert "Writing neoforge instance metadata" in progress


def test_install_modpack_rejects_existing_instance_without_overwriting(tmp_path):
    paths = _runtime_paths(tmp_path)
    create_instance(paths, "existing", minecraft_version="1.20.1")
    selected = instance_paths(paths, "existing")
    original = selected.metadata_file.read_bytes()
    pack = tmp_path / "pack.mrpack"
    _write_pack(pack, _manifest())

    with pytest.raises(ConfigurationError, match="already exists"):
        install_modpack(paths, pack, "existing")
    assert selected.metadata_file.read_bytes() == original


def test_install_modpack_removes_failed_staging_after_hash_failure(tmp_path):
    payload = b"actual payload"
    pack = tmp_path / "bad-hash.mrpack"
    _write_pack(
        pack,
        _manifest(
            files=[
                {
                    "path": "mods/example.jar",
                    "hashes": _hashes(b"different payload"),
                    "downloads": ["https://cdn.example.test/example.jar"],
                }
            ]
        ),
    )
    paths = _runtime_paths(tmp_path)

    with pytest.raises(ConfigurationError, match="hash mismatch"):
        install_modpack(paths, pack, "broken_pack", opener=lambda url, **kwargs: _Response(payload))
    assert not (paths.instances_root / "broken_pack").exists()
    assert list(paths.instances_root.glob(".broken_pack.mrpack.tmp-*")) == []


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
