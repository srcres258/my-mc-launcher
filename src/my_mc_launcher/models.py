"""Small, immutable data structures shared by the launcher layers."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath


@dataclass(frozen=True)
class Account:
    """Non-secret account identity exposed by PortableMC."""

    username: str
    uuid: str


@dataclass(frozen=True)
class InstalledVersion:
    """A Minecraft version discovered in PortableMC's local versions directory."""

    name: str
    last_modified: str


@dataclass(frozen=True)
class LoaderConfig:
    """Typed loader metadata persisted for one instance."""

    id: str
    version: str


@dataclass(frozen=True)
class ModpackFile:
    """One selected client file declared by a Modrinth pack."""

    path: PurePosixPath
    hashes: tuple[tuple[str, str], ...]
    downloads: tuple[str, ...]


@dataclass(frozen=True)
class ModpackArchiveEntry:
    """A safe relative entry from an archive override tree."""

    path: PurePosixPath
    directory: bool


@dataclass(frozen=True)
class ModpackManifest:
    """Validated Modrinth index data for the supported Fabric MVP."""

    name: str
    version_id: str
    minecraft_version: str
    fabric_loader_version: str
    files: tuple[ModpackFile, ...]
    overrides: tuple[ModpackArchiveEntry, ...]
    client_overrides: tuple[ModpackArchiveEntry, ...]


@dataclass(frozen=True)
class InstanceConfig:
    """Non-secret configuration persisted for one launcher instance."""

    minecraft_version: str
    name: str | None = None
    account: str | None = None
    jvm: Path | None = None
    jvm_policy: str | None = None
    # None means inherit the global list; an empty tuple explicitly clears it.
    jvm_args: tuple[str, ...] | None = None
    loader: LoaderConfig | None = None


@dataclass(frozen=True)
class InstanceInfo:
    """A launcher instance directory and its user-facing status."""

    instance_id: str
    path: Path
    exists: bool
    status: str = "present"
    name: str | None = None
    minecraft_version: str | None = None


@dataclass(frozen=True)
class InstanceDiagnostic:
    """Read-only health information for one instance path."""

    instance_id: str
    path: Path
    status: str
    metadata_status: str
    game_status: str
    lock_status: str
    name: str | None = None
    minecraft_version: str | None = None
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class InstanceOrphan:
    """A non-instance entry found directly under the instances root."""

    path: Path
    kind: str


@dataclass(frozen=True)
class InstanceDoctorReport:
    """Read-only diagnostics for instances and root-level leftovers."""

    instances: tuple[InstanceDiagnostic, ...]
    orphans: tuple[InstanceOrphan, ...]


@dataclass(frozen=True)
class LauncherConfig:
    """Non-secret settings loaded from the global TOML configuration."""

    main_dir: Path | None = None
    jvm: Path | None = None
    jvm_policy: str | None = None
    jvm_args: tuple[str, ...] = ()
    account: str | None = None


@dataclass(frozen=True)
class RuntimePaths:
    """Shared runtime locations resolved for one launcher invocation."""

    config_file: Path
    data_root: Path
    portablemc_main_dir: Path
    instances_root: Path
    cache_dir: Path
    natives_dir: Path
    state_dir: Path
    lock_dir: Path
    auth_file: Path
    log_dir: Path

    @property
    def default_instance_dir(self) -> Path:
        return self.instances_root / "default"

    # Compatibility properties for the Phase 1 bootstrap command and callers.
    @property
    def instance_dir(self) -> Path:
        return self.default_instance_dir

    @property
    def game_dir(self) -> Path:
        return self.default_instance_dir / "game"

    @property
    def log_file(self) -> Path:
        return self.log_dir / "my-mc-launcher.log"


@dataclass(frozen=True)
class InstancePaths:
    """Paths owned by one stable launcher instance ID."""

    instance_id: str
    instance_dir: Path
    metadata_file: Path
    game_dir: Path


@dataclass(frozen=True)
class LaunchSpec:
    """Policy needed to install and launch the bootstrap instance."""

    version: str
    account: str | None = None
    jvm: Path | None = None
    jvm_policy: str | None = None
    jvm_args: tuple[str, ...] = ()
    dry_run: bool = False
    loader: LoaderConfig | None = None
