"""How many answers are worked out on the workspace's rows at once (G6.2b review).

An answer worked out in SQLite (query_sql) reads little into Python; one the Python engine works out reads every row of the tables it needs and builds
their object graph, about 1.6 GB at 500,000 rows. With nothing bounding them, 20 people asking at once took the service to 10 GB and it was killed. Python
runs one thread at a time anyway (the GIL), so more answers at once only share it: they finish later, not sooner.

workspace_questions takes a slot for everything that reads rows for an answer (the inputs, the catalog a model reads, the answer, a board's card, a
step of a plan), never while the model is asked. A slot is held by its thread; an answer inside an answer keeps the one it has, and what was read into
Python is let go when the slot is given back (workspace_questions._heavy).

Every other read of a whole table during a request takes the same slot when it reads (need): a dataset's rows (workspace_store.dataset_records), a derived
property over every object, the explorer's rows of a selection and a link table, an AI property's rows. The slot is kept until the request has its answer
(request, around each request in ontology_server), so whatever reads again in that request keeps it: one slot per request at most, never one waited for
while another is held. A read that other threads of the request ask a model beside gives it back as it ends (for_the_read). A thread holding the upload lock (Serial: the service's runs_lock) reads without one: those reads are one at a time already, and
waiting for a slot there could leave a request that holds a slot waiting for the lock. So at most SLOTS reads plus one hold rows in Python at once.
The settings, read once from the environment at the first answer:

    ONTOPOC_HEAVY_SLOTS        answers worked out at once (default 2)
    ONTOPOC_HEAVY_QUEUE        answers that may wait for a slot, in the order they came (default 32; 0: none waits)
    ONTOPOC_HEAVY_WAIT         the longest an answer waits, in seconds (default 120)
    ONTOPOC_HEAVY_PER_PERSON   answers one person, and one token, may have worked out or waiting at once (default 4)

Past the queue, past the wait or past a person's own count, an answer is refused (Full); the service says so with 503 and Retry-After. A slot is given
back when the request's answer is worked out, even if the person has gone: the service learns of a closed connection only when it writes the answer."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import contextvars
import logging
import math
import os
import threading

from ontology_poc_generator.lang import tr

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


def busy_text(wait: int, mine: bool) -> str:
    if mine:
        return tr(f'你已有 {gate().per_person} 个问题在算或在等，请 {wait} 秒后再试',
                  f'You already have {gate().per_person} questions being worked out or waiting. Try again in {wait} seconds')
    return tr(f'现在同时在算的问题太多，请 {wait} 秒后再试', f'Too many questions are being worked out at once. Try again in {wait} seconds')


class TooBusy(BaseException):
    """A read during a request found no slot (need): `wait` seconds until asking again, `mine` as in Full. Not an Exception, so that no handler on the way that
    turns a failure into its own answer (a 400, a 500, a note on the page, a value left empty) takes it for one: the service answers it with 503 and
    Retry-After (ontology_server, around every request)."""

    def __init__(self, wait: int, mine: bool = False):
        super().__init__(busy_text(wait, mine))
        self.wait, self.mine, self.status = wait, mine, 503


HERE = threading.local()   # this thread's: held, the gate it has a slot of; who, whom it counts for; read, what was read into Python while it was held;
                           # pinned, taken by need and kept until the request ends; keep, inside kept(); asker, inside request(): who is asking;
                           # serial, how many Serial locks it holds; request, the Request it serves


class Request:
    """One request's slot as every thread working for it sees it: `thread` is the one serving the request, `held` whether it holds a slot now, `pinned` whether
    need took it, `done` once the request has its answer. REQUEST carries it into the threads the request starts with its context (lang.carry), such as the
    model calls of a batch, so a check can tell whether the request a model call works for holds a slot, from whichever thread."""

    __slots__ = ('thread', 'held', 'pinned', 'done')

    def __init__(self):
        self.thread, self.held, self.pinned, self.done = threading.current_thread(), False, False, False


REQUEST: contextvars.ContextVar[Request | None] = contextvars.ContextVar('ontopoc_heavy_request', default=None)


def request_holds() -> bool:
    """The request the current thread works for (its own, or the one whose context it runs in) holds a slot now."""
    r = REQUEST.get()
    return r is not None and not r.done and r.held


def who_of(user: dict | None) -> tuple:
    """Whom a slot counts for in the count per person: the person, and the token they ask with; nobody for the local no-sign-in person."""
    if not user or user.get('id') is None:
        return ()
    return (f'user:{user["id"]}', *((f'token:{user["token_id"]}',) if user.get('token_id') is not None else ()))


def holding() -> bool:
    """This thread may read a whole table now: it holds a slot, or the upload lock (Serial)."""
    return getattr(HERE, 'held', None) is not None or getattr(HERE, 'serial', 0) > 0


def was_read(later) -> None:
    """`later` holds rows read into Python now: let go when this thread's slot is given back."""
    if getattr(HERE, 'held', None) is not None:
        HERE.read.append(later)


def give_back() -> None:
    held, who, read = HERE.held, HERE.who, HERE.read
    HERE.held, HERE.read, HERE.pinned = None, [], False
    if getattr(HERE, 'request', None) is not None:
        HERE.request.held = HERE.request.pinned = False
    try:
        for later in read:
            later.forget()
    finally:
        held.leave(who)


def _take(who: tuple, pinned: bool) -> None:
    held = gate()
    held.enter(who)
    HERE.held, HERE.who, HERE.read, HERE.pinned = held, who, [], pinned
    if getattr(HERE, 'request', None) is not None:
        HERE.request.held, HERE.request.pinned = True, pinned


@contextmanager
def slot(who: tuple, refused=None):
    """A slot for the block, or the one this thread holds already (or none under the upload lock); Full, or refused(Full), when none comes. Given back at the
    end of the block unless it was there before, inside kept(), or taken by need."""
    if holding():
        yield
        return
    try:
        _take(who, False)
    except Full as exc:
        raise (refused(exc) if refused else exc) from None
    try:
        yield
    finally:
        if not getattr(HERE, 'keep', False) and getattr(HERE, 'held', None) is not None and not HERE.pinned:
            give_back()


@contextmanager
def kept():
    """Inside it, the first slot taken is kept until it ends (workspace_questions._kept_slot)."""
    if getattr(HERE, 'keep', False) or getattr(HERE, 'held', None) is not None:
        yield
        return
    HERE.keep = True
    try:
        yield
    finally:
        HERE.keep = False
        if getattr(HERE, 'held', None) is not None and not HERE.pinned:
            give_back()


def need() -> None:
    """Before a whole table is read during a request: a slot, unless this thread has one (or the upload lock), kept until the request ends; TooBusy when none
    comes. Outside a request (a job, a schedule, a script, a test calling in directly) nothing is taken."""
    asker = getattr(HERE, 'asker', None)
    if asker is None or holding():
        return
    try:
        _take(asker(), True)
    except Full as exc:
        raise TooBusy(exc.retry, exc.mine) from None


def before_model() -> None:
    """A slot need took is given back before a model is asked: the model's answer takes seconds to minutes, and the next read takes a slot again. A slot an
    answer holds (slot) is not taken away here: answers are worked out with the model asked outside it. Called by the thread that asks (agent_harness.ask_model)
    and by the thread that hands a batch of calls to others (pipeline_llm.call_many), before it does: a slot is given back only by the thread holding it."""
    if getattr(HERE, 'held', None) is not None and getattr(HERE, 'pinned', False):
        give_back()


@contextmanager
def for_the_read():
    """Around a read during a request that other threads of the request ask a model beside (workspace_store.key_errors: a build's extra runs ask while the
    shown run checks its draft's keys): a slot need takes in it is given back at its end, an error's too, not kept until the request ends, because
    before_model in those threads cannot give back a slot this thread holds. A slot held before it stays; the read still waits for the gate and counts
    for its person (need)."""
    before = getattr(HERE, 'held', None) is not None
    try:
        yield
    finally:
        if not before and getattr(HERE, 'held', None) is not None and getattr(HERE, 'pinned', False):
            give_back()


@contextmanager
def request(asker):
    """Around one request: `asker()` says whom a slot taken during it counts for (who_of of the signed-in person, known once the request is read). A slot
    still held at the end is given back."""
    HERE.asker, HERE.request = asker, Request()
    token = REQUEST.set(HERE.request)
    try:
        yield
    finally:
        HERE.asker = None
        HERE.keep = False
        if getattr(HERE, 'held', None) is not None:
            give_back()
        HERE.request.done = True
        HERE.request = None
        REQUEST.reset(token)


class Serial:
    """The service's upload lock (runs_lock), which also tells this thread it holds it (holding)."""

    def __init__(self):
        self._lock = threading.Lock()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        got = self._lock.acquire(blocking, timeout)
        if got:
            HERE.serial = getattr(HERE, 'serial', 0) + 1
        return got

    def release(self) -> None:
        HERE.serial = getattr(HERE, 'serial', 0) - 1
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()
