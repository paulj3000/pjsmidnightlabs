"""Key layout of the Universal Integration Engine (v0.4) in the ``pml-platform`` table.

Account-scoped partition (built from the *authenticated* account only)::

    pk = ACCT#<account_id>#INTEG

=========================================  ========================  =========================================
sk                                         entity                    notes
=========================================  ========================  =========================================
CONN#<connection_id>                       ExternalIntegration       provider, status, capabilities, write flags
BIND#<connection_id>#<binding_id>          board/repo binding        external container -> project + mappings
XRES#<connection_id>#<kind>#<external_id>  ExternalResource          mirror + SynchronizationState of one item
XTASK#<project_id>#<task_id>#<conn>#<id>   reverse lookup            task -> external resources
CONFLICT#<conflict_id>                     SynchronizationConflict   open until a user resolves it
SYNC#<sync_id>                             sync run                  time-ordered (ulid) with counts/errors
WHEVT#<connection_id>#<event_id>           webhook dedupe            TTL (``expires_at``) 7 days
=========================================  ========================  =========================================

Global lookup used by the *public* webhook endpoint, which has no caller identity.
The connection id is unguessable (ulid + random) and the request must also carry a
valid provider signature; the lookup only maps a connection id to its account::

    pk = INTEGCONN#<connection_id>   sk = LOOKUP   account_id, provider, status
    gsi1pk = INTEG#ACTIVE            gsi1sk = <connection_id>     (only while auto-sync is on)

``gsi1`` ``INTEG#ACTIVE`` is how the scheduled reconciler finds connections to
reconcile (bounded, paged); it never scans the table.

Credentials are never stored in DynamoDB: each connection has one Secrets Manager
secret named ``<secret_prefix>/integrations/<account_id>/<connection_id>``
(see ``credentials.py``).
"""

from __future__ import annotations


def integ_partition(account_id: str) -> str:
    return f"ACCT#{account_id}#INTEG"


def conn_lookup_pk(connection_id: str) -> str:
    return f"INTEGCONN#{connection_id}"


ACTIVE_GSI = "INTEG#ACTIVE"
LOOKUP_SK = "LOOKUP"

CONN = "CONN#"
BIND = "BIND#"
XRES = "XRES#"
XTASK = "XTASK#"
CONFLICT = "CONFLICT#"
SYNC = "SYNC#"
WHEVT = "WHEVT#"


def xres_sk(connection_id: str, kind: str, external_id: str) -> str:
    return f"{XRES}{connection_id}#{kind}#{external_id}"


def xtask_sk(project_id: str, task_id: str, connection_id: str, external_id: str) -> str:
    return f"{XTASK}{project_id}#{task_id}#{connection_id}#{external_id}"
