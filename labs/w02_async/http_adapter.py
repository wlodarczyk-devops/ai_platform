"""W02 lab: read status from a toy workload HTTP API with bounded retries.

Not used by the application; kept as the async-I/O exercise. No Kubernetes SDK
and no blocking I/O: every network wait is an ``await`` that frees the event loop.

Retry rules in brief
--------------------
Retry only failures that a later attempt can plausibly fix: connection errors,
timeouts, 429 Too Many Requests and 503 Service Unavailable. Everything else
(400/401/422/500, malformed JSON) fails at once: repeating it would not help.
Waits grow exponentially with random *jitter*, so many clients that failed
together do not all retry at the same instant.
"""

# asyncio.sleep: a non-blocking wait; other coroutines run during it.
import asyncio

# random.uniform(a, b): the jitter. Tests replace it to make waits deterministic.
import random

# quote(..., safe=""): percent-encode the ID so "a/b" cannot change the URL path.
from urllib.parse import quote

# httpx: an HTTP client with sync and async APIs. AsyncClient keeps a connection
# pool, so the caller creates it once and reuses it for many requests. Its errors:
#   HTTPStatusError   - raised by raise_for_status() on 4xx/5xx responses
#   ConnectError      - the TCP/TLS connection could not be established
#   TimeoutException  - base class of connect/read/write/pool timeouts
import httpx

from ai_platform_api.domain import WorkloadState


async def get_workload_state(
    client: httpx.AsyncClient,
    workload_id: str,
    *,
    max_attempts: int = 3,
    backoff: float = 0.1,
) -> WorkloadState:
    """Retry only connection errors, HTTP timeouts, 429 and 503 on this GET.

    max_attempts includes the initial request. The caller owns/reuses the client.
    Use poll_workloads for a total deadline across attempts and backoff; HTTPX's
    per-operation timeout alone is not a total request deadline.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least one")
    if backoff < 0:
        raise ValueError("backoff must be nonnegative")

    path = f"/v1/workloads/{quote(workload_id, safe='')}"
    attempt = 0
    delay = min(backoff, 5.0)

    while True:
        attempt += 1
        try:
            # timeout=5.0 bounds each network operation of this one request.
            response = await client.get(path, timeout=5.0)
            response.raise_for_status()  # Turn 4xx/5xx into HTTPStatusError.
        except httpx.HTTPStatusError as error:
            if error.response.status_code not in (429, 503):
                raise
            if attempt >= max_attempts:
                raise
        except (httpx.ConnectError, httpx.TimeoutException):
            if attempt >= max_attempts:
                raise
        else:
            # try/except/else: `else` runs only when no exception was raised.
            # Parsing stays outside the retry handlers: invalid data must fail.
            return WorkloadState(response.json()["state"])

        # Wait a random amount, then double the next wait, up to five seconds.
        await asyncio.sleep(random.uniform(delay / 2, delay))
        delay = min(delay * 2, 5.0)
