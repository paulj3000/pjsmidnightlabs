"""Amazon SES adapter for optional email notifications (the only module that talks to SES).

Uses the SES v2 ``SendEmail`` API with ``FromEmailAddressIdentityArn`` so the call is authorised against the one
identity the owner configured (IAM: ``ses:SendEmail`` on that identity ARN only). Plain-text messages only.

Errors are reduced to an AWS error *code* and a transient flag; messages are never logged or stored because
SES error messages can contain email addresses.
"""

from __future__ import annotations

import os
from typing import Protocol

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

TRANSIENT_CODES = frozenset(
    {
        "Throttling",
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailable",
        "InternalFailure",
        "InternalServiceError",
        "RequestTimeout",
        "LimitExceededException",  # sending rate exceeded: retry later
    }
)


class EmailSendError(Exception):
    def __init__(self, code: str, transient: bool) -> None:
        super().__init__(code)
        self.code = code[:80]
        self.transient = transient


class EmailAdapter(Protocol):
    def send(self, *, sender: str, identity_arn: str, to: str, subject: str, text: str) -> str: ...


class SesEmailAdapter:
    def __init__(self, region: str | None = None, configuration_set: str | None = None) -> None:
        import boto3

        self._client = boto3.client(
            "sesv2",
            region_name=region or None,
            config=Config(retries={"max_attempts": 2, "mode": "standard"}, connect_timeout=3, read_timeout=10),
        )
        self._configuration_set = configuration_set or None

    def send(self, *, sender: str, identity_arn: str, to: str, subject: str, text: str) -> str:
        kwargs = {
            "FromEmailAddress": sender,
            "FromEmailAddressIdentityArn": identity_arn,
            "Destination": {"ToAddresses": [to]},
            "Content": {
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": text, "Charset": "UTF-8"}},
                }
            },
        }
        if self._configuration_set:
            kwargs["ConfigurationSetName"] = self._configuration_set
        try:
            resp = self._client.send_email(**kwargs)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code") or "ClientError")
            raise EmailSendError(code, code in TRANSIENT_CODES) from None
        except BotoCoreError as exc:
            raise EmailSendError(type(exc).__name__, True) from None
        return str(resp.get("MessageId") or "")


_adapter: EmailAdapter | None = None


def get_adapter() -> EmailAdapter:
    global _adapter
    if _adapter is None:
        _adapter = SesEmailAdapter(
            region=(os.environ.get("PML_EMAIL_REGION") or "").strip() or None,
            configuration_set=(os.environ.get("PML_EMAIL_CONFIGURATION_SET") or "").strip() or None,
        )
    return _adapter


def set_adapter(adapter: EmailAdapter | None) -> None:
    """Test seam (``None`` resets to the SES adapter on next use)."""
    global _adapter
    _adapter = adapter
