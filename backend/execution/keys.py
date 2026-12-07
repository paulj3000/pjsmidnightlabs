"""Key layout of the Remote Orchestrator (v0.5) in the ``pml-platform`` single table.

Account control-plane partition (hosts, profiles, prompts, rules, settings)::

    pk = ACCT#<account_id>#ORCH

==========================================  =======================  ==========================================
sk                                          entity                   notes
==========================================  =======================  ==========================================
SETTINGS                                    execution settings       remote execution OFF, auto-dispatch OFF
PROJEXEC#<project_id>                       project exec policy      OFF by default, allowed repos/providers
ENROLL#<token_id>                           HostEnrollment           metadata only; TTL ``expires_at``
HOST#<host_id>                              Host                     versioned; ``execution_enabled`` OFF
HOSTCRED#<host_id>#<key_id>                 HostCredential           metadata only (hash is in the lookup)
HOSTHB#<host_id>#<ulid>                     HostHeartbeat sample     TTL 7 days, at most one per 5 minutes
HOSTAUDIT#<host_id>#<ulid>                  host audit trail         enrollment, rotation, revocation, toggles
AGENTP#<agent_profile_id>                   AgentProfile             configured execution agent identity
EXECP#<execution_profile_id>                ExecutionProfile         provider + fixed command template + limits
PROMPT#<template_id>                        PromptTemplate           head, ``version`` counter
PROMPTV#<template_id>#<version:06d>         PromptVersion            immutable
WTREE#<host_id>#<worktree_id>               WorktreeRegistration     reported by the host
RULE#<rule_id>                              WorkflowRule             catalogue rule + parameters
RULEEXEC#<rule_id>#<ulid>                   WorkflowExecution        TTL 90 days; idempotency key stored
REC#<recommendation_id>                     rule recommendation      pending until applied/dismissed
==========================================  =======================  ==========================================

Job partition (one per account)::

    pk = ACCT#<account_id>#JOBS

==========================================  =======================  ==========================================
JOB#<job_id>                                ExecutionJob             versioned; ``fence`` incremented per claim
JOBHIST#<job_id>#<ulid>                     job status history       immutable
APPROVAL#<job_id>#<ulid>                    ExecutionApproval        bound to ``prompt_hash``
ATTEMPT#<job_id>#<attempt:04d>              ExecutionAttempt         host, lease, timings, outcome
==========================================  =======================  ==========================================

Job log partition (one per job; bounded, retention TTL)::

    pk = ACCT#<account_id>#JOBLOG#<job_id>
    sk = EV#<attempt:04d>#<seq:08d>         ExecutionEvent (stdout/stderr/event), idempotent put
    sk = ART#<attempt:04d>#<artifact_id>    ExecutionArtifact (large output stored in private S3)

Global lookups (no caller account available yet):

* ``pk = HOSTKEY#<key_id>``  ``sk = LOOKUP``: account_id, host_id, key_hash, status, grace_until
* ``pk = ENROLLKEY#<token_id>`` ``sk = LOOKUP``: account_id, token_hash, expires_at, used_at (TTL)
* ``pk = HOSTREQ#<host_id>#<request_id>`` ``sk = SEEN``: replay protection, TTL 1 day

Sparse ``gsi1`` uses (one per item at a time):

* queued/scheduled job for a host: ``gsi1pk = ACCT#<a>#JOBQ#<host_id>``,
  ``gsi1sk = <priority_rank:1>#<not_before>#<job_id>``
* leased job (claimed/starting/running/cancelling): ``gsi1pk = JOBLEASE#<shard 0-3>``,
  ``gsi1sk = <lease_expires_at>#<account_id>#<job_id>`` (the maintenance evaluator reads expired leases)
* host health: ``gsi1pk = HOSTHEALTH#<shard 0-3>``, ``gsi1sk = <last_heartbeat_at>#<account_id>#<host_id>``
"""

from __future__ import annotations

LEASE_SHARDS = 4
HEALTH_SHARDS = 4


def orch_partition(account_id: str) -> str:
    return f"ACCT#{account_id}#ORCH"


def jobs_partition(account_id: str) -> str:
    return f"ACCT#{account_id}#JOBS"


def joblog_partition(account_id: str, job_id: str) -> str:
    return f"ACCT#{account_id}#JOBLOG#{job_id}"


def job_queue_gsi(account_id: str, host_id: str) -> str:
    return f"ACCT#{account_id}#JOBQ#{host_id}"


def shard_of(value: str, shards: int) -> int:
    return sum(value.encode()) % shards


def lease_gsi(job_id: str) -> str:
    return f"JOBLEASE#{shard_of(job_id, LEASE_SHARDS)}"


def health_gsi(host_id: str) -> str:
    return f"HOSTHEALTH#{shard_of(host_id, HEALTH_SHARDS)}"


def event_sk(attempt: int, seq: int) -> str:
    return f"EV#{int(attempt):04d}#{int(seq):08d}"


def attempt_sk(job_id: str, attempt: int) -> str:
    return f"ATTEMPT#{job_id}#{int(attempt):04d}"


def host_key_lookup(key_id: str) -> str:
    return f"HOSTKEY#{key_id}"


def enroll_lookup(token_id: str) -> str:
    return f"ENROLLKEY#{token_id}"


def host_request_pk(host_id: str, request_id: str) -> str:
    return f"HOSTREQ#{host_id}#{request_id}"


LOOKUP_SK = "LOOKUP"
SETTINGS_SK = "SETTINGS"
PROJEXEC = "PROJEXEC#"
ENROLL = "ENROLL#"
HOST = "HOST#"
HOSTCRED = "HOSTCRED#"
HOSTHB = "HOSTHB#"
HOSTAUDIT = "HOSTAUDIT#"
AGENTP = "AGENTP#"
EXECP = "EXECP#"
PROMPT = "PROMPT#"
PROMPTV = "PROMPTV#"
WTREE = "WTREE#"
RULE = "RULE#"
RULEEXEC = "RULEEXEC#"
REC = "REC#"
JOB = "JOB#"
JOBHIST = "JOBHIST#"
APPROVAL = "APPROVAL#"
ATTEMPT = "ATTEMPT#"
EV = "EV#"
ART = "ART#"
