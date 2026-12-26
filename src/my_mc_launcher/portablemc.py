"""PortableMC v5 subprocess adapter."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from typing import Any

from .errors import BackendError, ConfigurationError, ProtocolError
from .models import (
    Account,
    InstalledVersion,
    InstancePaths,
    LaunchSpec,
    LoaderConfig,
    RuntimePaths,
)

Runner = Callable[..., subprocess.CompletedProcess[str]]

_VERSION_RE = re.compile(r"^portablemc\s+(\d+)\.(\d+)\.(\d+)\b")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _unescape_tsv(value: str) -> str:
    return value.replace("\\n", "\n").replace("\\t", "\t")


def parse_auth_list_machine(output: str) -> list[Account]:
    """Strictly parse PortableMC v5 machine output for ``auth list``."""

    lines = output.splitlines()
    if len(lines) < 2:
        raise ProtocolError("PortableMC auth-list output is missing its header")
    if lines[0].split("\t") != ["row", "username", "uuid"]:
        raise ProtocolError("unexpected PortableMC auth-list header")
    if lines[1] != "sep":
        raise ProtocolError("PortableMC auth-list output is missing its separator")

    accounts: list[Account] = []
    for line_number, line in enumerate(lines[2:], start=3):
        if not line:
            raise ProtocolError(
                f"unexpected empty PortableMC auth-list record at line {line_number}"
            )
        parts = line.split("\t")
        if len(parts) != 3 or parts[0] != "row":
            raise ProtocolError(
                f"unexpected PortableMC auth-list record at line {line_number}"
            )
        username = _unescape_tsv(parts[1])
        uuid_value = _unescape_tsv(parts[2])
        if not username or not uuid_value:
            raise ProtocolError(
                f"incomplete PortableMC auth-list record at line {line_number}"
            )
        accounts.append(Account(username=username, uuid=uuid_value))
    return accounts


def parse_local_versions_machine(output: str) -> list[InstalledVersion]:
    """Strictly parse PortableMC v5 machine output for local versions."""

    lines = output.splitlines()
    if len(lines) < 2:
        raise ProtocolError("PortableMC local-version output is missing its header")
    if lines[0].split("\t") != ["row", "name", "last_modified_date"]:
        raise ProtocolError("unexpected PortableMC local-version header")
    if lines[1] != "sep":
        raise ProtocolError("PortableMC local-version output is missing its separator")

    versions: list[InstalledVersion] = []
    for line_number, line in enumerate(lines[2:], start=3):
        parts = line.split("\t")
        if len(parts) != 3 or parts[0] != "row":
            raise ProtocolError(
                f"unexpected PortableMC local-version record at line {line_number}"
            )
        name = _unescape_tsv(parts[1])
        last_modified = _unescape_tsv(parts[2])
        if not name or not last_modified:
            raise ProtocolError(
                f"incomplete PortableMC local-version record at line {line_number}"
            )
        versions.append(InstalledVersion(name=name, last_modified=last_modified))
    return versions


def _extract_error_codes(stdout: str, stderr: str) -> list[str]:
    codes: list[str] = []
    for stream in (stdout, stderr):
        for line in stream.splitlines():
            if line.startswith("error_"):
                code = line.split("\t", 1)[0]
                if code not in codes:
                    codes.append(code)
    return codes


def _base_argv(executable: str, paths: RuntimePaths) -> list[str]:
    return [
        executable,
        "--main-dir",
        str(paths.portablemc_main_dir),
        "--msa-db-file",
        str(paths.auth_file),
    ]


def build_version_selector(minecraft_version: str, loader: LoaderConfig | None) -> str:
    """Build the PortableMC v5 version selector from typed frontend policy."""

    if loader is None:
        return minecraft_version
    if loader.id not in {"fabric", "forge", "neoforge"}:
        raise ConfigurationError(f"unsupported loader: {loader.id!r}")
    if (
        not loader.version
        or loader.version.startswith("-")
        or ":" in loader.version
        or any(
            character.isspace() or ord(character) < 32
            for character in loader.version
        )
    ):
        raise ConfigurationError(f"invalid {loader.id} loader version")
    if loader.id == "fabric":
        if loader.version in {"stable", "unstable"}:
            raise ConfigurationError("invalid fabric loader version")
        return f"fabric:{minecraft_version}:{loader.version}"
    if loader.version in {"stable", "unstable"}:
        return f"{loader.id}:{minecraft_version}:{loader.version}"
    return f"{loader.id}::{loader.version}"


def build_launch_argv(
    executable: str,
    paths: RuntimePaths,
    spec: LaunchSpec,
    instance: InstancePaths | None = None,
) -> list[str]:
    """Build a PortableMC v5 argument vector for vanilla or modded launch."""

    if not spec.version.strip() or spec.version.startswith("-"):
        raise ConfigurationError("invalid Minecraft version")
    if ":" in spec.version:
        raise ConfigurationError(
            "mod-loader syntax must come from typed instance metadata"
        )
    if spec.jvm is not None and spec.jvm_policy is not None:
        raise ConfigurationError("--jvm and --jvm-policy are mutually exclusive")

    selected_game_dir = instance.game_dir if instance is not None else paths.game_dir
    version_selector = build_version_selector(spec.version, spec.loader)
    argv = _base_argv(executable, paths)
    argv.extend(
        [
            "-vv",
            "start",
            version_selector,
            "--mc-dir",
            str(selected_game_dir),
            "--bin-dir",
            str(paths.natives_dir),
        ]
    )

    if spec.account:
        selector_flag = "--uuid" if _UUID_RE.fullmatch(spec.account) else "--username"
        argv.extend(["--auth", selector_flag, spec.account])
    if spec.jvm is not None:
        argv.extend(["--jvm", str(spec.jvm)])
    elif spec.jvm_policy is not None:
        argv.extend(["--jvm-policy", spec.jvm_policy])
    for jvm_arg in spec.jvm_args:
        argv.append(f"--jvm-arg={jvm_arg}")
    if spec.dry_run:
        argv.append("--dry")
    return argv


class PortableMCAdapter:
    """Thin adapter around the PortableMC CLI, injected with a subprocess runner."""

    def __init__(
        self,
        executable: str = "portablemc",
        *,
        runner: Runner = subprocess.run,
    ) -> None:
        self.executable = executable
        self._runner = runner
        self._checked_version: str | None = None

    def ensure_version(self) -> str:
        """Verify that the backend exists and belongs to the supported v5 CLI."""

        if self._checked_version is not None:
            return self._checked_version

        result = self._run_captured([self.executable, "--version"])
        if result.returncode != 0:
            raise BackendError(
                f"PortableMC version check failed (exit {result.returncode})"
            )
        output = (result.stdout or "").strip()
        match = _VERSION_RE.match(output)
        if match is None:
            raise BackendError("could not determine the PortableMC version")
        major, minor, patch = map(int, match.groups())
        version = f"{major}.{minor}.{patch}"
        if major != 5:
            raise BackendError(
                f"unsupported PortableMC version {version}; expected a v5 release"
            )
        self._checked_version = version
        return version

    def _run_captured(
        self, argv: list[str]
    ) -> subprocess.CompletedProcess[str]:
        try:
            return self._runner(
                argv, capture_output=True, text=True, check=False
            )
        except FileNotFoundError as exc:
            raise BackendError(
                f"PortableMC executable not found: {self.executable}"
            ) from exc
        except OSError as exc:
            raise BackendError(
                f"cannot execute PortableMC ({self.executable}): {exc}"
            ) from exc

    def _run_interactive(self, argv: list[str]) -> int:
        try:
            result = self._runner(argv, check=False)
        except FileNotFoundError as exc:
            raise BackendError(
                f"PortableMC executable not found: {self.executable}"
            ) from exc
        except OSError as exc:
            raise BackendError(
                f"cannot execute PortableMC ({self.executable}): {exc}"
            ) from exc
        return result.returncode

    def local_versions(self, paths: RuntimePaths) -> list[InstalledVersion]:
        """List installed versions in the configured PortableMC main directory."""

        self.ensure_version()
        argv = _base_argv(self.executable, paths) + [
            "--output",
            "machine",
            "search",
            "--kind",
            "local",
        ]
        result = self._run_captured(argv)
        output = result.stdout or ""
        if result.returncode != 0:
            codes = _extract_error_codes(output, result.stderr or "")
            if (
                "error_search_local" in codes
                and "error_io\tnot_found" in output.splitlines()
            ):
                # PortableMC reports a missing versions directory as an error;
                # for a listing command this is simply an empty installation.
                return []
            detail = f" ({', '.join(codes)})" if codes else ""
            raise BackendError(
                f"PortableMC local-version search failed "
                f"(exit {result.returncode}){detail}"
            )
        return parse_local_versions_machine(output)

    def account_login(self, paths: RuntimePaths) -> int:
        self.ensure_version()
        argv = _base_argv(self.executable, paths) + ["auth", "login"]
        return self._run_interactive(argv)

    def account_list(self, paths: RuntimePaths) -> list[Account]:
        self.ensure_version()
        argv = _base_argv(self.executable, paths) + [
            "--output",
            "machine",
            "auth",
            "list",
        ]
        result = self._run_captured(argv)
        if result.returncode != 0:
            codes = _extract_error_codes(result.stdout or "", result.stderr or "")
            detail = f" ({', '.join(codes)})" if codes else ""
            raise BackendError(
                f"PortableMC auth list failed (exit {result.returncode}){detail}"
            )
        return parse_auth_list_machine(result.stdout or "")

    def launch(
        self,
        paths: RuntimePaths,
        spec: LaunchSpec,
        instance: InstancePaths | None = None,
    ) -> int:
        self.ensure_version()
        argv = build_launch_argv(self.executable, paths, spec, instance)
        return self._run_interactive(argv)
