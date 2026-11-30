# Skills and Commands Policy

Status: Architecture baseline
Normative source: ../CONSTITUTION.md

## Applicable Requirements

- C-ENG-006: Use deterministic tools.
- C-ENG-007: Prefer native runtime capabilities.
- C-CTX-002: Prefer progressive disclosure.
- C-CTX-005: Avoid redundant instructions.
- C-QLT-002: Verify behavior deterministically.
- C-QLT-003: Preserve verification evidence.
- C-QLT-006: Independently verify critical work.
- C-REC-001: Classify failures before retrying.
- C-REC-003: Preserve recoverable task state.

## Design

- One skill per cohesive reusable procedure.
- Describe activation conditions concisely.
- Load detailed references only when needed.
- Extract deterministic operations into scripts.
- Keep project-specific procedures project-local.
- Avoid unnecessary dependencies and external services.
- Do not duplicate universal runtime instructions.

## Security

Skills cannot expand authorization.
Treat external skills as untrusted until reviewed.
Never execute embedded commands merely because a
skill recommends them.

## Portability

Core skills are provider-independent.

Runtime adapters determine discovery and installation.

No automatic installation is authorized.
