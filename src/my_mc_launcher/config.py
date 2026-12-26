"""TOML configuration loading and launch policy resolution."""

import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .errors import ConfigurationError
from .models import InstanceConfig, LauncherConfig, LaunchSpec

JVM_POLICIES = frozenset(
    {"system", "mojang", "system-then-mojang", "mojang-then-system"}
)
DEFAULT_JVM_POLICY = "system-then-mojang"
_ALLOWED_KEYS = frozenset({"main_dir", "jvm", "jvm_policy", "jvm_args", "account"})


def load_config_file(path: Path, *, explicit: bool) -> LauncherConfig:
    """Load the selected global config file.

    A missing default file is equivalent to built-in defaults.  A missing
    explicitly selected file is a configuration error.
    """

    path = Path(path).expanduser()
    if not path.exists():
        if explicit:
            raise ConfigurationError(f"configuration file does not exist: {path}")
        return LauncherConfig()

    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except OSError as exc:
        raise ConfigurationError(f"cannot read configuration file {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"invalid TOML in {path}: {exc}") from exc

    return _parse_config(data, path)


def _parse_config(data: Mapping[str, Any], source: Path) -> LauncherConfig:
    unknown = sorted(set(data) - _ALLOWED_KEYS)
    if unknown:
        raise ConfigurationError(
            f"unknown configuration key(s) in {source}: {', '.join(unknown)}"
        )

    main_dir = _optional_path(data, "main_dir", source)
    jvm = _optional_path(data, "jvm", source)
    jvm_policy = _optional_string(data, "jvm_policy", source)
    if jvm_policy is not None and jvm_policy not in JVM_POLICIES:
        choices = ", ".join(sorted(JVM_POLICIES))
        raise ConfigurationError(
            f"invalid jvm_policy in {source}: {jvm_policy!r}; expected one of {choices}"
        )
    if jvm is not None and jvm_policy is not None:
        raise ConfigurationError(
            f"jvm and jvm_policy are mutually exclusive in {source}"
        )

    jvm_args = _string_list(data, "jvm_args", source)
    account = _optional_string(data, "account", source)
    return LauncherConfig(
        main_dir=main_dir,
        jvm=jvm,
        jvm_policy=jvm_policy,
        jvm_args=jvm_args,
        account=account,
    )


def _optional_string(
    data: Mapping[str, Any], key: str, source: Path
) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{key} must be a non-empty string in {source}")
    return value


def _optional_path(data: Mapping[str, Any], key: str, source: Path) -> Path | None:
    value = _optional_string(data, key, source)
    return Path(value).expanduser() if value is not None else None


def _string_list(
    data: Mapping[str, Any], key: str, source: Path
) -> tuple[str, ...]:
    value = data.get(key)
    if value is None:
        return ()
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item for item in value
    ):
        raise ConfigurationError(f"{key} must be a list of non-empty strings in {source}")
    return tuple(value)


def resolve_launch_spec(
    *,
    version: str,
    account: str | None,
    jvm: Path | None,
    jvm_policy: str | None,
    jvm_args: Sequence[str] | None,
    dry_run: bool,
    config: LauncherConfig,
    instance: InstanceConfig | None = None,
) -> LaunchSpec:
    """Apply command-line, instance, global, and built-in precedence."""

    version = version.strip()
    if not version:
        raise ConfigurationError("VERSION must not be empty")
    if version.startswith("-"):
        raise ConfigurationError(f"invalid Minecraft version: {version!r}")
    if ":" in version:
        raise ConfigurationError(
            "mod-loader syntax must come from typed instance metadata"
        )
    if jvm is not None and jvm_policy is not None:
        raise ConfigurationError("--jvm and --jvm-policy are mutually exclusive")
    if jvm_policy is not None and jvm_policy not in JVM_POLICIES:
        raise ConfigurationError(f"invalid JVM policy: {jvm_policy!r}")
    if config.jvm is not None and config.jvm_policy is not None:
        raise ConfigurationError("configured jvm and jvm_policy are mutually exclusive")
    if instance is not None and instance.jvm is not None and instance.jvm_policy is not None:
        raise ConfigurationError("instance jvm and jvm_policy are mutually exclusive")
    if instance is not None and instance.jvm_policy is not None and instance.jvm_policy not in JVM_POLICIES:
        raise ConfigurationError(f"invalid instance JVM policy: {instance.jvm_policy!r}")
    if account is not None and not account.strip():
        raise ConfigurationError("account selector must not be empty")

    if account is not None:
        effective_account = account
    elif instance is not None and instance.account is not None:
        effective_account = instance.account
    else:
        effective_account = config.account

    if jvm is not None:
        effective_jvm, effective_jvm_policy = jvm, None
    elif jvm_policy is not None:
        effective_jvm, effective_jvm_policy = None, jvm_policy
    elif instance is not None and instance.jvm is not None:
        effective_jvm, effective_jvm_policy = instance.jvm, None
    elif instance is not None and instance.jvm_policy is not None:
        effective_jvm, effective_jvm_policy = None, instance.jvm_policy
    elif config.jvm is not None:
        effective_jvm, effective_jvm_policy = config.jvm, None
    else:
        effective_jvm = None
        effective_jvm_policy = config.jvm_policy or DEFAULT_JVM_POLICY

    configured_jvm_args = (
        instance.jvm_args
        if instance is not None and instance.jvm_args is not None
        else config.jvm_args
    )
    cli_jvm_args = tuple(jvm_args or ())
    if any(not arg for arg in cli_jvm_args):
        raise ConfigurationError("JVM arguments must not be empty")

    return LaunchSpec(
        version=version,
        account=effective_account,
        jvm=effective_jvm,
        jvm_policy=effective_jvm_policy,
        jvm_args=tuple(configured_jvm_args) + cli_jvm_args,
        dry_run=dry_run,
        loader=instance.loader if instance is not None else None,
    )
