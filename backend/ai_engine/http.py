"""Outbound HTTPS for the HTTP-based providers (stdlib ``urllib``; no extra dependency in the Lambda package).

Server-side request forgery protection for configurable endpoints (Azure resources, OpenAI-compatible base URLs):

* only ``https://`` URLs; no user-info, no fragments; plain ``http://`` is accepted only in local development/tests
  and only when the endpoint is explicitly marked local (Ollama on a developer machine);
* host names that are IP literals in private, loopback, link-local, multicast or reserved ranges are refused, as are
  ``localhost``, ``*.local``, ``*.internal`` and the instance-metadata names;
* before connecting, the host name is resolved and **every** address must be public (re-checked per request);
* redirects are never followed (a 3xx is an error), responses are size-capped and time-limited.

Residual risk (documented in docs/ai/security.md): DNS can change between the check and the connection (rebinding);
the Lambda has no VPC access, so private AWS resources are not reachable either way.

Tests replace the network with ``set_transport`` (recorded/mocked responses); nothing in CI opens a socket.
"""

from __future__ import annotations

import ipaddress
import socket
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from shared.config import get_settings

MAX_RESPONSE_BYTES = 8 * 1024 * 1024
BLOCKED_HOSTS = frozenset({"localhost", "metadata", "metadata.google.internal", "instance-data"})
BLOCKED_SUFFIXES = (".local", ".internal", ".localhost", ".localdomain", ".home.arpa")


class UnsafeEndpoint(ValueError):
    """The URL is not an allowed provider endpoint."""


@dataclass
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None = None
    timeout: float = 60.0
    allow_local: bool = False


@dataclass
class HttpResponse:
    status: int
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)  # lower-case names


Transport = Callable[[HttpRequest], HttpResponse]
_transport: Transport | None = None


def set_transport(transport: Transport | None) -> Transport | None:
    """Replace the network (tests). Returns the previous transport."""
    global _transport
    previous = _transport
    _transport = transport
    return previous


def _ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None and _ip_blocked(ip.ipv4_mapped))
    )


def check_url(url: str, *, allow_local: bool = False) -> str:
    """Validate a provider endpoint URL (static checks). Returns the normalized URL or raises ``UnsafeEndpoint``."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise UnsafeEndpoint("The endpoint URL is missing or too long.")
    parts = urlsplit(url.strip())
    local_ok = allow_local and get_settings().is_local
    if parts.scheme != "https" and not (local_ok and parts.scheme == "http"):
        raise UnsafeEndpoint("Only https:// endpoints are allowed.")
    if parts.username or parts.password or "@" in parts.netloc:
        raise UnsafeEndpoint("Endpoint URLs must not contain credentials.")
    if parts.fragment:
        raise UnsafeEndpoint("Endpoint URLs must not contain a fragment.")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeEndpoint("The endpoint URL has no host.")
    if not local_ok:
        if host in BLOCKED_HOSTS or host.endswith(BLOCKED_SUFFIXES):
            raise UnsafeEndpoint("This endpoint host is not allowed.")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and _ip_blocked(ip):
            raise UnsafeEndpoint("Private, loopback and link-local addresses are not allowed.")
        if "." not in host and ip is None:
            raise UnsafeEndpoint("The endpoint host must be a fully qualified public name.")
    return url.strip()


def _resolve_public(host: str, port: int) -> None:
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise UnsafeEndpoint("The endpoint host could not be resolved.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _ip_blocked(ip):
            raise UnsafeEndpoint("The endpoint host resolves to a private address.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _urllib_transport(request: HttpRequest) -> HttpResponse:
    parts = urlsplit(request.url)
    local_ok = request.allow_local and get_settings().is_local
    if not local_ok:
        _resolve_public(parts.hostname or "", parts.port or 443)
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    req = urllib.request.Request(  # noqa: S310 - scheme checked by check_url
        request.url, data=request.body, method=request.method, headers=request.headers
    )
    try:
        with opener.open(req, timeout=request.timeout) as resp:
            body = resp.read(MAX_RESPONSE_BYTES + 1)
            status = resp.status
            headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as err:
        body = err.read(MAX_RESPONSE_BYTES + 1) if err.fp else b""
        status = err.code
        headers = {k.lower(): v for k, v in (err.headers or {}).items()}
    if len(body) > MAX_RESPONSE_BYTES:
        raise UnsafeEndpoint("The provider response is too large.")
    return HttpResponse(status=status, body=body, headers=headers)


def send(request: HttpRequest) -> HttpResponse:
    """Send one request after the SSRF checks. Network errors propagate as ``OSError``/``urllib.error.URLError``."""
    check_url(request.url, allow_local=request.allow_local)
    return (_transport or _urllib_transport)(request)
