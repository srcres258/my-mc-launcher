# my-mc-launcher

Lightweight CLI-first Minecraft Java Edition launcher orchestration for Linux
and NixOS, using PortableMC as the external authentication, installation, and
JVM launch backend.

## Usage

Build and run with Nix:

```bash
nix build
nix run . -- --help
nix run . -- account login
nix run . -- account list
nix run . -- version list
nix run . -- instance list
nix run . -- instance show survival
nix run . -- instance doctor
nix run . -- instance create survival --minecraft-version 1.21.1
nix run . -- instance create neo_manual --minecraft-version 1.21.1 \
  --loader neoforge --loader-version 21.1.137
nix run . -- instance delete survival --yes
nix run . -- instance configure survival --jvm-arg=-Xmx2G
nix run . -- modpack install pack.mrpack --instance survival_pack
nix run . -- instance launch survival --account PLAYER_OR_UUID
nix run . -- run 1.21.1 --account PLAYER_OR_UUID
```

Other launch options include `--jvm PATH`, `--jvm-policy POLICY`, repeated
`--jvm-arg=ARG`, and `--dry`. Run `--help` on the command or `run` subcommand
for the complete list.

The frontend accepts global `--main-dir PATH` (launcher data root override)
and `--config PATH` (global TOML configuration file override). Both are also
accepted after a leaf subcommand. `version list` displays the installed
Minecraft versions found in the configured PortableMC main directory, while
`instance list` displays launcher-owned instances, including the reserved
`default` compatibility instance. Create IDs with lowercase letters, digits,
and underscores only; omitting an ID generates one. `instance create` requires
`--minecraft-version`; add `--loader` and `--loader-version` to create an empty
Fabric, Forge, or NeoForge instance. This only writes metadata; PortableMC
installs the game and loader on the first launch (or `--dry`). Fabric requires
an exact loader version; Forge and NeoForge also accept `stable` or `unstable`.
Loader choice cannot be changed with `instance configure`. The configure command
still changes supported metadata-only fields.
`instance launch ID` uses an isolated `instances/<id>/game/` directory and the
shared PortableMC download directory. `instance show ID` reports metadata,
game-directory, and lock-file health without changing files. `instance doctor`
reports all instances plus root-level staging, tombstone, and orphan entries;
it never removes them. `instance delete ID --yes` removes only a managed
non-default instance after explicit confirmation. `run VERSION` remains the
compatibility entry point for `default` and does not rewrite its metadata. Both listing commands print the resolved data root so a new shell can reveal
an accidentally changed XDG/configuration context.

Phase 2, Phase 3, Phase 4A, and Phase 4B are complete and user-accepted.
`instance create` can create empty modded instances while storing loader
metadata without downloading files. On first launch or `--dry`, PortableMC
installs the selected Fabric, Forge, or NeoForge platform. Modpack installation
continues to work as before, and `instance configure` cannot change loader
choice; user-assisted dry-run, graphical launch, and world-entry acceptance for
manual Fabric/Forge/NeoForge instances is complete.

## Configuration

The default configuration file is
`$XDG_CONFIG_HOME/my-mc-launcher/config.toml` (normally
`~/.config/my-mc-launcher/config.toml`). A missing default file is valid; an
explicitly selected file must exist. See
[`examples/config.toml`](examples/config.toml) for a documented template.

Example:

```toml
main_dir = "/path/to/launcher-data"
jvm = "/path/to/bin/java"
jvm_args = ["-Xmx2G", "-XX:+UseG1GC"]
account = "PlayerName"
```

`jvm` and `jvm_policy` are mutually exclusive. Use `jvm_policy` with one of
`system`, `mojang`, `system-then-mojang`, or `mojang-then-system` instead of
`jvm`. CLI options override configured scalar settings; CLI `--jvm-arg` values
are appended after configured `jvm_args`.

Runtime data defaults to `$XDG_DATA_HOME/my-mc-launcher`; the bootstrap
instance game directory is `instances/default/game/`. PortableMC's shared
resources live in `portablemc/`. Natives and other rebuildable cache data live
under `$XDG_CACHE_HOME/my-mc-launcher`, while credentials and logs live under
`$XDG_STATE_HOME/my-mc-launcher`. Mutable data is never written to `/nix/store`.

## Development

```bash
nix develop -c python -m pytest
nix flake check
```

Real Microsoft login and graphical Minecraft launch require user interaction and
are not verified by the automated test suite.

## License

This project is licensed under the BSD 3-Clause License. See
[`LICENSE.txt`](LICENSE.txt) for the full license text.
