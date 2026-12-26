from pathlib import Path

import pytest

import my_mc_launcher.cli as cli
from my_mc_launcher.models import Account, InstalledVersion, LaunchSpec


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return tmp_path


@pytest.fixture
def stub_adapter(monkeypatch):
    class StubAdapter:
        def __init__(self):
            self.calls = []
            self.login_result = 0
            self.accounts = []
            self.versions = []
            self.launch_result = 0
            self.auth_file_to_create = None

        def account_login(self, paths):
            self.calls.append(("account_login", paths))
            if self.auth_file_to_create is not None:
                self.auth_file_to_create.write_text("{}", encoding="utf-8")
                self.auth_file_to_create.chmod(0o644)
            return self.login_result

        def account_list(self, paths):
            self.calls.append(("account_list", paths))
            return self.accounts

        def local_versions(self, paths):
            self.calls.append(("local_versions", paths))
            return self.versions

        def launch(self, paths, spec, instance=None):
            self.calls.append(("launch", paths, spec, instance))
            return self.launch_result

    instance = StubAdapter()
    monkeypatch.setattr(cli, "PortableMCAdapter", lambda: instance)
    return instance


def test_help_and_version_do_not_require_backend(
    isolated_env, stub_adapter, capsys
):
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--help"])
    assert exc_info.value.code == 0
    assert "account" in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--version"])
    assert exc_info.value.code == 0
    assert "my-mc-launcher 0.1.0" in capsys.readouterr().out
    assert stub_adapter.calls == []


def test_version_list_displays_versions_and_resolved_paths(
    isolated_env, stub_adapter, capsys
):
    stub_adapter.versions = [
        InstalledVersion("1.21.1", "2026-12-26T09:54:56+08:00")
    ]
    assert cli.main(["version", "list"]) == 0
    out = capsys.readouterr().out
    assert "Data root:" in out
    assert "PortableMC main dir:" in out
    assert "Installed versions:" in out
    assert "1.21.1\t2026-12-26T09:54:56+08:00" in out
    assert stub_adapter.calls[0][0] == "local_versions"


def test_version_list_displays_empty_state(
    isolated_env, stub_adapter, capsys
):
    assert cli.main(["version", "list"]) == 0
    assert "No installed Minecraft versions." in capsys.readouterr().out


def test_instance_list_includes_reserved_default_and_existing_instances(
    isolated_env, stub_adapter, capsys
):
    instances_root = isolated_env / "data/my-mc-launcher/instances"
    (instances_root / "survival").mkdir(parents=True)
    assert cli.main(["instance", "list"]) == 0
    out = capsys.readouterr().out
    assert "Instances:" in out
    assert "default\t" in out
    assert "bootstrap (not initialized)" in out
    assert "survival\t" in out
    assert stub_adapter.calls == []


def test_account_list_prints_non_secret_identity_and_writes_log(
    isolated_env, stub_adapter, capsys
):
    stub_adapter.accounts = [Account("Player", "uuid-1")]
    assert cli.main(["account", "list"]) == 0
    assert capsys.readouterr().out == "Player\tuuid-1\n"
    assert stub_adapter.calls[0][0] == "account_list"
    paths = stub_adapter.calls[0][1]
    assert paths.game_dir == (
        isolated_env / "data/my-mc-launcher/instances/default/game"
    )
    assert paths.log_file.exists()
    assert "starting command=account list" in paths.log_file.read_text(
        encoding="utf-8"
    )


def test_account_list_empty_message(isolated_env, stub_adapter, capsys):
    assert cli.main(["account", "list"]) == 0
    assert capsys.readouterr().out == "No authenticated accounts.\n"


def test_account_login_returns_backend_status_and_tightens_permissions(
    isolated_env, stub_adapter, capsys
):
    stub_adapter.login_result = 4
    assert cli.main(["account", "login"]) == 4
    assert capsys.readouterr().err == ""

    stub_adapter.login_result = 0
    paths = stub_adapter.calls[0][1]
    stub_adapter.auth_file_to_create = paths.auth_file
    assert cli.main(["account", "login"]) == 0
    assert paths.auth_file.stat().st_mode & 0o777 == 0o600


def test_run_resolves_config_and_cli_overrides(isolated_env, stub_adapter):
    config_file = isolated_env / "config/custom.toml"
    config_file.parent.mkdir(parents=True)
    config_file.write_text(
        'account = "ConfigAccount"\n'
        'jvm = "/configured/java"\n'
        'jvm_args = ["-Xmx2G"]\n',
        encoding="utf-8",
    )
    assert (
        cli.main(
            [
                "--config",
                str(config_file),
                "run",
                "1.21.1",
                "--dry",
                "--jvm-arg=-Xss1M",
            ]
        )
        == 0
    )
    call = stub_adapter.calls[0]
    assert call[0] == "launch"
    paths, spec = call[1], call[2]
    assert isinstance(spec, LaunchSpec)
    assert spec.version == "1.21.1"
    assert spec.account == "ConfigAccount"
    assert spec.jvm == Path("/configured/java")
    assert spec.jvm_policy is None
    assert spec.jvm_args == ("-Xmx2G", "-Xss1M")
    assert spec.dry_run is True
    assert paths.config_file == config_file

    log_text = paths.log_file.read_text(encoding="utf-8")
    assert "ConfigAccount" not in log_text
    assert "-Xmx2G" not in log_text


def test_modpack_install_dispatches_path_and_options(
    isolated_env, stub_adapter, monkeypatch, capsys
):
    calls = []

    def fake_install(paths, path, instance_id, *, include_optional, progress):
        calls.append((paths, path, instance_id, include_optional, progress))
        return instance_id

    monkeypatch.setattr(cli, "install_modpack", fake_install)
    assert cli.main(
        [
            "modpack",
            "install",
            "packs/test.mrpack",
            "--instance",
            "fabric_pack",
            "--include-optional",
        ]
    ) == 0
    assert calls[0][1] == Path("packs/test.mrpack")
    assert calls[0][2:4] == ("fabric_pack", True)
    calls[0][4]("Testing progress output")
    captured = capsys.readouterr()
    assert "Installed modpack instance: fabric_pack" in captured.out
    assert "[progress] Testing progress output" in captured.err
    assert stub_adapter.calls == []


def test_instance_show_and_doctor_report_instance_health_and_leftovers(
    isolated_env, stub_adapter, capsys
):
    assert cli.main(
        ["instance", "create", "survival", "--minecraft-version", "1.21.1"]
    ) == 0
    capsys.readouterr()
    instances_root = isolated_env / "data/my-mc-launcher/instances"
    (instances_root / ".survival.tmp-test").mkdir()
    (instances_root / ".deleting-old-test").mkdir()
    (instances_root / "unexpected-name").mkdir()

    assert cli.main(["instance", "show", "survival"]) == 0
    show_output = capsys.readouterr().out
    assert "Instance: survival" in show_output
    assert "Status: configured" in show_output
    assert "Metadata: valid" in show_output
    assert "Game directory: present" in show_output

    assert cli.main(["instance", "doctor"]) == 0
    doctor_output = capsys.readouterr().out
    assert "Instances root:" in doctor_output
    assert "survival\tconfigured\tmetadata=valid\tgame=present" in doctor_output
    assert "tombstone" in doctor_output
    assert "staging" in doctor_output
    assert "orphan" in doctor_output


def test_instance_delete_requires_confirmation_and_removes_instance(
    isolated_env, stub_adapter, capsys
):
    assert cli.main(
        ["instance", "create", "survival", "--minecraft-version", "1.21.1"]
    ) == 0
    assert cli.main(["instance", "delete", "survival"]) == 2
    assert "--yes" in capsys.readouterr().err
    assert cli.main(["instance", "delete", "survival", "--yes"]) == 0
    assert not (
        isolated_env / "data/my-mc-launcher/instances/survival"
    ).exists()
    assert "Deleted instance: survival" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("loader", "loader_version"),
    [("fabric", "0.16.9"), ("forge", "stable"), ("neoforge", "21.1.137")],
)
def test_instance_create_accepts_loader_and_launches_with_metadata(
    isolated_env, stub_adapter, capsys, loader, loader_version
):
    assert cli.main(
        [
            "instance",
            "create",
            "manual_modded",
            "--minecraft-version",
            "1.21.1",
            "--loader",
            loader,
            "--loader-version",
            loader_version,
        ]
    ) == 0
    metadata = isolated_env / "data/my-mc-launcher/instances/manual_modded/instance.toml"
    assert 'id = "' + loader + '"' in metadata.read_text()
    assert 'version = "' + loader_version + '"' in metadata.read_text()
    assert cli.main(["instance", "launch", "manual_modded", "--dry"]) == 0
    spec = stub_adapter.calls[-1][2]
    assert spec.loader is not None
    assert (spec.loader.id, spec.loader.version) == (loader, loader_version)
    capsys.readouterr()


def test_instance_create_requires_loader_and_version_together(
    isolated_env, stub_adapter, capsys
):
    assert cli.main(
        [
            "instance",
            "create",
            "missing_version",
            "--minecraft-version",
            "1.21.1",
            "--loader",
            "forge",
        ]
    ) == 2
    assert "must be provided together" in capsys.readouterr().err
    assert stub_adapter.calls == []


def test_instance_launch_carries_fabric_loader_metadata(
    isolated_env, stub_adapter, capsys
):
    assert cli.main(
        ["instance", "create", "fabric", "--minecraft-version", "1.21.1"]
    ) == 0
    metadata = isolated_env / "data/my-mc-launcher/instances/fabric/instance.toml"
    metadata.write_text(
        "schema_version = 2\n"
        'minecraft_version = "1.21.1"\n\n'
        "[loader]\n"
        'id = "fabric"\n'
        'version = "0.16.9"\n',
        encoding="utf-8",
    )
    assert cli.main(["instance", "launch", "fabric", "--dry"]) == 0
    spec = stub_adapter.calls[-1][2]
    assert spec.loader is not None
    assert spec.loader.id == "fabric"
    assert spec.loader.version == "0.16.9"
    capsys.readouterr()


def test_instance_create_configure_and_launch_use_instance_paths(
    isolated_env, stub_adapter, capsys
):
    assert cli.main(
        ["instance", "create", "survival", "--minecraft-version", "1.21.1"]
    ) == 0
    assert (isolated_env / "data/my-mc-launcher/instances/survival/game").is_dir()

    assert cli.main(
        ["instance", "configure", "survival", "--jvm-arg=-Xmx2G"]
    ) == 0
    assert cli.main(
        ["instance", "configure", "survival", "--clear-jvm-args"]
    ) == 0
    assert cli.main(["instance", "launch", "survival", "--dry"]) == 0
    assert "PortableMC verbose output follows" in capsys.readouterr().err
    call = stub_adapter.calls[-1]
    assert call[0] == "launch"
    assert call[1].game_dir == (
        isolated_env / "data/my-mc-launcher/instances/default/game"
    )
    assert call[3].game_dir == (
        isolated_env / "data/my-mc-launcher/instances/survival/game"
    )
    assert call[2].version == "1.21.1"
    assert call[2].jvm_args == ()
    capsys.readouterr()


def test_run_remains_default_compatibility_entry_point(
    isolated_env, stub_adapter, capsys
):
    assert cli.main(["run", "1.21.1", "--dry"]) == 0
    assert "Ensuring vanilla Minecraft 1.21.1" in capsys.readouterr().err
    call = stub_adapter.calls[-1]
    assert call[0] == "launch"
    assert len(call) == 4
    assert call[3] is None
    assert call[1].game_dir == (
        isolated_env / "data/my-mc-launcher/instances/default/game"
    )


def test_global_option_is_also_accepted_after_leaf_command(
    isolated_env, stub_adapter
):
    custom_data = isolated_env / "other-data"
    assert cli.main(["account", "list", "--main-dir", str(custom_data)]) == 0
    paths = stub_adapter.calls[0][1]
    assert paths.data_root == custom_data
    assert paths.portablemc_main_dir == custom_data / "portablemc"


def test_missing_explicit_config_fails_before_backend(
    isolated_env, stub_adapter, capsys
):
    assert (
        cli.main(
            ["--config", str(isolated_env / "missing.toml"), "account", "list"]
        )
        == 2
    )
    assert "does not exist" in capsys.readouterr().err
    assert stub_adapter.calls == []
