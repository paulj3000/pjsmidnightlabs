"""Provider-neutral request/response types shared by the adapters and the engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STOP_REASONS = ("complete", "length", "tool_call", "content_filter", "refusal", "context_overflow", "error")


@dataclass(frozen=True)
class Capabilities:
    """What an adapter (and the model behind it) can do. ``verified`` is False for adapters implemented from the
    provider's documentation but never exercised against the real service."""

    provider: str
    text: bool = True
    structured_output: bool = True
    tools: bool = False  # the engine never sends tools; reported for completeness
    streaming: bool = False  # the engine does not stream in v0.6
    reasoning: bool = False
    token_accounting: bool = True
    usage_reporting: bool = True
    cost_reporting: bool = False  # no provider here reports money; cost is calculated from tokens and prices
    embeddings: bool = False
    image_input: bool = False
    context_window: int | None = None
    max_output_tokens: int | None = None
    verified: bool = False
    simulated: bool = False
    notes: str = ""

    def public(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class Usage:
    """Normalized token usage. ``input_tokens`` EXCLUDES cache reads/writes (they are separate fields) for every
    provider; adapters convert (OpenAI reports cached tokens inside ``input_tokens``)."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    reported: bool = True  # False when the provider returned no usage (the reservation is then used)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read_tokens + self.cache_write_tokens

    def public(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
            "reported": self.reported,
        }


@dataclass(frozen=True)
class Message:
    role: str  # "user" | "assistant"
    text: str


@dataclass
class GenerateRequest:
    """One provider call. ``system`` is the trusted instruction channel; ``messages`` carry the (delimited) data.
    ``output_schema`` (provider-safe copy) requests native structured output; ``None`` means plain text."""

    model: str
    system: str
    messages: list[Message]
    max_output_tokens: int
    output_schema: dict[str, Any] | None = None
    schema_name: str = "result"
    timeout_seconds: float = 120.0
    metadata: dict[str, str] = field(default_factory=dict)  # non-sensitive tags (run id, feature)
    simulation: dict[str, Any] | None = None  # simulated provider only: fixture inputs


@dataclass
class GenerateResponse:
    text: str
    usage: Usage
    stop_reason: str
    model: str
    provider: str
    latency_ms: int = 0
    simulated: bool = False
    structured: bool = False  # True when the provider enforced the schema natively
    tool_call_attempted: bool = False
    raw_id: str | None = None
