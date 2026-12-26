"""Safe parsing, verification, and staged installation for Modrinth packs."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import stat
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse
from typing import Any

from .errors import ConfigurationError, LocalEnvironmentError
from .instances import instance_lock, write_instance_config
from .models import (
    InstanceConfig,
    LoaderConfig,
    ModpackArchiveEntry,
    ModpackFile,
    ModpackManifest,
    RuntimePaths,
)
from .paths import instance_paths

SUPPORTED_HASHES = ("sha512", "sha1")
_HASH_LENGTHS = {"sha1": 40, "sha512": 128}
_MANIFEST_NAME = "modrinth.index.json"
_OVERRIDE_PREFIXES = ("overrides/", "client-overrides/")
_EXACT_VERSION_FORBIDDEN = frozenset(":<>=~*|^")
_LOADER_DEPENDENCIES = {
    "fabric-loader": "fabric",
    "forge": "forge",
    "neoforge": "neoforge",
}
_UNSUPPORTED_LOADER_DEPENDENCIES = ("quilt-loader", "quilt")
UrlOpener = Callable[..., Any]
ProgressReporter = Callable[[str], None]


def _require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{field} must be a non-empty string")
    return value.strip()


def _validate_exact_version(value: Any, field: str) -> str:
    version = _require_string(value, field)
    if (
        version.startswith("-")
        or any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in version
        )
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
        _archive_relative_path(info.filename, "archive entry")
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
        if not relative_name:
            # Archives commonly include the override root itself as a
            # directory entry, e.g. "client-overrides/".
            if info.is_dir() or info.filename.endswith("/"):
                continue
            raise ConfigurationError(
                f"{prefix_name.rstrip('/')} entry has an empty path"
            )
        relative = _archive_relative_path(
            relative_name, f"{prefix_name.rstrip('/')} entry"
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
    """Read and validate a Fabric, Forge, or NeoForge Modrinth pack."""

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
    if "game" in manifest and manifest["game"] != "minecraft":
        raise ConfigurationError("manifest.game must be 'minecraft'")
    name = _require_string(manifest.get("name"), "manifest.name")
    version_id = _require_string(manifest.get("versionId"), "manifest.versionId")
    dependencies = manifest.get("dependencies")
    if not isinstance(dependencies, dict):
        raise ConfigurationError("manifest.dependencies must be an object")
    minecraft_version = _validate_exact_version(
        dependencies.get("minecraft"), "dependencies.minecraft"
    )
    declared_loaders = [
        (key, loader_id)
        for key, loader_id in _LOADER_DEPENDENCIES.items()
        if key in dependencies
    ]
    unsupported = sorted(
        key for key in _UNSUPPORTED_LOADER_DEPENDENCIES if key in dependencies
    )
    if unsupported:
        raise ConfigurationError(
            f"unsupported loader dependency: {', '.join(unsupported)}"
        )
    if len(declared_loaders) != 1:
        if len(declared_loaders) > 1:
            keys = ", ".join(key for key, _ in declared_loaders)
            raise ConfigurationError(f"conflicting loader dependencies: {keys}")
        raise ConfigurationError(
            "manifest.dependencies must include exactly one of "
            "fabric-loader, forge, or neoforge"
        )
    dependency_key, loader_id = declared_loaders[0]
    loader_version = _validate_exact_version(
        dependencies[dependency_key], f"dependencies.{dependency_key}"
    )
    if loader_version in {"stable", "unstable"}:
        raise ConfigurationError(
            f"dependencies.{dependency_key} must be an exact version"
        )

    return ModpackManifest(
        name=name,
        version_id=version_id,
        minecraft_version=minecraft_version,
        loader=LoaderConfig(loader_id, loader_version),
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
    if not supported or any(
        algorithm not in SUPPORTED_HASHES for algorithm, _ in supported
    ):
        raise ConfigurationError("no supported file hash was provided")
    digests = {algorithm: hashlib.new(algorithm) for algorithm, _ in supported}
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                for digest in digests.values():
                    digest.update(chunk)
    except OSError as exc:
        raise LocalEnvironmentError(
            f"cannot read file for hash verification {path}: {exc}"
        ) from exc
    for algorithm, expected in supported:
        if digests[algorithm].hexdigest() != expected:
            raise ConfigurationError(f"hash mismatch for {path} ({algorithm})")


def _staged_destination(root: Path, relative: PurePosixPath) -> Path:
    current = root
    for part in relative.parts[:-1]:
        current /= part
        if current.is_symlink():
            raise LocalEnvironmentError(f"staging path contains a symbolic link: {current}")
        current.mkdir(exist_ok=True)
        if not current.is_dir():
            raise LocalEnvironmentError(f"staging path is not a directory: {current}")
    target = current / relative.parts[-1]
    if target.is_symlink():
        raise LocalEnvironmentError(f"staging target is a symbolic link: {target}")
    return target


def _download_file(
    item: ModpackFile,
    destination: Path,
    opener: UrlOpener,
    progress: ProgressReporter,
) -> None:
    last_error: Exception | None = None
    for url in item.downloads:
        temporary = destination.with_name(
            f".{destination.name}.download-{secrets.token_hex(8)}"
        )
        try:
            with opener(url, timeout=60) as response, temporary.open("xb") as output:
                shutil.copyfileobj(response, output, length=1024 * 1024)
            progress(f"Verifying SHA-1/SHA-512: {item.path.as_posix()}")
            verify_file_hashes(temporary, item.hashes)
            progress(f"Downloaded and verified: {json.dumps(item.path.as_posix())}")
            temporary.replace(destination)
            return
        except (ConfigurationError, OSError, urllib.error.URLError) as exc:
            last_error = exc
        finally:
            temporary.unlink(missing_ok=True)
    if isinstance(last_error, ConfigurationError):
        raise last_error
    raise LocalEnvironmentError(
        f"could not download or verify modpack file: {item.path}"
    ) from last_error


def _copy_override_tree(
    archive: zipfile.ZipFile,
    prefix: str,
    entries: tuple[ModpackArchiveEntry, ...],
    game_root: Path,
    progress: ProgressReporter,
) -> None:
    info_by_name = {info.filename: info for info in archive.infolist()}
    ordered = sorted(
        entries, key=lambda item: (not item.directory, item.path.as_posix())
    )
    for index, entry in enumerate(ordered, start=1):
        progress(
            f"Applying {prefix.rstrip('/')} entry {index}/{len(ordered)}: "
            f"{json.dumps(entry.path.as_posix())}"
        )
        target = _staged_destination(game_root, entry.path)
        if entry.directory:
            target.mkdir(parents=True, exist_ok=True)
            continue
        info = info_by_name.get(f"{prefix}{entry.path.as_posix()}")
        if info is None or info.is_dir() or _zip_entry_is_symlink(info):
            raise ConfigurationError(f"override entry is not a regular file: {entry.path}")
        temporary = target.with_name(f".{target.name}.override-{secrets.token_hex(8)}")
        try:
            with archive.open(info, "r") as source, temporary.open("xb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
            temporary.replace(target)
        except OSError as exc:
            raise LocalEnvironmentError(
                f"cannot stage override file {entry.path}: {exc}"
            ) from exc
        finally:
            temporary.unlink(missing_ok=True)


def _cleanup_staging(staging: Path) -> None:
    if not staging.exists() and not staging.is_symlink():
        return
    shutil.rmtree(staging)


def install_modpack(
    paths: RuntimePaths,
    archive_path: Path,
    instance_id: str,
    *,
    include_optional: bool = False,
    opener: UrlOpener = urllib.request.urlopen,
    progress: ProgressReporter | None = None,
) -> str:
    """Install a validated modpack into a new managed instance."""

    selected = instance_paths(paths, instance_id)
    with instance_lock(paths, selected.instance_id):
        if selected.instance_dir.exists():
            raise ConfigurationError(f"instance already exists: {selected.instance_id}")
        report = progress or (lambda message: None)
        report(f"Inspecting modpack archive: {Path(archive_path).name!r}")
        manifest = read_mrpack(archive_path, include_optional=include_optional)
        report(
            f"Validated {manifest.minecraft_version} with {manifest.loader.id} "
            f"loader {manifest.loader.version}; "
            f"{len(manifest.files)} client file(s) selected"
        )
        paths.instances_root.mkdir(parents=True, exist_ok=True)
        staging = paths.instances_root / (
            f".{selected.instance_id}.mrpack.tmp-{secrets.token_hex(8)}"
        )
        try:
            game_root = staging / "game"
            game_root.mkdir(parents=True)
            for index, item in enumerate(manifest.files, start=1):
                report(
                    f"Downloading client file {index}/{len(manifest.files)}: "
                    f"{json.dumps(item.path.as_posix())}"
                )
                destination = _staged_destination(game_root, item.path)
                if destination.exists():
                    raise ConfigurationError(
                        f"duplicate staged target path: {item.path}"
                    )
                _download_file(item, destination, opener, report)
            report(f"Applying {len(manifest.overrides)} overrides/ entry(ies)")
            with zipfile.ZipFile(archive_path, "r") as archive:
                _copy_override_tree(
                    archive, "overrides/", manifest.overrides, game_root, report
                )
                report(
                    f"Applying {len(manifest.client_overrides)} client-overrides/ entry(ies)"
                )
                _copy_override_tree(
                    archive,
                    "client-overrides/",
                    manifest.client_overrides,
                    game_root,
                    report,
                )
            report(f"Writing {manifest.loader.id} instance metadata")
            write_instance_config(
                staging / "instance.toml",
                InstanceConfig(
                    minecraft_version=manifest.minecraft_version,
                    name=manifest.name,
                    loader=manifest.loader,
                ),
            )
            report("Finalizing staged instance")
            try:
                staging.rename(selected.instance_dir)
            except FileExistsError as exc:
                raise ConfigurationError(
                    f"instance already exists: {selected.instance_id}"
                ) from exc
        except Exception as exc:
            try:
                _cleanup_staging(staging)
            except OSError as cleanup_error:
                raise LocalEnvironmentError(
                    f"modpack installation failed and staging was retained at "
                    f"{staging}: {cleanup_error}"
                ) from exc
            raise
        report(f"Modpack installation complete: {selected.instance_id}")
    return selected.instance_id
