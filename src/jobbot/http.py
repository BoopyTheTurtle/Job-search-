"""Shared HTTP client with project User-Agent, timeouts and simple retry."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, TypeVar

import httpx

from jobbot import USER_AGENT

DEFAULT_TIMEOUT = 30.0
RETRY_STATUSES = {429, 500, 502, 503, 504}

T = TypeVar("T")


class SourceError(RuntimeError):
    """A connector could not complete its fetch. Recorded per source, never fatal to a run."""


class BlockedError(SourceError):
    """The site answered with a bot check (a Cloudflare challenge). It asks for a browser,
    so retrying cannot pass it, and ADR-0001 rules out pretending to be one."""


def _is_bot_check(response: httpx.Response) -> bool:
    return str(response.headers.get("cf-mitigated", "")).lower() == "challenge"


def make_client() -> httpx.Client:
    return httpx.Client(
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/xml;q=0.9, */*;q=0.8",
        },
        timeout=DEFAULT_TIMEOUT,
        follow_redirects=True,
    )


MAX_RETRY_AFTER = 60.0


def _retry_after(response: httpx.Response, fallback: float) -> float:
    """Seconds to wait before retrying: the `Retry-After` header (delta-seconds, capped)
    when present and valid, else the exponential-backoff `fallback`."""
    raw = response.headers.get("Retry-After", "").strip()
    try:
        seconds = float(raw)
    except ValueError:
        return fallback
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


def _request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    json: Any = None,
    attempts: int,
    parse: Callable[[httpx.Response], T],
) -> T:
    """Request with exponential backoff on transient errors and parse failures. A
    `Retry-After` header on a retryable status overrides the backoff delay."""
    delay = 1.0
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        wait = delay
        try:
            response = client.request(method, url, params=params, headers=headers, json=json)
            if _is_bot_check(response):
                raise BlockedError(f"{method} {url} blocked by bot check (Cloudflare challenge)")
            if response.status_code in RETRY_STATUSES and attempt < attempts:
                time.sleep(_retry_after(response, delay))
                delay *= 2
                continue
            response.raise_for_status()
            return parse(response)
        except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as exc:
            last_error = exc
            if attempt < attempts:
                if isinstance(exc, httpx.HTTPStatusError):
                    wait = _retry_after(exc.response, delay)
                time.sleep(wait)
                delay *= 2
    raise SourceError(
        f"{method} {url} failed after {attempts} attempts: {last_error}"
    ) from last_error


def _get(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, Any] | None,
    headers: dict[str, str] | None = None,
    attempts: int,
    parse: Callable[[httpx.Response], T],
) -> T:
    return _request(
        client, "GET", url, params=params, headers=headers, attempts=attempts, parse=parse
    )


def post_json(
    client: httpx.Client,
    url: str,
    body: Any,
    *,
    headers: dict[str, str] | None = None,
    attempts: int = 3,
) -> Any:
    """POST a JSON body with the same backoff as `get_json`. Returns parsed JSON."""
    return _request(
        client,
        "POST",
        url,
        headers=headers,
        json=body,
        attempts=attempts,
        parse=lambda r: r.json(),
    )


def get_json(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    attempts: int = 3,
) -> Any:
    """GET with exponential backoff on transient errors. Returns parsed JSON."""
    return _get(
        client, url, params=params, headers=headers, attempts=attempts, parse=lambda r: r.json()
    )


def get_text(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    attempts: int = 3,
) -> str:
    """GET with exponential backoff on transient errors. Returns the decoded body (RSS/XML)."""
    return _get(
        client, url, params=params, headers=headers, attempts=attempts, parse=lambda r: r.text
    )
