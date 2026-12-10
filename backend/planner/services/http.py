"""Shared HTTP session for the third-party APIs, and the time budget of one plan.

Every call is short (TIMEOUT_S) and retried at most once, so a slow provider
cannot hold a plan for long. A Deadline is created per plan request; calls
made after it has passed fail at once instead of starting.
"""

from __future__ import annotations

import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "weather-aware-truck-routing/1.0"
TIMEOUT_S = 8


class UpstreamError(Exception):
    """A third-party API failed or returned something we cannot use."""

    status_code = 502


class RateLimitedError(UpstreamError):
    """A third-party API answered 429 Too Many Requests."""

    status_code = 503


class DeadlineExceededError(UpstreamError):
    """The plan ran out of its time budget."""

    status_code = 504


class Deadline:
    """The time budget of one plan request."""

    def __init__(self, seconds: float):
        self.started = time.monotonic()
        self.end = self.started + seconds

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def remaining(self) -> float:
        return self.end - time.monotonic()


def _build_session(retries: int = 1) -> requests.Session:
    session = requests.Session()
    # 429 is not retried: retrying a rate limit only makes it worse. It becomes RateLimitedError instead.
    retry = Retry(total=retries, backoff_factor=0.3, status_forcelist=(502, 503, 504), allowed_methods=("GET",),
                  respect_retry_after_header=False, raise_on_status=False)
    adapter = HTTPAdapter(max_retries=retry, pool_maxsize=16)
    session.mount("https://", adapter)
    session.headers["User-Agent"] = USER_AGENT
    return session


session = _build_session()
# For calls that have a fallback provider: one try only, so a slow provider hands over quickly.
single_try_session = _build_session(retries=0)


def get_json(url: str, params: dict | None = None, service: str = "upstream", deadline: Deadline | None = None,
             timeout: float = TIMEOUT_S, retry: bool = True, accept: tuple[int, ...] = ()):
    """The JSON answer of a GET. An error status raises UpstreamError, except those in `accept`,
    whose JSON body is returned for the caller to read (e.g. OSRM's 400 "NoRoute")."""
    if deadline is not None:
        timeout = min(timeout, deadline.remaining())
        if timeout <= 0:
            raise DeadlineExceededError("Planning took too long; try again in a minute or use a 25 or 50 mile interval.")
    try:
        response = (session if retry else single_try_session).get(url, params=params, timeout=timeout)
    except requests.Timeout as exc:
        raise UpstreamError(f"The {service.lower()} service did not answer in time.") from exc
    except requests.RequestException as exc:
        raise UpstreamError(f"Could not reach the {service.lower()} service.") from exc
    if response.status_code == 429:
        raise RateLimitedError(f"{service} provider is rate-limited; wait a minute and try again.")
    if not response.ok and response.status_code not in accept:
        raise UpstreamError(f"The {service.lower()} service answered with an error (HTTP {response.status_code}).")
    try:
        return response.json()
    except ValueError as exc:
        raise UpstreamError(f"The {service.lower()} service sent an unreadable answer.") from exc
