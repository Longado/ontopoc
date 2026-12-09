"""How many answers are worked out on the workspace's rows at once (G6.2b review).

An answer worked out in SQLite (query_sql) reads little into Python; one the Python engine works out reads every row of the tables it needs and builds
their object graph, about 1.6 GB at 500,000 rows. With nothing bounding them, 20 people asking at once took the service to 10 GB and it was killed. Python
runs one thread at a time anyway (the GIL), so more answers at once only share it: they finish later, not sooner.

workspace_questions takes a slot for the catalog a model reads and for each answer, never while the model is asked. A slot is held by its thread; an answer
inside an answer keeps the one it has (workspace_questions._heavy). The settings, read once from the environment at the first answer:

    ONTOPOC_HEAVY_SLOTS   answers worked out at once (default 2)
    ONTOPOC_HEAVY_QUEUE   answers that may wait for a slot, in the order they came (default 32; 0: none waits)
    ONTOPOC_HEAVY_WAIT    the longest an answer waits, in seconds (default 120)

Past the queue, or past the wait, an answer is refused (Full); the service says so with 503 and Retry-After."""
from __future__ import annotations

from collections import deque
import logging
import math
import os
import threading

LOG = logging.getLogger(__name__)
SLOTS, QUEUE, WAIT = 2, 32, 120.0


class Full(Exception):
    """No slot now and none within the wait: `retry` is when to ask again, in whole seconds."""

    def __init__(self, retry: int):
        super().__init__(retry)
        self.retry = retry


class Gate:
    def __init__(self, slots: int = SLOTS, queue: int = QUEUE, wait: float = WAIT):
        self.slots, self.queue, self.wait = slots, queue, wait
        self._lock = threading.Lock()
        self._running = 0
        self._waiting: deque[threading.Event] = deque()   # in the order they came; a slot is handed to the first

    def running(self) -> int:
        with self._lock:
            return self._running

    def waiting(self) -> int:
        with self._lock:
            return len(self._waiting)

    def _retry(self) -> int:
        return max(1, math.ceil(min(self.wait, 30)))

    def enter(self) -> None:
        """A slot for this answer, now or after waiting its turn; Full when the queue is full or the wait runs out."""
        with self._lock:
            if self._running < self.slots and not self._waiting:
                self._running += 1
                return
            if len(self._waiting) >= self.queue:
                raise Full(self._retry())
            turn = threading.Event()
            self._waiting.append(turn)
        if turn.wait(self.wait):
            return
        with self._lock:
            if turn.is_set():   # handed a slot as the wait ran out: it is this answer's
                return
            self._waiting.remove(turn)
        raise Full(self._retry())

    def leave(self) -> None:
        """The slot back: to the first answer waiting, else free."""
        with self._lock:
            if self._waiting:
                self._waiting.popleft().set()   # the slot passes on: running stays as it is
            else:
                self._running -= 1


def from_environment(env) -> Gate:
    def read(name, kind, default, least):
        raw = env.get(name)
        if raw in (None, ''):
            return default
        try:
            value = kind(raw)
        except ValueError:
            value = None
        if value is None or value < least or (kind is float and not math.isfinite(value)):
            LOG.warning('%s=%r cannot be used: %s is used', name, raw, default)
            return default
        return value
    return Gate(read('ONTOPOC_HEAVY_SLOTS', int, SLOTS, 1), read('ONTOPOC_HEAVY_QUEUE', int, QUEUE, 0), read('ONTOPOC_HEAVY_WAIT', float, WAIT, 0))


GATE: Gate | None = None   # made at the first answer (tests set their own)
_MADE = threading.Lock()


def gate() -> Gate:
    global GATE
    with _MADE:
        if GATE is None:
            GATE = from_environment(os.environ)
        return GATE
