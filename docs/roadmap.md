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

## Phase 2 — Real instance management — basic functionality complete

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
- `instance delete` is not part of the Phase 2 core and is deferred to the
  Phase 2B follow-up enhancements.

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
- No deletion command or destructive cleanup is introduced.

### Phase 2 completion status

The Phase 2 core was implemented and user-accepted with automated checks and
manual multi-instance validation: creation, configuration, listing, dry-run and
real launch, isolated game directories, shared PortableMC downloads, `default`
compatibility, and negative input handling passed. The Phase 2 core is marked
complete; work below this line is follow-up enhancement scope.

### Phase 2B — Follow-up enhancements — in progress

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

Remaining Phase 2B candidates are:
- safe lifecycle operations only after their data-movement and recovery
  semantics are reviewed.

Instance IDs remain immutable in the accepted design. Loader metadata and
modpack import remain Phase 3 work, not Phase 2B.

## Phase 3 — Mod-loader and modpack workflow

Only after instance semantics are stable, add typed loader selectors and the
reviewed `.mrpack` import flow. Modpack installation will use an instance ID,
not a Minecraft version, and must preserve staging, hash verification, safe
archive paths, and no-overwrite-by-default behavior.

## Phase 4 — Content management and UX

Consider provider integrations, dependency resolution, updates/rollback,
content-addressed storage, and a richer UI only after their API, licensing,
security, and recovery requirements receive a separate design review.
