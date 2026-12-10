"""Who is acting in this thread. The HTTP gate sets it for each request; the store reads it when it writes a name, to keep the account's id
beside the name that was written (the name is a snapshot, so renaming a person does not rewrite history). A name that is not the actor's
(an old free-text signature, a signature typed under --no-auth) gets no id."""
from __future__ import annotations

from contextvars import ContextVar

_actor: ContextVar[dict | None] = ContextVar('actor', default=None)
_address: ContextVar[str | None] = ContextVar('address', default=None)


def set_actor(user: dict | None, address: str | None = None) -> None:
    """The signed-in person for this request, or None (nobody, or the built-in local admin, who has no account); and the caller's address as the gate saw it
    (auth_http.Gate.client), which a line written with a token keeps (log_chain)."""
    _actor.set(user if user and user.get('id') is not None else None)
    _address.set(address if user and user.get('id') is not None else None)


def current_actor() -> dict | None:
    return _actor.get()


def token_mark() -> str | None:
    """The label of the token this request carries ('' for a token without one), or None for a signed-in session and for work nobody asked for (an upload a
    schedule runs). Kept with every log line the request writes, so the log says a token did it."""
    user = _actor.get()
    return None if user is None or user.get('token_id') is None else user.get('token_label') or ''


def token_id() -> int | None:
    """The id of the token this request carries, None for a signed-in session and for work nobody asked for."""
    user = _actor.get()
    return None if user is None else user.get('token_id')


def token_address() -> str | None:
    """The caller's address when the request carries a token: kept with each line it writes. None at the page, where a person signed in."""
    return _address.get() if token_id() is not None else None


def actor_id_for(name: str | None) -> int | None:
    """The actor's account id when `name` is the actor's own display name."""
    user = _actor.get()
    return user['id'] if user and name is not None and user['display_name'] == name else None
