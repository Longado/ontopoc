"""A small client for the OntoPoc API v1 (/api/v1). Standard library only.

    from ontopoc_client import Client
    c = Client("https://host", token=os.environ["ONTOPOC_TOKEN"])
    orders = c.objects("order").where("status", "eq", "shipped").view("valid_orders")
    for o in orders.iterate(page_size=1000): ...
    total = orders.aggregate("sum", measure="amount", group_by="region")

Every answer says which definitions it stood on (`standing`) and which dataset versions it read (`datasets`). A refusal raises Refused, or one of its kinds:
Unconfirmed (the set reads a definition not confirmed), SetMoved (the data or a definition moved under a set being paged: start again), RateLimited,
Unreachable (no answer: the connection failed, broke or timed out). A busy or
rate-limited answer is retried at most three times, after its Retry-After. No redirect is followed: the token goes only to the address given, and over plain
http only to this machine."""
from __future__ import annotations

import http.client
import ipaddress
import json
import time
import urllib.error
import urllib.parse
import urllib.request

__version__ = '1.0.0'
API_MAJOR = '1'
RETRIES = 3

# every operation of the OpenAPI document (docs/api/openapi-v1.json), and the client method that makes it
OPERATIONS = {
    'getOntology': 'ontology', 'getObjectType': 'types', 'loadObjects': 'load', 'aggregateObjects': 'aggregate', 'callFunction': 'functions.call',
    'getFunctionRun': 'functions.run', 'requestAction': 'actions.request', 'listActionRequests': 'actions.requests', 'getActionRequest': 'actions.get',
    'getOpenApi': 'openapi',
}


class Refused(Exception):
    """The service refused: `status` (HTTP), `code` (English, stable), the message, and the `standing` when it names what was not confirmed."""

    def __init__(self, status: int, code: str, message: str, standing: dict | None = None, body: dict | None = None):
        super().__init__(f'{code}: {message}')
        self.status, self.code, self.message, self.standing, self.body = status, code, message, standing, body or {}


class Unconfirmed(Refused):
    """The set reads a definition that is not confirmed (409 unconfirmed); `standing` names it."""


class SetMoved(Refused):
    """What a set being paged stands on moved (409 set_moved): read it again from the first page."""


class RateLimited(Refused):
    """More requests than the rate (429), still after the retries."""


class Unreachable(Refused):
    """No answer came: the service could not be reached, the connection broke or timed out (status 0, code unreachable)."""


KINDS = {'unconfirmed': Unconfirmed, 'set_moved': SetMoved, 'rate_limited': RateLimited}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None   # the 3xx is answered as it is: the token is not sent to another address


class Answer:
    """An answer: `data`, `standing`, `datasets`, `rows_limited`."""

    def __init__(self, body: dict):
        self.body = body
        self.data = body.get('data')
        self.standing = body.get('standing') or {}
        self.datasets = body.get('datasets') or {}
        self.rows_limited = bool(body.get('rows_limited'))


class Page(Answer):
    """One page of an object set: `columns`, `rows` (dicts by property), `total`, `next_page_token`."""

    def __init__(self, body: dict):
        super().__init__(body)
        self.columns = self.data['columns']
        names = [c['column'] for c in self.columns]
        self.rows = [dict(zip(names, row)) for row in self.data['rows']]
        self.total = self.data['total']
        self.next_page_token = self.data.get('next_page_token')


class Aggregate(Answer):
    """An aggregate: `value` (no group), `groups` (by group), `table` (stats)."""

    def __init__(self, body: dict):
        super().__init__(body)
        self.value = self.data.get('value')
        self.groups = self.data.get('groups')
        self.table = self.data.get('table')


class ObjectSet:
    """Objects of one type, narrowed step by step; each step gives a new set."""

    def __init__(self, client: 'Client', spec: dict):
        self._client, self.spec = client, spec

    def _with(self, **more) -> 'ObjectSet':
        return ObjectSet(self._client, {**self.spec, **more})

    def where(self, prop: str, op: str, value=None) -> 'ObjectSet':
        condition = {'property': prop, 'op': op, **({'value': str(value)} if value is not None else {})}
        return self._with(where=[*self.spec.get('where', []), condition])

    def view(self, name: str) -> 'ObjectSet':
        return self._with(view=name)

    def search(self, word: str) -> 'ObjectSet':
        return self._with(search=word)

    def linked(self, link: str, object_type: str | None = None, side: str | None = None) -> 'ObjectSet':
        """The objects this set links to along a relation (one hop). The type at the other end is worked out by the service unless given; `side` (from or to)
        is needed for a relation of a type to itself."""
        hop = {'link': link, 'object_set': self.spec, **({'side': side} if side else {})}
        return ObjectSet(self._client, {**({'object_type': object_type} if object_type else {}), 'linked': hop})

    def page(self, page_size: int = 100, page_token: str | None = None, confirmed_only: bool = True) -> Page:
        return self._client.load(self.spec, page_size, page_token, confirmed_only)

    def iterate(self, page_size: int = 100, confirmed_only: bool = True):
        """Every object of the set as a dict, page after page; SetMoved when the set moved between two pages."""
        token = None
        while True:
            got = self.page(page_size, token, confirmed_only)
            yield from got.rows
            token = got.next_page_token
            if token is None:
                return

    def aggregate(self, fn: str = 'count', measure: str | None = None, group_by=None, top: int | None = None, order: str | None = None, stats: bool = False,
                  confirmed_only: bool = True) -> Aggregate:
        """group_by: a property, or (link, property) for a property of the object at the one end of a many-to-one link."""
        if isinstance(group_by, tuple):
            group_by = {'link': group_by[0], 'property': group_by[1]}
        return self._client.aggregate(self.spec, fn, measure, group_by, top, order, stats, confirmed_only)

    def __repr__(self) -> str:
        return f'ObjectSet({json.dumps(self.spec, ensure_ascii=False)})'


class _Functions:
    def __init__(self, client: 'Client'):
        self._client = client

    def call(self, function: str, profile: str | None = None) -> Answer:
        """The published version run over what the caller may read: `.data['table']`, `.data['record']`. A token needs a profile that grants it."""
        got = Answer(self._client._send('POST', '/functions/call', {'function': function, **({'profile': profile} if profile else {})}))
        got.table, got.record = got.data.get('table'), got.data.get('record')
        return got

    def run(self, record: int) -> dict:
        return self._client._send('GET', f'/functions/runs/{int(record)}')['data']


class _Actions:
    def __init__(self, client: 'Client'):
        self._client = client

    def request(self, action: str, key: dict, params: dict | None = None, reason: str | None = None, profile: str | None = None, idempotency_key: str | None = None) -> dict:
        """An action request: a pending record a person approves ({'request', 'record', 'state': 'waiting'}). `idempotency_key`: one key per attempt (not the object
        key): the same key and request sent again answers the first with 'replayed': True and makes no second record; another request under it raises Refused
        (code idempotency_conflict). A request that was rejected answers 'rejected' under its key for ever: a rerun is a new key."""
        body = {'action': action, 'key': key, **({'params': params} if params else {}), **({'reason': reason} if reason else {}), **({'profile': profile} if profile else {}),
                **({'idempotency_key': idempotency_key} if idempotency_key is not None else {})}
        return self._client._send('POST', '/actions/request', body)['data']

    def requests(self) -> dict:
        return self._client._send('GET', '/actions/requests')['data']

    def get(self, request: int) -> dict:
        return self._client._send('GET', f'/actions/requests/{int(request)}')['data']


def _this_machine(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_base(base: str, token: str | None) -> None:
    """A token goes over https, or over plain http only to this machine (a loopback address or localhost), where nothing between can read it."""
    url = urllib.parse.urlsplit(base)
    if url.scheme not in ('http', 'https') or not url.hostname:
        raise ValueError(f'the address must start with https:// (or http:// on this machine): {base!r}')
    if token and url.scheme == 'http' and not _this_machine(url.hostname):
        raise ValueError(f'a token is sent over https only, or over plain http to this machine (127.0.0.1, ::1, localhost): {url.hostname!r} is neither')


class Client:
    def __init__(self, base: str, token: str | None = None, language: str | None = None, timeout: float = 60.0, sleep=time.sleep):
        _check_base(base, token)
        self.base = base.rstrip('/')
        self._token, self.language, self.timeout, self._sleep = token, language, timeout, sleep
        self._opener = urllib.request.build_opener(_NoRedirect)
        self.functions, self.actions = _Functions(self), _Actions(self)

    def __repr__(self) -> str:
        return f'Client({self.base!r})'   # never the token

    # the operations
    def ontology(self) -> dict:
        return self._send('GET', '/ontology')['data']

    def types(self, name: str, confirmed_only: bool = True) -> dict:
        return self._send('GET', f'/types/{urllib.parse.quote(name, safe="")}' + ('' if confirmed_only else '?confirmed_only=false'))['data']

    def objects(self, object_type: str) -> ObjectSet:
        return ObjectSet(self, {'object_type': object_type})

    def load(self, object_set: dict, page_size: int = 100, page_token: str | None = None, confirmed_only: bool = True) -> Page:
        body = {'object_set': object_set, 'page_size': page_size, **({'page_token': page_token} if page_token else {}), **({} if confirmed_only else {'confirmed_only': False})}
        return Page(self._send('POST', '/objects/load', body))

    def aggregate(self, object_set: dict, fn: str = 'count', measure=None, group_by=None, top=None, order=None, stats: bool = False, confirmed_only: bool = True) -> Aggregate:
        body = {'object_set': object_set, 'fn': fn, **{k: v for k, v in (('measure', measure), ('group_by', group_by), ('top', top), ('order', order)) if v is not None},
                **({'stats': True} if stats else {}), **({} if confirmed_only else {'confirmed_only': False})}
        return Aggregate(self._send('POST', '/objects/aggregate', body))

    def openapi(self) -> dict:
        return self._send('GET', '/openapi.json', envelope=False)

    # the transport
    def _send(self, method: str, path: str, body: dict | None = None, envelope: bool = True) -> dict:
        headers = {'Accept': 'application/json'}
        if self._token:
            headers['Authorization'] = f'Bearer {self._token}'
        if self.language:
            headers['Accept-Language'] = self.language
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        for attempt in range(RETRIES + 1):
            request = urllib.request.Request(self.base + '/api/v1' + path, data=data, headers=headers, method=method)
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    got = json.loads(response.read().decode('utf-8'))
                    if envelope:
                        self._same_major(got)
                    return got
            except urllib.error.HTTPError as exc:
                status, text = exc.code, exc.read().decode('utf-8', 'replace')
                wait = exc.headers.get('Retry-After')
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:   # refused, reset, timed out, cut short
                reason = getattr(exc, 'reason', exc)
                raise Unreachable(0, 'unreachable', f'no answer from {self.base}: {type(reason).__name__}') from None
            if status in (429, 503) and attempt < RETRIES:
                self._sleep(float(wait) if wait and wait.replace('.', '', 1).isdigit() else 1.0)
                continue
            raise self._refusal(status, text)
        raise AssertionError('unreachable')

    @staticmethod
    def _same_major(got: dict) -> None:
        version = str(got.get('api_version', ''))
        if version.split('.')[0] != API_MAJOR:
            raise Refused(0, 'api_version', f'the service answered API version {version or "none"}; this client speaks {API_MAJOR}.x')

    @staticmethod
    def _refusal(status: int, text: str) -> Refused:
        try:
            body = json.loads(text)
        except ValueError:
            body = {}
        error = body.get('error') if isinstance(body, dict) else None
        if isinstance(error, dict):
            code, message = str(error.get('code') or 'error'), str(error.get('message') or '')
        else:
            code, message = 'http_' + str(status), str(error or text[:200])
        return KINDS.get(code, Refused)(status, code, message, body.get('standing') if isinstance(body, dict) else None, body if isinstance(body, dict) else None)
