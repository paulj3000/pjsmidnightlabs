"""Aggregates the integration engine's dashboard routes (merged into ``dashboard.handler.ROUTES``).

The public provider webhook (``HEAD|POST /v1/integrations/trello/webhooks/{connectionId}``)
is *not* a dashboard route: it is served by ``integrations.webhook.handler`` on its
own Lambda without the Cognito authorizer.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import conflicts, connections, external_actions, github_issues

INTEGRATION_ROUTES: dict[str, Callable[[Any], dict]] = {}
for _module in (connections, conflicts, external_actions, github_issues):
    for _key, _fn in _module.ROUTES.items():
        if _key in INTEGRATION_ROUTES:
            raise RuntimeError(f"duplicate integration route {_key}")
        INTEGRATION_ROUTES[_key] = _fn
