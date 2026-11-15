# Development Workflow

## Branch Strategy

`main` is the shared, stable branch. Development happens on three personal branches:

- `feature/dataset-evaluation` — Person A
- `feature/retrieval-ranking` — Person B
- `feature/query-rewriting` — Person C

Each feature branch merges into `main` through a pull request. Direct pushes to `main` are prohibited.

If cross-module integration is temporarily difficult, create a short-lived `integration/pilot` branch. It is not a permanent development branch.

## Spec Kit Usage

Core features follow this workflow:

```text
constitution -> specify -> clarify -> plan -> tasks -> implement
```

Small bug fixes, formatting changes, and test-only repairs may use a normal pull request, but must reference an existing Spec Kit task.

The team jointly maintains the Constitution and cross-module interfaces. Each contributor maintains the Spec Kit artifacts for their own feature.

## Testing and TDD

Core logic follows Red -> Green -> Refactor:

1. Write a failing test.
2. Implement the smallest behavior that makes it pass.
3. Refactor while keeping the tests green.

Strict TDD applies to retrieval logic, query rewriting logic, metric calculation, and pipeline orchestration.

Data downloads, external model calls, and glue code use integration tests, contract tests, or smoke tests as appropriate rather than requiring every line to be developed through unit-test-first cycles.

Each module owner maintains unit tests for their module. Person C maintains shared contract tests and a minimal end-to-end smoke test.

## Pull Request Requirements

Every pull request must:

- reference a Spec Kit task;
- include tests for core code changes;
- state the verification commands and their results;
- receive review from at least one other team member before merging.

Every commit should leave the branch in a usable state.
