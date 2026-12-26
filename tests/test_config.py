from pathlib import Path

import pytest

from my_mc_launcher.config import (
    DEFAULT_JVM_POLICY,
    load_config_file,
    resolve_launch_spec,
)
from my_mc_launcher.errors import ConfigurationError
from my_mc_launcher.models import InstanceConfig, LauncherConfig, LoaderConfig


def test_missing_default_config_returns_builtin_defaults(tmp_path):
    config = load_config_file(tmp_path / "missing.toml", explicit=False)
    assert config == LauncherConfig()


def test_missing_explicit_config_is_an_error(tmp_path):
    with pytest.raises(ConfigurationError, match="does not exist"):
        load_config_file(tmp_path / "missing.toml", explicit=True)


def test_invalid_toml_and_unknown_keys_are_errors(tmp_path):
    invalid = tmp_path / "invalid.toml"
    invalid.write_text("jvm = [", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="invalid TOML"):
        load_config_file(invalid, explicit=True)

    unknown = tmp_path / "unknown.toml"
    unknown.write_text('jvm_policy = "system"\ntypo = "x"\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="unknown configuration key"):
        load_config_file(unknown, explicit=True)


def test_valid_config_is_parsed_and_expanded(tmp_path):
    config_file = tmp_path / "config.toml"
    data_dir = tmp_path / "data"
    java = tmp_path / "bin/java"
    config_file.write_text(
        f'main_dir = "{data_dir}"\n'
        f'jvm = "{java}"\n'
        'jvm_args = ["-Xmx2G", "-XX:+UseG1GC"]\n'
        'account = "Player"\n',
        encoding="utf-8",
    )
    config = load_config_file(config_file, explicit=True)
    assert config.main_dir == data_dir
    assert config.jvm == java
    assert config.jvm_policy is None
    assert config.jvm_args == ("-Xmx2G", "-XX:+UseG1GC")
    assert config.account == "Player"


@pytest.mark.parametrize(
    "contents",
    [
        'jvm_policy = "not-a-policy"\n',
        'jvm = "/bin/java"\njvm_policy = "system"\n',
        'jvm_args = "not-a-list"\n',
        'jvm_args = [""]\n',
        'account = ""\n',
        'main_dir = ""\n',
    ],
)
def test_invalid_config_values_are_rejected(tmp_path, contents):
    config_file = tmp_path / "config.toml"
    config_file.write_text(contents, encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_config_file(config_file, explicit=True)


def test_launch_spec_uses_cli_over_config_and_appends_jvm_args():
    config = LauncherConfig(
        jvm=Path("/config/java"),
        jvm_args=("-Xmx2G",),
        account="ConfigAccount",
    )
    spec = resolve_launch_spec(
        version="1.21.1",
        account=None,
        jvm=None,
        jvm_policy="mojang",
        jvm_args=["-Xss1M"],
        dry_run=True,
        config=config,
    )
    assert spec.version == "1.21.1"
    assert spec.account == "ConfigAccount"
    assert spec.jvm is None
    assert spec.jvm_policy == "mojang"
    assert spec.jvm_args == ("-Xmx2G", "-Xss1M")
    assert spec.dry_run is True


def test_cli_jvm_clears_configured_policy_and_account_override():
    config = LauncherConfig(jvm_policy="mojang", account="ConfigAccount")
    spec = resolve_launch_spec(
        version="1.21.1",
        account="CliAccount",
        jvm=Path("/cli/java"),
        jvm_policy=None,
        jvm_args=None,
        dry_run=False,
        config=config,
    )
    assert spec.account == "CliAccount"
    assert spec.jvm == Path("/cli/java")
    assert spec.jvm_policy is None
    assert spec.jvm_args == ()


def test_instance_config_overrides_global_and_cli_jvm_args_append():
    config = LauncherConfig(
        account="GlobalAccount",
        jvm=Path("/global/java"),
        jvm_args=("-Xmx1G",),
    )
    instance = InstanceConfig(
        minecraft_version="1.21.1",
        account="InstanceAccount",
        jvm_policy="system",
        jvm_args=(),
    )
    spec = resolve_launch_spec(
        version="1.21.1",
        account=None,
        jvm=None,
        jvm_policy=None,
        jvm_args=["-Xss1M"],
        dry_run=False,
        config=config,
        instance=instance,
    )
    assert spec.account == "InstanceAccount"
    assert spec.jvm is None
    assert spec.jvm_policy == "system"
    assert spec.jvm_args == ("-Xss1M",)


def test_instance_loader_metadata_is_carried_into_launch_spec():
    instance = InstanceConfig(
        minecraft_version="1.21.1",
        loader=LoaderConfig("fabric", "0.16.9"),
    )
    spec = resolve_launch_spec(
        version=instance.minecraft_version,
        account=None,
        jvm=None,
        jvm_policy=None,
        jvm_args=None,
        dry_run=True,
        config=LauncherConfig(),
        instance=instance,
    )
    assert spec.loader == LoaderConfig("fabric", "0.16.9")


def test_launch_spec_defaults_to_supported_jvm_policy():
    spec = resolve_launch_spec(
        version="1.21.1",
        account=None,
        jvm=None,
        jvm_policy=None,
        jvm_args=None,
        dry_run=False,
        config=LauncherConfig(),
    )
    assert spec.jvm is None
    assert spec.jvm_policy == DEFAULT_JVM_POLICY


@pytest.mark.parametrize("version", ["", "  ", "-1.21", "fabric:1.21.1"])
def test_invalid_versions_are_rejected(version):
    with pytest.raises(ConfigurationError):
        resolve_launch_spec(
            version=version,
            account=None,
            jvm=None,
            jvm_policy=None,
            jvm_args=None,
            dry_run=False,
            config=LauncherConfig(),
        )


def test_mutually_exclusive_jvm_options_are_rejected():
    with pytest.raises(ConfigurationError, match="mutually exclusive"):
        resolve_launch_spec(
            version="1.21.1",
            account=None,
            jvm=Path("/bin/java"),
            jvm_policy="system",
            jvm_args=None,
            dry_run=False,
            config=LauncherConfig(),
        )
