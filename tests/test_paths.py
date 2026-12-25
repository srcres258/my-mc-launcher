from pathlib import Path

from my_mc_launcher.models import LauncherConfig
from my_mc_launcher.paths import (
    prepare_runtime_paths,
    resolve_config_file_path,
    resolve_runtime_paths,
    restrict_credential_file,
)


def test_xdg_defaults_resolve_to_documented_layout(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    paths = resolve_runtime_paths(env, config=LauncherConfig())

    assert paths.config_file == (
        tmp_path / "home/.config/my-mc-launcher/config.toml"
    )
    assert paths.data_root == tmp_path / "home/.local/share/my-mc-launcher"
    assert paths.portablemc_main_dir == paths.data_root / "portablemc"
    assert paths.instance_dir == paths.data_root / "instances/default"
    assert paths.game_dir == paths.data_root / "instances/default/game"
    assert paths.natives_dir == tmp_path / "home/.cache/my-mc-launcher/natives"
    assert paths.auth_file == (
        tmp_path / "home/.local/state/my-mc-launcher/auth/portablemc_msa.json"
    )
    assert paths.log_dir == tmp_path / "home/.local/state/my-mc-launcher/log"
    assert paths.log_file == paths.log_dir / "my-mc-launcher.log"


def test_xdg_overrides_and_main_dir_precedence(tmp_path):
    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }
    config = LauncherConfig(main_dir=tmp_path / "configured-data")
    paths = resolve_runtime_paths(
        env,
        config=config,
        main_dir_override=tmp_path / "cli-data",
    )

    assert paths.config_file == tmp_path / "config/my-mc-launcher/config.toml"
    assert paths.data_root == tmp_path / "cli-data"
    assert paths.portablemc_main_dir == tmp_path / "cli-data/portablemc"
    assert paths.game_dir == tmp_path / "cli-data/instances/default/game"
    assert paths.natives_dir == tmp_path / "cache/my-mc-launcher/natives"
    assert paths.auth_file == (
        tmp_path / "state/my-mc-launcher/auth/portablemc_msa.json"
    )


def test_config_main_dir_used_without_cli_override(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    configured = tmp_path / "from-config"
    paths = resolve_runtime_paths(
        env, config=LauncherConfig(main_dir=configured)
    )
    assert paths.data_root == configured
    assert paths.auth_file == (
        tmp_path / "home/.local/state/my-mc-launcher/auth/portablemc_msa.json"
    )


def test_explicit_config_file_path_and_relative_xdg_fallback(tmp_path):
    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": "relative-ignored",
    }
    override = tmp_path / "custom.toml"
    assert resolve_config_file_path(env, override) == override
    assert resolve_config_file_path(env, None) == (
        tmp_path / "home/.config/my-mc-launcher/config.toml"
    )


def test_prepare_runtime_paths_creates_layout_and_private_auth_dir(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    paths = resolve_runtime_paths(env, config=LauncherConfig())
    prepare_runtime_paths(paths, for_launch=True)

    assert paths.data_root.is_dir()
    assert paths.portablemc_main_dir.is_dir()
    assert paths.game_dir.is_dir()
    assert paths.natives_dir.is_dir()
    assert paths.auth_file.parent.is_dir()
    assert paths.log_dir.is_dir()
    assert paths.auth_file.parent.stat().st_mode & 0o777 == 0o700

    credential = paths.auth_file
    credential.write_text("{}", encoding="utf-8")
    credential.chmod(0o644)
    restrict_credential_file(credential)
    assert credential.stat().st_mode & 0o777 == 0o600
