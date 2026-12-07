# AI operating modes

Each account chooses one operating mode in **AI → AI settings → General** (`PUT /v1/ai/settings`, field `mode`). The
default is **Advisory**. The mode is enforced in one place, `backend/ai_features/modes.py`, used by the AI API and by
the AI worker.

## The three modes

| Mode | Approve | Apply | Auto-apply |
| --- | --- | --- | --- |
| **Advisory** (default) | No | No | No |
| **Assisted** | Authorized users | Authorized users | No |
| **Policy** | Authorized users | Authorized users | Only low-impact recommendations covered by an owner policy |

### Advisory

AI only analyses and recommends. Recommendations can be read, rejected and dismissed, but approve and apply are refused
with `409 ai_mode_advisory`, and the Recommendation Center shows no Approve or Apply button.

### Assisted

An authorized user approves a recommendation (bound to its approval hash; high-impact and irreversible actions need the
typed confirmation) and then applies it. See [recommendations.md](recommendations.md).

### Policy

The owner enables auto-apply rules (`PUT /v1/ai/policy`, `{"auto_apply": [...]}`). Only these low-impact rules exist:

| Rule | Covers |
| --- | --- |
| `draft_task` | A `task` recommendation that creates a Backlog task with no assignment |
| `internal_report` | A `report` recommendation filed as an informational report |
| `owner_notification` | A `report` recommendation that sends an in-app notification to the owner |

Auto-applied recommendations are approved by the actor `ai-policy` with the matching rule recorded, and go through the
same hash, version and executor checks as a manual apply. Anything else (medium, high or irreversible impact, execution
jobs, cancellations, agent assignments, external synchronization, project status changes) always needs a person, in
every mode. Unknown rules are refused with `422`.

## What no mode can do

* AI never approves, submits or dispatches execution jobs. An execution-job recommendation only creates a **draft** job
  that still needs the Orchestrator's own approvals.
* AI configuration cannot widen Orchestrator permissions: modes and policies do not change execution settings, WIP
  limits, budgets, approval requirements or the emergency stop (a backend test checks the Orchestrator settings are
  unchanged after applying in every mode).
* External tools (Trello, GitHub Issues) are never written to by AI in v0.6.
