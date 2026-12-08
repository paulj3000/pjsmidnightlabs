# Visual QA (v0.7)

Feature `qa.visual_review` (spec §30). Overview: [qa-manager.md](qa-manager.md).

## Off by default

Visual QA runs only when an owner enabled it **for the project** (`PUT /v1/ai/qa/settings`:
`visual_qa_enabled: true` and the project id in `visual_qa_project_ids`). Otherwise the run fails with
`409 ai_visual_qa_not_authorized` before any provider is involved. The web app offers the switch on
`/ai/qa/visual`.

## Private evidence only

* It reviews only evidence records already uploaded to the caller's account for the project
  (`evidence_ids`, optional `expected_evidence_id`, optional `case_id`). Other accounts' evidence is `404 not_found`.
* Evidence is never made public, no URL is created and nothing is uploaded anywhere.
* **No image bytes are sent to any provider in this version**: the engine contract has no image channel. The context
  holds evidence metadata only (file name, content type, size, linked case, run or defect) and, when the owner set
  `visual_qa_include_notes`, the tester's notes (the same setting governs evidence notes in defect analysis and the
  manual QA assistant). The policy item `metric:visual_qa_policy` records
  `image_content_included: false`, which items were skipped and why.

## Provider restriction

Unless `visual_qa_allow_external_providers` is true, the run's route may only use the Simulated provider or an
OpenAI-compatible provider flagged as local. Any other candidate fails the run with
`ai_visual_qa_external_provider` before routing.

## Limits

`visual_qa_max_evidence` (default 5, 1–10) and `visual_qa_max_bytes` (default 5 MB, 1 KB–20 MB). Items over the
limits are skipped and listed in the policy item.

## Output

Observations are either `observation` (what the record says) or `inferred_cause` (an unverified guess) with a category
(visual inconsistency, missing element, layout, overlap, responsive, accessibility, error message, playability,
other). Comparisons between expected and actual evidence, items that need interactive verification and limitations
complete the output. The feature is advisory and creates no recommendations.
