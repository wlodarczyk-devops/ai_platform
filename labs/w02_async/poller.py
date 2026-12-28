"""W02 lab: poll a finite batch once, limiting active I/O and owning all child tasks.

Not used by the application (which is synchronous and thread-pooled); kept as the
async-concurrency exercise. The four timeout/cancellation tests in
test_concurrency.py are prediction-gated: predict before running them.

asyncio in one paragraph
------------------------
An *event loop* runs many coroutines on one thread. A coroutine runs until it
reaches ``await`` on something not ready yet (a network reply, a sleep); it is
then suspended and the loop runs another ready coroutine. Concurrency therefore
comes from overlapping *waiting*, not from parallel CPU work.
"""

# asyncio: the event loop plus its primitives used here:
#   Semaphore  - a counter of free "slots"; `async with` takes one, waiting if none.
#   timeout()  - an async context manager that cancels its body after N seconds
#                and converts that cancellation into TimeoutError on exit.
#   TaskGroup  - structured concurrency: starts child tasks, and its `async with`
#                block does not exit until every child has finished.
import asyncio

# Abstract types for the parameters:
#   Sequence[str]                         - any ordered collection of IDs.
#   Callable[[str], Awaitable[...]]       - an async function taking one ID.
from collections.abc import Awaitable, Callable, Sequence

from ai_platform_api.domain import WorkloadState


async def poll_workloads(
    workload_ids: Sequence[str],
    get_state: Callable[[str], Awaitable[WorkloadState]],
    *,
    concurrency: int = 4,
    timeout: float = 5.0,
) -> dict[str, WorkloadState | None]:
    """Return states, using None for a timed-out workload.

    Queue wait is outside the timeout. Once admitted, the timeout covers the
    entire get_state call, including any retries. Other errors fail the batch.
    Cancelling this coroutine cancels and awaits its children through TaskGroup.
    The callback must use cooperative async I/O and propagate cancellation.
    """
    if concurrency < 1:
        raise ValueError("concurrency must be at least one")
    if timeout <= 0:
        raise ValueError("timeout must be positive")

    semaphore = asyncio.Semaphore(concurrency)
    # Safe to share without a lock: all tasks run on one thread and only switch
    # at `await`, and the assignments below contain no `await`.
    results: dict[str, WorkloadState | None] = {}

    async def poll_one(workload_id: str) -> None:
        # Wait for a free slot before starting this workload's timeout.
        async with semaphore:
            try:
                async with asyncio.timeout(timeout):
                    results[workload_id] = await get_state(workload_id)
            except TimeoutError:
                results[workload_id] = None

    # Keep the tasks together so completion and cancellation are handled together.
    async with asyncio.TaskGroup() as group:
        for workload_id in workload_ids:
            # create_task schedules the coroutine; it starts at the next await point.
            group.create_task(poll_one(workload_id))

    return results
