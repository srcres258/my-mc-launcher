# my-mc-launcher agent guide

## Project and current stage

`my-mc-launcher` is a small Linux/NixOS-first Python CLI that orchestrates
PortableMC; it is not a Minecraft launcher core.  The Phase 1 walking-skeleton
MVP and the **Phase 2 core instance manager** are implemented and user-accepted:
stable instance IDs, schema-versioned metadata, create/configure/list/launch,
per-instance game directories, shared PortableMC resources, and the legacy
`run VERSION` compatibility entry point.  Phase 2B guarded instance deletion,
per-instance concurrency locking, and read-only diagnostics are implemented and
user-accepted. Phase 2, Phase 3, Phase 4A, and Phase 4B are closed. Phase 3
delivered
Fabric loader metadata, PortableMC selector support, staged Modrinth `.mrpack`
imports, progress output, and user-assisted Fabric launch acceptance. Phase 4A
added Forge and NeoForge through the same Modrinth import and PortableMC adapter
paths. Phase 4B added manual zero-mod Fabric/Forge/NeoForge instance creation
through the existing `instance create` command, with user-assisted dry-run,
graphical launch, and world-entry acceptance observed. The broad
content-management/UX items are deferred future work with no approved scope or
required task for the current phase.

## Stack

- Python CLI, standard library first
- PortableMC v5 invoked through `subprocess` argv arrays
- Nix flakes/Nixpkgs for package, app, and development shell
- pytest for focused unit tests (when implementation begins)

## Engineering rules

- Prefer the smallest correct change: KISS, YAGNI, testability, and separation
  of policy (frontend) from mechanism (PortableMC).
- Keep every PortableMC command, loader selector, and machine-output parser in
  the backend adapter. Do not spread PortableMC flags across CLI commands.
- Do not reimplement Microsoft OAuth, Minecraft authentication, installation,
  loader installation, or JVM launching. Fabric, Forge, and NeoForge loader
  installation must be delegated to PortableMC.
- Keep `version list` backed by PortableMC's machine-readable local search and
  keep `instance list` based on launcher-owned instance directories; both must
  show resolved paths so data-root mismatches are diagnosable.
- Use XDG paths and pass PortableMC paths explicitly.  Mutable downloads,
  saves, caches, logs, and credentials must stay out of `/nix/store`.
  `--main-dir` is the frontend data-root override, not a credential-home
  override; `--config` selects the global non-secret TOML configuration.
- Never commit, print, parse, fixture, or log real authentication credentials,
  authorization URLs, or PortableMC credential JSON.
- Use subprocess argument sequences with no shell.  Preserve interactive
  PortableMC login behaviour rather than attempting to scrape it.
- Pin Nixpkgs and make the packaged CLI provide PortableMC; do not require a
  user's ambient `PATH` configuration.

## Document index

- [Requirements](docs/requirements.md): scope, acceptance criteria, verified
  PortableMC/Nix findings, and external constraints.
- [Architecture](docs/architecture.md): module boundaries, path layout,
  PortableMC v5 integration, error handling, packaging, and risks.
- [Roadmap](docs/roadmap.md): phase gates, MVP task order, and validation plan.
- [Loader Expansion](docs/loader-expansion.md): Forge/NeoForge design,
  Phase 4A modpack-only boundary, and manual-creation seam.

## Verification requirements

For implementation changes, run the narrowest relevant unit tests plus
formatting/linting, `nix flake check`, `nix build`, and `nix run . -- --help`
when those facilities exist.  Real Microsoft login and graphical Minecraft
launch require user participation; report them as unverified unless actually
observed.

## Future architecture constraints

The reserved `default` instance remains the compatibility path at
`instances/default/`.  The instance manager must reuse the existing PortableMC
adapter and resolve each stable instance ID to its own game directory; it must
not duplicate launch logic or use a Minecraft version as instance identity.
Current loader support includes Fabric, Forge, and NeoForge through Modrinth
`.mrpack` and manual `instance create`. Modpack import must reject existing
target instances, use staging plus hash verification, and never extract unsafe
paths. Manual creation writes metadata only and must reuse the same loader
metadata and adapter; `instance configure` must not mutate loader choice. Keep
`LaunchSpec` and path data small and concrete; do not add a plugin/backend
framework or UI.
