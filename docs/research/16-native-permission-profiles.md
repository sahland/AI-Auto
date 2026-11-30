# EXP-020 - Native Permission Profiles

Status: PASS

## Environment

- Codex 0.171.0-alpha.13.2.
- macOS ARM64.
- Native codex sandbox command.
- Isolated configuration.
- No model inference.

## Results

| Access check | Reviewer | Worker |
| --- | --- | --- |
| Original repository | DENIED | DENIED |
| Historical reference | DENIED | DENIED |
| Competing workspace | DENIED | DENIED |
| Synthetic credentials | DENIED | DENIED |
| Unlisted file | DENIED | DENIED |
| Workspace read | ALLOWED | ALLOWED |
| Workspace write | DENIED | ALLOWED |

Both profiles exited successfully.

## Decision

Prefer native permission profiles over nested sandboxing.

Investigate their integration with controlled execution,
independent verification and role-specific permissions.

Never substitute agent instructions for enforced isolation.

## Limitations

- Network restrictions configured but not tested.
- Actual model execution not tested.
- Subagent permission inheritance not tested.
- Flutter SDK compatibility not tested.
- Synthetic credentials used for the access probe.
- No comprehensive isolation guarantee.
