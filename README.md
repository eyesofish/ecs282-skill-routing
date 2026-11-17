# ecs282-skill-routing
ECS 282 shared project

Skill retrieval (Person B): BM25, multilingual E5 and Hybrid RRF.

- [Provisional interface and cache contract](docs/skill-retrieval.md)
- [Installation, usage, A/C integration and latency benchmarks](docs/retrieval-usage.md)
- [Actual real-model validation and small-fixture latency results](docs/retrieval-validation.md)

No real dataset or model cache is included in version-controlled artifacts.
Tests use explicitly synthetic fixtures, with opt-in integration tests for
a local real E5 model; real-data compatibility remains unverified.

Run existing-environment tests without model downloads:

```sh
python3 -m unittest discover -s tests -v
```
