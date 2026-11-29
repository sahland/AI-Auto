# Stage 00 - Environment Audit

## Status

Audit complete. Repository bootstrap pending initial commit.

## Objective

Establish a reproducible development baseline without
modifying existing AI configurations or working projects.

## Hardware

- Device: MacBookPro18,1
- Architecture: ARM64
- CPU cores: 10
- RAM: 16 GiB
- OS: macOS 27.2.1
- Build: 26B131
- Shell: zsh

## Toolchain

- Embedded Codex CLI: 0.171.0-alpha.13.2
- OpenCode: 1.16.2
- Claude Code: 2.1.220
- Git: 2.50.1
- Python: 3.12.7
- Node.js: 25.8.0
- npm: 11.11.0
- ripgrep: 15.1.0
- jq: 1.7.1-apple
- Homebrew: 7.0.15

## Codex Configuration

- Configured model: gpt-6.1-sol
- Reasoning effort: medium
- Service tier: default
- Global AGENTS.md: empty
- Explicit context window: not configured
- Explicit compaction threshold: not configured
- Explicit tool output limit: not configured
- Explicit sandbox policy: not configured
- Explicit approval policy: not configured
- Project entries: 9
- Plugin entries: 11
- Profiles in base config: 0
- Custom agents in base config: none found

## MCP Inventory

- node_repl: local, default enabled setting
- computer-use: local, explicitly disabled
- unityMCP: remote, default enabled setting

## Skills Inventory

System skills:

- review-agent
- create-statusline
- skill-creator
- skill-installer
- openai-docs
- imagegen

User skills:

- avito-growth
- unslop

## Confirmed CLI Capabilities

Observed in the installed binary help:

- Non-interactive execution
- Non-interactive review
- Configuration profiles V2
- Invocation-level configuration overrides
- Strict configuration validation
- Sandbox selection
- Managed Git worktrees
- Session resume and fork
- Session queue
- Feature inspection
- Experimental app-server and exec-server

Capability semantics and runtime behavior remain
subject to targeted research and verification.

## Decisions

Accepted for the initial stage:

- Keep AI-Auto in an independent local Git repository.
- Preserve existing global AI configurations.
- Do not modify Swiftly or FullBuy.
- Do not install additional dependencies yet.
- Do not invoke agent inference during bootstrap.
- Prefer native runtime capabilities over custom infrastructure.

## Deferred Research

- Effective configuration precedence.
- Desktop and CLI configuration differences.
- Effective permissions and sandbox behavior.
- Active plugins and effective MCP availability.
- Native subagent discovery and configuration.
- Model availability and actual session model selection.
- Context assembly and compaction.
- Token and usage telemetry.

## Verification

- Environment inventory: observed.
- Configuration inventory: observed.
- Embedded CLI version and help: observed.
- Repository initialization: observed.
- Model inference: not performed.
- Runtime behavior: not verified.
- Token optimization: not evaluated.
- Existing project modifications: none performed
  by the supplied bootstrap commands.

## Configuration Fingerprints

SHA-256 fingerprints only. No configuration contents
or authentication credentials are stored here.

- `codex/config.toml`: `ba3823851024eadcd3223c188aa2238b65c33f8216b56154db866cdd3ccaee53`
- `codex/AGENTS.md`: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
- `opencode/opencode.json`: `5b12bea1d35c5052f4f3896c7a716afa1c8ce905b5e6bbf71a7a2d40046850a2`
- `opencode/opencode.jsonc`: `6f98b1c949dc767cff0823a9a72d9ea7b007b5cbc3f41ef20f068b3bcac5c075`

Fingerprints detect changes but are not backups.
A private rollback backup is required before any
future configuration modification.

## Next Stage

Stage 01 - Research Foundation
