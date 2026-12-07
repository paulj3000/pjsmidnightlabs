# ADR-0023: Task dependency engine with double-written edges

* Status: Accepted (v0.4)

## Context
Tasks need prerequisites, blocking and related links, parent/child structure, cross-project dependencies inside an
account, cycle detection and enforcement: a task must not become eligible for development (or later dispatch to an
agent) while required prerequisites are incomplete, and overrides must be explicit and audited.

## Options considered
1. **Store prerequisites as a list on the task.** One item, but listing dependents needs a scan of every task, and
   cross-project edges would put one project's ids in another's item without a reverse index.
2. **A graph database or new GSI.** Powerful, but new infrastructure for small graphs.
3. **One edge item per direction in each project's partition, bounded DFS for cycles (chosen).**

## Decision
* An edge "A depends on B" is written in one transaction as `DEP#<A>#<B>` in A's project partition and
  `RDEP#<B>#<A>` in B's project partition (both partitions of the same authenticated account; both project ids are
  checked with `require_project`). Removal deletes both in one transaction.
* Types: `prerequisite` and `blocks` gate the dependent task; `related` never gates. At most 50 dependencies per task.
* Gating: entering `assigned`, `in_development`, `code_review`, `integration` or `ready_for_qa` requires every gating
  prerequisite to be `verified` or `completed`, otherwise `409 dependencies_incomplete`. A user may override only when
  the project policy `allow_dependency_override` is on, with a reason; overrides are written to task history and the
  audit log. Agents, GitHub events and synchronization cannot override.
* Cycles: before adding a gating edge, a depth-first search over gating edges (across projects, bounded to 1,000
  nodes) looks for a path back; a cycle is `409 dependency_cycle` with the path. Parent/child changes reject cycles and
  nesting deeper than 5 levels; milestone `depends_on` uses the same check.
* `dependencies.unsatisfied(account, project, task)` is the single function other modules (transitions, task detail,
  board, future job dispatch) use to decide eligibility.
* The dependency graph endpoint returns nodes, edges (`from` prerequisite, `to` dependent, `satisfied`) and flags
  cross-project nodes; it is bounded and reports `truncated`.

## Consequences
+ Both "what does this task wait for" and "what waits for this task" are single-partition queries.
+ Cross-project edges never leak across accounts.
+ Eligibility for future agent dispatch (v0.5) reuses the same rule.
− Edges are written twice; the transaction keeps them consistent.
− Cycle detection reads edges at write time; very large graphs are bounded and may be refused as too large rather than
  searched exhaustively.
