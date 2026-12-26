# my-mc-launcher roadmap

## Guiding rule

Each phase must leave a usable, tested increment.  Do not begin a later phase
because its architecture is imaginable; begin it when the preceding acceptance
criteria are met and its user value is needed.

## Phase 0 — Investigation and design (current)

**Goal:** establish a verified v5 PortableMC integration boundary and a minimal
MVP plan without writing launcher functionality.

**Deliverables:**

- `docs/requirements.md`
- `docs/architecture.md`
- this roadmap
- `AGENTS.md`

**Done when:** the documents distinguish inspected facts from design decisions
and open risks.  No implementation, credentials, generated game data, or VCS
commit is part of this phase.

## Phase 1 — Walking-skeleton MVP

**Goal:** `nix build` produces a CLI that can delegate real authentication and
vanilla launch to Nix-packaged PortableMC while keeping mutable data outside the
Nix store.

### Implementation tasks and dependencies

```text
1 project skeleton ─┬─> 2 paths/config/models ─> 3 PortableMC adapter ─> 4 CLI
                    │             │                       │                 │
                    │             └─> 5 unit tests ───────┴─────────────────┤
                    └─> 6 Nix flake/package wrapper ────────────────────────┤
                                                                              ▼
                                                              7 automated checks
                                                                              ▼
                                                              8 user-assisted E2E
```

| # | Task | Deliverable | Depends on |
| --- | --- | --- | --- |
| 1 | Create a minimal Python `src/` layout, `pyproject.toml`, entry point, and test layout. | Installable CLI skeleton; `--help` and `--version`. | Phase 0 approval. |
| 2 | Implement immutable XDG path resolution, `--main-dir`/`--config`, basic TOML settings, staged configuration precedence, the bootstrap `default` instance path, and `LaunchSpec`. | Unit-tested policy layer with no subprocess calls. | 1. |
| 3 | Implement the PortableMC v5 adapter. | Central argv construction; interactive login/launch execution; strict machine parser for account list; typed safe failures. | 2. |
| 4 | Wire `account login`, `account list`, `version list`, `instance list`, and `run VERSION` including account, Java, JVM argument, and dry-run options. | User-facing MVP commands with resolved-path diagnostics. | 3. |
| 5 | Add focused automated tests using temporary directories and a fake PortableMC executable. | Tests for paths, config, argv, output grammar, exits, and secret redaction. | 2, 3, 4 as applicable. |
| 6 | Add `flake.nix`/lockfile and package wrapper. | `packages.default`, `apps.default`, `devShells.default`; PortableMC is available without user PATH setup. | 1; coordinate with 3 for binary injection. |
| 7 | Run local automated validation. | Passing Python tests, formatter/linter if configured, `nix flake check`, `nix build`, and `nix run . -- --help`. | 4, 5, 6. |
| 8 | Perform manual real-environment acceptance with the user. | Recorded results for login, account reuse, dry install, graphical launch, and game-world entry. | 7 and user availability. |

### Phase 1 test and acceptance plan

**Automated (no credentials, no network required except Nix input acquisition):**

- path defaults plus `--main-dir` and XDG overrides resolve to the documented layout;
- `version list` reports the versions in the selected PortableMC main
  directory, and `instance list` reports the selected launcher data root;
- default/explicit `--config` file handling, staged config precedence, and
  invalid mutually exclusive Java choices are tested;
- the adapter passes an argv sequence, never a shell command;
- account-list tabular records parse correctly and malformed/unknown records
  fail safely;
- child exit status and backend absence are mapped to non-zero frontend exits;
- logs/errors redact configured sensitive patterns and never read a credential
  file;
- `nix build`, `nix flake check`, and `nix run . -- --help` succeed.

**Manual, user-assisted (must be recorded as not run until actually done):**

1. Run `my-mc-launcher account login` and complete Microsoft browser flow.
2. Run `my-mc-launcher account list`; confirm the expected non-secret identity.
3. Run `my-mc-launcher run VERSION --account ACCOUNT --dry`; confirm expected
   installation paths and no game process.
4. Run the corresponding non-dry command on a graphical Linux/NixOS session;
   confirm Minecraft reaches the main menu and can create or enter a world.
5. Close the game and launch again with the same account; confirm PortableMC
   reuses/refreshes the cached session without a new login when still valid.
6. Inspect paths and logs without exposing their contents: verify runtime data
   is outside `/nix/store`, and credential material is neither versioned nor
   logged.

A login, display, driver, or Microsoft service failure is a test result to
investigate—not a reason to mark the criterion passed.

## Phase 2 — Instance management

**Goal:** replace the single MVP `instances/default` bootstrap policy with
explicit, ID-addressed instances while preserving the adapter contract.

**Potential deliverables:**

- an `instance create` operation accepting a validated optional user-supplied
  ID or generating a collision-free ID;
- `instance list`, `instance configure ID`, and `instance launch ID` commands;
- persistent instance metadata and per-instance configuration at
  `instances/<id>/instance.toml`;
- a dedicated `instances/<id>/game/` directory per instance, with shared
  `portablemc/` download resources;
- migration of the MVP `default` instance and concurrency policy if warranted.

Minecraft version is an instance setting, not a substitute for the instance ID.
The detailed ID grammar and human display-name policy require a Phase 2 design
review before implementation.

**Entry criteria:** Phase 1 manual launch succeeds and the desired sharing model
for downloads/accounts is agreed.

## Phase 3 — Mod-loader and modpack workflow

**Goal:** expose selected PortableMC loader syntax through validated frontend
commands, then add deliberate modpack import/install/update policy.

**Potential deliverables:** typed version selectors, loader compatibility tests,
modpack metadata/lockfile design, transactional update/rollback requirements.

**Entry criteria:** instance semantics are stable.  Content API integration is
not started merely because PortableMC can launch a loader.

## Phase 4 — Content management and UX

**Goal:** consider Modrinth/CurseForge integration, dependency resolution,
content storage, richer automation, and only then a TUI/GUI if it solves a
validated workflow problem.

**Entry criteria:** explicit provider, licensing, API, security, and rollback
requirements.  This phase requires a separate design review because its data
and update semantics are materially more complex than the MVP.
