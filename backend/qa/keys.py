"""Key layout of the QA Manager (v0.3) inside the ``pml-platform`` single table.

All QA data for one project lives in one partition built from the
*authenticated* account and a validated project id::

    pk = ACCT#<account_id>#QA#<project_id>

so a request can never address another tenant's (or another project's) data.
Sort keys:

=================================  ===============================  ===================================
sk                                 entity                           notes
=================================  ===============================  ===================================
SETTINGS                           QASettings                       project QA policy + gate defaults
SEQ#defect                         defect number sequence           atomic counter (DEF-<n>)
PLAN#<plan_id>                     TestPlan                         optimistic concurrency (version)
PLANCASE#<plan_id>#<case_id>       TestPlanCase                     position, pinned case version
CASE#<case_id>                     TestCase                         current head, version counter
CASEV#<case_id>#<version:06d>      TestCaseVersion                  immutable snapshot
RUN#<run_id>                       TestRun                          run ids are time-ordered
EXEC#<run_id>#<case_id>            TestExecution                    step results embedded (TestStepResult)
EXECHIST#<run_id>#<ulid>           execution correction audit       immutable
DEFECT#<defect_id>                 Defect
DEFHIST#<defect_id>#<ulid>         DefectHistory                    immutable status/field history
EVID#<evidence_id>                 EvidenceAttachment               object lives in the private S3 bucket
AREPORT#<report_id>                AutomatedTestReport              report ids are time-ordered
ASUITE#<report_id>#<n:04d>         AutomatedTestSuite
ARESULT#<report_id>#<n:06d>        AutomatedTestResult              capped per report
RRULE#<rule_id>                    RegressionRule
RREC#<rec_id>                      RegressionRecommendation         time-ordered
RC#<rc_id>                         ReleaseCandidate                 commits + gate configuration
ASSESS#<rc_id>#<assessment_id>     readiness assessment             QualityGateResult list embedded
APPROVAL#<rc_id>#<approval_id>     QAApproval                       immutable, audited
=================================  ===============================  ===================================

Entities listed in the data model as separate types but stored embedded:
QualityGate (inside ``RC#`` ``gates``), QualityGateResult (inside ``ASSESS#``
``results``), TestStepResult (inside ``EXEC#`` ``steps``).

Cross-project lookups use the existing sparse ``gsi1`` (additive, no table
change):

* defects assigned to an agent: ``gsi1pk = ACCT#<a>#QAAGENT#<agent_id>``,
  ``gsi1sk = DEFECT#<defect_id>``
* plans with an assigned agent tester: same gsi1pk, ``gsi1sk = PLAN#<plan_id>``
  (a plan carries at most one gsi entry: the first agent tester)

Idempotency records for automated QA ingestion live in the accounts table
(``IDEMP#qa#...``), like ``/v1/report``.
"""

from __future__ import annotations


def qa_partition(account_id: str, project_id: str) -> str:
    return f"ACCT#{account_id}#QA#{project_id}"


def qa_agent_gsi(account_id: str, agent_id: str) -> str:
    return f"ACCT#{account_id}#QAAGENT#{agent_id}"


def version_sk(case_id: str, version: int) -> str:
    return f"CASEV#{case_id}#{int(version):06d}"


SETTINGS_SK = "SETTINGS"
DEFECT_SEQ_SK = "SEQ#defect"

# Sort-key prefixes, one per entity (see the table above).
PLAN = "PLAN#"
PLANCASE = "PLANCASE#"
CASE = "CASE#"
CASEV = "CASEV#"
RUN = "RUN#"
EXEC = "EXEC#"
EXECHIST = "EXECHIST#"
DEFECT = "DEFECT#"
DEFHIST = "DEFHIST#"
EVID = "EVID#"
AREPORT = "AREPORT#"
ASUITE = "ASUITE#"
ARESULT = "ARESULT#"
RRULE = "RRULE#"
RREC = "RREC#"
RC = "RC#"
ASSESS = "ASSESS#"
APPROVAL = "APPROVAL#"
