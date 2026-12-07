"""Key layout of the ``pml-platform`` single table (v0.2).

Every customer-owned item lives in a partition whose key starts with the
owning account (``ACCT#<account_id>``). Queries are always built from the
*authenticated* account id, so one tenant can never address another tenant's
partition. The only partitions without an account prefix are global
uniqueness/lookup records (GitHub installation ownership and webhook delivery
ids), which hold no customer data beyond the owning account id.

=========================================  ====================================  ==========================
pk                                         sk                                    entity
=========================================  ====================================  ==========================
ACCT#<a>                                   PROJECT#<project_id>                  Project
ACCT#<a>                                   PROJNAME#<lower(name)>                project name uniqueness guard
ACCT#<a>                                   GHINST#<installation_id>              GitHubInstallation
ACCT#<a>                                   REPO#<github_repo_id>                 Repository
ACCT#<a>                                   HOST#<lower(hostname)>                Host
ACCT#<a>                                   DISMISS#<notification_id>             dismissed notification (TTL)
ACCT#<a>#AGENT#<agent_id>                  EXEC#<execution_key>                  AgentExecution
ACCT#<a>#REPO#<repo_id>                    BRANCH#<name>                         GitHubBranch
ACCT#<a>#REPO#<repo_id>                    COMMIT#<sha>                          GitHubCommit
ACCT#<a>#REPO#<repo_id>                    PR#<number:010d>                      GitHubPullRequest
ACCT#<a>#REPO#<repo_id>                    ISSUE#<number:010d>                   GitHubIssue
ACCT#<a>#REPO#<repo_id>                    WORKFLOW#<id>                         GitHub Actions workflow
ACCT#<a>#REPO#<repo_id>                    RUN#<id:020d>                         GitHubWorkflowRun
ACCT#<a>#REPO#<repo_id>                    CHECK#<sha>#<id:020d>                 GitHubCheck run (by head SHA)
ACCT#<a>#REPO#<repo_id>                    SUITE#<sha>#<id:020d>                 GitHubCheck suite (by head SHA)
ACCT#<a>#REPO#<repo_id>                    REVIEW#<pr:010d>#<login>              latest review per reviewer
ACCT#<a>#REPO#<repo_id>                    RELEASE#<id:020d> / TAG#<name>        GitHubRelease / tag
ACCT#<a>#REPO#<repo_id>                    CONTRIB#<login>                       contributor
ACCT#<a>#ACTIVITY                          EVT#<ulid>                            ActivityEvent
ACCT#<a>#ACTIVITY                          DEDUPE#<hash>                         activity de-duplication guard (TTL)
ACCT#<a>#AUDIT                             EVT#<ulid>                            AuditEvent
ACCT#<a>#AIUSAGE                           REFUSED#<request_id>                  AI request refused (v0.5.2, TTL)
GHINST#<installation_id>                   OWNER                                 installation -> account (unique)
GHDELIVERY#<delivery_id>                   DELIVERY                              processed webhook delivery (TTL)
=========================================  ====================================  ==========================

GSI ``gsi1`` is sparse: only installation ownership records set ``gsi1pk``
(``GHINST``) so the scheduled reconciliation can enumerate installations
without scanning the table.
"""

from __future__ import annotations


def acct(account_id: str) -> str:
    return f"ACCT#{account_id}"


def repo_partition(account_id: str, repo_id: int | str) -> str:
    return f"ACCT#{account_id}#REPO#{repo_id}"


def agent_partition(account_id: str, agent_id: str) -> str:
    return f"ACCT#{account_id}#AGENT#{agent_id}"


def activity_partition(account_id: str) -> str:
    return f"ACCT#{account_id}#ACTIVITY"


def audit_partition(account_id: str) -> str:
    return f"ACCT#{account_id}#AUDIT"


def installation_owner(installation_id: int | str) -> str:
    return f"GHINST#{installation_id}"


def delivery(delivery_id: str) -> str:
    return f"GHDELIVERY#{delivery_id}"


def num(value: int, width: int = 10) -> str:
    return str(int(value)).zfill(width)


# The platform table's DynamoDB TTL attribute (amplify/pml/resources.ts ``timeToLiveAttribute``). DynamoDB deletes an
# item only when this attribute holds a NUMBER (epoch seconds); any other attribute or type is ignored.
TTL_ATTRIBUTE = "expires_at"

INSTALLATIONS_GSI = "gsi1"
INSTALLATIONS_GSI_PK = "GHINST"
