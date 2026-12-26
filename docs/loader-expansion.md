# Loader Expansion — Forge and NeoForge design

Status: implemented and user-accepted; Phase 4A complete. Manual creation was
subsequently added in the completed Phase 4B.

## Goal and scope

Extend the existing Fabric-only loader support to Forge and NeoForge while
keeping the current Modrinth `.mrpack` workflow and PortableMC boundary. The
work remains a small, explicit loader expansion, not a generic plugin system.

In scope:

- support `fabric`, `forge`, and `neoforge` loader IDs;
- map typed loader metadata to PortableMC v5 selectors in the adapter;
- accept Forge and NeoForge dependencies in `.mrpack` manifests;
- retain exact-version modpack installation and the existing staging, lock,
  hash, path-safety, no-overwrite, and progress behavior;
- verify Forge and NeoForge separately with user-assisted dry-run and graphical
  launch acceptance.

Out of scope for this expansion:

- CurseForge archives;
- manual loader CLI flags in the current increment;
- provider APIs, dependency resolution, updates/rollback, or content-addressed
  storage;
- loaders other than Fabric, Forge, and NeoForge;
- reimplementing loader installation or JVM launching.

## Creation paths and loader seam

During Phase 4A, **modpack installation was the only way to create a modded
instance**. `modpack install PATH --instance ID` creates Forge/NeoForge
instances only when that loader is present in the manifest. Phase 4A did not
add `instance create --loader` or `instance configure --loader`; manual
creation was added by the follow-on Phase 4B (now complete). `instance
configure` continues to preserve existing loader metadata and does not change
loader choice.

The design deliberately keeps loader metadata independent of modpack provenance:

- `InstanceConfig` already has an optional typed `[loader]` field;
- `game/` remains the ordinary per-instance game directory;
- a manual-creation path can write the same loader metadata, start with an
  empty/minimal `game/` (or the base platform layout), and let the user add
  mods manually;
- launch/install behavior resolves the same loader metadata through the same
  PortableMC adapter.

This remains a source-agnostic interface seam rather than a plugin/backend
framework; manual creation does not introduce a second launch implementation.

## Loader metadata and version policy

Compact schema v2 remains sufficient; no new fields or schema bump are required
for this expansion:

```toml
schema_version = 2
minecraft_version = "1.21.4"

[loader]
id = "forge"
version = "1.21.4-54.0.12"
```

`version` is interpreted per loader:

| Loader | Accepted metadata values | PortableMC selector |
| --- | --- | --- |
| `fabric` | exact loader version | `fabric:<game-version>:<loader-version>` |
| `forge` | exact loader version (PortableMC's example is game-prefixed) or `stable`/`unstable` | exact: `forge::<loader-version>`; selector: `forge:<game-version>:<selector>` |
| `neoforge` | exact dependency value or `stable`/`unstable` | exact: `neoforge::<loader-version>`; selector: `neoforge:<game-version>:<selector>` |

Forge and NeoForge accept exact versions plus PortableMC's `stable`/`unstable`
selectors. Modpack import always writes an exact dependency version; it never
imports a `stable`/`unstable` shortcut. Fabric remains exact-only to preserve
the existing Phase 3 contract.

All selector construction remains inside `portablemc.py`; CLI, instance
metadata, and `.mrpack` code never concatenate backend selector strings.
PortableMC 5.0.3 help confirms these selector forms. The supplied real
NeoForge pack uses dependency value `21.1.137`, so the exact selector is
`neoforge::21.1.137`; PortableMC documents a game-prefixed exact Forge example
such as `1.21.4-54.0.12`. The adapter preserves the exact manifest/metadata
value and rejects malformed or unsupported values rather than guessing.

## Modpack manifest handling

The `.mrpack` reader accepts exactly one supported loader dependency from
`dependencies`:

- `fabric-loader` for Fabric;
- `forge` for Forge;
- `neoforge` for NeoForge.

Missing, multiple, conflicting, or unsupported loader declarations are
configuration errors. Imported Forge/NeoForge dependency values must be exact
versions, not `stable`/`unstable`. The parser is covered with synthetic fixtures
for each loader, conflicting combinations, missing dependencies, and invalid
version values; real Forge and NeoForge manifests were checked during
acceptance.

File selection, overrides order (`overrides/` then `client-overrides/`), archive
path safety, HTTPS/hash checks, progress output, staging cleanup, and refusal to
overwrite an existing instance remain unchanged.

## Progress and diagnostics

Launch and installation progress messages are loader-aware without changing
the existing format:

- `Ensuring Minecraft <version> with <loader> <version> is installed ...`;
- Forge/NeoForge selector details remain visible through PortableMC `-vv`;
- no download URLs or credentials are printed or written to logs.

## Implementation sequence (completed)

1. Generalize loader metadata validation and model documentation for the three
   explicit IDs; keep schema v2 and preserve existing Fabric behavior.
2. Add adapter selector mapping and unit tests for exact and `stable`/`unstable`
   Forge/NeoForge values, including malformed inputs.
3. Extend `.mrpack` dependency parsing and synthetic manifest fixtures for all
   three loaders and conflict cases.
4. Generalize staged import metadata writing and progress labels; keep the
   no-overwrite and safety guarantees.
5. Run pytest, `nix build`, `nix flake check`, and CLI help checks.
6. Perform separate user-assisted Forge and NeoForge dry-run, graphical launch,
   and world-entry acceptance; update roadmap status only after both are
   observed.

All implementation and acceptance steps above are complete. Phase 4A is closed
and user-accepted.

## Acceptance observations

- A real NeoForge `.mrpack` confirmed `dependencies.neoforge = "21.1.137"`;
  a real Forge pack and both loaders passed user-assisted dry-run, graphical
  launch, and world-entry acceptance.
- PortableMC 5.0.3 selector syntax was confirmed and the actual loader
  installation was verified during acceptance; no version normalization was
  needed for the accepted packs.
- Java/runtime requirements were handled through PortableMC during graphical
  acceptance.
