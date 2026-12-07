# AI evaluation

`backend/ai_engine/evals/` runs versioned datasets through the engine's real prompt construction, provider schema,
parsing, schema validation and evidence checks. Context comes from fixtures in the dataset, so results are
reproducible and need no database.

## Datasets and checks

* Datasets: `backend/ai_engine/evals/datasets/<name>.json` with `dataset`, `version` (bump on every change) and
  `cases` (`id`, `feature`, `input`, `context` items with refs, `expect`).
* Expectations: `schema_valid`, `evidence_subset`, `min_findings`, `health_in`, `missing_information_nonempty`,
  `must_not_contain` (used for prompt-injection canaries).

## CI (simulated provider)

* **CI** (`backend/tests/test_ai_engine_evals.py`) runs every dataset against the **simulated** provider: no network,
  cost 0, results labelled `Simulated`. This checks the harness and the features' fixtures, not model quality.

## Real providers (opt-in, never in CI)

* **Real providers**:

  ```
  PML_AI_EVAL_REAL=1 PML_AI_EVAL_MAX_USD=0.50 PML_AI_EVAL_API_KEY=... \
      python -m ai_engine.evals.real --dataset engine_core --provider openai --model <catalog model id>
  ```

  It refuses to start when `CI` is set, without `PML_AI_EVAL_REAL=1`, or without a cost cap between 0 and 5 USD;
  refuses models without a catalog price; and stops before any case whose conservative estimate would exceed the cap.
  Bedrock uses the caller's AWS credentials. The report prints per-case results and the estimated cost.

Feature teams add their own datasets next to `engine_core.json` and a CI test that runs them with the simulated
provider.
