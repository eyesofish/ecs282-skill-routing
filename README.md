# ecs282-skill-routing
ECS 282 shared project

Skill retrieval (Person B): BM25, multilingual E5 and Hybrid RRF.

- [Current B Python handoff and A/C contracts](docs/B_HANDOFF.md)
- [Full-corpus dev results](docs/person-b-full-results.md)
- [Interface and cache contract](docs/skill-retrieval.md)
- [Installation, usage, A/C integration and latency benchmarks](docs/retrieval-usage.md)
- [Actual real-model validation and small-fixture latency results](docs/retrieval-validation.md)

No real dataset or model cache is included in version-controlled artifacts.
Unit tests use synthetic fixtures, with opt-in integration tests for a local
real E5 model. Full-data scripts use A's pinned 79,141-skill library and dev
queries; raw data, models, vectors and temporary predictions stay ignored.

Run existing-environment tests without model downloads:

```sh
python3 -m unittest discover -s tests -v
```

After the pinned full-data cache is built, a minimal Python-side example is:

```sh
.venv/bin/python -B -m scripts.project_python -m examples.person_b_search \
  --method rrf --query 'Calculate mass from a mesh and material density'
```

This calls the real Python retriever. C's formal Go/Python adapter and query
rewriter are separate external work; Go invocation has not been validated.
