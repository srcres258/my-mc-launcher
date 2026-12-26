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
from .errors import LauncherError
from .log import configure_logging
from .models import LauncherConfig, LaunchSpec, RuntimePaths
from .paths import (
    list_instances,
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
        "instance", help="inspect launcher instances"
    )
    instance_sub = instance_parser.add_subparsers(
        dest="instance_command", required=True
    )
    instance_list_parser = instance_sub.add_parser(
        "list", help="list instance directories under the launcher data root"
    )
    _add_runtime_options(instance_list_parser, suppress_default=True)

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
        return _handle_instance(args, paths, logger)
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
    logger: logging.Logger,
) -> int:
    if args.instance_command != "list":
        raise LauncherError(f"unknown instance command: {args.instance_command}")

    instances = list_instances(paths)
    logger.info("instance list returned=%d", len(instances))
    print(f"Data root: {paths.data_root}")
    print("Instances:")
    for instance in instances:
        status = "present" if instance.exists else "bootstrap (not initialized)"
        print(f"{instance.instance_id}\t{instance.path}\t{status}")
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
