"""Azure OpenAI adapter: the v1 GA Responses API on ``https://<resource>.openai.azure.com/openai/v1`` (or
``.services.ai.azure.com``) with the ``api-key`` header; ``model`` is the owner's deployment name.

NOT VERIFIED against the real service: request/response mapping follows the Microsoft Learn v1 API documentation and
is unit-tested with recorded responses only."""

from __future__ import annotations

import re
from typing import Any

from ai_engine import http
from ai_engine.errors import ProviderError
from ai_engine.providers.base import ProviderCredential
from ai_engine.providers.openai import OpenAIProvider

ENDPOINT_RE = re.compile(r"^https://[a-z0-9][a-z0-9-]{1,62}\.(openai\.azure\.com|services\.ai\.azure\.com)/?$")


def validate_endpoint(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not ENDPOINT_RE.match(text):
        raise http.UnsafeEndpoint("The Azure endpoint must look like https://<resource>.openai.azure.com (no path).")
    return text.rstrip("/")


class AzureOpenAIProvider(OpenAIProvider):
    name = "azure_openai"
    verified = False
    notes = "Implemented from Microsoft documentation (v1 Responses API); not verified against the real service."

    def _headers(self, credential: ProviderCredential) -> dict[str, str]:
        if not credential.api_key:
            raise ProviderError("No API key is configured.", provider=self.name, kind="auth")
        return {"api-key": credential.api_key}

    def base_url(self, credential: ProviderCredential) -> str:
        try:
            endpoint = validate_endpoint(credential.options.get("endpoint"))
        except http.UnsafeEndpoint as exc:
            raise ProviderError(str(exc), provider=self.name, kind="invalid_request") from exc
        return f"{endpoint}/openai/v1"
