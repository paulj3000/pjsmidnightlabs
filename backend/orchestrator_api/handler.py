"""Lambda entry point of the host-facing Orchestrator API (hosts workstream owns this file).

Routes come from ``host_routes.ROUTES`` and ``job_routes.ROUTES``. Every route except
``POST /v1/orchestrator/register`` (enrollment-token auth) authenticates with ``auth.authenticate_host``.
"""

from __future__ import annotations


def handler(event, context):  # pragma: no cover - implemented by the hosts workstream
    raise NotImplementedError
