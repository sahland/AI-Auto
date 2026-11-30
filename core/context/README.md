# Context Architecture

Status: Draft

## Context Layers

- L0: Universal runtime instructions.
- L1: Project and module instructions.
- L2: Task contract.
- L3: On-demand knowledge.
- L4: Execution state and recovery evidence.

## Principles

- Progressive context disclosure.
- No automatic loading of the complete constitution.
- Project knowledge stays project-local.
- Global instructions contain portable behavioral rules.
- Skills contain reusable procedures.
- ADRs contain architectural decisions.
- Project maps provide navigation rather than full documentation.

## Global Instruction Candidate

Source: global.AGENTS.md

This is a deployment template, not an installed instruction file.

Normative source: ../CONSTITUTION.md

Applicable requirements:
- C-CON: authority and scope.
- C-ENG: engineering behavior.
- C-CTX: context management.
- C-AGT: delegation.
- C-SEC: security.
- C-QLT: verification.
- C-REC: recovery.

Execution modes and acceptance outcomes follow
the corresponding constitution sections.

Not all constitutional requirements belong in the global prompt.
Remaining requirements must be implemented through applicable
profiles, skills, adapters, checks or measurement components.

## Deployment

No installation is authorized by this draft.

Native integration must preserve existing configuration,
validate compatibility and support rollback.
