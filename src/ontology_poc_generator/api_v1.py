"""/api/v1: a versioned door for a team's own code (card object-set-api-sdk, stage 1).

A thin layer over what already answers: the explorer for object sets (a type, a view, up to 8 conditions, a search and one hop along a relation), published
functions, and agents' action requests. It has no SQL and reads no row of its own: rows come only through the explorer, which reads them as the asker may. What
it adds:

  - one table of operations (OPERATIONS), from which the OpenAPI 3.1 document is generated (openapi; docs/api/openapi-v1.json is its golden, and
    docs/api/openapi-v1.0.0.json the baseline frozen at first ship: v1 only grows by additions);
  - one envelope on every answer: {api_version, data, rows_limited, standing (the definitions it stood on, with their versions), datasets (the versions read)};
    a refusal is {api_version, error: {code, message}}, the code English and stable, the message in the asker's language;
  - definitions not confirmed are refused by default (confirmed_only), 409 unconfirmed with the standing that names them; a builder may ask for the grey answer;
  - pages of up to 1,000 by row number, not by OFFSET, with sealed page tokens (source_vault, its own subkey) pinned to the definitions, the dataset versions,
    the row rule and the columns kept from the reader: a token continues exactly where its page ended, or is refused (409 set_moved, 400 bad_page_token);
  - a rate per person, every call of each of their tokens charged to it as well as to the token's own: ONTOPOC_API_RATE a second (default 10), bursts of
    ONTOPOC_API_BURST (default 20), in memory, on /api/v1 only; past it, 429 rate_limited with Retry-After. Heavy work is the explorer's rule: an aggregate, and a page of more than one explorer page (50 rows),
    take a slot of heavy_work (503 busy with Retry-After when none comes); a page of at most 50 rows does not.

Tokens and scopes are as on every other route; nothing here confirms or approves (an action request waits for a person)."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ontology_poc_generator import agent_access, agent_requests, explorer, heavy_work, published_functions, source_vault
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import TypeRefused
from ontology_poc_generator.workspace_store import open_workspace

API_VERSION = '1.0'   # every answer says it; a client refuses another major
DOCUMENT_VERSION = '1.0.0'   # the OpenAPI document's info.version: semver, additions only within 1.x
PREFIX = '/api/v1'
PAGE_DEFAULT, PAGE_MOST = 100, 1000
SEALED_LENGTH = 384   # a page token's plain text is padded to this, so its length says nothing of the row number it holds
RATE, BURST = 10.0, 20
CURSOR = b'cursor'

CODES = {400: 'bad_request', 401: 'unauthorized', 403: 'forbidden', 404: 'not_found', 409: 'conflict', 413: 'too_large', 415: 'bad_request', 429: 'rate_limited',
         503: 'busy'}


class Refused(Exception):
    """A refusal of this layer: `status`, `code` (English, stable), str() the message in the asker's language, `more` added to the error (a standing)."""

    def __init__(self, status: int, code: str, message: str, **more):
        super().__init__(message)
        self.status, self.code, self.more = status, code, more


def _clock() -> float:
    return time.monotonic()


# --- the rate per token or person --------------------------------------------------------------------------------------------------------------------------

class RateLimit:
    """A token bucket per asker: `rate` a second, `burst` at once. take() says how long to wait (0: go on)."""

    KEEP = 4096   # askers remembered before the full buckets are let go

    def __init__(self, rate: float = RATE, burst: int = BURST):
        self.rate, self.burst = rate, burst
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    @classmethod
    def from_environment(cls, env) -> 'RateLimit':
        def read(name, kind, default):
            try:
                value = kind(env.get(name) or default)
            except ValueError:
                return default
            return value if value > 0 and math.isfinite(value) else default
        return cls(read('ONTOPOC_API_RATE', float, RATE), read('ONTOPOC_API_BURST', int, BURST))

    def take(self, *who: str) -> float:
        """One call charged to every bucket named (a token's and its person's): all of them pay, or none does and the longest wait is said."""
        now = _clock()
        with self._lock:
            if len(self._buckets) > self.KEEP:   # a bucket refilled to the brim is the same as none
                full = self.burst / self.rate
                self._buckets = {k: v for k, v in self._buckets.items() if now - v[1] < full}
            filled = {}
            for name in dict.fromkeys(who):
                tokens, at = self._buckets.get(name, (float(self.burst), now))
                filled[name] = min(float(self.burst), tokens + max(now - at, 0.0) * self.rate)
            short = [(1.0 - tokens) / self.rate for tokens in filled.values() if tokens < 1.0]
            for name, tokens in filled.items():
                self._buckets[name] = (tokens if short else tokens - 1.0, now)
            return max(short, default=0.0)


def _askers(user: dict | None) -> tuple[str, ...]:
    """The buckets a call is charged to: the person's always, and the token's when it came with one (more tokens give a person no more than the rate)."""
    if not user or user.get('id') is None:
        return ('local',)
    person = f'user:{user["id"]}'
    return (person, f'token:{user["token_id"]}') if user.get('token_id') is not None else (person,)


# --- what was sent ---------------------------------------------------------------------------------------------------------------------------------------

def _bad(zh: str, en: str):
    raise Refused(400, 'bad_request', tr(zh, en))


def _fields(payload: dict, allowed: tuple, what: str) -> None:
    """what: the part's name, already in the asker's language."""
    if not isinstance(payload, dict):
        _bad(f'{what}要是一个 JSON 对象', f'{what} must be a JSON object')
    extra = sorted(k for k in payload if k not in allowed)
    if extra:
        _bad(f'{what}没有这些字段：{"、".join(extra)}', f'{what} has no field {", ".join(extra)}')


def _flag(payload: dict, name: str, default: bool) -> bool:
    value = payload.get(name, default)
    if not isinstance(value, bool):
        _bad(f'{name} 要写 true 或 false', f'{name} must be true or false')
    return value


def _query(conn, user: dict | None, given, depth: int = 0) -> dict:
    """The explorer query an object set stands for: {object_type, view?, where: [{property, op, value?}], search?, linked?: {link, side?, object_set}}. One
    hop; a set that links again is refused, as the explorer refuses a second pivot."""
    _fields(given, ('object_type', 'view', 'where', 'search', 'linked'), tr('对象集', 'An object set'))
    where = given.get('where', [])
    if not isinstance(where, list) or len(where) > explorer.MAX_FILTERS:
        _bad(f'where 是条件列表，最多 {explorer.MAX_FILTERS} 个', f'where is a list of at most {explorer.MAX_FILTERS} conditions')
    filters = []
    for w in where:
        _fields(w, ('property', 'op', 'value'), tr('条件', 'A condition'))
        filters.append({'field': w.get('property'), 'op': w.get('op'), 'value': '' if w.get('value') is None else w.get('value')})
    query = {'type': given.get('object_type'), 'view': given.get('view'), 'filters': filters, **({'search': given['search']} if 'search' in given else {})}
    linked = given.get('linked')
    if linked is not None:
        if depth:
            _bad('只能沿关系走一步：linked 里的对象集不能再写 linked', 'One hop only: the object set inside linked cannot link again')
        _fields(linked, ('link', 'side', 'object_set'), 'linked')
        if linked.get('side') not in (None, 'from', 'to'):
            _bad('side 要写 from 或 to', 'side must be from or to')
        source = _query(conn, user, linked.get('object_set'), depth + 1)
        side, target = explorer.hop(conn, user, linked.get('link'), source['type'], linked.get('side'), query['type'] if isinstance(query['type'], str) else None)
        query.update(type=target, pivot={'relation': linked.get('link'), 'side': side, 'source': source})
    elif not isinstance(query['type'], str) or not query['type']:
        _bad('要写明对象类型（object_type）', 'Say which object type (object_type)')
    return explorer.normalize_query(query, depth)


def _set_digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


# --- page tokens -------------------------------------------------------------------------------------------------------------------------------------------

def _not_a_token() -> Refused:
    """One refusal for a token that was changed, is another person's, or another set's: which of them is not said."""
    return Refused(400, 'bad_page_token', tr('page_token 不是这个对象集给你的下一页：请从第一页重新读', 'page_token is not the next page of this object set for you: start again from the first page'))


def _seal(folder: Path | None, state: dict) -> str:
    plain = json.dumps(state, separators=(',', ':'))
    if len(plain) > SEALED_LENGTH:
        raise ValueError('a page token outgrew its padding')
    return source_vault.seal(folder, plain.ljust(SEALED_LENGTH), purpose=CURSOR)


def _unseal(folder: Path | None, token, who: list, wanted: str) -> dict:
    if not isinstance(token, str) or len(token) > 2 * SEALED_LENGTH:
        raise _not_a_token()
    try:
        state = json.loads(source_vault.unseal(folder, token, purpose=CURSOR))
    except (ValueError, KeyError, TypeError):   # VaultError, a broken JSON or a text that is not UTF-8
        raise _not_a_token() from None
    if not isinstance(state, dict) or state.get('v') != 1 or state.get('who') != who or state.get('set') != wanted or not isinstance(state.get('rid'), int):
        raise _not_a_token()
    return state


# --- the envelope ------------------------------------------------------------------------------------------------------------------------------------------

def _standing(said: dict) -> dict:
    return {'confirmed': said['confirmed'], 'why': said['why'], 'definitions': said['definitions']}


def _checker(confirmed_only: bool, pins: str | None):
    """The check run before any row is read: what a page token was pinned to has not moved, and nothing read is unconfirmed when only confirmed is asked for."""
    def check(said: dict) -> None:
        if pins is not None and said['pins'] != pins:
            raise Refused(409, 'set_moved', tr('这个对象集在上一页之后变了（数据有了新版本、定义被退回或改过、行规则或不让看的列变了）：请从第一页重新读',
                                               'This object set changed after the last page (a new data version, a definition sent back or edited, a row rule or a hidden column changed): start again from the first page'))
        if confirmed_only and not said['confirmed']:
            raise Refused(409, 'unconfirmed', tr(f'这个回答用到还没确认的定义：{said["why"]}。搭建者可以写 confirmed_only: false 看灰色的回答',
                                                 f'This answer reads definitions that are not confirmed: {said["why"]}. A builder may send confirmed_only: false for the grey answer'),
                          standing=_standing(said))
    return check


def _envelope(data, said: dict | None = None, rows_limited: bool = False) -> dict:
    standing = _standing(said) if said else {'confirmed': True, 'why': None, 'definitions': []}
    return {'api_version': API_VERSION, 'data': data, 'rows_limited': rows_limited, 'standing': standing, 'datasets': (said or {}).get('datasets', {})}


def wrapped(status: int, payload):
    """A refusal another part of the service sent on an /api/v1 path (the sign-in gate, a body too large, a busy gate), in v1's error envelope."""
    if status < 400 or not isinstance(payload, dict) or not isinstance(payload.get('error'), str):
        return status, payload
    more = {k: v for k, v in payload.items() if k not in ('error', 'code')}
    return status, {'api_version': API_VERSION, 'error': {'code': payload.get('code') or CODES.get(status, 'error'), 'message': payload['error'], **more}}


# --- the operations ----------------------------------------------------------------------------------------------------------------------------------------

def _user_role(user: dict | None) -> str:
    return (user or {}).get('role') or 'viewer'


def get_ontology(ctx, h, conn, payload, params, query) -> dict:
    user = h.user
    from ontology_poc_generator import object_actions
    with agent_access._one_moment(conn):
        found = agent_access.definitions(conn, user)
        versions = agent_access.pins(conn, user)
        unconfirmed = agent_access._not_confirmed(conn, user)
        functions = published_functions.listing(conn, user)['functions']
        actions = []
        if _user_role(user) != 'viewer':
            for t in found['types']:
                actions += object_actions.list_actions(conn, t['id'], user)
    definitions = {k: found[k] for k in ('types', 'relations', 'views', 'derived')}
    return _envelope({'definitions': definitions, 'versions': versions, 'unconfirmed': unconfirmed, 'functions': functions, 'actions': actions})


def get_object_type(ctx, h, conn, payload, params, query) -> dict:
    said = (query.get('confirmed_only') or ['true'])[-1]
    if said not in ('true', 'false'):
        _bad('confirmed_only 要写 true 或 false', 'confirmed_only must be true or false')
    confirmed_only = said == 'true'
    got = explorer.describe(conn, h.user, params['type'], check=_checker(confirmed_only, None))
    meta = got['meta']
    data = {'type': meta['type'], 'dataset': meta['dataset'], 'dataset_version': meta['dataset_version'], 'objects': meta['rows'], 'fields': meta['fields'],
            'views': meta['views'], 'links': meta['relations'], 'group_through': meta['reach'], 'filter_ops': list(explorer.FILTER_OPS), 'aggregations': list(explorer.AGGREGATIONS)}
    return _envelope(data, got, meta['rows_limited'])


def load_objects(ctx, h, conn, payload, params, query) -> dict:
    _fields(payload, ('object_set', 'page_size', 'page_token', 'confirmed_only'), tr('请求', 'The request'))
    size = payload.get('page_size', PAGE_DEFAULT)
    if not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= PAGE_MOST:
        _bad(f'page_size 是 1 到 {PAGE_MOST} 的整数', f'page_size is a whole number from 1 to {PAGE_MOST:,}')
    confirmed_only = _flag(payload, 'confirmed_only', True)
    user = h.user or {}
    who = [user.get('id'), user.get('token_id')]
    wanted = _set_digest({'set': payload.get('object_set'), 'confirmed_only': confirmed_only})
    token = payload.get('page_token')
    state = _unseal(ctx['folder'], token, who, wanted) if token is not None else None
    with explorer.one_read(conn):
        q = _query(conn, h.user, payload.get('object_set'))
        got = explorer.page_after(conn, h.user, q, state['rid'] if state else None, size, count=state is None,
                                  check=_checker(confirmed_only, state['pins'] if state else None), confirmed_columns_only=confirmed_only)
    total = state['total'] if state else got['total']
    following = None if got['last'] is None else _seal(ctx['folder'], {'v': 1, 'who': who, 'set': wanted, 'pins': got['pins'], 'rid': got['last'], 'total': total})
    return _envelope({'columns': got['columns'], 'rows': got['rows'], 'total': total, 'next_page_token': following, 'enums': got['enums']}, got, got['rows_limited'])


CHART_OUT = ('rows', 'fn', 'group', 'measure', 'value', 'groups', 'groups_hidden', 'rows_hidden', 'hidden_groups', 'columns', 'table', 'groups_model_written', 'ai_generated',
             'doubled', 'unplaced', 'unplaced_groups', 'unplaced_rows', 'unplaced_through')


def aggregate_objects(ctx, h, conn, payload, params, query) -> dict:
    _fields(payload, ('object_set', 'fn', 'measure', 'group_by', 'top', 'order', 'stats', 'confirmed_only'), tr('请求', 'The request'))
    confirmed_only = _flag(payload, 'confirmed_only', True)
    stats = _flag(payload, 'stats', False)
    group = payload.get('group_by')
    if isinstance(group, dict):
        _fields(group, ('link', 'property'), 'group_by')
        if not isinstance(group.get('link'), str) or not isinstance(group.get('property'), str):
            _bad('group_by 写一个属性，或 {link, property}：沿多对一关系到另一端对象的属性', 'group_by is a property, or {link, property}: a property of the object at the one end of a many-to-one link')
        group = f'{explorer.VIA}{group["link"]}:{group["property"]}'
    chart = {'kind': 'table' if stats else 'bar' if group is not None else 'number', 'group': group, 'measure': payload.get('measure'), 'fn': payload.get('fn', 'count'),
             'top': payload.get('top'), 'order': payload.get('order')}
    with explorer.one_read(conn):
        q = _query(conn, h.user, payload.get('object_set'))
        got = explorer.aggregate(conn, h.user, q, chart, check=_checker(confirmed_only, None), confirmed_only=confirmed_only)
    body = got['chart']
    return _envelope({k: body[k] for k in CHART_OUT if k in body}, got, body['rows_limited'])


def _function_rows_limited(inputs: list[dict]) -> bool:
    # Older type and view inputs did not record whether the caller had all rows.
    return any(i.get('rows_limited', i['kind'] in ('type', 'view')) for i in inputs)


def _function_standing(record: dict, table: dict | None) -> dict | None:
    """None when the output is code's over confirmed definitions; else {confirmed: false, why}: a model wrote some of it (a model block, or an input column a
    model wrote: the record says model_written, even when the run failed part-way and gave no table), or the run failed."""
    if record.get('model_written'):
        names = [c['name'] for c in (table or {}).get('columns', []) if c.get('model_written')]
        return {'confirmed': False, 'why': tr(f'输出里的 {"、".join(names)} 是模型写的，没有人确认过', f'{", ".join(names)} in the output was written by a model and no one has confirmed it')
                if names else tr('这次运行用到模型写的文字，没有人确认过', 'This run used text a model wrote, and no one has confirmed it')}
    if record.get('status') == 'failed':
        return {'confirmed': False, 'why': tr('这次运行没有跑完', 'This run did not finish')}
    return None


def call_function(ctx, h, conn, payload, params, query) -> dict:
    got = published_functions.call(conn, h.user, payload, ctx.get('gateway'))
    inputs = got['record']['inputs']
    definitions = [{'id': i['element'], 'kind': i['kind'], 'name': i['name'], 'state': 'confirmed', 'version': i.get('version')} for i in inputs]
    datasets = {i['dataset']: i['dataset_version'] for i in inputs if i.get('dataset')}
    standing = _function_standing(got['record'], got.get('table'))
    return _envelope(got, {**(standing or {'confirmed': True, 'why': None}), 'definitions': definitions, 'datasets': datasets}, _function_rows_limited(inputs))


def get_function_run(ctx, h, conn, payload, params, query) -> dict:
    record = published_functions.record(conn, h.user, params['id'])
    standing = _function_standing(record, None)
    return _envelope(record, {**standing, 'definitions': []} if standing else None, _function_rows_limited(record['inputs']))


def request_action(ctx, h, conn, payload, params, query) -> dict:
    with ctx['lock']:
        return _envelope(agent_requests.submit(conn, payload, h.signer(payload, 'who'), h.user))


def list_action_requests(ctx, h, conn, payload, params, query) -> dict:
    return _envelope(agent_requests.listing(conn, h.user))


def get_action_request(ctx, h, conn, payload, params, query) -> dict:
    return _envelope(agent_requests.one(conn, h.user, params['id']))


def get_openapi(ctx, h, conn, payload, params, query) -> None:
    return None   # served as the golden's bytes (handle)


# --- the document ------------------------------------------------------------------------------------------------------------------------------------------

def _ref(name: str) -> dict:
    return {'$ref': f'#/components/schemas/{name}'}


ANY = {}
TEXT = {'type': 'string'}
OBJECT = {'type': 'object', 'additionalProperties': True}
SCHEMAS = {
    'Condition': {'type': 'object', 'additionalProperties': False, 'required': ['property', 'op'], 'properties': {
        'property': {'type': 'string', 'description': 'A property of the type, or derived:<name> for a derived property'},
        'op': {'type': 'string', 'enum': ['eq', 'ne', 'contains', 'name_is', 'gt', 'ge', 'lt', 'le', 'empty', 'filled']},
        'value': {'type': 'string', 'description': 'Not for empty and filled'}}},
    'Linked': {'type': 'object', 'additionalProperties': False, 'required': ['link', 'object_set'], 'properties': {
        'link': {'type': 'string', 'description': "A relation's English name"},
        'side': {'type': 'string', 'enum': ['from', 'to'], 'description': 'Which end of the relation the inner set is on; needed only for a relation of a type to itself'},
        'object_set': _ref('ObjectSet')}},
    'ObjectSet': {'type': 'object', 'additionalProperties': False, 'description': 'Objects of one type: conditions ANDed, a view, a search word, one hop along a relation', 'properties': {
        'object_type': {'type': 'string', 'description': 'Needed unless linked names the way to it'},
        'view': {'type': 'string'},
        'where': {'type': 'array', 'maxItems': explorer.MAX_FILTERS, 'items': _ref('Condition')},
        'search': {'type': 'string', 'maxLength': 100},
        'linked': _ref('Linked')}},
    'LoadRequest': {'type': 'object', 'additionalProperties': False, 'required': ['object_set'], 'properties': {
        'object_set': _ref('ObjectSet'), 'page_size': {'type': 'integer', 'minimum': 1, 'maximum': PAGE_MOST, 'default': PAGE_DEFAULT},
        'page_token': {'type': 'string', 'description': 'next_page_token of the page before, for the same set'},
        'confirmed_only': {'type': 'boolean', 'default': True}}},
    'Column': {'type': 'object', 'additionalProperties': True, 'properties': {
        'column': TEXT, 'name': TEXT, 'type': TEXT, 'key': {'type': 'boolean'}, 'derived': {'type': 'boolean'}, 'confirmed': {'type': 'boolean'},
        'model_written': {'type': 'boolean'}, 'ai_generated': {'type': 'boolean'}}},
    'LoadData': {'type': 'object', 'additionalProperties': True, 'properties': {
        'columns': {'type': 'array', 'items': _ref('Column')}, 'rows': {'type': 'array', 'items': {'type': 'array'}},
        'total': {'type': 'integer'}, 'next_page_token': {'type': ['string', 'null']}, 'enums': OBJECT}},
    'AggregateRequest': {'type': 'object', 'additionalProperties': False, 'required': ['object_set'], 'properties': {
        'object_set': _ref('ObjectSet'), 'fn': {'type': 'string', 'default': 'count'}, 'measure': {'type': 'string'},
        'group_by': {'oneOf': [{'type': 'string'}, {'type': 'object', 'additionalProperties': False, 'required': ['link', 'property'],
                                                    'properties': {'link': TEXT, 'property': TEXT}}]},
        'top': {'type': 'integer', 'minimum': 1, 'maximum': explorer.MAX_GROUPS}, 'order': {'type': 'string', 'enum': ['desc', 'asc']},
        'stats': {'type': 'boolean', 'default': False}, 'confirmed_only': {'type': 'boolean', 'default': True}}},
    'AggregateData': {'type': 'object', 'additionalProperties': True, 'properties': {
        'rows': {'type': 'integer'}, 'value': ANY, 'groups': {'type': 'array', 'items': OBJECT}, 'groups_hidden': {'type': 'integer'},
        'rows_hidden': {'type': 'integer'}, 'hidden_groups': {'type': 'array', 'items': OBJECT}, 'table': {'type': 'array', 'items': OBJECT},
        'groups_model_written': {'type': 'boolean'}}},
    'FunctionCallRequest': {'type': 'object', 'additionalProperties': False, 'required': ['function'], 'properties': {
        'function': TEXT, 'profile': {'type': 'string', 'description': 'A confirmed agent profile that grants the function: needed with a token'}}},
    'FunctionCallData': {'type': 'object', 'additionalProperties': True, 'properties': {'record': OBJECT, 'table': OBJECT}},
    'ActionRequest': {'type': 'object', 'additionalProperties': True, 'required': ['action', 'key'], 'properties': {
        'action': TEXT, 'key': OBJECT, 'params': OBJECT, 'reason': TEXT, 'profile': TEXT,
        'idempotency_key': {'type': 'string', 'minLength': 1, 'maxLength': 64, 'description': (
            'Optional. One key per ATTEMPT, never the object key or the run id: the same key with the same request again answers the first request as it stands, with '
            'replayed: true, and makes no second pending record; the same key with another request is 409 idempotency_conflict. A key is the caller\'s own, scoped by '
            'token and action. A refused call does not hold its key. A request that was rejected, withdrawn or expired still answers its own state under its key for ever, '
            'so a rerun of the same object is a new key (for example CUBE-0412#2). One line, 1 to 64 characters.')}}},
    'ActionRequestData': {'type': 'object', 'additionalProperties': True, 'properties': {
        'request': {'type': 'integer'}, 'record': {'type': 'integer'}, 'state': TEXT, 'replayed': {'type': 'boolean'}}},
    'Definition': {'type': 'object', 'additionalProperties': True, 'properties': {
        'id': TEXT, 'kind': TEXT, 'name': TEXT, 'state': {'type': ['string', 'null']}, 'version': {'type': ['integer', 'null']},
        'confirmed_by': {'type': ['string', 'null']}, 'confirmed_on': {'type': ['string', 'null']}, 'self_confirmed': {'type': 'boolean'},
        'reason': {'type': ['string', 'null']}}},
    'Standing': {'type': 'object', 'additionalProperties': True, 'properties': {
        'confirmed': {'type': 'boolean'}, 'why': {'type': ['string', 'null']}, 'definitions': {'type': 'array', 'items': _ref('Definition')}}},
    'Envelope': {'type': 'object', 'additionalProperties': True, 'required': ['api_version', 'data', 'rows_limited', 'standing', 'datasets'], 'properties': {
        'api_version': TEXT, 'data': ANY, 'rows_limited': {'type': 'boolean'}, 'standing': _ref('Standing'),
        'datasets': {'type': 'object', 'additionalProperties': {'type': 'integer'}}}},
    'Error': {'type': 'object', 'additionalProperties': True, 'required': ['api_version', 'error'], 'properties': {
        'api_version': TEXT, 'error': {'type': 'object', 'additionalProperties': True, 'required': ['code', 'message'], 'properties': {
            'code': {'type': 'string', 'description': 'bad_request, unauthorized, forbidden, not_found, conflict, unconfirmed, set_moved, bad_page_token, too_large, rate_limited, '
                                                      'busy; a function call and an action request keep their own codes'},
            'message': {'type': 'string', 'description': "In the asker's language (Accept-Language)"}}},
        'standing': _ref('Standing')}},
}

# method, path, operationId, role, token (read: a read token may make it; logged: a read token is refused by its handler, and the call kept), summary,
# request schema, data schema, handler
OPERATIONS = [dict(zip(('method', 'path', 'operation_id', 'role', 'token', 'summary', 'request', 'data', 'handler'), row)) for row in (
    ('GET', '/api/v1/ontology', 'getOntology', 'viewer', None, 'The definitions this reader may see, their versions, the published functions; for a builder also what is not confirmed and the actions', None, None, get_ontology),
    ('GET', '/api/v1/types/{type}', 'getObjectType', 'viewer', None, 'One object type: its properties, views, links each way, objects and dataset version', None, None, get_object_type),
    ('POST', '/api/v1/objects/load', 'loadObjects', 'viewer', 'read', 'A page of an object set, in row order, with a token for the next', 'LoadRequest', 'LoadData', load_objects),
    ('POST', '/api/v1/objects/aggregate', 'aggregateObjects', 'viewer', 'read', 'One value, or a value per group, over an object set', 'AggregateRequest', 'AggregateData', aggregate_objects),
    ('POST', '/api/v1/functions/call', 'callFunction', 'viewer', 'read', 'Run the published version of a function over what the caller may read; kept as a run record', 'FunctionCallRequest', 'FunctionCallData', call_function),
    ('GET', '/api/v1/functions/runs/{id}', 'getFunctionRun', 'viewer', None, "One of the caller's own run records", None, None, get_function_run),
    ('POST', '/api/v1/actions/request', 'requestAction', 'viewer', 'logged', "An agent's action request: a pending record a person approves; a refusal keeps its code and the call is kept", 'ActionRequest', 'ActionRequestData', request_action),
    ('GET', '/api/v1/actions/requests', 'listActionRequests', 'viewer', None, 'The agent requests this reader may read, newest first', None, None, list_action_requests),
    ('GET', '/api/v1/actions/requests/{id}', 'getActionRequest', 'viewer', None, 'One agent request', None, None, get_action_request),
    ('GET', '/api/v1/openapi.json', 'getOpenApi', 'viewer', None, 'This document', None, None, get_openapi),
)]
_MATCH = [(op, re.compile('^' + re.sub(r'\\\{(\w+)\\\}', r'(?P<\1>[^/]+)', re.escape(op['path'])) + '$')) for op in OPERATIONS]


def openapi() -> dict:
    paths: dict = {}
    for op in OPERATIONS:
        out = {'operationId': op['operation_id'], 'summary': op['summary'], 'x-ontopoc-role': op['role'],
               'responses': {'200': {'description': 'The answer, in the envelope' if op['operation_id'] != 'getOpenApi' else 'The OpenAPI document',
                                     'content': {'application/json': {'schema': OBJECT if op['operation_id'] == 'getOpenApi' else
                                                                      {'allOf': [_ref('Envelope'), {'properties': {'data': _ref(op['data']) if op['data'] else OBJECT}}]}}}},
                             'default': {'description': 'A refusal', 'content': {'application/json': {'schema': _ref('Error')}}}}}
        if op['token']:
            out['x-ontopoc-token'] = op['token']
        names = re.findall(r'\{(\w+)\}', op['path'])
        if names:
            out['parameters'] = [{'name': n, 'in': 'path', 'required': True, 'schema': TEXT} for n in names]
        if op['operation_id'] == 'getObjectType':
            out['parameters'].append({'name': 'confirmed_only', 'in': 'query', 'required': False, 'schema': {'type': 'boolean', 'default': True}})
        if op['request']:
            out['requestBody'] = {'required': True, 'content': {'application/json': {'schema': _ref(op['request'])}}}
        paths.setdefault(op['path'], {})[op['method'].lower()] = out
    return {'openapi': '3.1.0',
            'info': {'title': 'OntoPoc API', 'version': DOCUMENT_VERSION, 'license': {'name': 'AGPL-3.0-only', 'identifier': 'AGPL-3.0-only'},
                     'description': 'Object sets, aggregates, published functions and action requests over the definitions a team confirmed. Every answer carries '
                                    'the standing and versions of what it read; definitions not confirmed are refused unless confirmed_only is false. Version 1 '
                                    'grows by additions only: clients ignore fields they do not know.'},
            'security': [{'bearer': []}, {'session': []}],
            'components': {'securitySchemes': {'bearer': {'type': 'http', 'scheme': 'bearer', 'description': 'A token an admin made for a person (read or all)'},
                                               'session': {'type': 'apiKey', 'in': 'cookie', 'name': 'ontopoc_session'}},
                           'schemas': SCHEMAS},
            'paths': paths}


def rendered() -> str:
    return json.dumps(openapi(), sort_keys=True, indent=2, ensure_ascii=False) + '\n'


_BYTES: list = []


def openapi_bytes() -> bytes:
    if not _BYTES:
        _BYTES.append(rendered().encode('utf-8'))
    return _BYTES[0]


# --- serving -----------------------------------------------------------------------------------------------------------------------------------------------

def owns(path: str) -> bool:
    return path == PREFIX or path.startswith(PREFIX + '/')


def handle(h, method: str, ctx: dict) -> None:
    """One /api/v1 request, after the sign-in gate: the rate, the operation, the answer in its envelope. ctx: {'folder' (the data folder: the page-token key),
    'workspace' (the file), 'lock' (runs_lock), 'limits' (RateLimit), 'body' (the largest body read)}."""
    url = urlsplit(h.path)
    path = url.path
    wait = ctx['limits'].take(*_askers(h.user))
    if wait:
        retry = max(1, math.ceil(wait))
        h.reply(429, {'api_version': API_VERSION, 'error': {'code': 'rate_limited', 'message': tr(f'请求太快了，请 {retry} 秒后再试', f'Too many requests. Try again in {retry} seconds')}},
                {'Retry-After': str(retry)})
        return
    found = next(((op, hit) for op, pattern in _MATCH if op['method'] == method and (hit := pattern.match(path))), None)
    if found is None:
        h.reply(404, {'api_version': API_VERSION, 'error': {'code': 'not_found', 'message': tr('没有这个 API 接口', 'Unknown API endpoint')}})
        return
    op, match = found
    if op['operation_id'] == 'getOpenApi':
        body = openapi_bytes()
        h.send_response(200)
        h.send_header('Content-Type', 'application/json; charset=utf-8')
        h.send_header('Content-Length', str(len(body)))
        h.send_header('Cache-Control', 'no-store')
        h.end_headers()
        h.wfile.write(body)
        return
    params = {k: unquote(v) for k, v in match.groupdict().items()}
    try:
        payload = h.read_json(ctx['body']) if method == 'POST' else {}
        if payload is None:
            return   # read_json said why
        conn = open_workspace(ctx['workspace'])
        try:
            body = op['handler'](ctx, h, conn, payload, params, parse_qs(url.query))
        finally:
            conn.close()
    except Refused as exc:
        h.reply(exc.status, {'api_version': API_VERSION, 'error': {'code': exc.code, 'message': str(exc)}, **exc.more})
        return
    except agent_requests.RequestRefused as exc:
        h.reply(exc.status, {'api_version': API_VERSION, 'error': {'code': exc.code, 'message': str(exc), **({'request': exc.request} if exc.request is not None else {})}})
        return
    except published_functions.FunctionRefused as exc:
        h.reply(exc.status, {'api_version': API_VERSION, 'error': {'code': exc.code or CODES.get(exc.status, 'bad_request'), 'message': str(exc)}})
        return
    except TypeRefused as exc:
        h.reply(exc.status, {'api_version': API_VERSION, 'error': {'code': CODES.get(exc.status, 'bad_request'), 'message': str(exc)}})
        return
    except (ValueError, UnicodeError) as exc:
        h.reply(400, {'api_version': API_VERSION, 'error': {'code': 'bad_request', 'message': str(exc)}})
        return
    except (heavy_work.TooBusy, OverflowError):
        raise   # answered by do_GET and do_POST: 503 with Retry-After, 400
    except Exception:   # a body no check above foresaw: answered, never a dropped connection; the trace goes to the log, not to the asker
        print(f'{method} {path}:\n{traceback.format_exc()}', file=sys.stderr, flush=True)
        h.reply(500, {'api_version': API_VERSION, 'error': {'code': 'internal', 'message': tr('服务出错了，已经记下', 'The service failed; it has been logged')}})
        return
    h.reply(200, body)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args != ['openapi']:
        print('usage: python -m ontology_poc_generator.api_v1 openapi > docs/api/openapi-v1.json', file=sys.stderr)
        return 2
    sys.stdout.write(rendered())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
