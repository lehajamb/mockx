Closes #<issue-number>

## Change and design

<!-- Describe the change and its scope. For a consequential choice, name the consumer, the outcome they rely on, the evidence you inspected or measured, and why that evidence supports the chosen implementation. -->

```mermaid
flowchart LR
    A["Affected entry point"] --> B["Changed behavior or component"] --> C["Observable result"]
```

<!-- Replace the example nodes and edges with the actual flow. For tooling or documentation, diagram the workflow it affects. -->

## Acceptance evidence

| Issue criterion | Evidence at the observable boundary |
| --- | --- |
| <criterion> | <test, comparison, or artifact and what it showed> |

## Validation

| Exact command and environment | Result | What it verified |
| --- | --- | --- |
| <targeted, full suite, applicable CTest, or unchanged example smoke> | <passed, failed, or skipped with reason> | <behavior or consumer exercised> |

<!-- Add rows for the checks run. Identify missing or skipped checks and their impact. For a hot path, give build and revisions, machine, workload/seed and units, base/head measurements, and a separate capacity verdict. If approval is needed, document the reproduction, expected/actual behavior, proposal and rationale here and keep this PR in draft. -->
