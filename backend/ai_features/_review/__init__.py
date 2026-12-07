"""AI Code Review Manager internals (v0.7, PML05; spec sections 35-47). Not a feature module: the leading underscore
keeps the engine's auto-discovery away. The registered features are ``ai_features/review_*.py``; the API routes are
``ai_api/review_routes.py``; the documentation is docs/ai/code-review.md.

Modules:

* ``common``       -- constants, enums and output-schema fragments shared by the review features
* ``diff``         -- unified-diff parser and per-file line maps (the ground truth for source references)
* ``snapshot``     -- authorized source snapshots (GitHub Manager read-only fetch or a supplied diff/files)
* ``store``        -- reviews, snapshots and findings (platform table), materialization and incremental logic
* ``context``      -- context builders of the review features (snapshot -> untrusted data items)
* ``verification`` -- independent engineering verification ledger (section 42)
* ``readiness``    -- advisory AI release readiness on top of the deterministic quality gates (section 43)
* ``templates``    -- AI workflow templates and the integrated lifecycle map (sections 44-45)
* ``reports``      -- code review / security / architecture / readiness reports (section 46)
"""
