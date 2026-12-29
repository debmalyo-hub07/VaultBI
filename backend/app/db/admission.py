"""Worker-local admission for runtime database checkouts (one event loop)."""

import asyncio
from collections import OrderedDict, deque
from uuid import UUID

from psycopg_pool import TooManyRequests


class CheckoutSlots:
    """Bound consecutive admissions and rotate workspaces within returns."""

    def __init__(self, capacity: int, max_waiting: int = 128):
        if capacity < 1 or max_waiting < 1:
            raise ValueError("Invalid checkout capacity")
        self.capacity = self.available = capacity
        self.max_waiting = max_waiting
        self.waiting = 0
        self._new: deque[asyncio.Future] = deque()
        self._returns: OrderedDict[UUID, deque[asyncio.Future]] = OrderedDict()
        self._new_streak = 0

    async def acquire(self, workspace: UUID | None = None):
        if self.available:
            self.available -= 1
            return
        # Keep one extra pool-width for turns returning from planning or cleanup.
        limit = self.max_waiting + (self.capacity if workspace is not None else 0)
        if self.waiting >= limit:
            raise TooManyRequests("Runtime checkout queue full")
        ticket = asyncio.get_running_loop().create_future()
        queue = self._new if workspace is None else self._returns.setdefault(workspace, deque())
        queue.append(ticket)
        self.waiting += 1
        try:
            await ticket
        except asyncio.CancelledError:
            if not ticket.cancelled():
                # Cancellation between handoff and resumption must not lose a slot.
                self.release()
            elif ticket in queue:
                queue.remove(ticket)
                self.waiting -= 1
                if workspace is not None and not queue:
                    del self._returns[workspace]
            raise

    def _arrival_limit(self, arrivals: int) -> int:
        # Strict alternation bounds waits for authenticated returns under load.
        return 1

    def release(self):
        while self._new or self._returns:
            # Never let more than two new tickets pass a waiting return.
            arrivals = len(self._new)
            new = bool(arrivals) and (not self._returns or self._new_streak < self._arrival_limit(arrivals))
            if new:
                ticket = self._new.popleft()
            else:
                workspace, queue = self._returns.popitem(last=False)
                ticket = queue.popleft()
                if queue:
                    self._returns[workspace] = queue
            self.waiting -= 1
            if not ticket.cancelled():
                self._new_streak = min(2, self._new_streak + 1) if new else 0
                ticket.set_result(None)
                return
        if self.available == self.capacity:
            raise ValueError("Checkout slot released twice")
        self.available += 1
