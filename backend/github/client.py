"""Minimal GitHub REST client (stdlib only) with rate-limit awareness.

* Authenticates as the App (JWT) to mint installation tokens, which are cached
  in memory until five minutes before they expire. Tokens are never persisted
  or logged.
* Raises :class:`RateLimited` (with the number of seconds to wait) for primary
  and secondary rate limits so callers can reschedule instead of hammering.
* The transport is injectable so automated tests run against a fake GitHub;
  no test talks to the real GitHub API.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from github.app_auth import app_jwt, load_private_key
from github.config import GitHubAppConfig, load_config
from shared.config import get_settings
from shared.timeutil import parse_iso

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, dict[str, str], bytes]]
USER_AGENT = "pjsmidnightlabs-github-app"
TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


class GitHubError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class RateLimited(GitHubError):
    def __init__(self, retry_after: int) -> None:
        super().__init__(429, f"GitHub rate limit; retry after {retry_after}s")
        self.retry_after = retry_after


class NotFound(GitHubError):
    pass


class Unavailable(GitHubError):
    """Network errors and 5xx responses: retryable."""


class NotConfigured(Exception):
    """The GitHub App credentials have not been configured yet."""


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None):
    request = urllib.request.Request(url, data=body, method=method, headers=headers)  # noqa: S310 - https only
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read(65536)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unavailable(0, f"network error: {type(exc).__name__}") from exc


_transport: Transport = _urllib_transport
_token_cache: dict[int, tuple[float, str]] = {}


def set_transport(transport: Transport | None) -> None:
    """Tests and local development install a fake GitHub here."""
    global _transport
    _transport = transport or _urllib_transport
    _token_cache.clear()


def _check(status: int, headers: dict[str, str], body: bytes) -> Any:
    if status in (403, 429):
        remaining = headers.get("x-ratelimit-remaining")
        retry_after = headers.get("retry-after")
        if retry_after or remaining == "0" or status == 429:
            if retry_after and retry_after.isdigit():
                wait = int(retry_after)
            elif headers.get("x-ratelimit-reset", "").isdigit():
                wait = int(headers["x-ratelimit-reset"]) - int(time.time())
            else:
                wait = 60
            raise RateLimited(max(1, min(wait, 3600)))
    if status == 404:
        raise NotFound(404, "not found")
    if status >= 500:
        raise Unavailable(status, f"GitHub returned {status}")
    if status >= 400:
        raise GitHubError(status, f"GitHub returned {status}")
    if not body:
        return None
    try:
        return json.loads(body)
    except ValueError as exc:
        raise Unavailable(status, "invalid JSON from GitHub") from exc


def quote_path(path: str) -> str:
    """A repository file path as URL path segments (``/`` kept, everything else percent-encoded), so that ``?``,
    ``#`` or ``%`` in a path can never add a query (such as another ``ref``) or a fragment to an API URL."""
    return urllib.parse.quote(path, safe="/")


def request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    bearer: str | None = None,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    base: str | None = None,
    accept: str = "application/vnd.github+json",
) -> tuple[Any, dict[str, str]]:
    settings = get_settings()
    url = (base or settings.github_api_url) + path
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    if not url.startswith("https://") and not settings.is_local:
        raise GitHubError(0, "refusing non-HTTPS GitHub URL")
    headers = {"Accept": accept, "User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"token {token}"
    elif bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    status, resp_headers, raw = _transport(method, url, headers, data)
    return _check(status, resp_headers, raw), resp_headers


def _config(config: GitHubAppConfig | None) -> GitHubAppConfig:
    config = config or load_config()
    if not config.configured:
        raise NotConfigured("GitHub App is not configured")
    return config


def jwt_for_app(config: GitHubAppConfig | None = None) -> str:
    config = _config(config)
    return app_jwt(config.client_id or config.app_id, load_private_key(config.private_key))


def installation_token(installation_id: int, config: GitHubAppConfig | None = None) -> str:
    cached = _token_cache.get(int(installation_id))
    if cached and cached[0] - time.time() > 300:
        return cached[1]
    data, _ = request("POST", f"/app/installations/{int(installation_id)}/access_tokens", bearer=jwt_for_app(config))
    token = data["token"]
    try:
        expires = parse_iso(data.get("expires_at", "")).timestamp()
    except ValueError:
        expires = time.time() + 3000
    _token_cache[int(installation_id)] = (expires, token)
    return token


def get_installation(installation_id: int, config: GitHubAppConfig | None = None) -> dict[str, Any]:
    data, _ = request("GET", f"/app/installations/{int(installation_id)}", bearer=jwt_for_app(config))
    return data


class InstallationClient:
    """REST calls on behalf of one installation (read-only usage)."""

    def __init__(self, installation_id: int, config: GitHubAppConfig | None = None) -> None:
        self.installation_id = int(installation_id)
        self.config = config
        self.calls = 0

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self.calls += 1
        token = installation_token(self.installation_id, self.config)
        try:
            data, _ = request("GET", path, token=token, params=params)
        except GitHubError as exc:
            if exc.status != 401:
                raise
            _token_cache.pop(self.installation_id, None)
            data, _ = request("GET", path, token=installation_token(self.installation_id, self.config), params=params)
        return data

    def list(self, path: str, params: dict[str, Any] | None = None, limit: int = 100, key: str | None = None) -> list:
        """Paginated GET returning at most ``limit`` items (``key`` for wrapped responses)."""
        out: list = []
        page = 1
        while len(out) < limit:
            data = self.get(path, {**(params or {}), "per_page": min(100, limit), "page": page})
            items = (data or {}).get(key, []) if key else (data or [])
            out.extend(items)
            if len(items) < min(100, limit):
                break
            page += 1
        return out[:limit]


def exchange_oauth_code(code: str, config: GitHubAppConfig | None = None) -> str:
    """Exchange an OAuth ``code`` (user authorization during installation) for a user token."""
    config = _config(config)
    data, _ = request(
        "POST",
        "/login/oauth/access_token",
        body={"client_id": config.client_id, "client_secret": config.client_secret, "code": code},
        base=get_settings().github_web_url,
        accept="application/json",
    )
    token = (data or {}).get("access_token")
    if not token:
        raise GitHubError(401, "OAuth code was rejected")
    return token


def user_installations(user_token: str) -> list[dict[str, Any]]:
    data, _ = request("GET", "/user/installations", bearer=user_token, params={"per_page": 100})
    return (data or {}).get("installations", [])
