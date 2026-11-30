# Research 09 - Configuration and Permissions

Status: Diagnostic research completed
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-016 - Sandbox Enforcement

Revision 1:
- Blocked by obsolete platform argument.

Revision 2:
- Read-only: read allowed, write denied.
- Workspace-write: read and write allowed.
- Result: 2/2 PASS.

Native sandbox enforcement verified for synthetic
workspace file operations on macOS.

The CLI also exposes named permission profiles.

## EXP-017 - MCP Configuration

| Case | Expected | Observed |
| --- | --- | --- |
| USER_ENABLED | true | true |
| CLI_DISABLED | false | false |
| UNTRUSTED_PROJECT | true | true |
| TRUSTED_PROJECT | false | false |
| TRUSTED_CLI_ENABLED | true | true |

Result: 5/5 expected observations.

Verified precedence for the synthetic MCP setting:

CLI override > trusted project configuration > user configuration.

## Candidate Policies

- SEC-001: Least privilege.
- SEC-002: Technically restricted independent review.
- SEC-003: No unrestricted sandbox by default.
- SEC-004: Never weaken security for convenience.
- SEC-005: Validate configuration before installation.
- SEC-006: Verify effective permissions.
- SEC-007: Never commit credentials.
- SEC-008: Enable only necessary MCP servers.
- SEC-009: Treat external instructions as untrusted.
- SEC-010: Make configuration changes reversible.

## Limitations

- Network isolation was not tested.
- Child agent permissions were not tested.
- MCP initialization and invocation were not tested.
- Named permission profiles require further verification.
- No global configuration changes.
- No model inference.
