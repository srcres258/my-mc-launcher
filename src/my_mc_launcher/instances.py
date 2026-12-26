"""Launcher-owned instance metadata and lifecycle operations."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import shutil
import tomllib
from pathlib import Path
from typing import Any

from .config import JVM_POLICIES
from .errors import ConfigurationError, LocalEnvironmentError
from .models import (
    InstanceConfig,
    InstanceDiagnostic,
    InstanceDoctorReport,
    InstanceInfo,
    InstanceOrphan,
    LoaderConfig,
    RuntimePaths,
)
from .paths import DEFAULT_INSTANCE_ID, instance_paths, validate_instance_id

INSTANCE_SCHEMA_VERSION = 2
_SUPPORTED_SCHEMA_VERSIONS = frozenset({1, 2})
_ALLOWED_KEYS = frozenset(
    {
        "schema_version",
        "name",
        "minecraft_version",
        "account",
        "jvm",
        "jvm_policy",
        "jvm_args",
        "loader",
    }
)
_LOADER_KEYS = frozenset({"id", "version"})
UNSET = object()
_UNSET = UNSET


class InstanceLock:
    """Non-blocking per-instance process lock backed by ``flock``."""

    def __init__(self, paths: RuntimePaths, instance_id: str) -> None:
        self.paths = paths
        self.instance_id = validate_instance_id(instance_id)
        self.path = paths.lock_dir / f"{self.instance_id}.lock"
        self._stream = None

    def __enter__(self) -> "InstanceLock":
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.path.parent.is_symlink() or self.path.is_symlink():
                raise LocalEnvironmentError(
                    f"instance lock path is a symbolic link: {self.path}"
                )
            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(self.path, flags, 0o600)
            self._stream = os.fdopen(descriptor, "a+")
            os.chmod(self.path, 0o600)
            try:
                fcntl.flock(self._stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                self._stream.close()
                self._stream = None
                raise LocalEnvironmentError(
                    f"instance is busy: {self.instance_id}"
                ) from exc
        except LocalEnvironmentError:
            raise
        except OSError as exc:
            if self._stream is not None:
                self._stream.close()
                self._stream = None
            raise LocalEnvironmentError(
                f"cannot acquire lock for instance {self.instance_id}: {exc}"
            ) from exc
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if self._stream is not None:
            try:
                fcntl.flock(self._stream.fileno(), fcntl.LOCK_UN)
            finally:
                self._stream.close()
                self._stream = None


def instance_lock(paths: RuntimePaths, instance_id: str) -> InstanceLock:
    """Return the per-instance lock context manager."""

    return InstanceLock(paths, instance_id)


def _validate_minecraft_version(value: str) -> str:
    version = value.strip()
    if not version or version.startswith("-") or ":" in version:
        raise ConfigurationError(f"invalid Minecraft version: {value!r}")
    return version


def _validate_loader_version(loader_id: str, value: str) -> str:
    version = value.strip()
    if (
        not version
        or version.startswith("-")
        or ":" in version
        or any(character.isspace() or ord(character) < 32 for character in version)
    ):
        raise ConfigurationError(f"invalid {loader_id} loader version: {value!r}")
    if version in {"stable", "unstable"} and loader_id not in {
        "forge",
        "neoforge",
    }:
        raise ConfigurationError(f"invalid {loader_id} loader version: {value!r}")
    return version


def _validated_loader(loader: LoaderConfig) -> LoaderConfig:
    if not isinstance(loader.id, str) or loader.id not in {
        "fabric",
        "forge",
        "neoforge",
    }:
        raise ConfigurationError(f"unsupported loader: {loader.id!r}")
    if not isinstance(loader.version, str):
        raise ConfigurationError("loader version must be a string")
    return LoaderConfig(
        id=loader.id,
        version=_validate_loader_version(loader.id, loader.version),
    )


def _parse_loader(
    data: dict[str, Any], schema_version: int, source: Path
) -> LoaderConfig | None:
    raw_loader = data.get("loader")
    if raw_loader is None:
        return None
    if schema_version < 2:
        raise ConfigurationError(
            f"loader metadata requires schema_version 2 in {source}"
        )
    if not isinstance(raw_loader, dict):
        raise ConfigurationError(f"loader must be a table in {source}")
    unknown = sorted(set(raw_loader) - _LOADER_KEYS)
    if unknown:
        raise ConfigurationError(
            f"unknown loader key(s) in {source}: {', '.join(unknown)}"
        )
    loader_id = raw_loader.get("id")
    if not isinstance(loader_id, str) or loader_id not in {
        "fabric",
        "forge",
        "neoforge",
    }:
        raise ConfigurationError(
            f"unsupported loader in {source}: {loader_id!r}; "
            "expected 'fabric', 'forge', or 'neoforge'"
        )
    loader_version = raw_loader.get("version")
    if not isinstance(loader_version, str):
        raise ConfigurationError(f"loader.version must be a string in {source}")
    return _validated_loader(LoaderConfig(loader_id, loader_version))


def _optional_string(data: dict[str, Any], key: str, source: Path) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{key} must be a non-empty string in {source}")
    return value


def load_instance_config(path: Path, *, explicit: bool = True) -> InstanceConfig | None:
    """Load and validate one instance metadata file."""

    path = Path(path)
    if not path.exists():
        if explicit:
            raise ConfigurationError(f"instance metadata does not exist: {path}")
        return None
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except OSError as exc:
        raise ConfigurationError(f"cannot read instance metadata {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"invalid TOML in {path}: {exc}") from exc

    unknown = sorted(set(data) - _ALLOWED_KEYS)
    if unknown:
        raise ConfigurationError(
            f"unknown instance configuration key(s) in {path}: {', '.join(unknown)}"
        )
    schema_version = data.get("schema_version")
    if schema_version not in _SUPPORTED_SCHEMA_VERSIONS:
        raise ConfigurationError(
            f"unsupported instance schema_version in {path}: {schema_version!r}"
        )
    loader = _parse_loader(data, schema_version, path)
    raw_version = data.get("minecraft_version")
    if not isinstance(raw_version, str):
        raise ConfigurationError(f"minecraft_version must be a string in {path}")
    version = _validate_minecraft_version(raw_version)
    name = _optional_string(data, "name", path)
    account = _optional_string(data, "account", path)
    jvm_value = _optional_string(data, "jvm", path)
    jvm_policy = _optional_string(data, "jvm_policy", path)
    if jvm_policy is not None and jvm_policy not in JVM_POLICIES:
        choices = ", ".join(sorted(JVM_POLICIES))
        raise ConfigurationError(
            f"invalid jvm_policy in {path}: {jvm_policy!r}; expected one of {choices}"
        )
    if jvm_value is not None and jvm_policy is not None:
        raise ConfigurationError(f"jvm and jvm_policy are mutually exclusive in {path}")
    jvm_args_value = data.get("jvm_args")
    if jvm_args_value is None:
        jvm_args = None
    elif (
        not isinstance(jvm_args_value, list)
        or any(not isinstance(item, str) or not item for item in jvm_args_value)
    ):
        raise ConfigurationError(
            f"jvm_args must be a list of non-empty strings in {path}"
        )
    else:
        jvm_args = tuple(jvm_args_value)

    return InstanceConfig(
        minecraft_version=version,
        name=name,
        account=account,
        jvm=Path(jvm_value).expanduser() if jvm_value is not None else None,
        jvm_policy=jvm_policy,
        jvm_args=jvm_args,
        loader=loader,
    )


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _serialize_instance_config(config: InstanceConfig) -> str:
    schema_version = 2 if config.loader is not None else 1
    lines = [f"schema_version = {schema_version}"]
    if config.name is not None:
        lines.append(f"name = {_toml_string(config.name)}")
    lines.append(f"minecraft_version = {_toml_string(config.minecraft_version)}")
    if config.account is not None:
        lines.append(f"account = {_toml_string(config.account)}")
    if config.jvm is not None:
        lines.append(f"jvm = {_toml_string(str(config.jvm))}")
    elif config.jvm_policy is not None:
        lines.append(f"jvm_policy = {_toml_string(config.jvm_policy)}")
    if config.jvm_args is not None:
        values = ", ".join(_toml_string(arg) for arg in config.jvm_args)
        lines.append(f"jvm_args = [{values}]")
    if config.loader is not None:
        lines.extend(
            [
                "",
                "[loader]",
                f"id = {_toml_string(config.loader.id)}",
                f"version = {_toml_string(config.loader.version)}",
            ]
        )
    return "\n".join(lines) + "\n"


def write_instance_config(path: Path, config: InstanceConfig) -> None:
    """Atomically replace an instance metadata file."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{secrets.token_hex(8)}")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(_serialize_instance_config(config))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise LocalEnvironmentError(f"cannot write instance metadata {path}: {exc}") from exc


def _generated_id(paths: RuntimePaths) -> str:
    for _ in range(100):
        candidate = f"instance_{secrets.token_hex(4)}"
        if not (paths.instances_root / candidate).exists():
            return candidate
    raise LocalEnvironmentError("could not generate a unique instance ID")


def create_instance(
    paths: RuntimePaths,
    instance_id: str | None,
    *,
    minecraft_version: str,
    name: str | None = None,
    account: str | None = None,
    jvm: Path | None = None,
    jvm_policy: str | None = None,
    jvm_args: tuple[str, ...] | None = None,
    loader: LoaderConfig | None = None,
) -> str:
    """Create instance metadata and an empty game directory without downloads."""

    selected_id = (
        _generated_id(paths)
        if instance_id is None
        else validate_instance_id(instance_id)
    )
    with instance_lock(paths, selected_id):
        return _create_instance_unlocked(
            paths,
            selected_id,
            minecraft_version=minecraft_version,
            name=name,
            account=account,
            jvm=jvm,
            jvm_policy=jvm_policy,
            jvm_args=jvm_args,
            loader=loader,
        )


def _create_instance_unlocked(
    paths: RuntimePaths,
    selected_id: str,
    *,
    minecraft_version: str,
    name: str | None,
    account: str | None,
    jvm: Path | None,
    jvm_policy: str | None,
    jvm_args: tuple[str, ...] | None,
    loader: LoaderConfig | None,
) -> str:
    if selected_id == DEFAULT_INSTANCE_ID:
        raise ConfigurationError("the reserved default instance cannot be created")
    selected = instance_paths(paths, selected_id)
    if selected.instance_dir.exists():
        raise ConfigurationError(f"instance already exists: {selected_id}")
    if jvm is not None and jvm_policy is not None:
        raise ConfigurationError("jvm and jvm_policy are mutually exclusive")
    if jvm_policy is not None and jvm_policy not in JVM_POLICIES:
        raise ConfigurationError(f"invalid JVM policy: {jvm_policy!r}")
    if jvm_args is not None and any(not arg for arg in jvm_args):
        raise ConfigurationError("JVM arguments must not be empty")
    if account is not None and not account.strip():
        raise ConfigurationError("account selector must not be empty")
    if loader is not None:
        loader = _validated_loader(loader)
    config = InstanceConfig(
        minecraft_version=_validate_minecraft_version(minecraft_version),
        name=name or selected_id,
        account=account,
        jvm=jvm,
        jvm_policy=jvm_policy,
        jvm_args=jvm_args,
        loader=loader,
    )
    paths.instances_root.mkdir(parents=True, exist_ok=True)
    staging = paths.instances_root / f".{selected_id}.tmp-{secrets.token_hex(8)}"
    try:
        staging.mkdir()
        (staging / "game").mkdir()
        write_instance_config(staging / "instance.toml", config)
        os.rename(staging, selected.instance_dir)
    except FileExistsError as exc:
        raise ConfigurationError(f"instance already exists: {selected_id}") from exc
    except OSError as exc:
        raise LocalEnvironmentError(f"cannot create instance {selected_id}: {exc}") from exc
    finally:
        if staging.exists():
            try:
                for child in staging.iterdir():
                    if child.is_dir():
                        child.rmdir()
                    else:
                        child.unlink()
                staging.rmdir()
            except OSError:
                pass
    return selected_id


def delete_instance(paths: RuntimePaths, instance_id: str, *, confirmed: bool) -> None:
    """Delete one managed instance after an explicit confirmation flag."""

    if not confirmed:
        return _delete_instance_unlocked(paths, instance_id, confirmed=False)
    selected_id = validate_instance_id(instance_id)
    with instance_lock(paths, selected_id):
        return _delete_instance_unlocked(paths, selected_id, confirmed=True)


def _delete_instance_unlocked(
    paths: RuntimePaths, instance_id: str, *, confirmed: bool
) -> None:
    """Delete one managed instance without acquiring its lock.

    The directory is first renamed to a private tombstone under the same
    instances root. This makes the user-visible ID disappear atomically and
    leaves a recoverable diagnostic path if recursive cleanup fails.
    """

    if not confirmed:
        raise ConfigurationError(
            "refusing to delete an instance without explicit --yes confirmation"
        )
    selected_id = validate_instance_id(instance_id)
    if selected_id == DEFAULT_INSTANCE_ID:
        raise ConfigurationError("the reserved default instance cannot be deleted")
    selected = instance_paths(paths, selected_id)
    if not selected.instance_dir.exists():
        raise ConfigurationError(f"instance does not exist: {selected_id}")
    if not selected.instance_dir.is_dir():
        raise LocalEnvironmentError(
            f"instance path is not a directory: {selected.instance_dir}"
        )
    metadata = selected.metadata_file
    if metadata.is_symlink() or not metadata.is_file():
        raise ConfigurationError(
            f"instance is not a managed instance with a regular instance.toml: {selected_id}"
        )

    tombstone = paths.instances_root / (
        f".deleting-{selected_id}-{secrets.token_hex(8)}"
    )
    try:
        os.rename(selected.instance_dir, tombstone)
    except OSError as exc:
        raise LocalEnvironmentError(
            f"cannot stage instance for deletion {selected_id}: {exc}"
        ) from exc
    try:
        shutil.rmtree(tombstone)
    except OSError as exc:
        raise LocalEnvironmentError(
            f"instance was staged but could not be fully deleted; "
            f"remove or recover {tombstone}: {exc}"
        ) from exc


def save_instance_config(paths: RuntimePaths, instance_id: str, config: InstanceConfig) -> None:
    """Persist metadata for an existing or explicitly configured instance."""

    selected = instance_paths(paths, instance_id)
    if not selected.instance_dir.exists():
        raise ConfigurationError(f"instance does not exist: {selected.instance_id}")
    if not selected.instance_dir.is_dir():
        raise LocalEnvironmentError(f"instance path is not a directory: {selected.instance_dir}")
    if config.jvm is not None and config.jvm_policy is not None:
        raise ConfigurationError("jvm and jvm_policy are mutually exclusive")
    if config.jvm_policy is not None and config.jvm_policy not in JVM_POLICIES:
        raise ConfigurationError(f"invalid JVM policy: {config.jvm_policy!r}")
    if config.jvm_args is not None and any(not arg for arg in config.jvm_args):
        raise ConfigurationError("JVM arguments must not be empty")
    write_instance_config(selected.metadata_file, config)


def configure_instance(
    paths: RuntimePaths,
    instance_id: str,
    *,
    minecraft_version: str | None | object = _UNSET,
    name: str | None | object = _UNSET,
    account: str | None | object = _UNSET,
    jvm: Path | None | object = _UNSET,
    jvm_policy: str | None | object = _UNSET,
    jvm_args: tuple[str, ...] | None | object = _UNSET,
    unset: set[str] | None = None,
) -> InstanceConfig:
    """Apply metadata-only configuration updates atomically."""

    selected_id = validate_instance_id(instance_id)
    with instance_lock(paths, selected_id):
        return _configure_instance_unlocked(
            paths,
            selected_id,
            minecraft_version=minecraft_version,
            name=name,
            account=account,
            jvm=jvm,
            jvm_policy=jvm_policy,
            jvm_args=jvm_args,
            unset=unset,
        )


def _configure_instance_unlocked(
    paths: RuntimePaths,
    instance_id: str,
    *,
    minecraft_version: str | None | object = _UNSET,
    name: str | None | object = _UNSET,
    account: str | None | object = _UNSET,
    jvm: Path | None | object = _UNSET,
    jvm_policy: str | None | object = _UNSET,
    jvm_args: tuple[str, ...] | None | object = _UNSET,
    unset: set[str] | None = None,
) -> InstanceConfig:
    """Apply metadata-only configuration updates without acquiring a lock."""

    selected = instance_paths(paths, instance_id)
    current = load_instance_config(selected.metadata_file, explicit=False)
    unset = unset or set()
    if current is None:
        if minecraft_version is _UNSET:
            raise ConfigurationError(
                f"instance {selected.instance_id} has no metadata; --minecraft-version is required"
            )
        current = InstanceConfig(minecraft_version=_validate_minecraft_version(str(minecraft_version)), name=selected.instance_id)
    values = {
        "minecraft_version": current.minecraft_version,
        "name": current.name,
        "account": current.account,
        "jvm": current.jvm,
        "jvm_policy": current.jvm_policy,
        "jvm_args": current.jvm_args,
        "loader": current.loader,
    }
    for key, value in (
        ("minecraft_version", minecraft_version),
        ("name", name),
        ("account", account),
        ("jvm", jvm),
        ("jvm_policy", jvm_policy),
        ("jvm_args", jvm_args),
    ):
        if value is not _UNSET:
            values[key] = value
    for key in unset:
        if key not in {"account", "jvm", "jvm_policy", "jvm_args"}:
            raise ConfigurationError(f"cannot unset instance field: {key}")
        values[key] = None
    if "jvm" in unset and jvm_policy is not _UNSET:
        values["jvm_policy"] = jvm_policy
    if "jvm_policy" in unset and jvm is not _UNSET:
        values["jvm"] = jvm
    if jvm is not _UNSET:
        values["jvm_policy"] = None
    if jvm_policy is not _UNSET:
        values["jvm"] = None
    if values["account"] is not None and not str(values["account"]).strip():
        raise ConfigurationError("account selector must not be empty")
    updated = InstanceConfig(
        minecraft_version=_validate_minecraft_version(str(values["minecraft_version"])),
        name=values["name"],
        account=values["account"],
        jvm=values["jvm"],
        jvm_policy=values["jvm_policy"],
        jvm_args=values["jvm_args"],
        loader=values["loader"],
    )
    if not selected.instance_dir.exists():
        selected.instance_dir.mkdir(parents=True)
    selected.game_dir.mkdir(parents=True, exist_ok=True)
    save_instance_config(paths, selected.instance_id, updated)
    return updated


def _lock_file_status(paths: RuntimePaths, instance_id: str) -> str:
    lock_path = paths.lock_dir / f"{instance_id}.lock"
    if lock_path.is_symlink():
        return "symlink"
    return "present" if lock_path.exists() else "absent"


def _inspect_instance(paths: RuntimePaths, instance_id: str) -> InstanceDiagnostic:
    target = paths.instances_root / instance_id
    issues: list[str] = []
    lock_status = _lock_file_status(paths, instance_id)
    if lock_status == "symlink":
        issues.append("lock file is a symbolic link")

    if target.is_symlink():
        return InstanceDiagnostic(
            instance_id=instance_id,
            path=target,
            status="symlink",
            metadata_status="not checked",
            game_status="not checked",
            lock_status=lock_status,
            issues=("instance path is a symbolic link", *issues),
        )
    if not target.exists():
        return InstanceDiagnostic(
            instance_id=instance_id,
            path=target,
            status="bootstrap" if instance_id == DEFAULT_INSTANCE_ID else "missing",
            metadata_status="missing",
            game_status="missing",
            lock_status=lock_status,
            issues=tuple(issues),
        )
    if not target.is_dir():
        return InstanceDiagnostic(
            instance_id=instance_id,
            path=target,
            status="invalid",
            metadata_status="not checked",
            game_status="not checked",
            lock_status=lock_status,
            issues=("instance path is not a directory", *issues),
        )

    metadata = target / "instance.toml"
    config = None
    if metadata.is_symlink():
        metadata_status = "symlink"
        issues.append("instance.toml is a symbolic link")
    elif not metadata.is_file():
        metadata_status = "missing"
    else:
        try:
            config = load_instance_config(metadata)
        except ConfigurationError as exc:
            metadata_status = "invalid"
            issues.append(str(exc))
        else:
            metadata_status = "valid"

    game = target / "game"
    if game.is_symlink():
        game_status = "symlink"
        issues.append("game directory is a symbolic link")
    elif game.is_dir():
        game_status = "present"
    elif game.exists():
        game_status = "invalid"
        issues.append("game path is not a directory")
    else:
        game_status = "missing"
        issues.append("game directory is missing")

    if metadata_status == "valid":
        status = "configured"
    elif metadata_status == "invalid":
        status = "invalid"
    elif instance_id == DEFAULT_INSTANCE_ID:
        status = "bootstrap"
    else:
        status = "uninitialized"

    return InstanceDiagnostic(
        instance_id=instance_id,
        path=target,
        status=status,
        metadata_status=metadata_status,
        game_status=game_status,
        lock_status=lock_status,
        name=config.name if config is not None else None,
        minecraft_version=(config.minecraft_version if config is not None else None),
        issues=tuple(issues),
    )


def inspect_instance(paths: RuntimePaths, instance_id: str) -> InstanceDiagnostic:
    """Inspect one validated instance ID without changing any files."""

    return _inspect_instance(paths, validate_instance_id(instance_id))


def diagnose_instances(paths: RuntimePaths) -> InstanceDoctorReport:
    """Inspect instances and report root-level staging/orphan entries."""

    root = paths.instances_root
    diagnostics: dict[str, InstanceDiagnostic] = {}
    orphans: list[InstanceOrphan] = []
    if root.exists() and not root.is_dir():
        raise LocalEnvironmentError(f"instances path is not a directory: {root}")
    if root.is_dir():
        try:
            entries = sorted(root.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            raise LocalEnvironmentError(f"cannot read instances directory {root}: {exc}") from exc
        for entry in entries:
            try:
                validate_instance_id(entry.name)
            except ConfigurationError:
                if entry.name.startswith(".deleting-"):
                    kind = "tombstone"
                elif entry.name.startswith(".") and ".tmp-" in entry.name:
                    kind = "staging"
                else:
                    kind = "orphan"
                orphans.append(InstanceOrphan(entry, kind))
            else:
                diagnostics[entry.name] = _inspect_instance(paths, entry.name)
    diagnostics.setdefault(DEFAULT_INSTANCE_ID, _inspect_instance(paths, DEFAULT_INSTANCE_ID))
    return InstanceDoctorReport(
        instances=tuple(diagnostics[key] for key in sorted(diagnostics)),
        orphans=tuple(sorted(orphans, key=lambda item: item.path.name)),
    )


def list_instance_infos(paths: RuntimePaths) -> list[InstanceInfo]:
    """Discover instances and classify metadata without failing the whole list."""

    root = paths.instances_root
    discovered: dict[str, InstanceInfo] = {}
    if root.is_dir():
        try:
            entries = sorted((entry for entry in root.iterdir() if entry.is_dir()), key=lambda item: item.name)
        except OSError as exc:
            raise LocalEnvironmentError(f"cannot read instances directory {root}: {exc}") from exc
        for entry in entries:
            metadata = entry / "instance.toml"
            if not metadata.exists():
                status = "bootstrap" if entry.name == DEFAULT_INSTANCE_ID else "uninitialized"
                discovered[entry.name] = InstanceInfo(entry.name, entry, True, status=status)
                continue
            try:
                config = load_instance_config(metadata)
            except ConfigurationError:
                discovered[entry.name] = InstanceInfo(entry.name, entry, True, status="invalid")
            else:
                discovered[entry.name] = InstanceInfo(
                    entry.name,
                    entry,
                    True,
                    status="configured",
                    name=config.name,
                    minecraft_version=config.minecraft_version,
                )
    default_path = root / DEFAULT_INSTANCE_ID
    discovered.setdefault(
        DEFAULT_INSTANCE_ID,
        InstanceInfo(DEFAULT_INSTANCE_ID, default_path, default_path.is_dir(), status="bootstrap"),
    )
    return [discovered[key] for key in sorted(discovered)]
