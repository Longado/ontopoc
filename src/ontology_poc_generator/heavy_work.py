"""How many answers are worked out on the workspace's rows at once (G6.2b review).

An answer worked out in SQLite (query_sql) reads little into Python; one the Python engine works out reads every row of the tables it needs and builds
their object graph, about 1.6 GB at 500,000 rows. With nothing bounding them, 20 people asking at once took the service to 10 GB and it was killed. Python
runs one thread at a time anyway (the GIL), so more answers at once only share it: they finish later, not sooner.

workspace_questions takes a slot for everything that reads rows for an answer (the inputs, the catalog a model reads, the answer, a board's card, a
step of a plan), never while the model is asked. A slot is held by its thread; an answer inside an answer keeps the one it has, and what was read into
Python is let go when the slot is given back (workspace_questions._heavy). The settings, read once from the environment at the first answer:

    ONTOPOC_HEAVY_SLOTS        answers worked out at once (default 2)
    ONTOPOC_HEAVY_QUEUE        answers that may wait for a slot, in the order they came (default 32; 0: none waits)
    ONTOPOC_HEAVY_WAIT         the longest an answer waits, in seconds (default 120)
    ONTOPOC_HEAVY_PER_PERSON   answers one person, and one token, may have worked out or waiting at once (default 4)

Past the queue, past the wait or past a person's own count, an answer is refused (Full); the service says so with 503 and Retry-After."""
from __future__ import annotations

from collections import deque
import logging
import math
import os
import threading

LOG = logging.getLogger(__name__)
SLOTS, QUEUE, WAIT, PER_PERSON = 2, 32, 120.0, 4


class Full(Exception):
    """No slot now and none within the wait: `retry` is when to ask again, in whole seconds; `mine`: refused because the asker has their own count of
    answers running or waiting (PER_PERSON), not because everyone's are full."""

    def __init__(self, retry: int, mine: bool = False):
        super().__init__(retry)
        self.retry, self.mine = retry, mine


class Gate:
    def __init__(self, slots: int = SLOTS, queue: int = QUEUE, wait: float = WAIT, per_person: int = PER_PERSON):
        self.slots, self.queue, self.wait, self.per_person = slots, queue, wait, per_person
        self._lock = threading.Lock()
        self._running = 0
        self._waiting: deque[threading.Event] = deque()   # in the order they came; a slot is handed to the first
        self._mine: dict[str, int] = {}   # 'user:<id>' / 'token:<id>' -> its answers running or waiting

    def running(self) -> int:
        with self._lock:
            return self._running

    def waiting(self) -> int:
        with self._lock:
            return len(self._waiting)

    def _retry(self) -> int:
        return max(1, math.ceil(min(self.wait, 30)))

    def _count(self, who: tuple, by: int) -> None:
        for key in who:
            n = self._mine.get(key, 0) + by
            if n:
                self._mine[key] = n
            else:
                self._mine.pop(key, None)

    def enter(self, who: tuple = ()) -> None:
        """A slot for this answer, now or after waiting its turn; Full when the queue is full, the wait runs out or one of `who` (the asker 'user:<id>', and
        the token 'token:<id>' they ask with) already has `per_person` answers running or waiting."""
        with self._lock:
            if any(self._mine.get(key, 0) >= self.per_person for key in who):
                raise Full(self._retry(), mine=True)
            if self._running < self.slots and not self._waiting:
                self._running += 1
                self._count(who, 1)
                return
            if len(self._waiting) >= self.queue:
                raise Full(self._retry())
            turn = threading.Event()
            self._waiting.append(turn)
            self._count(who, 1)
        if turn.wait(self.wait):
            return
        with self._lock:
            if turn.is_set():   # handed a slot as the wait ran out: it is this answer's
                return
            self._waiting.remove(turn)
            self._count(who, -1)
        raise Full(self._retry())

    def leave(self, who: tuple = ()) -> None:
        """The slot back (`who` as it was entered with): to the first answer waiting, else free."""
        with self._lock:
            self._count(who, -1)
            if self._waiting:
                self._waiting.popleft().set()   # the slot passes on: running stays as it is
            else:
                self._running -= 1

    def said(self) -> dict:
        """The settings and what is running and waiting now, for the readiness answer an admin reads."""
        with self._lock:
            return {'slots': self.slots, 'queue': self.queue, 'wait': self.wait, 'per_person': self.per_person, 'running': self._running, 'waiting': len(self._waiting)}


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
    return Gate(read('ONTOPOC_HEAVY_SLOTS', int, SLOTS, 1), read('ONTOPOC_HEAVY_QUEUE', int, QUEUE, 0), read('ONTOPOC_HEAVY_WAIT', float, WAIT, 0),
                read('ONTOPOC_HEAVY_PER_PERSON', int, PER_PERSON, 1))


GATE: Gate | None = None   # made at the first answer (tests set their own)
_MADE = threading.Lock()


def gate() -> Gate:
    global GATE
    with _MADE:
        if GATE is None:
            GATE = from_environment(os.environ)
        return GATE
