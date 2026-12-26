"""XDG runtime path resolution and directory preparation."""

from collections.abc import Mapping
from pathlib import Path
import re

from .errors import ConfigurationError, LocalEnvironmentError
from .models import InstanceInfo, InstancePaths, LauncherConfig, RuntimePaths

APP_DIR = "my-mc-launcher"
DEFAULT_INSTANCE_ID = "default"
INSTANCE_ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")


def _home_dir(env: Mapping[str, str]) -> Path:
    home = env.get("HOME")
    return Path(home) if home else Path.home()


def _xdg_dir(env: Mapping[str, str], variable: str, default_suffix: str) -> Path:
    value = env.get(variable)
    if value:
        path = Path(value).expanduser()
        if path.is_absolute():
            return path
    return _home_dir(env) / default_suffix


def resolve_config_file_path(
    env: Mapping[str, str], override: Path | None = None
) -> Path:
    """Resolve the selected global configuration file path."""

    if override is not None:
        return Path(override).expanduser()
    return _xdg_dir(env, "XDG_CONFIG_HOME", ".config") / APP_DIR / "config.toml"


def resolve_runtime_paths(
    env: Mapping[str, str],
    *,
    config: LauncherConfig,
    main_dir_override: Path | None = None,
    config_file_override: Path | None = None,
) -> RuntimePaths:
    """Resolve all runtime paths using XDG defaults and explicit overrides."""

    config_file = resolve_config_file_path(env, config_file_override)
    if main_dir_override is not None:
        data_root = Path(main_dir_override).expanduser()
    elif config.main_dir is not None:
        data_root = Path(config.main_dir).expanduser()
    else:
        data_root = _xdg_dir(env, "XDG_DATA_HOME", ".local/share") / APP_DIR

    cache_root = _xdg_dir(env, "XDG_CACHE_HOME", ".cache") / APP_DIR
    state_root = _xdg_dir(env, "XDG_STATE_HOME", ".local/state") / APP_DIR
    instances_root = data_root / "instances"

    return RuntimePaths(
        config_file=config_file,
        data_root=data_root,
        portablemc_main_dir=data_root / "portablemc",
        instances_root=instances_root,
        cache_dir=cache_root,
        natives_dir=cache_root / "natives",
        state_dir=state_root,
        lock_dir=state_root / "locks" / "instances",
        auth_file=state_root / "auth" / "portablemc_msa.json",
        log_dir=state_root / "log",
    )


def _ensure_dir(path: Path, *, mode: int | None = None) -> None:
    try:
        if mode is None:
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.mkdir(parents=True, exist_ok=True, mode=mode)
    except OSError as exc:
        raise LocalEnvironmentError(
            f"cannot create runtime directory {path}: {exc}"
        ) from exc


def validate_instance_id(instance_id: str) -> str:
    """Validate and normalize a stable, directory-safe instance ID."""

    normalized = instance_id
    if not INSTANCE_ID_RE.fullmatch(normalized):
        raise ConfigurationError(
            "instance ID must contain only lowercase letters, digits, and underscores "
            "(maximum 64 characters)"
        )
    return normalized


def instance_paths(paths: RuntimePaths, instance_id: str) -> InstancePaths:
    """Resolve paths for an instance without permitting path traversal."""

    normalized = validate_instance_id(instance_id)
    root = paths.instances_root
    target = root / normalized
    try:
        target.resolve(strict=False).relative_to(root.resolve(strict=False))
    except ValueError as exc:
        raise ConfigurationError(f"instance path escapes the instances root: {normalized}") from exc
    if target.is_symlink():
        raise LocalEnvironmentError(f"instance path is a symbolic link: {target}")
    return InstancePaths(
        instance_id=normalized,
        instance_dir=target,
        metadata_file=target / "instance.toml",
        game_dir=target / "game",
    )


def prepare_runtime_paths(
    paths: RuntimePaths,
    *,
    for_launch: bool = False,
    instance: InstancePaths | None = None,
) -> None:
    """Create required directories and keep credential directories private."""

    _ensure_dir(paths.data_root)
    _ensure_dir(paths.portablemc_main_dir)
    auth_dir = paths.auth_file.parent
    _ensure_dir(auth_dir, mode=0o700)
    try:
        auth_dir.chmod(0o700)
    except OSError as exc:
        raise LocalEnvironmentError(
            f"cannot restrict permissions on {auth_dir}: {exc}"
        ) from exc
    _ensure_dir(paths.log_dir, mode=0o700)

    if for_launch:
        selected = instance or instance_paths(paths, DEFAULT_INSTANCE_ID)
        _ensure_dir(selected.instance_dir)
        _ensure_dir(selected.game_dir)
        _ensure_dir(paths.natives_dir)


def list_instances(paths: RuntimePaths) -> list[InstanceInfo]:
    """Discover instance directories and include the reserved MVP instance."""

    instances_root = paths.instances_root
    discovered: dict[str, InstanceInfo] = {}
    if instances_root.is_dir():
        try:
            entries = sorted(
                (entry for entry in instances_root.iterdir() if entry.is_dir()),
                key=lambda entry: entry.name,
            )
        except OSError as exc:
            raise LocalEnvironmentError(
                f"cannot read instances directory {instances_root}: {exc}"
            ) from exc
        for entry in entries:
            discovered[entry.name] = InstanceInfo(
                instance_id=entry.name,
                path=entry,
                exists=True,
            )

    default_path = instances_root / DEFAULT_INSTANCE_ID
    discovered.setdefault(
        DEFAULT_INSTANCE_ID,
        InstanceInfo(
            instance_id=DEFAULT_INSTANCE_ID,
            path=default_path,
            exists=default_path.is_dir(),
        ),
    )
    return [discovered[key] for key in sorted(discovered)]


def restrict_credential_file(path: Path) -> None:
    """Best-effort permission tightening after PortableMC writes its cache."""

    if path.exists():
        path.chmod(0o600)
