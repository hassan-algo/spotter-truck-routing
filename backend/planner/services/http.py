"""Shared HTTP session for the third-party APIs."""

from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "weather-aware-truck-routing/1.0"
TIMEOUT_S = 20


class UpstreamError(Exception):
    """A third-party API failed or returned something we cannot use."""


def _build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(total=2, backoff_factor=0.5, status_forcelist=(429, 502, 503, 504), allowed_methods=("GET",))
    adapter = HTTPAdapter(max_retries=retry, pool_maxsize=16)
    session.mount("https://", adapter)
    session.headers["User-Agent"] = USER_AGENT
    return session


session = _build_session()


def get_json(url: str, params: dict | None = None, service: str = "upstream"):
    try:
        response = session.get(url, params=params, timeout=TIMEOUT_S)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        raise UpstreamError(f"{service} request failed: {exc}") from exc
