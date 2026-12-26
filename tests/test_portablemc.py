import subprocess
from pathlib import Path

import pytest

from my_mc_launcher.errors import BackendError, ConfigurationError, ProtocolError
from my_mc_launcher.models import (
    InstancePaths,
    InstalledVersion,
    LaunchSpec,
    LauncherConfig,
    LoaderConfig,
)
from my_mc_launcher.paths import resolve_runtime_paths
from my_mc_launcher.portablemc import (
    PortableMCAdapter,
    build_launch_argv,
    build_version_selector,
    parse_auth_list_machine,
    parse_local_versions_machine,
)

UUID = "12345678-1234-1234-1234-123456789abc"


def runtime_paths(tmp_path):
    return resolve_runtime_paths(
        {"HOME": str(tmp_path / "home")}, config=LauncherConfig()
    )


class FakeRunner:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        if not self.responses:
            raise AssertionError(f"unexpected subprocess call: {argv}")
        response = self.responses.pop(0)
        if callable(response):
            return response(argv, kwargs)
        return response

    def result(self, argv, *, returncode=0, stdout="", stderr=""):
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)


def test_parse_auth_list_machine_accepts_header_separator_and_rows():
    output = (
        "row\tusername\tuuid\n"
        "sep\n"
        "row\tPlayer\\tOne\tuuid-1\n"
        "row\tOther\tuuid-2\n"
    )
    accounts = parse_auth_list_machine(output)
    assert [(account.username, account.uuid) for account in accounts] == [
        ("Player\tOne", "uuid-1"),
        ("Other", "uuid-2"),
    ]


def test_parse_auth_list_machine_accepts_empty_table():
    accounts = parse_auth_list_machine("row\tusername\tuuid\nsep\n")
    assert accounts == []


@pytest.mark.parametrize(
    "output",
    [
        "",
        "row\tusername\nsep\n",
        "row\tusername\tuuid\n",
        "row\tusername\tuuid\nsep\nnot-a-row\n",
        "row\tusername\tuuid\nsep\nrow\tname\n",
        "row\tusername\tuuid\nsep\n\n",
        "row\tusername\tuuid\nsep\nrow\t\tuuid\n",
    ],
)
def test_parse_auth_list_machine_rejects_malformed_records(output):
    with pytest.raises(ProtocolError):
        parse_auth_list_machine(output)


def test_parse_local_versions_machine_accepts_rows():
    output = (
        "row\tname\tlast_modified_date\n"
        "sep\n"
        "row\t1.21.1\t2026-12-26T09:54:56+08:00\n"
    )
    assert parse_local_versions_machine(output) == [
        InstalledVersion("1.21.1", "2026-12-26T09:54:56+08:00")
    ]


@pytest.mark.parametrize(
    "output",
    [
        "",
        "row\tname\nsep\n",
        "row\tname\tlast_modified_date\n",
        "row\tname\tlast_modified_date\nsep\nnot-a-row\n",
        "row\tname\tlast_modified_date\nsep\nrow\t\tdate\n",
    ],
)
def test_parse_local_versions_machine_rejects_malformed_records(output):
    with pytest.raises(ProtocolError):
        parse_local_versions_machine(output)


def test_build_launch_argv_has_canonical_v5_options(tmp_path):
    paths = runtime_paths(tmp_path)
    spec = LaunchSpec(
        version="1.21.1",
        account=UUID,
        jvm=Path("/opt/java/bin/java"),
        jvm_args=("-Xmx2G", "-XX:+UseG1GC"),
        dry_run=True,
    )
    assert build_launch_argv("portablemc", paths, spec) == [
        "portablemc",
        "--main-dir",
        str(paths.portablemc_main_dir),
        "--msa-db-file",
        str(paths.auth_file),
        "-vv",
        "start",
        "1.21.1",
        "--mc-dir",
        str(paths.game_dir),
        "--bin-dir",
        str(paths.natives_dir),
        "--auth",
        "--uuid",
        UUID,
        "--jvm",
        "/opt/java/bin/java",
        "--jvm-arg=-Xmx2G",
        "--jvm-arg=-XX:+UseG1GC",
        "--dry",
    ]


def test_build_version_selector_supports_fabric_forge_and_neoforge():
    assert build_version_selector(
        "1.21.1", LoaderConfig("fabric", "0.16.9")
    ) == "fabric:1.21.1:0.16.9"
    assert build_version_selector(
        "1.21.4", LoaderConfig("forge", "1.21.4-54.0.12")
    ) == "forge::1.21.4-54.0.12"
    assert build_version_selector(
        "1.21.1", LoaderConfig("neoforge", "21.1.137")
    ) == "neoforge::21.1.137"
    assert build_version_selector(
        "1.21.1", LoaderConfig("forge", "stable")
    ) == "forge:1.21.1:stable"
    assert build_version_selector(
        "1.21.1", LoaderConfig("neoforge", "unstable")
    ) == "neoforge:1.21.1:unstable"
    assert build_version_selector("1.21.1", None) == "1.21.1"

    with pytest.raises(ConfigurationError, match="unsupported loader"):
        build_version_selector("1.21.1", LoaderConfig("quilt", "0.27.0"))
    with pytest.raises(ConfigurationError, match="invalid fabric"):
        build_version_selector("1.21.1", LoaderConfig("fabric", "stable"))
    with pytest.raises(ConfigurationError, match="invalid neoforge"):
        build_version_selector("1.21.1", LoaderConfig("neoforge", "bad:version"))


def test_build_launch_argv_uses_fabric_selector(tmp_path):
    paths = runtime_paths(tmp_path)
    spec = LaunchSpec(
        version="1.21.1",
        loader=LoaderConfig("fabric", "0.16.9"),
        dry_run=True,
    )
    argv = build_launch_argv("portablemc", paths, spec)
    assert argv[argv.index("start") + 1] == "fabric:1.21.1:0.16.9"


def test_build_launch_argv_uses_selected_instance_game_directory(tmp_path):
    paths = runtime_paths(tmp_path)
    selected = InstancePaths(
        "survival",
        paths.instances_root / "survival",
        paths.instances_root / "survival/instance.toml",
        paths.instances_root / "survival/game",
    )
    argv = build_launch_argv(
        "portablemc", paths, LaunchSpec(version="1.21.1"), selected
    )
    assert argv[argv.index("--mc-dir") + 1] == str(selected.game_dir)


def test_build_launch_argv_uses_username_and_policy(tmp_path):
    paths = runtime_paths(tmp_path)
    spec = LaunchSpec(
        version="1.21.1",
        account="PlayerName",
        jvm_policy="mojang",
    )
    argv = build_launch_argv("portablemc", paths, spec)
    assert argv[argv.index("--auth") :] == [
        "--auth",
        "--username",
        "PlayerName",
        "--jvm-policy",
        "mojang",
    ]


def test_build_launch_argv_rejects_invalid_combinations(tmp_path):
    paths = runtime_paths(tmp_path)
    with pytest.raises(ConfigurationError, match="mutually exclusive"):
        build_launch_argv(
            "portablemc",
            paths,
            LaunchSpec(
                version="1.21.1",
                jvm=Path("/bin/java"),
                jvm_policy="system",
            ),
        )
    with pytest.raises(ConfigurationError, match="mod-loader"):
        build_launch_argv(
            "portablemc", paths, LaunchSpec(version="fabric:1.21.1")
        )


def test_adapter_lists_local_versions_and_handles_missing_directory(tmp_path):
    paths = runtime_paths(tmp_path)
    table = (
        "row\tname\tlast_modified_date\n"
        "sep\n"
        "row\t1.21.1\t2026-12-26T09:54:56+08:00\n"
    )
    runner = FakeRunner(
        [
            lambda argv, kwargs: runner.result(argv, stdout="portablemc 5.0.3\n"),
            lambda argv, kwargs: runner.result(argv, stdout=table),
        ]
    )
    adapter = PortableMCAdapter(runner=runner)
    assert adapter.local_versions(paths) == [
        InstalledVersion("1.21.1", "2026-12-26T09:54:56+08:00")
    ]
    assert runner.calls[1][0] == [
        "portablemc",
        "--main-dir",
        str(paths.portablemc_main_dir),
        "--msa-db-file",
        str(paths.auth_file),
        "--output",
        "machine",
        "search",
        "--kind",
        "local",
    ]

    missing_runner = FakeRunner(
        [
            lambda argv, kwargs: missing_runner.result(
                argv, stdout="portablemc 5.0.3\n"
            ),
            lambda argv, kwargs: missing_runner.result(
                argv,
                returncode=1,
                stdout=(
                    "error_search_local\t/some/main/versions\n"
                    "error_io\tnot_found\n"
                ),
            ),
        ]
    )
    assert PortableMCAdapter(runner=missing_runner).local_versions(paths) == []

    permission_runner = FakeRunner(
        [
            lambda argv, kwargs: permission_runner.result(
                argv, stdout="portablemc 5.0.3\n"
            ),
            lambda argv, kwargs: permission_runner.result(
                argv,
                returncode=1,
                stdout=(
                    "error_search_local\t/some/main/versions\n"
                    "error_io\tpermission_denied\n"
                ),
            ),
        ]
    )
    with pytest.raises(BackendError):
        PortableMCAdapter(runner=permission_runner).local_versions(paths)


def test_adapter_checks_version_once_and_parses_account_list(tmp_path):
    paths = runtime_paths(tmp_path)
    table = "row\tusername\tuuid\nsep\nrow\tPlayer\tuuid-1\n"
    runner = FakeRunner(
        [
            lambda argv, kwargs: runner.result(
                argv, stdout="portablemc 5.0.3\n"
            ),
            lambda argv, kwargs: runner.result(argv, stdout=table),
            lambda argv, kwargs: runner.result(argv, stdout=table),
        ]
    )
    adapter = PortableMCAdapter(runner=runner)
    first = adapter.account_list(paths)
    second = adapter.account_list(paths)

    assert [(account.username, account.uuid) for account in first] == [
        ("Player", "uuid-1")
    ]
    assert second == first
    assert [call[0][0] for call in runner.calls] == [
        "portablemc",
        "portablemc",
        "portablemc",
    ]
    assert runner.calls[0][0] == ["portablemc", "--version"]
    assert runner.calls[0][1] == {
        "capture_output": True,
        "text": True,
        "check": False,
    }
    assert runner.calls[1][0] == [
        "portablemc",
        "--main-dir",
        str(paths.portablemc_main_dir),
        "--msa-db-file",
        str(paths.auth_file),
        "--output",
        "machine",
        "auth",
        "list",
    ]
    assert "shell" not in runner.calls[1][1]


def test_adapter_rejects_unsupported_portablemc_major(tmp_path):
    runner = FakeRunner(
        [
            lambda argv, kwargs: runner.result(
                argv, stdout="portablemc 6.0.0\n"
            )
        ]
    )
    adapter = PortableMCAdapter(runner=runner)
    with pytest.raises(BackendError, match="unsupported PortableMC version"):
        adapter.ensure_version()


def test_adapter_missing_executable_is_a_backend_error(tmp_path):
    def missing(argv, **kwargs):
        raise FileNotFoundError("portablemc")

    adapter = PortableMCAdapter(runner=missing)
    with pytest.raises(BackendError, match="not found"):
        adapter.ensure_version()


def test_account_list_backend_failure_reports_only_error_codes(tmp_path):
    paths = runtime_paths(tmp_path)
    runner = FakeRunner(
        [
            lambda argv, kwargs: runner.result(
                argv, stdout="portablemc 5.0.3\n"
            ),
            lambda argv, kwargs: runner.result(
                argv,
                returncode=1,
                stdout=(
                    "error_msa_database_corrupted\t"
                    "/tmp/secret-path/portablemc_msa.json\n"
                ),
            ),
        ]
    )
    adapter = PortableMCAdapter(runner=runner)
    with pytest.raises(BackendError) as exc_info:
        adapter.account_list(paths)
    message = str(exc_info.value)
    assert "error_msa_database_corrupted" in message
    assert "/tmp/secret-path" not in message


def test_account_login_is_interactive_and_returns_child_status(tmp_path):
    paths = runtime_paths(tmp_path)
    runner = FakeRunner(
        [
            lambda argv, kwargs: runner.result(
                argv, stdout="portablemc 5.0.3\n"
            ),
            lambda argv, kwargs: runner.result(argv, returncode=0),
        ]
    )
    adapter = PortableMCAdapter(runner=runner)
    assert adapter.account_login(paths) == 0
    assert runner.calls[1][0] == [
        "portablemc",
        "--main-dir",
        str(paths.portablemc_main_dir),
        "--msa-db-file",
        str(paths.auth_file),
        "auth",
        "login",
    ]
    assert runner.calls[1][1] == {"check": False}


def test_launch_is_interactive_and_returns_child_status(tmp_path):
    paths = runtime_paths(tmp_path)
    runner = FakeRunner(
        [
            lambda argv, kwargs: runner.result(
                argv, stdout="portablemc 5.0.3\n"
            ),
            lambda argv, kwargs: runner.result(argv, returncode=7),
        ]
    )
    adapter = PortableMCAdapter(runner=runner)
    spec = LaunchSpec(version="1.21.1", jvm_policy="system-then-mojang", dry_run=True)
    assert adapter.launch(paths, spec) == 7
    assert runner.calls[1][0] == build_launch_argv("portablemc", paths, spec)
    assert runner.calls[1][1] == {"check": False}
    assert "shell" not in runner.calls[1][1]
