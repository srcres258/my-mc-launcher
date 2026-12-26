# my-mc-launcher architecture

## 1. Status and design basis

This document describes the implemented Phase 1/2/3/4A/4B boundary, including
the accepted loader/modpack and manual modded-instance designs. It is based on
local PortableMC **5.0.3** CLI
help and the Nixpkgs 26.11 package expression inspected on 2026-12-25.
Upstream's latest observed release is v5.0.6.  Consequently,
the implementation must pin Nixpkgs and treat PortableMC v5 as the supported
backend contract; it must not infer a contract from legacy Python-era
PortableMC documentation.

## 2. Overall architecture

```text
user
  │
  ▼
Python CLI layer ──> configuration + XDG path layer
  │                         │
  │ creates LaunchSpec      ▼
  └──────────────────> PortableMC adapter ──subprocess──> Nix-packaged PortableMC
                                  │                             │
                                  │                             ├─ Microsoft/Mojang/services
                                  │                             ├─ Java runtime
                                  │                             └─ Minecraft process
                                  ▼
                         structured result / mapped errors
```

The frontend is policy.  PortableMC is mechanism.  The CLI never calls game,
Microsoft, or Mojang protocols directly, and the adapter is the only module
that knows PortableMC flags or its output grammar.

## 3. Proposed module responsibilities

The package layout below is deliberately small and may be adjusted for Python
naming conventions, but responsibility boundaries are required.

| Module | Responsibility | Must not do |
| --- | --- | --- |
| `cli` | Parse commands, format user messages, choose exit status. | Build PortableMC flags inline or read credential JSON. |
| `config` | Load/validate global TOML settings and merge CLI/instance/global/default launch policy. | Run subprocesses or write instance metadata. |
| `paths` | Resolve XDG paths plus `--main-dir`/`--config` overrides, derive safe instance paths, and create directories. | Make backend decisions from CLI text. |
| `instances` | Validate IDs, read/write schema-versioned `instance.toml`, atomically create/update instances, and classify listings. | Construct PortableMC commands or own credentials. |
| `modpacks` | Inspect `.mrpack` manifests, validate safe paths/hashes, and stage selected client files. | Install loaders, launch games, or overwrite instances. |
| `models` | Small immutable data structures such as `LaunchSpec`, `InstanceConfig`, `InstancePaths`, `Account`, and `RuntimePaths`. | Represent a generic backend plugin system. |
| `portablemc` | Build argv, map typed loader metadata to v5 selectors, invoke PortableMC, stream interactive processes, parse v5 machine records, map known failures. | Decide XDG policy or own tokens. |
| `logging` | Configure redacting application diagnostics. | Log complete subprocess output or config values indiscriminately. |

`LaunchSpec` contains only current launch policy: a version identifier,
optional account selector, optional Java executable, optional JVM policy,
additional JVM arguments, and dry-run status. `InstancePaths` separately
resolves a stable ID to its metadata and game directories. The adapter accepts
that selected path without learning instance metadata semantics.

## 4. Dependency relationships

```text
cli ───────> config ───────> models
 │              │
 ├──────────────┼──────────> paths ───────> models
 │              │
 └─────────────────────────> portablemc ─> models
                                      │
                                      └─ standard-library subprocess
```

Dependencies point inward.  The adapter receives `RuntimePaths`, `LaunchSpec`,
and an injected backend executable path, which makes unit testing possible with
a temporary fake executable.  `cli` is the composition root.

## 5. Backend integration strategy

### Supported PortableMC v5 calls

The adapter shall form an argv list similar to the following (the exact order
will be verified by tests against v5):

```text
portablemc --main-dir DATA/portablemc \
  --msa-db-file STATE/auth/portablemc_msa.json \
  --output machine auth list

portablemc --main-dir DATA/portablemc \
  --msa-db-file STATE/auth/portablemc_msa.json \
  start VERSION \
  --mc-dir DATA/instances/default/game \
  --bin-dir CACHE/natives \
  [--auth --username NAME | --auth --uuid UUID] \
  [--jvm PATH | --jvm-policy POLICY] [--jvm-arg=ARG]... [--dry]

# Fabric selector built by the adapter from typed loader metadata
portablemc ... start fabric:1.21.1:0.16.9 ...
```

The implementation must use one canonical command-building function per
operation and pass its result to `subprocess` with `shell=False` (the Python
default for a sequence).  No backend executable, Java path, version, or JVM
argument is concatenated into a shell string.

`account list` uses `--output machine` and a narrowly scoped tab-separated
parser.  It validates record kinds and field counts, treats unknown/malformed
records as an integration error, and does not scrape human output.  `version
list` uses the same machine-output contract with `search --kind local` and
reports the versions found under the selected PortableMC main directory.  A
missing local `versions/` directory is reported as an empty list; other backend
errors remain failures.

`account login` must be an interactive, pass-through subprocess using PortableMC
human output, so that it can open the browser by default and show its own
instructions. Launch/install likewise streams backend progress to the user's
terminal. Game install/launch argv includes PortableMC's `-vv` verbosity option
so version, library, asset, and launch steps remain visible. The frontend adds
a concise terminal/file-log summary before the backend starts; it does not
capture or persist raw backend output. This split avoids breaking login merely
to obtain machine-readable output.

Before normal work, the adapter should run `portablemc --version` on demand or
at startup and produce an actionable error for a missing executable or an
unsupported major version.  The initial supported range should be v5; a
pinned flake, not an unbounded system executable, is the normal production
source.

## 6. Runtime directory layout and configuration

The defaults below use XDG variables, falling back to the XDG specification's
usual per-user defaults.  The frontend passes all PortableMC path flags
explicitly, so it does not touch the user's pre-existing `~/.minecraft` by
default.

```text
$XDG_CONFIG_HOME/my-mc-launcher/
  config.toml                         # non-secret global frontend settings

$XDG_DATA_HOME/my-mc-launcher/        # frontend main directory; --main-dir overrides this root
  portablemc/                         # PortableMC --main-dir: versions, assets, libraries, Mojang JVMs
  instances/
    .<id>.mrpack.tmp-<token>/         # import staging; never a finalized instance
    default/                          # reserved bootstrap/compatibility instance
      instance.toml                   # optional Phase 2 metadata for explicit management
      game/                           # PortableMC --mc-dir: saves, options, screenshots, packs
    <id>/
      instance.toml                   # schema-versioned launcher-owned metadata
      game/                           # selected PortableMC --mc-dir

$XDG_CACHE_HOME/my-mc-launcher/
  natives/                            # --bin-dir: extracted native libraries, rebuildable

$XDG_STATE_HOME/my-mc-launcher/
  auth/portablemc_msa.json            # --msa-db-file; PortableMC token/session database
  locks/instances/<id>.lock           # per-instance flock files, rebuildable
  log/                                # redacted frontend logs
```

`--main-dir PATH` overrides only `$XDG_DATA_HOME/my-mc-launcher` for one
invocation.  Thus PortableMC receives `PATH/portablemc`, and the MVP game
receives `PATH/instances/default/game`; cache, state, and configuration retain
their respective XDG roots.  This deliberately avoids treating PortableMC's
own `--main-dir` as an application-wide home directory or storing credentials
with downloadable game artifacts.

The selected global configuration path is `--config PATH` when supplied;
otherwise it is `$XDG_CONFIG_HOME/my-mc-launcher/config.toml`.  It may set the
data main directory, default Java executable/JVM policy/JVM arguments, and
other non-secret launcher defaults.  Its initial precedence rules are:

```text
command-line option > selected instance configuration > selected global TOML > built-in default
```

Path discovery is necessarily staged: `--config` selects the global file;
`--main-dir` overrides its data-root setting; otherwise the global setting or
XDG default selects the data root; only then may an instance configuration be
loaded. The compatibility `run VERSION` command uses the reserved `default`
path, while instance commands resolve a validated stable ID. A missing default
global file is valid; a missing explicit `--config` file is an error.

Mutating or launching operations acquire a non-blocking per-instance
`fcntl.flock` under XDG state. The lock is outside the instance directory so
instance deletion cannot remove the lock while it is held; kernel lock release
makes process termination safe without stale-lock cleanup.

`instance show ID` performs a read-only inspection of metadata, the game
directory, and rebuildable lock-file presence. `instance doctor` scans all
direct children of `instances/`, classifies valid instance IDs, and reports
root-level staging, deletion tombstones, and unexpected entries. Neither
command follows instance symlinks or performs cleanup.

The credential parent is created with mode 0700 where supported; the credential
file is requested/normalized to 0600 where supported.  Permissions are defense
in depth, not a replacement for account security.

`XDG_RUNTIME_DIR` is intentionally not used for Minecraft installation or
state: it is session-scoped and may be deleted on logout.  It may later host
short-lived lock or IPC files only if a concrete need arises.

Phase 2 implements stable instance IDs matching `^[a-z0-9_]{1,64}$` and
reserves `default`. `instance create` requires a Minecraft version, optionally
generates a collision-free ID, and stages `instance.toml` plus `game/` before
finalizing the directory. Metadata-only updates use atomic replacement. The
ID is the directory name and cannot be changed; instance paths are always
`instances/<id>/game/` and cannot be configured in metadata. `run VERSION`
remains a compatibility alias using `default/game/` without implicitly writing
metadata. Downloads, credentials, and caches are shared as in Phase 1.

### Phase 3 and Phase 4A loader and modpack design

Phase 3's Fabric selector, read-only `.mrpack` reader, staged import flow, and
progress reporting are implemented and user-accepted. Phase 4A is also complete
and expands loader metadata and Modrinth imports to Fabric, Forge, and
NeoForge. Vanilla instances
remain valid with schema version 1 metadata. Loader-bearing instances use
schema version 2 and an optional typed `[loader]` table. The adapter alone maps
that metadata to PortableMC selectors: Fabric uses
`fabric:<game-version>:<loader-version>`; Forge and NeoForge use
`forge::<exact-loader-version>` / `neoforge::<exact-loader-version>`, or the
corresponding `<loader>:<game-version>:stable|unstable` selector. Modpack
imports write exact versions; Forge/NeoForge metadata may also use the
stable/unstable selectors. CLI and archive reader never assemble backend
selector strings. Phase 4B is complete and extends `instance create` with an
optional paired `--loader`/`--loader-version` selection, writing only metadata
and an empty instance game directory; PortableMC installs the selected platform
at first launch or dry-run. `instance configure` cannot mutate loader choice,
avoiding implicit file cleanup or cross-loader migration policy.

The `.mrpack` importer is a separate policy/mechanism boundary. The `modpacks`
module inspects only the Modrinth root manifest, validates manifest
dependencies and archive paths, downloads and hash-checks selected client files
into `instances/.<id>.mrpack.tmp-<token>/`, applies `overrides/` then
`client-overrides/`, and atomically renames the complete instance into place.
It acquires the existing per-instance lock, rejects an existing instance before
staging, and retains failed staging evidence if cleanup fails. The adapter
remains responsible for turning loader metadata into PortableMC argv and for
actual loader installation during launch.

## 7. Authentication delegation

PortableMC owns browser/device interaction, OAuth token exchange, session
refresh, and token serialization.  The frontend:

1. passes its state-owned database path through `--msa-db-file`;
2. asks PortableMC to `auth login` without changing its default Azure app ID;
3. lists accounts by parsing only non-secret username/UUID fields; and
4. asks PortableMC to refresh a selected session implicitly during
   `start --auth`.

It does not set `--msa-azure-app-id` in the MVP.  Supplying a custom app
registration introduces ownership, redirect, consent, and policy obligations
that are not required to validate the walking skeleton.  The default PortableMC
application identity remains an upstream dependency and possible failure point.

## 8. Error-handling strategy

Errors are classified at the boundary and presented with an operation-specific,
actionable message:

| Class | Example | CLI behaviour |
| --- | --- | --- |
| Usage/configuration | Invalid version format, mutually exclusive Java settings. | Explain error; non-zero; do not start backend. |
| Local environment | Backend missing/unsupported, unwritable XDG path, no usable Java. | Explain remediation; non-zero. |
| Backend/protocol | Non-zero PortableMC exit, malformed machine record. | Preserve safe user-visible context; identify PortableMC; non-zero. |
| External/service | Login cancelled, network/Microsoft/Mojang failure. | State that it was delegated/backend-reported; non-zero. |
| Game-process | Java/Minecraft exits after launch. | Return failure and point to relevant game/backend output without copying secrets to logs. |

The adapter retains the child exit code in a typed result/exception.  It must
not assume every non-zero exit is an authentication failure, and it must never
include the MSA JSON body, authorization URI, or unbounded subprocess output in
an exception message or log record.  Unknown PortableMC machine records are
not silently reinterpreted.

## 9. Nix packaging strategy

Phase 1 should use a conventional `pyproject.toml` + `src/` Python package,
built with Nixpkgs' `buildPythonApplication` and a minimal PEP 517 backend
(such as setuptools).  Start with only standard-library runtime dependencies;
use pytest and small quality tools in the development shell.

`flake.nix` will pin `nixpkgs` in `flake.lock` and expose, for supported Linux
systems:

- `packages.default`: the frontend wrapped with Nixpkgs `portablemc` on `PATH`;
- `apps.default`: the same executable for `nix run . -- …`;
- `devShells.default`: Python, PortableMC, test/format tools, and Nix tooling
  needed by contributors.

The package wrapper must prefix `PATH` with the exact Nix `portablemc` package,
not rely on a user's profile.  Nixpkgs' PortableMC 5.0.3 wrapper in the
investigated snapshot in turn provides JDK 8/17/21/25 plus the Linux runtime
library paths it declares (GLFW/OpenAL/X11/GL/Vulkan/audio/input).  This makes
Nix packaging the source of reproducible executable dependencies while all
Minecraft downloads and credentials remain under XDG paths.

The Nix wrapper is encouraging evidence of NixOS compatibility, not proof of
successful graphical launch on every driver, desktop, architecture, or game
version.  The flake targets `x86_64-linux`, `aarch64-linux`, and
`aarch64-darwin`; further platforms depend on the upstream PortableMC, JDK,
and Nixpkgs availability for each system.

## 10. Future extension points

- **Listing commands:** `version list` exposes the backend's installed local
  versions, and `instance list` exposes the launcher data-root instance
  directories.  These commands also print resolved paths to make accidental
  XDG/configuration changes visible across shell sessions.
- **Instance manager:** implemented create/list/configure/launch stable IDs;
  resolve an ID to `instances/<id>/`, a dedicated `--mc-dir`, and instance
  metadata while retaining `PortableMCAdapter`.
- **Loader support:** Phase 4A/4B support typed Fabric, Forge, and NeoForge
  metadata through the same PortableMC adapter, including manual zero-mod
  creation. Future loaders require an explicit design and acceptance rather
  than a plugin framework.
- **Mod/modpack management:** Phase 3 imports safe Modrinth `.mrpack` archives
  into staged instance directories before calling the same launch adapter; do
  not fold archive policy or provider APIs into the adapter.
- **Additional user output formats:** add a frontend-owned JSON interface only
  after command semantics are stable; do not promise PortableMC human output as
  a stable API.
- **Concurrency controls:** add a per-game lock after a demonstrated concurrent
  launch/download hazard, not speculatively in the MVP.

These are extension seams, not a plugin framework or commitments to multiple
backends.

## 11. Technical risks and open questions

| Risk or open question | Current mitigation / required validation |
| --- | --- |
| PortableMC v5 CLI/output can change, and Nixpkgs 5.0.3 lags observed upstream 5.0.6. | Pin Nixpkgs; probe version; isolate adapter; test only the pinned v5 contract. Decide an update policy before unpinning. |
| Microsoft authorization or PortableMC's built-in Azure app may be unavailable, rate-limited, or policy-restricted. | Delegate transparently; do not claim a guarantee; perform a user-assisted login test. A custom Azure app is explicitly deferred. |
| NixOS graphics/audio/native library compatibility varies by hardware and driver. | Use the Nixpkgs PortableMC wrapper; manually verify a real graphical launch, audio, and world entry. |
| JVM selection may conflict with a Minecraft version or a user override. | Expose explicit Java/policy controls; rely on PortableMC checks; document Java version in manual tests. |
| Credential database is JSON and may contain refresh/session material. | Store only in XDG state, restrict permissions, exclude it from VCS/logs/tests, and never parse it. |
| Sharing one main directory across instances may have caching/concurrency implications. | Share only PortableMC downloads; per-instance lifecycle and import operations use the existing locks, while loader installation remains delegated to PortableMC. |
| Desired account and game-data sharing policy has not been confirmed. | Proposed default is one launcher-owned account database, shared `portablemc/` downloads, and one game directory per future `instances/<id>/`; obtain product confirmation before implementation. |

## 12. Evidence references

- Local v5 CLI: `portablemc --help`; `portablemc start --help`; `portablemc auth
  --help`; and auth subcommand help, inspected 2026-12-25.
- Local machine-output smoke check: an empty temporary main directory with
  `portablemc --main-dir … --output machine auth list`, inspected 2026-12-25.
- Nix wrapper definition: Nixpkgs 26.11
  `pkgs/by-name/po/portablemc/package.nix`.
- Upstream: <https://github.com/theorzr/portablemc> and
  <https://github.com/theorzr/portablemc/releases>.
