import os
from pathlib import Path

import pytest

from my_mc_launcher.errors import ConfigurationError, LocalEnvironmentError
from my_mc_launcher.instances import (
    configure_instance,
    create_instance,
    delete_instance,
    diagnose_instances,
    inspect_instance,
    instance_lock,
    list_instance_infos,
    load_instance_config,
)
from my_mc_launcher.models import LauncherConfig, LoaderConfig
from my_mc_launcher.paths import instance_paths, resolve_runtime_paths, validate_instance_id


def runtime_paths(tmp_path):
    return resolve_runtime_paths(
        {"HOME": str(tmp_path / "home")}, config=LauncherConfig()
    )


def test_instance_id_accepts_only_lowercase_safe_names():
    assert validate_instance_id("survival_1") == "survival_1"
    with pytest.raises(ConfigurationError):
        validate_instance_id("Survival")
    with pytest.raises(ConfigurationError):
        validate_instance_id("survival-world")
    with pytest.raises(ConfigurationError):
        validate_instance_id("../outside")


def test_create_and_load_instance_is_atomic_layout(tmp_path):
    paths = runtime_paths(tmp_path)
    created = create_instance(
        paths,
        "survival",
        minecraft_version="1.21.1",
        name="Survival",
        jvm_args=("-Xmx2G",),
    )
    assert created == "survival"
    selected = instance_paths(paths, "survival")
    assert selected.game_dir.is_dir()
    assert load_instance_config(selected.metadata_file) is not None
    config = load_instance_config(selected.metadata_file)
    assert config is not None
    assert config.minecraft_version == "1.21.1"
    assert config.name == "Survival"
    assert config.jvm_args == ("-Xmx2G",)

    with pytest.raises(ConfigurationError, match="already exists"):
        create_instance(paths, "survival", minecraft_version="1.20.1")


def test_create_instance_rejects_invalid_loader_metadata(tmp_path):
    paths = runtime_paths(tmp_path)
    for instance_id, loader in (
        ("bad_fabric_selector", LoaderConfig("fabric", "stable")),
        ("bad_loader_id", LoaderConfig("quilt", "1.0")),
    ):
        with pytest.raises(ConfigurationError):
            create_instance(
                paths,
                instance_id,
                minecraft_version="1.21.1",
                loader=loader,
            )
        assert not (paths.instances_root / instance_id).exists()


def test_create_instance_persists_typed_loader_metadata_without_installing(tmp_path):
    paths = runtime_paths(tmp_path)
    create_instance(
        paths,
        "neo_manual",
        minecraft_version="1.21.1",
        loader=LoaderConfig("neoforge", "21.1.137"),
    )
    selected = instance_paths(paths, "neo_manual")
    config = load_instance_config(selected.metadata_file)

    assert selected.game_dir.is_dir()
    assert config is not None
    assert config.loader == LoaderConfig("neoforge", "21.1.137")
    assert "schema_version = 2" in selected.metadata_file.read_text()
    assert list(selected.game_dir.iterdir()) == []


def test_delete_requires_confirmation_and_removes_managed_tree(tmp_path):
    paths = runtime_paths(tmp_path)
    create_instance(paths, "survival", minecraft_version="1.21.1")
    selected = instance_paths(paths, "survival")
    (selected.game_dir / "saves").mkdir()
    (selected.game_dir / "saves/world.txt").write_text("synthetic", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="--yes"):
        delete_instance(paths, "survival", confirmed=False)
    assert selected.instance_dir.exists()

    delete_instance(paths, "survival", confirmed=True)
    assert not selected.instance_dir.exists()
    assert list(paths.instances_root.glob(".deleting-survival-*")) == []


@pytest.mark.parametrize("instance_id", ["default", "missing"])
def test_delete_rejects_reserved_or_missing_instances(tmp_path, instance_id):
    paths = runtime_paths(tmp_path)
    if instance_id == "default":
        configure_instance(paths, "default", minecraft_version="1.21.1")
        match = "reserved"
    else:
        match = "does not exist"
    with pytest.raises(ConfigurationError, match=match):
        delete_instance(paths, instance_id, confirmed=True)


def test_delete_rejects_unmanaged_directory(tmp_path):
    paths = runtime_paths(tmp_path)
    unmanaged = paths.instances_root / "unmanaged"
    unmanaged.mkdir(parents=True)
    with pytest.raises(ConfigurationError, match="managed instance"):
        delete_instance(paths, "unmanaged", confirmed=True)


def test_instance_lock_is_exclusive_per_id_and_allows_other_ids(tmp_path):
    paths = runtime_paths(tmp_path)
    with instance_lock(paths, "survival") as lock:
        assert lock.path == paths.lock_dir / "survival.lock"
        with pytest.raises(LocalEnvironmentError, match="busy"):
            with instance_lock(paths, "survival"):
                pass
        with instance_lock(paths, "creative"):
            pass


def test_inspect_instance_reports_metadata_game_and_lock_state(tmp_path):
    paths = runtime_paths(tmp_path)
    create_instance(paths, "survival", minecraft_version="1.21.1")
    selected = instance_paths(paths, "survival")
    selected.game_dir.rmdir()

    diagnostic = inspect_instance(paths, "survival")
    assert diagnostic.status == "configured"
    assert diagnostic.metadata_status == "valid"
    assert diagnostic.game_status == "missing"
    assert diagnostic.lock_status == "present"
    assert "game directory is missing" in diagnostic.issues

    (selected.metadata_file).write_text("schema_version = 1\n", encoding="utf-8")
    diagnostic = inspect_instance(paths, "survival")
    assert diagnostic.status == "invalid"
    assert diagnostic.metadata_status == "invalid"


def test_diagnose_instances_does_not_follow_instance_symlinks(tmp_path):
    paths = runtime_paths(tmp_path)
    paths.instances_root.mkdir(parents=True)
    os.symlink(tmp_path / "outside", paths.instances_root / "linked")

    report = diagnose_instances(paths)
    linked = next(item for item in report.instances if item.instance_id == "linked")
    assert linked.status == "symlink"
    assert "symbolic link" in linked.issues[0]


def test_diagnose_instances_reports_leftovers_without_removing_them(tmp_path):
    paths = runtime_paths(tmp_path)
    paths.instances_root.mkdir(parents=True)
    (paths.instances_root / ".survival.tmp-deadbeef").mkdir()
    (paths.instances_root / ".deleting-survival-deadbeef").mkdir()
    (paths.instances_root / "unexpected-name").mkdir()

    report = diagnose_instances(paths)
    assert [item.instance_id for item in report.instances] == ["default"]
    assert [(item.kind, item.path.name) for item in report.orphans] == [
        ("tombstone", ".deleting-survival-deadbeef"),
        ("staging", ".survival.tmp-deadbeef"),
        ("orphan", "unexpected-name"),
    ]
    assert (paths.instances_root / ".survival.tmp-deadbeef").exists()
    assert (paths.instances_root / ".deleting-survival-deadbeef").exists()


def test_default_cannot_be_created(tmp_path):
    with pytest.raises(ConfigurationError, match="reserved"):
        create_instance(runtime_paths(tmp_path), "default", minecraft_version="1.21.1")


def test_schema_v1_vanilla_and_schema_v2_loader_metadata_are_supported(tmp_path):
    paths = runtime_paths(tmp_path)
    create_instance(paths, "vanilla", minecraft_version="1.21.1")
    vanilla_path = instance_paths(paths, "vanilla").metadata_file
    assert "schema_version = 1" in vanilla_path.read_text(encoding="utf-8")
    vanilla = load_instance_config(vanilla_path)
    assert vanilla is not None
    assert vanilla.loader is None

    fabric = paths.instances_root / "fabric"
    fabric.mkdir(parents=True)
    (fabric / "game").mkdir()
    (fabric / "instance.toml").write_text(
        "schema_version = 2\n"
        'minecraft_version = "1.21.1"\n\n'
        "[loader]\n"
        'id = "fabric"\n'
        'version = "0.16.9"\n',
        encoding="utf-8",
    )
    config = load_instance_config(fabric / "instance.toml")
    assert config is not None
    assert config.loader is not None
    assert config.loader.id == "fabric"
    assert config.loader.version == "0.16.9"

    configure_instance(paths, "fabric", name="Fabric pack")
    updated = load_instance_config(fabric / "instance.toml")
    assert updated is not None
    assert updated.loader is not None
    assert updated.loader.version == "0.16.9"

    for loader_id, version in (
        ("forge", "1.21.4-54.0.12"),
        ("neoforge", "21.1.137"),
        ("forge", "stable"),
        ("neoforge", "unstable"),
    ):
        instance_dir = paths.instances_root / f"{loader_id}_{version.replace('.', '_')}"
        instance_dir.mkdir()
        metadata_path = instance_dir / "instance.toml"
        metadata_path.write_text(
            "schema_version = 2\n"
            'minecraft_version = "1.21.1"\n\n'
            "[loader]\n"
            f'id = "{loader_id}"\n'
            f'version = "{version}"\n',
            encoding="utf-8",
        )
        loaded = load_instance_config(metadata_path)
        assert loaded is not None and loaded.loader is not None
        assert (loaded.loader.id, loaded.loader.version) == (loader_id, version)


@pytest.mark.parametrize(
    "metadata, match",
    [
        (
            'schema_version = 1\nminecraft_version = "1.21.1"\n\n'
            '[loader]\nid = "fabric"\nversion = "0.16.9"\n',
            "requires schema_version 2",
        ),
        (
            'schema_version = 2\nminecraft_version = "1.21.1"\n\n'
            '[loader]\nid = "quilt"\nversion = "0.27.0"\n',
            "unsupported loader",
        ),
        (
            'schema_version = 2\nminecraft_version = "1.21.1"\n\n'
            '[loader]\nid = "fabric"\nversion = "bad:version"\n',
            "invalid fabric loader version",
        ),
        (
            'schema_version = 2\nminecraft_version = "1.21.1"\n\n'
            '[loader]\nid = "fabric"\nversion = "stable"\n',
            "invalid fabric loader version",
        ),
        (
            'schema_version = 2\nminecraft_version = "1.21.1"\n\n'
            '[loader]\nid = "neoforge"\nversion = "bad:version"\n',
            "invalid neoforge loader version",
        ),
    ],
)
def test_loader_metadata_rejects_unsupported_or_malformed_values(
    tmp_path, metadata, match
):
    paths = runtime_paths(tmp_path)
    create_instance(paths, "broken", minecraft_version="1.21.1")
    metadata_path = instance_paths(paths, "broken").metadata_file
    metadata_path.write_text(metadata, encoding="utf-8")
    with pytest.raises(ConfigurationError, match=match):
        load_instance_config(metadata_path)


def test_configure_updates_fields_and_can_clear_overrides(tmp_path):
    paths = runtime_paths(tmp_path)
    create_instance(
        paths,
        "survival",
        minecraft_version="1.21.1",
        jvm=Path("/config/java"),
        jvm_args=("-Xmx2G",),
    )
    configure_instance(
        paths,
        "survival",
        minecraft_version="1.20.4",
        jvm_policy="system",
        unset={"jvm_args"},
    )
    config = load_instance_config(instance_paths(paths, "survival").metadata_file)
    assert config is not None
    assert config.minecraft_version == "1.20.4"
    assert config.jvm is None
    assert config.jvm_policy == "system"
    assert config.jvm_args is None


def test_configure_can_initialize_default_but_requires_version(tmp_path):
    paths = runtime_paths(tmp_path)
    with pytest.raises(ConfigurationError, match="minecraft-version"):
        configure_instance(paths, "default")
    configure_instance(paths, "default", minecraft_version="1.21.1")
    config = load_instance_config(instance_paths(paths, "default").metadata_file)
    assert config is not None
    assert config.minecraft_version == "1.21.1"


def test_list_classifies_bootstrap_configured_and_invalid_instances(tmp_path):
    paths = runtime_paths(tmp_path)
    paths.instances_root.mkdir(parents=True)
    (paths.instances_root / "default").mkdir()
    create_instance(paths, "survival", minecraft_version="1.21.1")
    broken = paths.instances_root / "broken"
    broken.mkdir()
    (broken / "instance.toml").write_text("schema_version = 1\n", encoding="utf-8")

    infos = {item.instance_id: item for item in list_instance_infos(paths)}
    assert infos["default"].status == "bootstrap"
    assert infos["survival"].status == "configured"
    assert infos["broken"].status == "invalid"
