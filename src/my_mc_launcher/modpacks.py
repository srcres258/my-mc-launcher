"""Safe, read-only parsing and verification helpers for Modrinth packs."""

from __future__ import annotations

import hashlib
import json
import re
import stat
import zipfile
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse
from typing import Any

from .errors import ConfigurationError, LocalEnvironmentError
from .models import ModpackArchiveEntry, ModpackFile, ModpackManifest

SUPPORTED_HASHES = ("sha512", "sha1")
_HASH_LENGTHS = {"sha1": 40, "sha512": 128}
_MANIFEST_NAME = "modrinth.index.json"
_OVERRIDE_PREFIXES = ("overrides/", "client-overrides/")
_EXACT_VERSION_FORBIDDEN = frozenset(":<>=~*|^")


def _require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{field} must be a non-empty string")
    return value.strip()


def _validate_exact_version(value: Any, field: str) -> str:
    version = _require_string(value, field)
    if (
        version.startswith("-")
        or any(character.isspace() for character in version)
        or any(character in _EXACT_VERSION_FORBIDDEN for character in version)
    ):
        raise ConfigurationError(f"{field} must be an exact version")
    return version


def _safe_relative_path(value: Any, field: str) -> PurePosixPath:
    raw = _require_string(value, field)
    if (
        "\x00" in raw
        or "\\" in raw
        or raw.startswith("/")
        or raw.startswith("//")
        or "//" in raw
        or raw.endswith("/")
    ):
        raise ConfigurationError(f"unsafe relative path in {field}: {raw!r}")
    path = PurePosixPath(raw)
    if (
        not path.parts
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.parts[0].endswith(":")
        or path.as_posix() != raw
    ):
        raise ConfigurationError(f"unsafe relative path in {field}: {raw!r}")
    return path


def _archive_relative_path(name: str, field: str) -> PurePosixPath | None:
    if not name:
        raise ConfigurationError("archive contains an empty entry name")
    directory = name.endswith("/")
    raw = name[:-1] if directory else name
    if not raw:
        return None
    return _safe_relative_path(raw, field)


def _zip_entry_is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def _normalize_hashes(value: Any, field: str) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{field} must be an object")
    normalized: list[tuple[str, str]] = []
    for algorithm in SUPPORTED_HASHES:
        expected = value.get(algorithm)
        if expected is None:
            continue
        if not isinstance(expected, str) or not re.fullmatch(
            rf"[0-9a-fA-F]{{{_HASH_LENGTHS[algorithm]}}}", expected
        ):
            raise ConfigurationError(f"invalid {algorithm} hash in {field}")
        normalized.append((algorithm, expected.lower()))
    if not normalized:
        supported = ", ".join(SUPPORTED_HASHES)
        raise ConfigurationError(f"{field} must declare a supported hash ({supported})")
    return tuple(normalized)


def _normalize_downloads(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigurationError(f"{field} must be a non-empty list")
    downloads: list[str] = []
    for item in value:
        url = _require_string(item, field)
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ConfigurationError(f"{field} must contain HTTPS URLs")
        downloads.append(url)
    return tuple(downloads)


def _parse_manifest_files(value: Any, *, include_optional: bool) -> tuple[ModpackFile, ...]:
    if not isinstance(value, list):
        raise ConfigurationError("manifest files must be a list")
    files: list[ModpackFile] = []
    seen_paths: set[PurePosixPath] = set()
    for index, raw_file in enumerate(value):
        field = f"files[{index}]"
        if not isinstance(raw_file, dict):
            raise ConfigurationError(f"{field} must be an object")
        path = _safe_relative_path(raw_file.get("path"), f"{field}.path")
        if path in seen_paths:
            raise ConfigurationError(f"duplicate modpack file path: {path}")
        seen_paths.add(path)

        env = raw_file.get("env", {})
        if env is None:
            env = {}
        if not isinstance(env, dict):
            raise ConfigurationError(f"{field}.env must be an object")
        client_env = env.get("client", "required")
        if client_env not in {"required", "optional", "unsupported"}:
            raise ConfigurationError(f"invalid {field}.env.client value")
        if client_env == "unsupported" or (
            client_env == "optional" and not include_optional
        ):
            continue

        hashes = _normalize_hashes(raw_file.get("hashes"), f"{field}.hashes")
        downloads = _normalize_downloads(
            raw_file.get("downloads"), f"{field}.downloads"
        )
        files.append(ModpackFile(path, hashes, downloads))
    return tuple(files)


def _collect_override_entries(
    archive: zipfile.ZipFile,
) -> tuple[tuple[ModpackArchiveEntry, ...], tuple[ModpackArchiveEntry, ...]]:
    overrides: list[ModpackArchiveEntry] = []
    client_overrides: list[ModpackArchiveEntry] = []
    seen: set[tuple[str, PurePosixPath]] = set()
    for info in archive.infolist():
        if _zip_entry_is_symlink(info):
            raise ConfigurationError(f"ZIP symlink entry is not allowed: {info.filename}")
        path = _archive_relative_path(info.filename, "archive entry")
        if path is None:
            continue
        if info.filename == _MANIFEST_NAME:
            continue

        destination: list[ModpackArchiveEntry] | None = None
        prefix_name = ""
        if info.filename.startswith(_OVERRIDE_PREFIXES[0]):
            destination = overrides
            prefix_name = _OVERRIDE_PREFIXES[0]
        elif info.filename.startswith(_OVERRIDE_PREFIXES[1]):
            destination = client_overrides
            prefix_name = _OVERRIDE_PREFIXES[1]
        if destination is None:
            continue

        relative_name = info.filename[len(prefix_name) :]
        relative = _archive_relative_path(
            relative_name, f"{prefix_name.rstrip('/') } entry"
        )
        if relative is None:
            continue
        key = (prefix_name, relative)
        if key in seen:
            raise ConfigurationError(f"duplicate archive override path: {relative}")
        seen.add(key)
        destination.append(
            ModpackArchiveEntry(relative, info.is_dir() or info.filename.endswith("/"))
        )
    return tuple(overrides), tuple(client_overrides)


def read_mrpack(path: Path, *, include_optional: bool = False) -> ModpackManifest:
    """Read and validate a Fabric-only Modrinth ``.mrpack`` archive."""

    path = Path(path).expanduser()
    if path.suffix != ".mrpack":
        raise ConfigurationError("modpack path must use the lowercase .mrpack suffix")
    if path.is_symlink() or not path.is_file():
        raise ConfigurationError(f"modpack is not a regular file: {path}")

    try:
        archive = zipfile.ZipFile(path, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ConfigurationError(f"cannot read .mrpack archive {path}: {exc}") from exc

    with archive:
        manifest_infos = [
            info for info in archive.infolist() if info.filename == _MANIFEST_NAME
        ]
        if len(manifest_infos) != 1:
            raise ConfigurationError(
                ".mrpack must contain exactly one root modrinth.index.json"
            )
        manifest_info = manifest_infos[0]
        if _zip_entry_is_symlink(manifest_info) or manifest_info.is_dir():
            raise ConfigurationError("modrinth.index.json must be a regular file")
        overrides, client_overrides = _collect_override_entries(archive)
        try:
            with archive.open(manifest_info, "r") as stream:
                manifest = json.load(stream)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"invalid modrinth.index.json: {exc}") from exc

    if not isinstance(manifest, dict):
        raise ConfigurationError("modrinth.index.json must contain an object")
    if manifest.get("formatVersion") != 1:
        raise ConfigurationError("unsupported Modrinth manifest formatVersion")
    name = _require_string(manifest.get("name"), "manifest.name")
    version_id = _require_string(manifest.get("versionId"), "manifest.versionId")
    dependencies = manifest.get("dependencies")
    if not isinstance(dependencies, dict):
        raise ConfigurationError("manifest.dependencies must be an object")
    minecraft_version = _validate_exact_version(
        dependencies.get("minecraft"), "dependencies.minecraft"
    )
    fabric_loader_version = _validate_exact_version(
        dependencies.get("fabric-loader"), "dependencies.fabric-loader"
    )
    conflicting = sorted(
        key
        for key in ("forge", "neoforge", "quilt-loader", "quilt")
        if key in dependencies
    )
    if conflicting:
        raise ConfigurationError(
            f"conflicting unsupported loader dependency: {', '.join(conflicting)}"
        )

    return ModpackManifest(
        name=name,
        version_id=version_id,
        minecraft_version=minecraft_version,
        fabric_loader_version=fabric_loader_version,
        files=_parse_manifest_files(
            manifest.get("files"), include_optional=include_optional
        ),
        overrides=overrides,
        client_overrides=client_overrides,
    )


def verify_file_hashes(
    path: Path, hashes: Mapping[str, str] | Iterable[tuple[str, str]]
) -> None:
    """Verify a regular file against all supplied supported hashes."""

    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise LocalEnvironmentError(f"cannot hash a non-regular file: {path}")
    items = tuple(hashes.items()) if isinstance(hashes, Mapping) else tuple(hashes)
    supported = [(algorithm, expected.lower()) for algorithm, expected in items]
    if not supported or any(algorithm not in SUPPORTED_HASHES for algorithm, _ in supported):
        raise ConfigurationError("no supported file hash was provided")
    digests = {algorithm: hashlib.new(algorithm) for algorithm, _ in supported}
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                for digest in digests.values():
                    digest.update(chunk)
    except OSError as exc:
        raise LocalEnvironmentError(f"cannot read file for hash verification {path}: {exc}") from exc
    for algorithm, expected in supported:
        if digests[algorithm].hexdigest() != expected:
            raise ConfigurationError(f"hash mismatch for {path} ({algorithm})")
