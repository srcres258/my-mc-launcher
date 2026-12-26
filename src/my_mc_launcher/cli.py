"""Command-line interface and composition root."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .config import (
    JVM_POLICIES,
    load_config_file,
    resolve_launch_spec,
)
from .errors import ConfigurationError, LauncherError
from .instances import (
    configure_instance,
    create_instance,
    delete_instance,
    diagnose_instances,
    inspect_instance,
    instance_lock,
    list_instance_infos,
    load_instance_config,
    UNSET,
)
from .log import configure_logging
from .modpacks import install_modpack
from .models import (
    InstanceDiagnostic,
    LauncherConfig,
    LaunchSpec,
    LoaderConfig,
    RuntimePaths,
)
from .paths import (
    instance_paths,
    prepare_runtime_paths,
    resolve_config_file_path,
    resolve_runtime_paths,
    restrict_credential_file,
)
from .portablemc import PortableMCAdapter


def _add_runtime_options(
    parser: argparse.ArgumentParser, *, suppress_default: bool = False
) -> None:
    default = argparse.SUPPRESS if suppress_default else None
    parser.add_argument(
        "--main-dir",
        metavar="PATH",
        type=Path,
        default=default,
        help="override the launcher data root for this invocation",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        type=Path,
        default=default,
        help="use PATH as the global TOML configuration file",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="my-mc-launcher",
        description=(
            "Lightweight CLI-first Minecraft Java Edition launcher "
            "orchestrating PortableMC"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    _add_runtime_options(parser)

    subparsers = parser.add_subparsers(dest="command", required=True)

    account_parser = subparsers.add_parser(
        "account", help="manage Microsoft authentication accounts"
    )
    account_sub = account_parser.add_subparsers(
        dest="account_command", required=True
    )
    login_parser = account_sub.add_parser(
        "login", help="log in through PortableMC's interactive browser flow"
    )
    _add_runtime_options(login_parser, suppress_default=True)
    list_parser = account_sub.add_parser(
        "list", help="list cached PortableMC accounts"
    )
    _add_runtime_options(list_parser, suppress_default=True)

    version_parser = subparsers.add_parser(
        "version", help="inspect installed Minecraft versions"
    )
    version_sub = version_parser.add_subparsers(
        dest="version_command", required=True
    )
    version_list_parser = version_sub.add_parser(
        "list", help="list versions installed in the configured PortableMC directory"
    )
    _add_runtime_options(version_list_parser, suppress_default=True)

    instance_parser = subparsers.add_parser(
        "instance", help="manage launcher instances"
    )
    instance_sub = instance_parser.add_subparsers(
        dest="instance_command", required=True
    )
    instance_list_parser = instance_sub.add_parser(
        "list", help="list instances under the launcher data root"
    )
    _add_runtime_options(instance_list_parser, suppress_default=True)

    instance_show_parser = instance_sub.add_parser(
        "show", help="inspect one instance without changing it"
    )
    _add_runtime_options(instance_show_parser, suppress_default=True)
    instance_show_parser.add_argument("instance_id", metavar="ID")

    instance_doctor_parser = instance_sub.add_parser(
        "doctor", help="diagnose instances and leftover staging entries"
    )
    _add_runtime_options(instance_doctor_parser, suppress_default=True)

    instance_delete_parser = instance_sub.add_parser(
        "delete", help="delete a managed instance and its game data"
    )
    _add_runtime_options(instance_delete_parser, suppress_default=True)
    instance_delete_parser.add_argument("instance_id", metavar="ID")
    instance_delete_parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm permanent deletion of the selected instance",
    )

    instance_create_parser = instance_sub.add_parser(
        "create",
        help="create vanilla or modded instance metadata without downloading game files",
    )
    _add_runtime_options(instance_create_parser, suppress_default=True)
    instance_create_parser.add_argument("instance_id", nargs="?", metavar="ID")
    instance_create_parser.add_argument(
        "--minecraft-version", required=True, metavar="VERSION"
    )
    instance_create_parser.add_argument(
        "--loader",
        choices=("fabric", "forge", "neoforge"),
        help="create a modded instance using this loader",
    )
    instance_create_parser.add_argument(
        "--loader-version",
        metavar="VERSION",
        help="exact loader version; Forge/NeoForge also accept stable or unstable",
    )
    instance_create_parser.add_argument("--name", metavar="NAME")
    instance_create_parser.add_argument("--account", metavar="NAME_OR_UUID")
    create_jvm = instance_create_parser.add_mutually_exclusive_group()
    create_jvm.add_argument("--jvm", metavar="PATH", type=Path)
    create_jvm.add_argument("--jvm-policy", choices=sorted(JVM_POLICIES))
    instance_create_parser.add_argument(
        "--jvm-arg", action="append", metavar="ARG"
    )

    instance_configure_parser = instance_sub.add_parser(
        "configure", help="modify an instance's persistent metadata"
    )
    _add_runtime_options(instance_configure_parser, suppress_default=True)
    instance_configure_parser.add_argument("instance_id", metavar="ID")
    instance_configure_parser.add_argument("--minecraft-version", metavar="VERSION")
    instance_configure_parser.add_argument("--name", metavar="NAME")
    instance_configure_parser.add_argument("--account", metavar="NAME_OR_UUID")
    configure_jvm = instance_configure_parser.add_mutually_exclusive_group()
    configure_jvm.add_argument("--jvm", metavar="PATH", type=Path)
    configure_jvm.add_argument("--jvm-policy", choices=sorted(JVM_POLICIES))
    instance_configure_parser.add_argument(
        "--jvm-arg", action="append", metavar="ARG"
    )
    instance_configure_parser.add_argument(
        "--clear-jvm-args",
        action="store_true",
        help="persist an empty JVM-argument list instead of inheriting global arguments",
    )
    instance_configure_parser.add_argument(
        "--unset",
        action="append",
        choices=("account", "jvm", "jvm_policy", "jvm_args"),
        help="clear an optional instance field; repeatable",
    )

    instance_launch_parser = instance_sub.add_parser(
        "launch", help="install if needed and launch an instance"
    )
    _add_runtime_options(instance_launch_parser, suppress_default=True)
    instance_launch_parser.add_argument("instance_id", metavar="ID")
    instance_launch_parser.add_argument("--account", metavar="NAME_OR_UUID")
    launch_jvm = instance_launch_parser.add_mutually_exclusive_group()
    launch_jvm.add_argument("--jvm", metavar="PATH", type=Path)
    launch_jvm.add_argument("--jvm-policy", choices=sorted(JVM_POLICIES))
    instance_launch_parser.add_argument(
        "--jvm-arg", action="append", metavar="ARG"
    )
    instance_launch_parser.add_argument(
        "--dry", action="store_true", help="ensure the version is installed but do not launch"
    )

    modpack_parser = subparsers.add_parser(
        "modpack", help="install supported modpacks"
    )
    modpack_sub = modpack_parser.add_subparsers(
        dest="modpack_command", required=True
    )
    modpack_install_parser = modpack_sub.add_parser(
        "install",
        help="install a Fabric/Forge/NeoForge Modrinth .mrpack into a new instance",
    )
    _add_runtime_options(modpack_install_parser, suppress_default=True)
    modpack_install_parser.add_argument("path", metavar="PATH", type=Path)
    modpack_install_parser.add_argument(
        "--instance", required=True, metavar="ID", dest="instance_id"
    )
    modpack_install_parser.add_argument(
        "--include-optional",
        action="store_true",
        help="include files marked env.client=optional",
    )

    run_parser = subparsers.add_parser(
        "run", help="install if needed and launch a vanilla Minecraft version"
    )
    _add_runtime_options(run_parser, suppress_default=True)
    run_parser.add_argument(
        "version",
        metavar="VERSION",
        help="vanilla Minecraft version id",
    )
    run_parser.add_argument(
        "--account",
        metavar="NAME_OR_UUID",
        help="authenticate with the matching cached account",
    )
    run_parser.add_argument(
        "--jvm",
        metavar="PATH",
        type=Path,
        help="explicit Java executable; mutually exclusive with --jvm-policy",
    )
    run_parser.add_argument(
        "--jvm-policy",
        choices=sorted(JVM_POLICIES),
        help="PortableMC Java runtime selection policy",
    )
    run_parser.add_argument(
        "--jvm-arg",
        action="append",
        metavar="ARG",
        help=(
            "additional JVM argument; repeatable and appended after configured "
            "jvm_args (use --jvm-arg=-Xmx2G for dash-prefixed values)"
        ),
    )
    run_parser.add_argument(
        "--dry",
        action="store_true",
        help="ensure the version is installed but do not launch the game",
    )
    return parser


def _command_label(args: argparse.Namespace) -> str:
    if args.command == "account":
        return f"account {args.account_command}"
    if args.command == "version":
        return f"version {args.version_command}"
    if args.command == "instance":
        return f"instance {args.instance_command}"
    if args.command == "modpack":
        return f"modpack {args.modpack_command}"
    return args.command


def _execute(args: argparse.Namespace) -> int:
    environ = os.environ
    config_file = resolve_config_file_path(environ, args.config)
    config = load_config_file(config_file, explicit=args.config is not None)
    paths = resolve_runtime_paths(
        environ,
        config=config,
        main_dir_override=args.main_dir,
        config_file_override=args.config,
    )
    prepare_runtime_paths(paths, for_launch=args.command == "run")
    logger = configure_logging(paths.log_file)
    adapter = PortableMCAdapter()

    label = _command_label(args)
    logger.info("starting command=%s", label)

    if args.command == "account":
        return _handle_account(args, paths, adapter, logger)
    if args.command == "version":
        return _handle_version(args, paths, adapter, logger)
    if args.command == "instance":
        return _handle_instance(args, paths, config, adapter, logger)
    if args.command == "modpack":
        return _handle_modpack(args, paths, logger)
    if args.command == "run":
        return _handle_run(args, paths, config, adapter, logger)
    raise LauncherError(f"unknown command: {args.command}")


def _handle_account(
    args: argparse.Namespace,
    paths: RuntimePaths,
    adapter: PortableMCAdapter,
    logger: logging.Logger,
) -> int:
    if args.account_command == "login":
        return_code = adapter.account_login(paths)
        if return_code == 0:
            try:
                restrict_credential_file(paths.auth_file)
            except OSError as exc:
                print(
                    f"warning: could not restrict permissions on "
                    f"{paths.auth_file}: {exc}",
                    file=sys.stderr,
                )
        logger.info("account login exit=%s", return_code)
        return return_code

    if args.account_command == "list":
        accounts = adapter.account_list(paths)
        logger.info("account list returned=%d", len(accounts))
        if not accounts:
            print("No authenticated accounts.")
        else:
            for account in accounts:
                print(f"{account.username}\t{account.uuid}")
        return 0

    raise LauncherError(f"unknown account command: {args.account_command}")


def _handle_version(
    args: argparse.Namespace,
    paths: RuntimePaths,
    adapter: PortableMCAdapter,
    logger: logging.Logger,
) -> int:
    if args.version_command != "list":
        raise LauncherError(f"unknown version command: {args.version_command}")

    versions = adapter.local_versions(paths)
    logger.info("version list returned=%d", len(versions))
    print(f"Data root: {paths.data_root}")
    print(f"PortableMC main dir: {paths.portablemc_main_dir}")
    if not versions:
        print("No installed Minecraft versions.")
    else:
        print("Installed versions:")
        for version in versions:
            print(f"{version.name}\t{version.last_modified}")
    return 0


def _handle_instance(
    args: argparse.Namespace,
    paths: RuntimePaths,
    config: LauncherConfig,
    adapter: PortableMCAdapter,
    logger: logging.Logger,
) -> int:
    if args.instance_command == "show":
        diagnostic = inspect_instance(paths, args.instance_id)
        _print_instance_diagnostic(diagnostic)
        return 0

    if args.instance_command == "doctor":
        report = diagnose_instances(paths)
        print(f"Data root: {paths.data_root}")
        print(f"Instances root: {paths.instances_root}")
        print("Instances:")
        for diagnostic in report.instances:
            status = (
                "bootstrap (not initialized)"
                if diagnostic.status == "bootstrap"
                else diagnostic.status
            )
            print(
                f"{diagnostic.instance_id}\t{status}\t"
                f"metadata={diagnostic.metadata_status}\t"
                f"game={diagnostic.game_status}\t"
                f"lock={diagnostic.lock_status}\t{diagnostic.path}"
            )
            for issue in diagnostic.issues:
                print(f"  issue: {issue}")
        if report.orphans:
            print("Staging/orphan entries:")
            for orphan in report.orphans:
                print(f"{orphan.kind}\t{orphan.path}")
        else:
            print("No staging/orphan entries.")
        return 0

    if args.instance_command == "list":
        instances = list_instance_infos(paths)
        logger.info("instance list returned=%d", len(instances))
        print(f"Data root: {paths.data_root}")
        print("Instances:")
        for instance in instances:
            details = []
            if instance.name is not None:
                details.append(instance.name)
            if instance.minecraft_version is not None:
                details.append(instance.minecraft_version)
            status = (
                "bootstrap (not initialized)"
                if instance.status == "bootstrap"
                else instance.status
            )
            suffix = "\t" + "\t".join(details) if details else ""
            print(f"{instance.instance_id}{suffix}\t{status}\t{instance.path}")
        return 0

    if args.instance_command == "delete":
        delete_instance(paths, args.instance_id, confirmed=args.yes)
        logger.info("instance deleted id=%s", args.instance_id)
        print(f"Deleted instance: {args.instance_id}")
        return 0

    if args.instance_command == "create":
        if (args.loader is None) != (args.loader_version is None):
            raise ConfigurationError(
                "--loader and --loader-version must be provided together"
            )
        loader = (
            LoaderConfig(args.loader, args.loader_version)
            if args.loader is not None
            else None
        )
        jvm_args = tuple(args.jvm_arg or ())
        if any(not value for value in jvm_args):
            raise ConfigurationError("JVM arguments must not be empty")
        created_id = create_instance(
            paths,
            args.instance_id,
            minecraft_version=args.minecraft_version,
            name=args.name,
            account=args.account,
            jvm=args.jvm,
            jvm_policy=args.jvm_policy,
            jvm_args=jvm_args if args.jvm_arg is not None else None,
            loader=loader,
        )
        logger.info("instance created id=%s", created_id)
        print(f"Created instance: {created_id}")
        return 0

    if args.instance_command == "configure":
        if args.clear_jvm_args and args.jvm_arg is not None:
            raise ConfigurationError("--clear-jvm-args and --jvm-arg are mutually exclusive")
        jvm_args = (
            ()
            if args.clear_jvm_args
            else tuple(args.jvm_arg or ()) if args.jvm_arg is not None else None
        )
        if jvm_args is not None and any(not value for value in jvm_args):
            raise ConfigurationError("JVM arguments must not be empty")
        updated = configure_instance(
            paths,
            args.instance_id,
            minecraft_version=args.minecraft_version if args.minecraft_version is not None else UNSET,
            name=args.name if args.name is not None else UNSET,
            account=args.account if args.account is not None else UNSET,
            jvm=args.jvm if args.jvm is not None else UNSET,
            jvm_policy=args.jvm_policy if args.jvm_policy is not None else UNSET,
            jvm_args=jvm_args if args.clear_jvm_args or args.jvm_arg is not None else UNSET,
            unset=set(args.unset or ()),
        )
        logger.info("instance configured id=%s", args.instance_id)
        print(f"Configured instance: {args.instance_id}")
        return 0

    if args.instance_command == "launch":
        selected = instance_paths(paths, args.instance_id)
        with instance_lock(paths, selected.instance_id):
            instance_config = load_instance_config(selected.metadata_file)
            assert instance_config is not None
            prepare_runtime_paths(paths, for_launch=True, instance=selected)
            spec = resolve_launch_spec(
                version=instance_config.minecraft_version,
                account=args.account,
                jvm=args.jvm,
                jvm_policy=args.jvm_policy,
                jvm_args=args.jvm_arg,
                dry_run=args.dry,
                config=config,
                instance=instance_config,
            )
            loader_label = (
                f" with {spec.loader.id} {spec.loader.version}"
                if spec.loader is not None
                else ""
            )
            _report_progress(
                logger,
                f"Ensuring Minecraft {spec.version}{loader_label} is installed "
                f"for instance {selected.instance_id}; PortableMC verbose output follows.",
            )
            return_code = adapter.launch(paths, spec, selected)
        logger.info("instance launch id=%s exit=%s", selected.instance_id, return_code)
        return return_code

    raise LauncherError(f"unknown instance command: {args.instance_command}")


def _print_instance_diagnostic(diagnostic: InstanceDiagnostic) -> None:
    status = (
        "bootstrap (not initialized)"
        if diagnostic.status == "bootstrap"
        else diagnostic.status
    )
    print(f"Instance: {diagnostic.instance_id}")
    print(f"Status: {status}")
    print(f"Path: {diagnostic.path}")
    print(f"Metadata: {diagnostic.metadata_status}")
    print(f"Game directory: {diagnostic.game_status}")
    print(f"Lock file: {diagnostic.lock_status}")
    if diagnostic.name is not None:
        print(f"Name: {diagnostic.name}")
    if diagnostic.minecraft_version is not None:
        print(f"Minecraft version: {diagnostic.minecraft_version}")
    for issue in diagnostic.issues:
        print(f"Issue: {issue}")


def _report_progress(logger: logging.Logger, message: str) -> None:
    """Write a concise progress message to both the terminal and file log."""

    logger.info("progress: %s", message)
    print(f"[progress] {message}", file=sys.stderr, flush=True)


def _handle_modpack(
    args: argparse.Namespace,
    paths: RuntimePaths,
    logger: logging.Logger,
) -> int:
    if args.modpack_command != "install":
        raise LauncherError(f"unknown modpack command: {args.modpack_command}")
    instance_id = install_modpack(
        paths,
        args.path,
        args.instance_id,
        include_optional=args.include_optional,
        progress=lambda message: _report_progress(logger, message),
    )
    logger.info("modpack installed instance=%s path=%s", instance_id, args.path)
    print(f"Installed modpack instance: {instance_id}")
    return 0


def _handle_run(
    args: argparse.Namespace,
    paths: RuntimePaths,
    config: LauncherConfig,
    adapter: PortableMCAdapter,
    logger: logging.Logger,
) -> int:
    spec: LaunchSpec = resolve_launch_spec(
        version=args.version,
        account=args.account,
        jvm=args.jvm,
        jvm_policy=args.jvm_policy,
        jvm_args=args.jvm_arg,
        dry_run=args.dry,
        config=config,
    )
    default_instance = instance_paths(paths, "default")
    with instance_lock(paths, default_instance.instance_id):
        _report_progress(
            logger,
            f"Ensuring vanilla Minecraft {spec.version} is installed for "
            "the default instance; PortableMC verbose output follows.",
        )
        return_code = adapter.launch(paths, spec)
    logger.info("run exit=%s", return_code)
    return return_code


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _execute(args)
    except LauncherError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130
