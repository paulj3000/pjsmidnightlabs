"""Cognito PostConfirmation trigger: provision a private account for each verified user."""

from __future__ import annotations

import logging

from accounts.service import provision_account
from shared.logs import get_logger, log

logger = get_logger("post_confirmation")


def handler(event, context):
    trigger = event.get("triggerSource", "")
    # Only provision on sign-up confirmation, not on forgotten-password confirmation.
    if trigger == "PostConfirmation_ConfirmSignUp":
        attrs = (event.get("request") or {}).get("userAttributes") or {}
        sub = attrs.get("sub")
        if sub:
            account = provision_account(sub, email=attrs.get("email"), display_name=attrs.get("name"))
            log(logger, logging.INFO, "account provisioned", account_id=account["account_id"])
    return event
