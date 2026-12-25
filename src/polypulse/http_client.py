"""Reusable HTTP GET helper with timeouts, polite headers, and retries."""

from __future__ import annotations

import time
from typing import Any

import requests

from polypulse import config

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def build_session() -> requests.Session:
    """Create a requests session with our default User-Agent header."""
    session = requests.Session()
    session.headers.update({"User-Agent": config.USER_AGENT})
    return session


def get_json(
    url: str,
    params: dict[str, Any] | None = None,
    session: requests.Session | None = None,
) -> Any:
    """Fetch JSON from url with exponential backoff on transient failures."""
    client = session or build_session()
    owns_session = session is None

    try:
        for attempt in range(config.MAX_RETRIES + 1):
            try:
                response = client.get(
                    url,
                    params=params,
                    timeout=config.REQUEST_TIMEOUT_SECONDS,
                )
            except requests.RequestException:
                if attempt == config.MAX_RETRIES:
                    raise
                time.sleep(config.RETRY_BACKOFF_SECONDS * (2**attempt))
                continue

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < config.MAX_RETRIES:
                retry_after = response.headers.get("Retry-After")
                delay = (
                    min(float(retry_after), 60.0)
                    if retry_after and retry_after.isdigit()
                    else config.RETRY_BACKOFF_SECONDS * (2**attempt)
                )
                time.sleep(delay)
                continue

            response.raise_for_status()
            return response.json()
    finally:
        if owns_session:
            client.close()

    raise RuntimeError(f"Exhausted retries while fetching {url}")
