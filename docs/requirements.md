# my-mc-launcher requirements

## 1. Background and goal

`my-mc-launcher` is a lightweight, CLI-first launcher orchestrator for
Minecraft: Java Edition, aimed primarily at Linux and NixOS.  It provides the
user-facing policy (commands, configuration, XDG paths, and diagnostics) and
delegates Minecraft installation, Microsoft authentication, mod-loader support,
and JVM invocation to the external PortableMC backend.

The Phase 1 MVP is a walking skeleton: a Nix-built CLI must be able to invoke
its bundled PortableMC backend to authenticate a real user and install and
launch a specified vanilla version.  It is explicitly **not** a replacement
for PortableMC.

## 2. Functional requirements

### 2.1 User-facing commands

The Phase 1/2 command surface, Phase 3/4A `modpack install` implementation, and
Phase 4B manual modded-instance creation are complete and user-accepted:

| Operation | Minimum behaviour |
| --- | --- |
| `my-mc-launcher --help` | Show CLI help without requiring network access. |
| `my-mc-launcher --version` | Print the frontend version. |
| `my-mc-launcher account login` | Delegate an interactive Microsoft login to PortableMC. |
| `my-mc-launcher account list` | Show cached PortableMC accounts (username and UUID). |
| `my-mc-launcher run VERSION` | Install if necessary and launch a vanilla Minecraft version. |
| `my-mc-launcher version list` | List versions installed in the configured PortableMC main directory. |
| `my-mc-launcher instance list` | List launcher instances, including the reserved `default`. |
| `my-mc-launcher instance show ID` | Inspect one instance's metadata, game directory, and lock-file health without mutation. |
| `my-mc-launcher instance doctor` | Report instance health and root-level staging, tombstone, and orphan entries without cleanup. |
| `my-mc-launcher instance create [ID] --minecraft-version VERSION` | Create an isolated vanilla or empty modded instance without downloading game files. |
| `my-mc-launcher instance configure ID` | Modify supported instance metadata fields. |
| `my-mc-launcher instance launch ID` | Install if necessary and launch the selected instance. |
| `my-mc-launcher instance delete ID --yes` | Delete a managed non-default instance after explicit confirmation. |
| `my-mc-launcher modpack install PATH --instance ID` | Import a Fabric, Forge, or NeoForge Modrinth `.mrpack` into a new managed instance without overwriting an existing instance. |

`run` shall additionally support: an optional authenticated account selector,
a Java executable override, a JVM-selection policy, repeated JVM arguments,
and an install-only/dry-run option.  If no account is selected, the frontend
shall not silently enable PortableMC authentication; this leaves offline/demo
behaviour under PortableMC's normal semantics.

### 2.2 Backend delegation

The frontend shall invoke PortableMC with `subprocess` argument arrays, never
through a shell.  It shall map its policy to PortableMC v5 options including:

- `auth login` and `auth list` for account operations;
- `start VERSION` for install/launch;
- `--main-dir`, `--mc-dir`, `--bin-dir`, and `--msa-db-file` for paths;
- `--auth` plus `--username` or `--uuid` only for a selected account;
- `--jvm`, `--jvm-policy`, and `--jvm-arg` for Java configuration.

The frontend owns neither OAuth nor Minecraft authentication protocol logic.
It also does not inspect, transform, or persist PortableMC credential contents.

### 2.3 Configuration, paths, and future instances

The application shall derive defaults from the XDG Base Directory variables,
create required directories with user-only permissions where practical, and
allow documented explicit configuration overrides.  Game downloads, game data,
credentials, native extractions, configuration, and logs shall be separated as
described in [architecture.md](architecture.md).

The frontend's `--main-dir PATH` shall override the launcher **data** root for
the current invocation.  It defaults to
`$XDG_DATA_HOME/my-mc-launcher` (or `~/.local/share/my-mc-launcher` when XDG is
unset).  Under this root, the MVP bootstrap instance is stored at
`instances/default/`; its game directory is `instances/default/game/`.
`--main-dir` maps PortableMC's own `--main-dir` to `PATH/portablemc`, but it
must not relocate credentials into the data directory.

The global TOML configuration file defaults to
`$XDG_CONFIG_HOME/my-mc-launcher/config.toml` (or
`~/.config/my-mc-launcher/config.toml`).  `--config PATH` selects a different
configuration file for the current invocation.  A missing default file means
built-in defaults; an explicitly selected missing or invalid file is a clear,
non-zero configuration error.  Configuration precedence is defined in the
architecture document.

The launcher reserves the bootstrap instance ID `default`. Phase 2 provides
explicit instance lifecycle commands. Instance IDs are stable directory-safe
names matching `^[a-z0-9_]{1,64}$`; `default` cannot be created as a new
instance. Omitting an ID generates a collision-free ID. Each managed instance
has `instances/<id>/instance.toml` and `instances/<id>/game/`, while PortableMC
downloads and the account database remain shared. Minecraft version identifies
an artifact to install, not a durable launcher instance.

`instance create` requires `--minecraft-version`. It accepts
`--loader {fabric,forge,neoforge}` together with `--loader-version VERSION` to
create an empty modded instance. Fabric loader versions must be exact; Forge
and NeoForge accept exact versions or `stable`/`unstable`. Creation writes only
instance metadata and an empty game directory; PortableMC installs the game and
loader on first launch or `--dry`. `instance configure` cannot change loader
metadata and may modify other metadata-only fields such as name, Minecraft
version, account, Java selection, and JVM arguments. Instance IDs, schema
versions, and paths are not mutable. `run VERSION` remains a compatibility alias targeting
`instances/default/game/`; it neither requires nor implicitly rewrites default
metadata. `instance delete ID --yes` is a Phase 2B enhancement: it requires
explicit confirmation, rejects `default`, unmanaged directories, and symlink
paths, and stages the directory under the instances root before cleanup.
`instance show ID` and `instance doctor` provide read-only diagnostics for
metadata, game directories, rebuildable lock-file presence, staging directories,
tombstones, and unexpected root-level entries; diagnostics never perform
cleanup.
Lifecycle operations that mutate or launch an instance use a non-blocking
per-instance lock under XDG state; different instances may operate in parallel.

### 2.4 Phase 3 and Phase 4A loader/modpack requirements

Phase 3 initially supported Fabric only. Phase 4A implements Forge and NeoForge
support through the same workflow; all three accept only regular files whose
names end in the lowercase `.mrpack` suffix. The command is:

```text
my-mc-launcher modpack install PATH --instance ID [--include-optional]
```

`--instance ID` is required, must use the stable instance-ID grammar, and
must name a target that does not already exist. Existing instances and files
are never overwritten by the import operation. Modpack installation and Phase
4B manual creation reuse the same loader metadata and adapter path. CurseForge
archives, provider APIs, updates, rollback, dependency resolution, and loaders
other than Fabric, Forge, and NeoForge remain out of scope.

Imported instances use schema version 2 when loader metadata is present:

```toml
schema_version = 2
minecraft_version = "1.21.1"

[loader]
id = "fabric"
version = "0.16.9"
```

Schema version 1 vanilla metadata remains readable. The importer requires a
root `modrinth.index.json`, exact `dependencies.minecraft`, and exactly one
supported loader dependency:
`fabric-loader`, `forge`, or `neoforge`. Unsupported or conflicting loader
declarations are rejected. Modpack imports always store exact loader versions.
The backend adapter alone constructs PortableMC selectors: Fabric uses
`fabric:<game-version>:<loader-version>`; Forge and NeoForge use
`<loader>::<exact-loader-version>` or
`<loader>:<game-version>:stable|unstable` for manual metadata.

Only client files are selected. `env.client = "unsupported"` is skipped, and
`env.client = "optional"` is skipped by default; an explicit
`--include-optional` choice may include it. Every selected file must use a safe
relative path and have declared SHA-1 or SHA-512 hashes that are verified
after an HTTPS download. ZIP symlink entries are rejected. The importer applies
`overrides/` and then `client-overrides/` into
staging, writes no target instance until all validation and downloads succeed,
and never extracts an archive entry outside the staged game directory.

Failed staging cleanup must not silently discard recovery evidence: if cleanup
itself fails, the staging directory remains with a diagnostic name reported by
`instance doctor`.

No mutable runtime data may be written to `/nix/store`.

### 2.5 Output, logging, and exit status

- The CLI shall return zero on success and non-zero for invalid input,
  configuration errors, missing backend, or backend failure.
- `account list` shall use PortableMC's documented machine output and parse only
  its tab-separated protocol; it shall not scrape human-oriented tables.
- Interactive authentication and launch progress shall remain visible to the
  user. Authentication must retain a usable terminal and PortableMC's normal
  browser-opening behaviour. Install/launch invokes PortableMC with verbose
  output so Minecraft libraries and assets have visible progress details.
- Modpack installation reports manifest validation, per-file download/hash
  status, override application, metadata writing, and finalization to stderr;
  it must not print download URLs or credentials.
- Application logs shall contain operation metadata and diagnostics, but no
  authorization URLs, tokens, credential databases, Java command lines that
  could contain secrets, or raw unredacted backend output.

## 3. Non-functional requirements

- **Linux/NixOS first:** build and run reproducibly from a flake on supported
  Linux systems; Nix supplies the PortableMC binary, Java candidates, and
  native runtime libraries.
- **Small and maintainable:** Python standard library should be preferred for
  the MVP unless a dependency materially reduces risk.  Modules must have
  narrow responsibilities and be unit-testable without Minecraft, Nix, or a
  real account.
- **Stable integration boundary:** pin Nixpkgs in `flake.lock`; centralize all
  PortableMC command construction and machine-output parsing in one adapter.
- **Privacy and security:** credential files remain outside the repository and
  Nix store.  Test fixtures must contain synthetic data only.  Logs and error
  reporting must redact sensitive values.
- **User control:** downloads, login, and game start occur only in response to
  an explicit command.  The frontend must not modify a user's existing
  `~/.minecraft` unless that location is explicitly configured.
- **Instance identity:** a Minecraft version identifies an artifact to install,
  not a durable launcher instance.  Future per-instance settings and launch
  commands must be addressed by a stable, unique instance ID.

## 4. MVP scope

Included in the first implementation phase:

1. A Python `src/` project, CLI entry point, tests, and basic logging.
2. XDG path resolution, `--main-dir`/`--config` overrides, and a small TOML
   configuration model for data paths and Java settings.
3. A PortableMC v5 subprocess adapter.
4. Account login and account listing delegated to PortableMC.
5. Vanilla version install and launch, including selected-account launch.
6. Installed-version and instance listing with resolved path display.
7. Java executable/JVM policy and additive JVM-argument configuration.
8. Stable-ID instance creation, configuration, and per-instance launch paths.
9. A Nix flake exposing `packages.default`, `apps.default`, and `devShells.default`.
10. Automated unit tests plus documented, user-assisted real-environment checks.

## 5. Out of scope

Phase 2, Phase 3, Phase 4A, and Phase 4B are complete, including guarded
deletion, per-instance locking, read-only diagnostics, Fabric/Forge/NeoForge
`.mrpack` support, and manual zero-mod Fabric/Forge/NeoForge creation. CurseForge
archives, provider APIs, updates, rollback, dependency resolution,
content-addressed storage, a TUI/GUI, custom Microsoft OAuth, custom Minecraft
authentication, loaders other than Fabric/Forge/NeoForge, and mod-management/UI
work remain out of scope.

## 6. Acceptance criteria

The future implementation is acceptable only when all of the following are
met:

1. `nix build` succeeds and `nix run . -- --help` works.
2. The installed CLI finds PortableMC through its Nix-provided wrapper; users do
   not need to add PortableMC to `PATH` themselves.
3. Unit tests cover XDG paths, configuration precedence, PortableMC argv
   construction, machine-output parsing, failure mapping, and redaction.
4. A user can complete a real Microsoft login through PortableMC, list the
   resulting account, and start a chosen vanilla version with it.
5. The game reaches its main menu and can create or enter a world in a
   user-assisted graphical test.
6. A subsequent authenticated launch reuses PortableMC's still-valid cached
   session.
7. Downloads, game data, cache, state, and credentials are outside `/nix/store`.
8. No test, log, or versioned file includes real credentials.

Items 4--6 require user participation and are not considered passed until
actually observed.  They cannot be satisfied by mocks alone.

### 6.1 Phase 3/4A acceptance criteria

1. Synthetic `.mrpack` fixtures cover valid Fabric, Forge, and NeoForge
   metadata, optional client
   files, malformed manifests, unsafe paths, unsupported loaders, and hash
   failures without containing real credentials or authorization URLs.
2. PortableMC argv tests prove that typed loader metadata becomes the exact
   Fabric, Forge, or NeoForge selector in the adapter only.
3. Import rejects a pre-existing target instance and leaves it byte-for-byte
   untouched.
4. Successful import verifies downloads, applies overrides in documented order,
   writes schema-versioned loader metadata, and atomically finalizes the new
   instance.
5. Failed validation or download does not create a target instance; failed
   staging cleanup leaves a doctor-visible recovery path.
6. `nix build`, `nix flake check`, focused tests, and CLI help pass.
7. User-assisted Fabric (Phase 3) and Forge/NeoForge (Phase 4A) dry-run and
   graphical launches, including world entry, were observed.

### 6.2 Phase 4B manual modded-instance acceptance — complete

Phase 4B acceptance is complete and user-accepted. The following criteria were
validated:

1. `instance create` accepts `--loader` and `--loader-version` only as a pair;
   vanilla creation remains unchanged.
2. Fabric accepts exact versions only; Forge and NeoForge accept exact versions
   and `stable`/`unstable`. Invalid IDs, versions, and pairings fail without
   creating an instance.
3. Creation writes schema v2 loader metadata and an empty per-instance game
   directory without downloading game or loader files.
4. `instance configure` preserves loader metadata and does not expose a loader
   mutation option.
5. First `instance launch ID --dry` uses the same PortableMC adapter selector
   path and installs the requested game/loader without launching a window.
6. User-assisted dry-run and graphical launch/world-entry checks were observed
   for manually created Fabric, Forge, and NeoForge instances.

## 7. External dependencies and constraints

### Confirmed investigation facts (2026-12-25)

- The locally installed Nix package is **PortableMC 5.0.3**.  Its actual CLI
  exposes `start`, `search`, and `auth`; account subcommands are `login`,
  `list`, `refresh`, and `forget`.  There is no top-level `login` command.
- `portablemc auth list --output machine` emits a tab-separated protocol.  An
  empty temporary database produced `row\tusername\tuuid` followed by `sep` and
  exit status 0.  PortableMC documents `error_`-prefixed records on machine-mode
  failures.
- `auth login` opens the system browser in human output mode unless
  `--no-browser` is supplied.  Its session cache defaults to
  `<main-dir>/portablemc_msa.json`, but `--msa-db-file` relocates it.
- PortableMC defaults its JVM policy to `system-then-mojang`; it accepts an
  explicit `--jvm` or a mutually exclusive `--jvm-policy`.
- The locally evaluated Nixpkgs 26.11 package is 5.0.3.  Its wrapper supplies
  JDK 8/17/21/25 and Linux graphics/audio/input libraries via `PATH` and
  `LD_LIBRARY_PATH`.  Upstream's latest GitHub release observed on this date is
  v5.0.6, so Nixpkgs currently lags the observed upstream release.

### Sources

- Local PortableMC 5.0.3: `portablemc --help`, `portablemc auth --help`, and
  subcommand help, executed 2026-12-25.
- Nixpkgs 26.11: `pkgs/by-name/po/portablemc/package.nix` (locally evaluated),
  especially its version, wrapper, JDK, and runtime-library definitions.
- Upstream releases: <https://github.com/theorzr/portablemc/releases>.
- PortableMC source and usage documentation:
  <https://github.com/theorzr/portablemc>.

### Constraints and assumptions

PortableMC, Microsoft, Mojang, network endpoints, a working display/audio/GPU
stack, and a Java runtime compatible with the selected Minecraft version are
external dependencies.  The Nix wrapper establishes a plausible NixOS runtime
closure, but a real graphical launch on the target machine remains to be
validated.  The availability and behaviour of PortableMC's built-in Azure app
registration is controlled upstream and by Microsoft; the frontend must not
claim to guarantee it.
