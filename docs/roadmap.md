# my-mc-launcher roadmap

## Guiding rule

Each phase leaves a usable, tested increment. The frontend owns instance policy
and paths; PortableMC remains responsible for authentication, installation,
loader handling, and JVM launching.

## Phase 0 — Investigation and design — complete

Delivered the verified PortableMC v5 boundary, XDG/config model, architecture,
roadmap, and project instructions. No credentials or generated game data are
part of the repository.

## Phase 1 — Walking-skeleton MVP — complete

Delivered and validated:

- Python CLI, XDG paths, `--main-dir`, and `--config`;
- global TOML configuration and JVM policy/argument handling;
- PortableMC v5 subprocess adapter with machine-output parsing;
- `account login`, `account list`, `version list`, `instance list`, and
  compatibility command `run VERSION`;
- Nix package, app, dev shell, and checks with PortableMC supplied by the
  package wrapper;
- automated tests and user-assisted real login/vanilla launch acceptance.

## Phase 2 — Real instance management — complete

### Goal

Replace the fixed bootstrap policy with explicit, stable-ID instances while
preserving the PortableMC adapter contract and the existing `run VERSION`
compatibility entry point.

### Confirmed semantics

- IDs match `^[a-z0-9_]{1,64}$`; uppercase, hyphens, whitespace, path
  separators, and traversal are rejected.
- `default` is reserved and cannot be created by `instance create`.
- `instance create [ID] --minecraft-version VERSION` requires a Minecraft
  version. Omitting ID generates a collision-free `instance_<hex>` ID.
- Managed instances live at `instances/<id>/instance.toml` and
  `instances/<id>/game/`.
- `portablemc/`, the account database, cache, and logs remain shared according
  to the existing XDG layout.
- Metadata-only fields (`name`, `minecraft_version`, `account`, Java selection,
  and JVM arguments) are configurable. ID, schema version, and paths are not.
- `jvm` and `jvm_policy` are mutually exclusive. `--unset` clears optional
  instance overrides so they can inherit global settings again.
- Scalar precedence is CLI > instance > global > built-in default.
- `jvm_args` uses the instance list when defined, otherwise the global list;
  CLI `--jvm-arg` values append to that base list. An explicit instance empty
  list clears the global list.
- `run VERSION` continues to target `default/game/`, does not require or
  implicitly rewrite `default/instance.toml`, and remains the legacy alias.
- `instance delete ID --yes` is a guarded Phase 2B lifecycle operation;
  deletion is explicit, limited to managed non-default instances, and staged
  through a same-root tombstone before cleanup.

### Persistent metadata

The current schema is version 1:

```toml
schema_version = 1
name = "Survival"
minecraft_version = "1.21.1"
account = "PlayerName"
jvm_policy = "system-then-mojang"
jvm_args = ["-Xmx2G"]
```

The directory name is the authoritative ID. Metadata is written with a
same-directory temporary file and `os.replace`; creation stages the complete
instance before finalizing it. Missing or invalid metadata is reported by
`instance list` instead of aborting the entire listing.

### Implementation sequence

```text
2.1 paths/models
  -> 2.2 metadata and atomic storage
  -> 2.3 configuration precedence
  -> 2.4 CLI lifecycle commands
  -> 2.5 per-instance PortableMC launch
  -> 2.6 automated/Nix validation
  -> 2.7 user-assisted multi-instance acceptance
```

1. **Paths and models:** separate shared `RuntimePaths` from derived
   `InstancePaths`; add instance metadata and status models; retain compatible
   `default` path properties.
2. **Metadata/storage:** validate IDs, parse and serialize schema-versioned
   TOML, create/update atomically, reject collisions, and classify configured,
   bootstrap, uninitialized, and invalid directories.
3. **Configuration:** merge global and selected instance settings without
   allowing an instance to change `main_dir`; test JVM selection and list
   precedence thoroughly.
4. **CLI:** provide `instance create`, `instance list`, `instance configure`,
   and `instance launch`; support optional-field clearing and keep `run`.
5. **Backend integration:** pass the selected instance game directory to the
   existing adapter; keep downloads and authentication shared.
6. **Validation:** run focused pytest tests, `nix build`, `nix flake check`,
   and `nix run . -- --help`.
7. **Acceptance:** create and launch multiple instances, verify isolated game
   directories, shared PortableMC resources, preserved `default` data, and
   unchanged credential placement.

### Phase 2 acceptance criteria

- Two or more stable IDs can be created, configured, listed, and launched.
- Each launch uses its own `instances/<id>/game/` directory.
- Duplicate and invalid IDs fail without overwriting existing data.
- Metadata corruption is diagnosed safely and does not expose credentials.
- CLI, instance, global, and built-in precedence is covered by tests.
- `run VERSION` still launches through the reserved default game directory.
- Guarded deletion, per-instance locking, and read-only diagnostics do not
  overwrite unrelated data or perform implicit cleanup.

### Phase 2 completion status

Phase 2 and its accepted Phase 2B enhancements were implemented and
user-accepted with automated checks and manual multi-instance validation:
creation, configuration, listing, dry-run and real launch, isolated game
directories, shared PortableMC downloads, `default` compatibility, guarded
delete, per-instance locking, diagnostics, and negative input handling passed.
Phase 2 is closed; future lifecycle operations are optional follow-up work.

### Phase 2B — Follow-up enhancements — complete

These enhancements are intentionally outside the accepted Phase 2 core. The
Phase 2B enhancements implemented so far are:

- `instance delete ID --yes` only removes a managed instance with a regular
  `instance.toml`;
- `default`, missing instances, unmanaged directories, and symbolic-link
  instance paths are rejected;
- deletion first renames the directory to a same-root tombstone, then removes
  it recursively so a failed cleanup has a recoverable diagnostic path.

Per-instance locking uses non-blocking Linux `flock` files under XDG state;
launch, compatibility `run`, configure, delete, and create operations acquire
the relevant lock. Different instance IDs can still operate concurrently, and
process exit releases locks automatically.

Read-only diagnostics are available through `instance show ID` and
`instance doctor`. They report metadata/game-directory state, lock-file
presence, and root-level staging, tombstone, and unexpected entries without
performing cleanup.

Deferred Phase 2 lifecycle candidates are intentionally not prerequisites for
Phase 3:

- rename remains deferred because instance IDs are immutable;
- clone, backup, export, and automatic orphan cleanup require separate data
  movement and recovery designs.

## Phase 3 — Fabric loader and Modrinth modpack workflow — complete

### Scope and gate

Phase 3 starts with one verified loader and one archive format only:

- Fabric is the only supported loader;
- Modrinth `.mrpack` is the only accepted modpack suffix and manifest format;
- the user-facing command is `modpack install PATH --instance ID`;
- an existing target instance is rejected by default and is never overwritten;
- no CurseForge `manifest.json` ZIP support, provider API, update/rollback, or
  dependency resolver is included in the MVP.

The loader metadata, PortableMC Fabric selector, read-only `.mrpack` reader,
staged `modpack install` flow, and progress reporting are implemented and
covered by synthetic and argv tests. User-assisted Fabric dry-run and graphical
launch with world entry were observed. The frontend owns loader and archive
policy; PortableMC owns loader installation, game installation, authentication,
and JVM launching.

### Loader metadata design

Loader metadata is optional for vanilla instances and represented by a typed
`[loader]` table when present:

```toml
schema_version = 2
minecraft_version = "1.21.1"

[loader]
id = "fabric"
version = "0.16.9"
```

`id` is currently required to be `fabric`; `version` is an exact Fabric Loader
version selected from the modpack dependency metadata. A schema-version 1
vanilla instance remains readable and equivalent to no loader. Phase 3 writes
schema version 2 for imported loader instances; it does not introduce a
backend/plugin registry. Loader metadata is passed as policy to the adapter,
which alone constructs PortableMC's backend selector
`fabric:<minecraft-version>:<loader-version>`.

### Modpack import MVP

`modpack install PATH --instance ID` creates a new managed instance through a
staging directory under `instances/`. It must:

1. require a regular file whose name ends in `.mrpack`;
2. inspect the ZIP and require a root `modrinth.index.json` manifest;
3. require a supported manifest version and exact `dependencies.minecraft` and
   `dependencies.fabric-loader` values;
4. reject missing, conflicting, unsupported, or non-exact loader metadata;
5. select client files only, skip `env.client = "unsupported"`, and skip
   `env.client = "optional"` unless the explicit `--include-optional` option
   is supplied;
6. reject absolute, traversal, symlink, or otherwise unsafe archive paths;
   require HTTPS downloads and verify every selected file against its declared
   SHA-1/SHA-512 manifest hashes before installation;
7. download into staging, apply `overrides/` and then `client-overrides/`, and
   finalize `instance.toml` plus `game/` atomically;
8. remove staging after success, while retaining a clearly named failed
   staging directory if cleanup itself fails.

The importer never overwrites an existing instance, existing target files in a
staging tree are treated deterministically, and no archive entry can escape the
staging game directory. The import operation uses the existing per-instance
lock and leaves all shared PortableMC downloads and credentials in their
existing locations. Terminal progress reports manifest validation, each client
file download and hash verification, each override entry, metadata writing, and
finalization; URLs and credentials are never printed. Vanilla/Fabric client
installation and launch also use PortableMC verbose output for library and
asset progress.

### Phase 3 implementation sequence

```text
3.1 loader metadata models/parser and schema compatibility       [complete]
  -> 3.2 PortableMC Fabric selector and launch argv tests        [complete]
  -> 3.3 synthetic .mrpack reader, safe paths, and hash verification [complete]
  -> 3.4 staged modpack installation and CLI                         [complete]
  -> 3.5 Nix/pytest validation and user-assisted Fabric acceptance   [complete]
```

### Phase 3 completion status

Phase 3 is complete and user-accepted. Fabric loader metadata, staged Modrinth
`.mrpack` installation, refusal to overwrite existing instances, hash and path
validation, progress output, and user-assisted Fabric dry-run plus graphical
launch/world entry have been validated.

## Phase 4A — Forge and NeoForge loader expansion — complete

Phase 4A is complete and user-accepted. Forge and NeoForge are supported
through the same Modrinth `.mrpack` import and PortableMC adapter paths as
Fabric. Automated validation and user-assisted Forge/NeoForge dry-run,
graphical launch, and world-entry acceptance have been observed. Modpack
installation remains the only current creation path for modded instances; the
schema v2 loader metadata and adapter seam remain available for future manual
instance creation and manual mod addition.

See [loader-expansion.md](loader-expansion.md) for the compact design,
version/selector policy, safety boundaries, and acceptance sequence.

## Phase 4B — Manual modded instance creation — in progress

Extend the existing `instance create` command rather than adding a parallel
subcommand. `--loader` and `--loader-version` are supplied together. The
existing loader metadata and PortableMC adapter are reused; create writes only
an empty instance and metadata, while PortableMC installs the game and loader
on first launch or `--dry`. Fabric requires an exact version; Forge and
NeoForge also accept `stable`/`unstable`. `instance configure` does not change
loader metadata. This enables zero-mod instances for users to populate manually
without adding mod-management behavior.

Acceptance covers CLI argument pairing and invalid values, schema v2 metadata,
vanilla backward compatibility, selector propagation through launch, and
user-assisted dry-run plus graphical launch/world entry for Fabric, Forge, and
NeoForge. See the Phase 4B acceptance checklist in `docs/requirements.md`.

## Deferred future work — Content management and UX

There is no approved scope or remaining required task for this work. Provider
integrations, dependency resolution, updates/rollback, content-addressed
storage, and a richer UI are deferred candidates; revisit them only after
separate design review of API, licensing, security, and recovery requirements.
