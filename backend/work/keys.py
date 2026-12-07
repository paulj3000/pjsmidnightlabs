"""Key layout of the Task Manager (v0.4) inside the ``pml-platform`` single table.

All work-management data for one project lives in one partition built from the
*authenticated* account and a validated project id::

    pk = ACCT#<account_id>#WORK#<project_id>

so a request can never address another tenant's (or another project's) data.

=====================================  ========================  ============================================
sk                                     entity                    notes
=====================================  ========================  ============================================
SETTINGS                               TaskWorkflow              project workflow policy (versioned)
SEQ#task / SEQ#req / SEQ#ms            number sequences          atomic counters: TASK-<n>, REQ-<n>, MS-<n>
TASK#<task_id>                         Task                      optimistic concurrency (``version``)
TASKHIST#<task_id>#<ulid>              TaskHistory               immutable: field changes, transitions, overrides
TASKCMT#<task_id>#<ulid>               TaskComment               immutable
DEP#<task_id>#<prereq_task_id>         TaskDependency            edge stored with the dependent task
RDEP#<prereq_task_id>#<task_id>        reverse edge              stored in the *prerequisite's* project partition
CORR#<defect_id>                       corrective-task claim     conditional put: one corrective task per defect
REQ#<requirement_id>                   Requirement               head, ``version`` counter
REQV#<requirement_id>#<version:06d>    RequirementVersion        immutable snapshot of content fields
REQHIST#<requirement_id>#<ulid>        requirement history       immutable status changes
MS#<milestone_id>                      Milestone                 optimistic concurrency
VIEW#<view_id>                         saved task view           filters only (no data)
=====================================  ========================  ============================================

Embedded rather than separate items: TaskAssignment (``assigned_developer``,
``assigned_agent_id``, ``assigned_agent_group`` on the task), TaskExternalReference
(``external_refs`` list on the task, mirrored by ``integrations`` XRES items),
RequirementTask (``requirement_ids`` on the task; the reverse view is computed by a
bounded read of the project's tasks).

Cross-project lookups use the existing sparse ``gsi1`` (additive, no table change):

* tasks assigned to an agent: ``gsi1pk = ACCT#<a>#TASKAGENT#<agent_id>``,
  ``gsi1sk = TASK#<project_id>#<task_id>``

Reads that filter or sort in memory are bounded by ``common.MAX_ITEMS_LOADED``.
"""

from __future__ import annotations


def work_partition(account_id: str, project_id: str) -> str:
    return f"ACCT#{account_id}#WORK#{project_id}"


def task_agent_gsi(account_id: str, agent_id: str) -> str:
    return f"ACCT#{account_id}#TASKAGENT#{agent_id}"


def req_version_sk(requirement_id: str, version: int) -> str:
    return f"REQV#{requirement_id}#{int(version):06d}"


SETTINGS_SK = "SETTINGS"
TASK_SEQ_SK = "SEQ#task"
REQ_SEQ_SK = "SEQ#req"
MS_SEQ_SK = "SEQ#ms"

TASK = "TASK#"
TASKHIST = "TASKHIST#"
TASKCMT = "TASKCMT#"
DEP = "DEP#"
RDEP = "RDEP#"
CORR = "CORR#"
REQ = "REQ#"
REQV = "REQV#"
REQHIST = "REQHIST#"
MS = "MS#"
VIEW = "VIEW#"
