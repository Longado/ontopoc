"""HTTP write-back on an action (A15): once a change the action asked for is approved and written, its row is sent to an outside system.

The settings are part of the action's definition (content['writeback']), set by a builder signed in on the page and confirmed by another like the rest of the
action: a method, a URL, headers, query values and a JSON body template. A header value is plain text, or a secret sealed like a data source's password
(source_vault; kept in writeback_secret, never in the definition, a log line, an answer or a record). The template may use ${row.<column>} (a property of the
action's type, never one kept from anyone by a column rule or one whose values are never sent out), ${action.<field>} (ACTION_FIELDS), ${run.id} (the send's
number) and ${person.name} / ${person.username} (who approved); anything else is refused when it is saved. References go in the body's JSON strings and in query
values; the URL and the headers are fixed text.

Where it may go: a host on ONTOPOC_WRITEBACK_HOSTS (the same syntax as A2's ONTOPOC_REST_HOSTS, read through source_rest: host:port, addresses, networks; a private,
loopback or link-local address must be named itself; the cloud metadata addresses never), checked when it is saved (a metadata name is refused there,
before any lookup), after DNS on every attempt (the checked address is the one dialled) and on every redirect. Only a 307 or 308 is followed, and only to the same
scheme, host and port; any other redirect ends the send (redirect_refused), since following a 301, 302 or 303 would send the body again or turn it into a GET. The list is its own,
not ONTOPOC_REST_HOSTS: reading from a host and sending rows to it are different grants.

When it is sent: the approval queues it in the same transaction as the write (a write that fails or never happens queues nothing) and the service's sender sends
it afterwards, on its own thread, never inside a request and never under a lock. Each attempt has a timeout and the send has a total deadline; an answer of 5xx,
408, 425 or 429, a timeout or a broken connection is tried again with backoff, up to `tries` attempts (3 by default); a refused address or redirect, any other
4xx and a 2xx are final. Every send carries an Idempotency-Key, the same on each try and each resend of it. An approved undo is recorded as skipped (reason
'undo') unless the settings say send_on_undo. A builder may resend a finished or skipped send (the same body, recorded as a new send) and test-send the body
rendered from a chosen row, shown to them first (also while the action waits for confirmation: it is how the settings are tried).

Every attempt is recorded: the body sent, the status, the duration, the attempt number, a reason code (REASONS: our words, never the server's) and the first
EXCERPT bytes of the answer, with any secret replaced by *** (plain, URL-encoded and base64, the whole value and each part of it longer than 8 characters). A
body or address that would carry a secret is not sent at all. Whoever a column the send used is kept from now reads its state, status, timing and reason only.
"""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import uuid
from urllib.parse import urlencode, urljoin, urlsplit

from ontology_poc_generator.lang import tr
from ontology_poc_generator import source_rest
from ontology_poc_generator.object_actions import _action_row, _anchors, _find, _may_read, _op, _reads, _records, action_id, kind_of, record_view
from ontology_poc_generator.object_types import TypeRefused, _content, element_row, type_id, write_elements
from ontology_poc_generator.row_rules import types_on_dataset_of
from ontology_poc_generator.source_connect import SourceError, _check_address, _embedded, check_host
from ontology_poc_generator.source_vault import VaultError, seal, unseal
from ontology_poc_generator.type_access import column_allowed, hidden_columns, hidden_values
from ontology_poc_generator.workspace_sources import _directory
from ontology_poc_generator.workspace_store import current_dataset, log_line, now_text, open_workspace

ALLOW_ENV = 'ONTOPOC_WRITEBACK_HOSTS'
METHODS = ('POST', 'PUT', 'PATCH', 'DELETE', 'GET')
WITH_BODY = ('POST', 'PUT', 'PATCH')
LIMITS = {   # field -> (default, lowest, highest)
    'timeout_seconds': (10, 1, 30),     # one attempt: connecting, sending and the whole answer
    'deadline_seconds': (60, 1, 600),   # the whole send: every attempt and the waits between them
    'tries': (3, 1, 5),
    'backoff_seconds': (2, 0, 60),      # the wait before the second attempt; doubled before each next one
}
ACTION_FIELDS = ('name', 'kind', 'type', 'record', 'reason', 'submitted_by', 'approved_by', 'version')
RUN_FIELDS = ('id',)
PERSON_FIELDS = ('name', 'username')
MAX_HEADERS = 10
MAX_QUERY = 20
MAX_TEMPLATE = 8000
MAX_SENT = 64 * 1024     # the rendered body
MAX_READ = 64 * 1024     # what is read of an answer
EXCERPT = 1024           # what is kept of it, in bytes
MAX_REDIRECTS = 5
IDLE = 30.0              # seconds between the sender's looks for sends nobody woke it for
_REF = re.compile(r'\$\{([^{}]*)\}')
_RETRIED_STATUS = (408, 425, 429)
_RESERVED = {'idempotency-key', 'host', 'content-length', 'content-type', 'transfer-encoding', 'connection', 'expect', 'te', 'upgrade', 'keep-alive', 'proxy-connection'}
_PLAIN_REFUSED = {'authorization', 'proxy-authorization', 'cookie'}

# The tables are made the first time an action is given a write-back (and by a send), not with the workspace: a workspace that never uses write-back keeps the
# tables it had. The sealed header values, each send (what goes, where, its state) and each attempt of it.
SCHEMA = '''
CREATE TABLE IF NOT EXISTS writeback_secret (
    action_id TEXT NOT NULL, header TEXT NOT NULL, sealed TEXT NOT NULL, set_by TEXT, set_at TEXT NOT NULL, PRIMARY KEY (action_id, header));
CREATE TABLE IF NOT EXISTS writeback_send (
    id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, record_id INTEGER, test INTEGER NOT NULL DEFAULT 0, resend_of INTEGER,
    state TEXT NOT NULL CHECK (state IN ('queued', 'sending', 'sent', 'failed', 'skipped')), reason TEXT, idempotency_key TEXT, status INTEGER, method TEXT NOT NULL, url TEXT NOT NULL,
    headers_json TEXT NOT NULL, body TEXT NOT NULL, columns_json TEXT NOT NULL, limits_json TEXT NOT NULL, row_key_json TEXT, created_by TEXT,
    created_by_user_id INTEGER, created_at TEXT NOT NULL, next_at REAL, started_at REAL, ended_at TEXT);
CREATE INDEX IF NOT EXISTS writeback_send_action ON writeback_send(action_id, id);
CREATE TABLE IF NOT EXISTS writeback_attempt (
    id INTEGER PRIMARY KEY AUTOINCREMENT, send_id INTEGER NOT NULL, attempt INTEGER NOT NULL, at TEXT NOT NULL, status INTEGER, duration_ms INTEGER NOT NULL,
    reason TEXT NOT NULL, body TEXT NOT NULL, excerpt TEXT);
'''


def _tables(conn) -> None:
    """Make the write-back tables, one statement at a time: inside the caller's write, never committing it as executescript would."""
    for statement in (part.strip() for part in SCHEMA.split(';')):
        if statement:
            conn.execute(statement)


@contextlib.contextmanager
def _write(conn):
    """One write, all of it or none."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _made(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'writeback_send'").fetchone() is not None


REASONS = {   # code -> (Chinese, English): what happened, never what the server said
    'ok': ('已发出，对方回了 2xx', 'Sent; the server answered 2xx'),
    'http_status': ('对方回的不是 2xx', 'The server did not answer 2xx'),
    'timeout': ('这一次尝试超时', 'This attempt ran past its time limit'),
    'deadline': ('整次发送超过了总时限', 'The whole send ran past its total deadline'),
    'connect': ('连不上：没有应答或拒绝连接', 'Cannot connect: no answer, or the connection was refused'),
    'tls': ('TLS 握手或证书验证没通过', 'The TLS handshake or the certificate check failed'),
    'bad_response': ('回答的格式读不了', 'The answer could not be read as HTTP'),
    'bad_url': ('地址要写成 http:// 或 https:// 开头的完整网址', 'The address must be a full URL starting with http:// or https://'),
    'not_set_up': source_rest.NOT_SET_UP,   # ONTOPOC_WRITEBACK_HOSTS names nothing (source_rest.hosts_missing): the same check readiness.py answers with
    'not_listed': (f'主机不在写回的允许名单上（{ALLOW_ENV}）', f'The host is not on the write-back allow list ({ALLOW_ENV})'),
    'private_address': ('主机解析到内网、本机或链路本地地址，允许名单没有点名这个地址', 'The host resolves to a private, loopback or link-local address that the allow list does not name'),
    'metadata': ('地址是云服务商的元数据服务，不能发往这里', 'The address is the cloud provider\'s metadata service; nothing is sent there'),
    'no_dns': ('主机名解析不出地址', 'The host name does not resolve to an address'),
    'redirect_off_host': ('被重定向到另一个主机或端口，已拒绝', 'Redirected to another host or port; refused'),
    'redirect_refused': ('对方回了 307、308 以外的重定向：正文只发一次，不跟过去', 'The server answered a redirect other than 307 or 308: the body goes once, so it is not followed'),
    'undo': ('这是一次撤销，写回设成撤销时不发：可以手动重发', 'This was an undo, and the write-back is set not to send undos: it can be resent by hand'),
    'too_many_redirects': (f'重定向超过 {MAX_REDIRECTS} 次', f'More than {MAX_REDIRECTS} redirects'),
    'column_kept': ('用到的列现在对一部分人藏起来了，或者它的取值不往外发：没有发送', 'A column it uses is now kept from some people, or its values are never sent out: nothing was sent'),
    'secret_in_body': ('渲染出的正文或地址里有密钥：没有发送', 'The rendered body or address would carry a secret: nothing was sent'),
    'secret_unreadable': ('保存的密钥打不开（钥匙文件换过），请重新填一次', 'A saved secret cannot be opened (the key file changed); set it again'),
    'interrupted': ('服务在发送时停了：可能发到了，也可能没有', 'The service stopped while sending: it may or may not have arrived'),
    'error': ('出了别的错', 'Something else went wrong'),
}
_FINAL = {'redirect_refused', 'not_set_up', 'not_listed', 'private_address', 'metadata', 'no_dns', 'bad_url', 'redirect_off_host', 'too_many_redirects', 'secret_unreadable'}


def reason_text(code: str | None) -> str | None:
    return tr(*REASONS[code]) if code in REASONS else None


class _Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _refuse(code: str, host: str | None = None):
    zh, en = REASONS[code]
    return TypeRefused(tr(f'{zh}{"：" + host if host else ""}（{code}）', f'{en}{": " + host if host else ""} ({code})'))


# --- the allow list (A2's syntax and checks, read through source_rest, on a list of its own) ----------------------------------------------------------------

def allow_list() -> tuple[dict, list]:
    """({host name or address: the ports named, None for 80 and 443}, [(network, port or None)]), from ONTOPOC_WRITEBACK_HOSTS now (source_rest reads it)."""
    return source_rest.allow_list(ALLOW_ENV)


def _checked(host: str, port: int, allow_unresolved: bool = False) -> str | None:
    """The address to dial: the host on the list, every address it resolves to checked (source_rest._checked's rule). None only when allow_unresolved and the
    name does not resolve yet."""
    if source_rest.hosts_missing(ALLOW_ENV):   # the list names nothing: write-back is not set up here (what readiness.py says too)
        raise _Refused('not_set_up')
    names, networks = allow_list()
    if not source_rest._host_listed(host, port, names, networks):
        raise _Refused('not_listed')
    try:
        found = [ipaddress.ip_address(a) for a in source_rest.lookup(host, port)]
    except (socket.gaierror, UnicodeError, ValueError):
        if allow_unresolved:
            return None
        raise _Refused('no_dns') from None
    if not found:
        raise _Refused('no_dns')
    for address in found:
        try:
            _check_address(address)
        except SourceError:
            raise _Refused('metadata') from None
        for each in _embedded(address):
            if not each.is_global and not source_rest._named(each, port, names, networks) and not source_rest._named(address, port, names, networks):
                raise _Refused('private_address')
    return str(min(found, key=lambda a: a.version))


def _split(url: str) -> tuple[str, str, int, str]:
    try:
        return source_rest._split(url)
    except source_rest.RestError:
        raise _Refused('bad_url') from None


# --- the settings ---------------------------------------------------------------------------------------------------------------------------------------

def _int(value, field: str) -> int:
    default, low, high = LIMITS[field]
    if value is None or value == '':
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise TypeRefused(tr(f'{field} 要写成 {low} 到 {high} 的整数', f'{field} must be a whole number from {low} to {high}'))
    return value


def _key_like(name: str) -> bool:
    return name.lower() in _PLAIN_REFUSED or source_rest._key_like(name)


def kept_columns(conn, english: str) -> set[str]:
    """The columns of this type a write-back may not use: kept from some people by a column rule (on any type over the same dataset), or never sent out."""
    element = type_id(english)
    return {c for t in types_on_dataset_of(conn, element) for c in column_allowed(conn, t)} | hidden_values(conn, element)


def references(text: str) -> list[str]:
    """The references in a text, as written between ${ and }. TypeRefused for a ${ that is not closed."""
    found = _REF.findall(text)
    if text.count('${') != len(found):
        raise TypeRefused(tr('有一个 ${ 没有写完（要写成 ${row.列名} 这样）', 'A ${ is not closed (write it as ${row.column})'))
    return found


def _check_reference(inner: str, props: dict, kept: set, type_name: str) -> str | None:
    """The row column it names (None for the other kinds); TypeRefused when it names nothing a write-back has."""
    scope, _, field = inner.partition('.')
    shown = '${' + inner + '}'
    if scope == 'row' and field in props:
        if field in kept:
            raise TypeRefused(tr(f'“{shown}”用到的列“{field}”对一部分人藏起来了，或者它的取值不往外发：写回不能用它', f'"{shown}" uses "{field}", which is kept from some people or whose values are never sent out: write-back cannot use it'))
        return field
    if (scope, field) in {('action', f) for f in ACTION_FIELDS} | {('run', f) for f in RUN_FIELDS} | {('person', f) for f in PERSON_FIELDS}:
        return None
    if scope == 'row':
        raise TypeRefused(tr(f'“{shown}”不是“{type_name}”的属性', f'"{shown}" is not a property of "{type_name}"'))
    raise TypeRefused(tr(f'“{shown}”不是能用的引用：只能用 ${{row.列名}}、${{action.{"|".join(ACTION_FIELDS)}}}、${{run.id}}、${{person.name|username}}',
                         f'"{shown}" is not a reference write-back has: use ${{row.column}}, ${{action.{"|".join(ACTION_FIELDS)}}}, ${{run.id}} or ${{person.name|username}}'))


def _walk(value, change):
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_walk(v, change) for v in value]
    if isinstance(value, dict):
        return {change(k): _walk(v, change) for k, v in value.items()}
    return value


def check_config(conn, content: dict, raw, secret_names: set[str]) -> tuple[dict, dict[str, str]]:
    """(the settings as stored, {header: a new secret value}) from what a person sent; TypeRefused says what is wrong. `secret_names`: the headers that have a
    sealed value already (a header sent with "secret": true keeps it)."""
    if not isinstance(raw, dict):
        raise TypeRefused(tr('写回要写成 {method, url, headers, query, body, …}', 'Write-back must be {method, url, headers, query, body, ...}'))
    t = _content(element_row(conn, type_id(content['type'])))
    props = {p['column']: p for p in t['properties']}
    method = str(raw.get('method') or 'POST').upper()
    if method not in METHODS:
        raise TypeRefused(tr(f'方法只能是 {"、".join(METHODS)}', f'The method must be one of {", ".join(METHODS)}'))
    url = raw.get('url')
    if not isinstance(url, str) or len(url) > 2000:
        raise _refuse('bad_url')
    url = url.strip()
    try:
        scheme, host, port, _ = _split(url)
        parts = urlsplit(url)
        if parts.query or parts.fragment:
            raise TypeRefused(tr('地址里不写查询串：查询值写在“查询”里，可以用引用', 'Put no query string in the address: query values go in Query, where they may use references'))
        try:
            check_host(host)   # a metadata name, or a metadata address written out: refused here, before any lookup, whatever the list says
        except SourceError:
            raise _Refused('metadata') from None
        _checked(host, port, allow_unresolved=True)
    except _Refused as no:
        raise _refuse(no.code, None if no.code in ('bad_url', 'not_set_up') else f'{host}:{port}') from None
    headers, secrets, seen = [], {}, set()
    raw_headers = raw.get('headers') or []
    if not isinstance(raw_headers, list) or len(raw_headers) > MAX_HEADERS or not all(isinstance(h, dict) for h in raw_headers):
        raise TypeRefused(tr(f'请求头要写成 [{{name, value}}] 或 [{{name, secret}}]，最多 {MAX_HEADERS} 个', f'Headers must be a list of {{name, value}} or {{name, secret}}, at most {MAX_HEADERS}'))
    for h in raw_headers:
        name = h.get('name').strip() if isinstance(h.get('name'), str) else ''
        if not source_rest._HEADER_NAME.fullmatch(name) or name.lower() in _RESERVED:
            raise TypeRefused(tr('请求头名只能用字母、数字和 -，不能是 Host、Content-Type、Content-Length 这类', 'A header name may use only letters, digits and -, and not Host, Content-Type, Content-Length and the like'))
        if name.lower() in seen:
            raise TypeRefused(tr(f'请求头“{name}”写了两次', f'The header "{name}" is there twice'))
        seen.add(name.lower())
        if 'secret' in h:
            if h['secret'] is True:
                if name not in secret_names:
                    raise TypeRefused(tr(f'请求头“{name}”还没有保存的密钥：要填它的值', f'The header "{name}" has no saved secret yet: give its value'))
            else:
                try:
                    source_rest.check_secret(h['secret'])
                except ValueError as exc:
                    raise TypeRefused(str(exc)) from None
                secrets[name] = h['secret']
            headers.append({'name': name, 'secret': True})
            continue
        value = h.get('value')
        if not isinstance(value, str) or len(value) > 1000 or not value.isascii() or not value.isprintable():
            raise TypeRefused(tr(f'请求头“{name}”的值要写成一行英文字符，最多 1000 个', f'The value of the header "{name}" must be one line of plain ASCII characters, at most 1000'))
        if '${' in value:
            raise TypeRefused(tr('请求头里不用引用：引用写在正文和查询值里', 'Headers take no references: references go in the body and in query values'))
        if _key_like(name):
            raise TypeRefused(tr(f'请求头“{name}”像是密钥：要用“密钥”保存（加密，不显示），不能写成明文', f'The header "{name}" looks like a key: save it as a secret (sealed, never shown), not as plain text'))
        headers.append({'name': name, 'value': value})
    query = []
    raw_query = raw.get('query') or []
    if not isinstance(raw_query, list) or len(raw_query) > MAX_QUERY or not all(isinstance(q, dict) for q in raw_query):
        raise TypeRefused(tr(f'查询要写成 [{{name, value}}]，最多 {MAX_QUERY} 个', f'Query must be a list of {{name, value}}, at most {MAX_QUERY}'))
    for q in raw_query:
        name, value = q.get('name'), q.get('value')
        if not isinstance(name, str) or not source_rest._PARAM.fullmatch(name):
            raise TypeRefused(tr('查询参数名只能用字母、数字和 _ . - [ ]，至多 60 个字符', 'A query name may use only letters, digits and _ . - [ ], at most 60 characters'))
        if source_rest._key_like(name):
            raise TypeRefused(tr(f'查询参数“{name}”像是密钥：查询值会显示出来，密钥请放进“密钥”请求头', f'The query name "{name}" looks like a key: query values are shown, so put a key in a secret header'))
        if not isinstance(value, str) or len(value) > 500 or not value.isprintable():
            raise TypeRefused(tr(f'查询“{name}”的值要写成一行，最多 500 个字', f'The query value of "{name}" must be one line, at most 500 characters'))
        query.append({'name': name, 'value': value})
    body = raw.get('body') or ''
    if not isinstance(body, str) or len(body) > MAX_TEMPLATE:
        raise TypeRefused(tr(f'正文模板要写成文字，最多 {MAX_TEMPLATE} 个字', f'The body template must be text, at most {MAX_TEMPLATE} characters'))
    if body.strip() and method not in WITH_BODY:
        raise TypeRefused(tr(f'{method} 不带正文：要发正文请用 POST、PUT 或 PATCH', f'{method} sends no body: use POST, PUT or PATCH to send one'))
    if body.strip():
        try:
            json.loads(body)
        except ValueError:
            raise TypeRefused(tr('正文模板要是 JSON（引用写在字符串里，例如 {"id": "${row.订单号}"}）', 'The body template must be JSON, with references inside strings, for example {"id": "${row.order_id}"}')) from None
    kept = kept_columns(conn, content['type'])
    columns = []
    for text in [body, *(q['value'] for q in query)]:
        for inner in references(text):
            column = _check_reference(inner, props, kept, t['name'])
            if column and column not in columns:
                columns.append(column)
    send_on_undo = raw.get('send_on_undo', False)
    if not isinstance(send_on_undo, bool):
        raise TypeRefused(tr('send_on_undo 要写成 true 或 false', 'send_on_undo must be true or false'))
    out = {'method': method, 'url': url, 'headers': headers, 'query': query, 'body': body.strip(), 'send_on_undo': send_on_undo,
           **{field: _int(raw.get(field), field) for field in LIMITS}}
    return out, secrets


def row_columns(config: dict) -> list[str]:
    """The row columns the settings use."""
    found = [inner.partition('.')[2] for text in [config['body'], *(q['value'] for q in config['query'])] for inner in _REF.findall(text) if inner.startswith('row.')]
    return list(dict.fromkeys(found))


def carry(conn, old: dict, content: dict) -> dict:
    """An action edited elsewhere keeps its write-back; refused when the edit leaves a reference naming nothing (a property taken off the type, another type)."""
    wb = old.get('writeback')
    if not wb:
        return content
    t = _content(element_row(conn, type_id(content['type'])))
    props, kept = {p['column'] for p in t['properties']}, kept_columns(conn, content['type'])
    for text in [wb['body'], *(q['value'] for q in wb['query'])]:
        for inner in references(text):
            try:
                _check_reference(inner, props, kept, t['name'])
            except TypeRefused as no:
                raise TypeRefused(tr(f'这个改动和写回冲突：{no}。先改写回', f'This change does not fit the write-back: {no}. Change the write-back first'), 409) from None
    return {**content, 'writeback': wb}


def _secrets(conn, element_id: str) -> dict[str, str]:
    """{header: sealed value} of an action."""
    if not _made(conn):
        return {}
    return dict(conn.execute('SELECT header, sealed FROM writeback_secret WHERE action_id = ?', (element_id,)).fetchall())


def save(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{action, version, writeback: {...} | null}: the settings, checked; a change of them puts the action forward again for another builder to confirm. New secret
    values are sealed; a header sent with "secret": true keeps the one saved. A new value for a secret alone is logged and does not put the action forward
    (reset: False): the settings, which another builder confirmed, are unchanged."""
    row = _action_row(conn, payload.get('action'), user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('这个行为在你打开之后被改了，请刷新后再改', 'This action was changed after you opened it. Refresh and edit again'), 409)
    old = _content(row)
    sealed = _secrets(conn, row['element_id'])
    raw = payload.get('writeback')
    if raw is None:
        content, secrets = {k: v for k, v in old.items() if k != 'writeback'}, {}
    else:
        wb, secrets = check_config(conn, old, raw, set(sealed))
        content = {**old, 'writeback': wb}
    named = {h['name'] for h in (content.get('writeback') or {}).get('headers', []) if h.get('secret')}
    dropped = sorted(set(sealed) - named)
    folder = _directory(conn)

    def keep_secrets(c) -> None:
        _tables(c)
        for name in dropped:
            c.execute('DELETE FROM writeback_secret WHERE action_id = ? AND header = ?', (row['element_id'], name))
        for name, value in secrets.items():
            c.execute('INSERT OR REPLACE INTO writeback_secret(action_id, header, sealed, set_by, set_at) VALUES (?, ?, ?, ?, ?)',
                      (row['element_id'], name, seal(folder, value), who, now_text()))
            log_line(c, who or tr('未署名', 'unsigned'), row['element_id'], 'writeback_secret_set', after={'header': name})   # which header, never its value
    changed = old.get('writeback') != content.get('writeback')
    if changed:
        anchors = _anchors(conn, content)
        write_elements(conn, [(row['element_id'], 'checked', f'dataset:{anchors.get("dataset")}@v{anchors.get("version")}', who, content, anchors, who)],
                       {row['element_id']: _reads(conn, content)}, {row['element_id']: row['version']}, after=keep_secrets)
    elif secrets or dropped:
        with _write(conn):
            keep_secrets(conn)
    return {'state': element_row(conn, row['element_id'])['state'], 'reset': changed}


# --- rendering ------------------------------------------------------------------------------------------------------------------------------------------

def render(config: dict, values: dict[str, str]) -> tuple[str, str]:
    """(the URL with its query, the body) with every reference replaced by its value ('' for none): in JSON strings, so a value can never break the JSON."""
    sub = lambda text: _REF.sub(lambda m: values.get(m.group(1), ''), text)
    query = [(q['name'], sub(q['value'])) for q in config['query']]
    url = config['url'] + ('?' + urlencode(query) if query else '')
    body = json.dumps(_walk(json.loads(config['body']), sub), ensure_ascii=False) if config['body'] else ''
    return url, body


def _values(content: dict, row: dict, action: dict, person: tuple[str, str], run: str) -> dict[str, str]:
    out = {f'row.{c}': '' if v is None else str(v) for c, v in row.items()}
    out.update({f'action.{k}': '' if v is None else str(v) for k, v in action.items()})
    out.update({'run.id': run, 'person.name': person[0] or '', 'person.username': person[1] or ''})
    return out


def _forms(conn, element_id: str) -> list[str]:
    """Every form a saved secret of this action might be echoed in (source_rest.secret_forms); [] when none can be opened."""
    out = set()
    for sealed in _secrets(conn, element_id).values():
        try:
            out.update(source_rest.secret_forms(unseal(_directory(conn), sealed), ''))
        except VaultError:
            continue
    return sorted(out, key=len, reverse=True)


def scrub(text: str | None, forms: list[str]) -> str | None:
    if text is None:
        return None
    for form in forms:
        text = text.replace(form, '***')
    return text


def _excerpt(raw: bytes, forms: list[str]) -> str:
    """The first EXCERPT bytes of an answer as text, every secret replaced; a cut that leaves the start of one is trimmed of it."""
    text = scrub(raw.decode('utf-8', 'replace'), forms)
    cut = text.encode('utf-8')[:EXCERPT].decode('utf-8', 'ignore')
    for form in forms:
        for n in range(min(len(form) - 1, len(cut)), 2, -1):
            if cut.endswith(form[:n]):
                cut = cut[:-n]
                break
    return cut


def _carries_secret(forms: list[str], *texts: str) -> bool:
    return any(form in text for form in forms for text in texts)


def _insert(conn, element_id: str, *, record_id, test: bool, resend_of, config: dict, url: str, body: str, columns: list, who, user, row_key=None,
            state: str = 'queued', reason: str | None = None) -> int:
    limits = {field: config[field] for field in LIMITS}
    if test:
        limits['tries'] = 1   # a test send is one try
    headers = [{'name': h['name'], **({'secret': True} if h.get('secret') else {'value': h['value']})} for h in config['headers']]
    return conn.execute('INSERT INTO writeback_send(action_id, record_id, test, resend_of, state, reason, idempotency_key, method, url, headers_json, body, columns_json,'
                        ' limits_json, row_key_json, created_by, created_by_user_id, created_at, next_at, ended_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (element_id, record_id, int(test), resend_of, state, reason, uuid.uuid4().hex, config['method'], url, json.dumps(headers, ensure_ascii=False), body,
                         json.dumps(columns, ensure_ascii=False), json.dumps(limits), json.dumps(row_key, ensure_ascii=False) if row_key is not None else None,
                         who, user['id'] if user else None, now_text(), time.time(), None if state == 'queued' else now_text())).lastrowid


def queue(conn, action: dict, rec: dict, row: dict, version: int, who: str | None, user: dict | None) -> int | None:
    """Inside the approval's write: the send of this approved change, rendered from the row as written (a delete: the row removed). The sender sends it once
    the write is committed. None when the action has no write-back."""
    content = _content(action)
    wb = content.get('writeback')
    if not wb:
        return None
    _tables(conn)
    columns = row_columns(wb)
    send_id = _insert(conn, action['element_id'], record_id=rec['id'], test=False, resend_of=None, config=wb, url='', body='', columns=columns, who=who, user=user)
    fields = {'name': content['name'], 'kind': _op(rec), 'type': content['type'], 'record': rec['id'], 'reason': rec['reason'], 'submitted_by': rec['submitted_by'],
              'approved_by': who, 'version': version}
    url, body = render(wb, _values(content, row, fields, (who, user['username'] if user else ''), str(send_id)))
    reason = 'column_kept' if set(columns) & kept_columns(conn, content['type']) else 'secret_in_body' if _carries_secret(_forms(conn, action['element_id']), url, body) else None
    if reason:   # nothing goes out; the record says why
        conn.execute("UPDATE writeback_send SET state = 'failed', reason = ?, ended_at = ?, next_at = NULL WHERE id = ?", (reason, now_text(), send_id))
    elif rec.get('undo_of') is not None and not wb.get('send_on_undo'):   # an undo, with "send on undo" off: rendered and kept, not sent; a person may resend it
        conn.execute("UPDATE writeback_send SET state = 'skipped', reason = 'undo', url = ?, body = ?, ended_at = ?, next_at = NULL WHERE id = ?", (url, body, now_text(), send_id))
    else:
        conn.execute('UPDATE writeback_send SET url = ?, body = ? WHERE id = ?', (url, body, send_id))
    return send_id


def _chosen_row(conn, content: dict, payload: dict, user: dict | None) -> tuple[dict, dict, dict]:
    """(the type, the row the person picked, its dataset), for a test send: one they may read."""
    t = _content(element_row(conn, type_id(content['type'])))
    type_row = element_row(conn, type_id(content['type']))
    dataset = current_dataset(conn, t['dataset'])
    key = payload.get('key')
    if dataset is None or not isinstance(key, dict) or set(key) != set(t['key']) or any(not isinstance(v, (str, int, float)) or isinstance(v, bool) for v in key.values()):
        raise TypeRefused(tr(f'要用主键“{" + ".join(t["key"])}”指定拿哪一行来试', f'Name the row to try with the key "{" + ".join(t["key"])}"'), 400)
    found = _find(conn, t, dataset, key, reader=user)   # the rows they read: a key a row they may not read repeats is their row's key to them
    if found is None or not _may_read(conn, type_row, found, user):
        raise TypeRefused(tr('没有这个对象，或者你看不到它', 'There is no such object, or you cannot see it'), 404)
    return t, found, dataset


def _test_render(conn, payload: dict, who, user) -> tuple[dict, dict, dict, str, str, str]:
    row = _action_row(conn, payload.get('action'), user)
    content = _content(row)
    wb = content.get('writeback')
    if not wb:
        raise TypeRefused(tr('这个行为还没有写回', 'This action has no write-back yet'), 409)
    t, found, dataset = _chosen_row(conn, content, payload, user)
    if set(row_columns(wb)) & kept_columns(conn, content['type']):
        raise TypeRefused(reason_text('column_kept'), 409)
    fields = {'name': content['name'], 'kind': kind_of(content), 'type': content['type'], 'record': 'test', 'reason': tr('试发', 'test send'), 'submitted_by': who,
              'approved_by': who, 'version': dataset['version']}
    url, body = render(wb, _values(content, found, fields, (who, user['username'] if user else ''), 'test'))   # ${run.id} is "test": what is shown is what goes
    if _carries_secret(_forms(conn, row['element_id']), url, body):
        raise TypeRefused(reason_text('secret_in_body'), 409)
    digest = hashlib.sha256(json.dumps([wb['method'], url, wb['headers'], body], ensure_ascii=False).encode('utf-8')).hexdigest()[:24]
    return row, wb, {c: found[c] for c in t['key']}, url, body, digest


def preview(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{action, key}: what a test send from this row would send, shown before anything is sent. Nothing is written."""
    _, wb, _, url, body, digest = _test_render(conn, payload, who, user)
    headers = [{'name': h['name'], 'value': '***' if h.get('secret') else h['value'], 'secret': bool(h.get('secret'))} for h in wb['headers']]
    return {'method': wb['method'], 'url': url, 'headers': headers, 'body': body, 'digest': digest}


def test_send(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{action, key, digest}: send what preview showed (the digest says it is the same), once, marked test. The sender sends it."""
    row, wb, key, url, body, digest = _test_render(conn, payload, who, user)
    if payload.get('digest') != digest:
        raise TypeRefused(tr('要发的内容和你看到的不一样了（数据或写回变了），请重新看一遍', 'What would be sent is not what you were shown (the data or the write-back changed). Look again'), 409)
    _tables(conn)
    with _write(conn):
        send_id = _insert(conn, row['element_id'], record_id=None, test=True, resend_of=None, config=wb, url=url, body=body, columns=row_columns(wb), who=who, user=user, row_key=key)
        log_line(conn, who or tr('未署名', 'unsigned'), row['element_id'], 'writeback_test', after={'send': send_id})
    return {'send': send_id, 'state': 'queued'}


def _send_row(conn, send_id) -> dict | None:
    if not isinstance(send_id, int) or isinstance(send_id, bool) or not _made(conn):
        return None
    cursor = conn.execute('SELECT * FROM writeback_send WHERE id = ?', (send_id,))
    found = cursor.fetchone()
    return dict(zip([c[0] for c in cursor.description], found)) if found else None


def _readable(conn, send: dict, user: dict | None) -> bool:
    """Whether this person may read a send: the object it was rendered from is one they may read (the approved request's, or the test's row)."""
    if send['record_id'] is not None:
        found = _records(conn, 'id = ?', (send['record_id'],))
        return bool(found) and record_view(conn, found[0], user, light=True) is not None
    action = element_row(conn, send['action_id'])
    if action is None:
        return False
    t_row = element_row(conn, type_id(_content(action)['type']))
    if t_row is None:
        return False
    t = _content(t_row)
    dataset = current_dataset(conn, t['dataset'])
    key = json.loads(send['row_key_json'] or 'null')
    found = _find(conn, t, dataset, key, ambiguous_as_missing=True, reader=user) if dataset and isinstance(key, dict) else None
    return _may_read(conn, t_row, found, user)


def resend(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id}: send a finished or skipped send again: the same method, address, headers, body and idempotency key, recorded as a new send. Not a test send (try
    it again from the page), not while the action waits for confirmation, not when a column it uses is kept now."""
    send = _send_row(conn, payload.get('id'))
    action = element_row(conn, send['action_id']) if send else None
    if send is None or action is None:
        raise TypeRefused(tr('没有这次发送', 'There is no such send'), 404)
    _action_row(conn, _content(action)['name'], user)
    if not _readable(conn, send, user):
        raise TypeRefused(tr('没有这次发送', 'There is no such send'), 404)
    if send['test']:
        raise TypeRefused(tr('试发不重发：在写回里再试发一次', 'A test send is not resent: test-send again from Write-back'), 409)
    if send['state'] not in ('sent', 'failed', 'skipped'):
        raise TypeRefused(tr('这次发送还没结束', 'This send has not finished yet'), 409)
    if action['state'] != 'confirmed':
        raise TypeRefused(tr('这个行为在等确认：确认之后才能重发', 'This action waits for confirmation: it can be resent once it is confirmed'), 409)
    if set(json.loads(send['columns_json'])) & kept_columns(conn, _content(action)['type']):
        raise TypeRefused(reason_text('column_kept'), 409)
    if not send['url']:
        raise TypeRefused(tr('这次发送没有渲染出内容（它在发送前就被拦下了），不能重发', 'This send was stopped before anything was rendered, so it cannot be resent'), 409)
    with _write(conn):
        cursor = conn.execute('INSERT INTO writeback_send(action_id, record_id, test, resend_of, state, idempotency_key, method, url, headers_json, body, columns_json,'
                              " limits_json, row_key_json, created_by, created_by_user_id, created_at, next_at) SELECT action_id, record_id, 0, id, 'queued', idempotency_key,"
                              " method, url, headers_json, body, columns_json,"
                              ' limits_json, row_key_json, ?, ?, ?, ? FROM writeback_send WHERE id = ?', (who, user['id'] if user else None, now_text(), time.time(), send['id']))
        log_line(conn, who or tr('未署名', 'unsigned'), send['action_id'], 'writeback_resend', after={'send': cursor.lastrowid, 'resend_of': send['id']})
    return {'send': cursor.lastrowid, 'state': 'queued'}


# --- what a person reads --------------------------------------------------------------------------------------------------------------------------------

def _send_view(conn, send: dict, forms: list[str], user: dict | None, hidden: set[str], kept: set[str]) -> dict:
    """A send as this person reads it. `hidden`: the columns kept from them now. When the send used one of them, what carried the row's values (the address with
    its query, the body, each attempt's body and the answer's excerpt) is left out: they read the state, the status, the timing and the reason code only."""
    columns = set(json.loads(send['columns_json']))
    shown = not columns & hidden
    keep = (lambda text: scrub(text, forms)) if shown else (lambda text: None)
    attempts = [{'attempt': n, 'at': at, 'status': status, 'duration_ms': ms, 'reason': reason, 'reason_text': reason_text(reason), 'body': keep(body),
                 'excerpt': keep(excerpt)}
                for n, at, status, ms, reason, body, excerpt in conn.execute(
                    'SELECT attempt, at, status, duration_ms, reason, body, excerpt FROM writeback_attempt WHERE send_id = ? ORDER BY attempt', (send['id'],))]
    person = user is not None and user.get('token_id') is None and user['role'] != 'viewer'
    return {'id': send['id'], 'record': send['record_id'], 'test': bool(send['test']), 'resend_of': send['resend_of'], 'state': send['state'], 'reason': send['reason'],
            'reason_text': reason_text(send['reason']), 'status': send['status'], 'method': send['method'], 'url': keep(send['url']), 'values_hidden': not shown,
            'headers': json.loads(send['headers_json']), 'body': keep(send['body']), 'tries': json.loads(send['limits_json'])['tries'],
            'idempotency_key': send['idempotency_key'], 'created_by': send['created_by'], 'created_at': send['created_at'], 'ended_at': send['ended_at'],
            'attempts': attempts, 'can_resend': person and shown and not columns & kept and not send['test'] and send['state'] in ('sent', 'failed', 'skipped')
                                                and bool(send['url'])}


def detail(conn, name: str, user: dict | None) -> dict:
    """The action's write-back as a builder who may see the action reads it: the settings (a secret header says only that it is set), what the template may use,
    and the last 50 sends they may read, newest first."""
    row = _action_row(conn, name, user)
    content = _content(row)
    wb = content.get('writeback')
    sealed = _secrets(conn, row['element_id'])
    config = None
    if wb:
        config = {'send_on_undo': False, **wb, 'headers': [{'name': h['name'], 'secret': True, 'set': h['name'] in sealed} if h.get('secret') else h for h in wb['headers']]}
    t = _content(element_row(conn, type_id(content['type'])))
    kept = kept_columns(conn, content['type'])
    forms = _forms(conn, row['element_id'])
    hidden = hidden_columns(conn, type_id(content['type']), user)   # now, not when it was sent: a column kept from them since hides what carried its values
    sends = []
    if _made(conn):
        cursor = conn.execute('SELECT * FROM writeback_send WHERE action_id = ? ORDER BY id DESC LIMIT 50', (row['element_id'],))
        names = [c[0] for c in cursor.description]
        sends = [s for s in (dict(zip(names, r)) for r in cursor.fetchall()) if _readable(conn, s, user)]
    return {'action': content['name'], 'state': row['state'], 'version': row['version'], 'config': config, 'allow_env': ALLOW_ENV,
            'references': {'row': [p['column'] for p in t['properties'] if p['column'] not in kept], 'action': list(ACTION_FIELDS), 'run': list(RUN_FIELDS),
                           'person': list(PERSON_FIELDS)},
            'methods': list(METHODS), 'limits': {k: {'default': d, 'min': lo, 'max': hi} for k, (d, lo, hi) in LIMITS.items()},
            'sends': [_send_view(conn, s, forms, user, hidden, kept) for s in sends]}


# --- one attempt --------------------------------------------------------------------------------------------------------------------------------------------

def _attempt(method: str, url: str, headers: dict, body: bytes, limit: float, cut_is_deadline: bool) -> tuple[int | None, str, bytes]:
    """(status or None, reason code, the first MAX_READ bytes of the answer). Never raises. Only 307 and 308 are followed, only to the same scheme, host and
    port, each hop checked against the list after DNS; a watchdog shuts the connection at `limit` seconds however slowly the server answers."""
    started = time.monotonic()
    stalled = 'deadline' if cut_is_deadline else 'timeout'
    try:
        scheme, host, port, target = _split(url)
    except _Refused as no:
        return None, no.code, b''
    home = (scheme, host, port)
    for hop in range(MAX_REDIRECTS + 1):
        left = limit - (time.monotonic() - started)
        if left <= 0:
            return None, stalled, b''
        try:
            address = _checked(host, port)
        except _Refused as no:
            return None, no.code, b''
        conn = (source_rest._Https if scheme == 'https' else source_rest._Http)(host, port, address, left)
        fired = threading.Event()

        def cut(conn=conn, fired=fired):
            fired.set()
            sock = conn.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        watchdog = threading.Timer(left, cut)
        watchdog.daemon = True
        watchdog.start()
        try:
            conn.request(method, target, body=body or None, headers=headers)
            answer = conn.getresponse()
            if fired.is_set():
                return None, stalled, b''
            if 300 <= answer.status < 400 and (answer.status not in (307, 308) or not answer.getheader('Location')):
                return answer.status, 'redirect_refused', b''   # 301, 302 and 303 would turn a POST into a GET or send it again: the body goes once
            if answer.status in (307, 308):
                following = urljoin(url, answer.getheader('Location'))
                try:
                    scheme, host, port, target = _split(following)
                except _Refused:
                    return answer.status, 'redirect_off_host', b''
                if (scheme, host, port) != home:
                    return answer.status, 'redirect_off_host', b''
                url = following
                continue
            chunks, size = [], 0
            while size < MAX_READ:
                chunk = answer.read1(MAX_READ - size)
                if fired.is_set():
                    return None, stalled, b''
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            return answer.status, 'ok' if 200 <= answer.status < 300 else 'http_status', b''.join(chunks)
        except Exception as exc:   # nothing of it travels on: its text could be the server's
            if fired.is_set() or isinstance(exc, (TimeoutError, socket.timeout)):
                return None, stalled, b''
            if isinstance(exc, ssl.SSLError):
                return None, 'tls', b''
            if isinstance(exc, (http.client.HTTPException, ValueError, UnicodeError)):
                return None, 'bad_response', b''
            if isinstance(exc, OSError):
                return None, 'connect', b''
            return None, 'error', b''
        finally:
            watchdog.cancel()
            conn.close()
    return None, 'too_many_redirects', b''


def _retried(status: int | None, reason: str) -> bool:
    if reason in _FINAL or reason == 'ok':
        return False
    if reason == 'http_status':
        return status is not None and (status >= 500 or status in _RETRIED_STATUS)
    return True


def send_due(conn, send: dict) -> None:
    """One attempt of a claimed send (state 'sending'), recorded; then the send is sent, failed, or queued again after its backoff. Runs outside any transaction."""
    limits = json.loads(send['limits_json'])
    now = time.time()
    started = send['started_at'] or now
    if not send['started_at']:
        conn.execute('UPDATE writeback_send SET started_at = ? WHERE id = ?', (started, send['id']))
    end = started + limits['deadline_seconds']
    n = conn.execute('SELECT COUNT(*) FROM writeback_attempt WHERE send_id = ?', (send['id'],)).fetchone()[0] + 1
    forms = _forms(conn, send['action_id'])
    if end - now <= 0:
        conn.execute("UPDATE writeback_send SET state = 'failed', reason = 'deadline', ended_at = ?, next_at = NULL WHERE id = ?", (now_text(), send['id']))
        return
    headers = {'User-Agent': 'ontopoc-writeback', 'Accept': 'application/json, */*;q=0.5', 'Accept-Encoding': 'identity',
               'Idempotency-Key': send['idempotency_key']}   # one per send: the same on every try and every resend of it, so the receiver can drop a repeat
    if send['body']:
        headers['Content-Type'] = 'application/json; charset=utf-8'
    sealed = _secrets(conn, send['action_id'])
    reason, status, raw, ms = None, None, b'', 0
    for h in json.loads(send['headers_json']):
        if h.get('secret'):
            try:
                headers[h['name']] = unseal(_directory(conn), sealed[h['name']])
            except (VaultError, KeyError):
                reason = 'secret_unreadable'
                break
        else:
            headers[h['name']] = h['value']
    if reason is None:
        clock = time.monotonic()
        limit = min(limits['timeout_seconds'], end - now)
        status, reason, raw = _attempt(send['method'], send['url'], headers, send['body'].encode('utf-8'), limit, end - now < limits['timeout_seconds'])
        ms = int((time.monotonic() - clock) * 1000)
    conn.execute('INSERT INTO writeback_attempt(send_id, attempt, at, status, duration_ms, reason, body, excerpt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                 (send['id'], n, now_text(), status, ms, reason, scrub(send['body'], forms), _excerpt(raw, forms)))
    if reason == 'ok':
        conn.execute("UPDATE writeback_send SET state = 'sent', reason = 'ok', status = ?, ended_at = ?, next_at = NULL WHERE id = ?", (status, now_text(), send['id']))
        return
    wait = limits['backoff_seconds'] * 2 ** (n - 1)
    if _retried(status, reason) and n < limits['tries'] and time.time() + wait < end:
        conn.execute("UPDATE writeback_send SET state = 'queued', reason = ?, status = ?, next_at = ? WHERE id = ?", (reason, status, time.time() + wait, send['id']))
    else:
        conn.execute("UPDATE writeback_send SET state = 'failed', reason = ?, status = ?, ended_at = ?, next_at = NULL WHERE id = ?", (reason, status, now_text(), send['id']))


# --- the sender: one thread per service, outside every lock and request -------------------------------------------------------------------------------------

_senders: dict[str, 'Sender'] = {}
_senders_lock = threading.Lock()


def wake(path) -> None:
    """Tell the service's sender there is something to send (after the write that queued it is committed). Sends nothing itself."""
    with _senders_lock:
        sender = _senders.get(os.path.realpath(path))
    if sender is not None:
        sender.wake()


def drain(conn, sender: 'Sender | None' = None) -> float | None:
    """Send every send that is due, one attempt at a time, each claimed first (so never sent twice). Returns when the next one queued is due (a time.time()),
    or None when nothing waits."""
    if not _made(conn):
        return None
    while sender is None or not sender.stopping():
        due = conn.execute("SELECT id FROM writeback_send WHERE state = 'queued' AND next_at <= ? ORDER BY next_at, id LIMIT 1", (time.time(),)).fetchone()
        if due is None:
            break
        if not conn.execute("UPDATE writeback_send SET state = 'sending' WHERE id = ? AND state = 'queued'", (due[0],)).rowcount:
            continue
        send = _send_row(conn, due[0])
        try:
            send_due(conn, send)
        except Exception as exc:   # recorded without detail that could hold a secret
            conn.execute("UPDATE writeback_send SET state = 'failed', reason = 'error', ended_at = ?, next_at = NULL WHERE id = ? AND state = 'sending'", (now_text(), due[0]))
            print(f'write-back {due[0]} failed: {type(exc).__name__}', file=sys.stderr, flush=True)
    found = conn.execute("SELECT MIN(next_at) FROM writeback_send WHERE state = 'queued'").fetchone()
    return found[0] if found else None


def _interrupted(conn) -> None:
    """A send the last service was making when it stopped: it may or may not have arrived, and is not sent again by itself. Only when there is one, a write:
    an idle start-up takes no write lock."""
    if _made(conn) and conn.execute("SELECT 1 FROM writeback_send WHERE state = 'sending' LIMIT 1").fetchone():
        conn.execute("UPDATE writeback_send SET state = 'failed', reason = 'interrupted', ended_at = ?, next_at = NULL WHERE state = 'sending'", (now_text(),))


class Sender:
    """The service's write-back sender: a thread that wakes when an approval or a person queued a send (and when the next retry is due, or every IDLE seconds),
    opens the workspace itself and sends."""

    def __init__(self, path):
        self.path = os.path.realpath(path)
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> 'Sender':
        with _senders_lock:
            _senders[self.path] = self
        self._thread = threading.Thread(target=self._loop, name='writeback', daemon=True)
        self._wake.set()   # a first look: sends queued while no service ran
        self._thread.start()
        return self

    def wake(self) -> None:
        self._wake.set()

    def stopping(self) -> bool:
        return self._stop.is_set()

    def stop(self, wait: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(wait)
        with _senders_lock:
            if _senders.get(self.path) is self:
                del _senders[self.path]

    def _loop(self) -> None:
        first, pause = True, IDLE
        while True:
            self._wake.wait(pause)
            self._wake.clear()
            if self._stop.is_set():
                return
            pause = IDLE
            if not os.path.exists(self.path):
                continue
            try:
                conn = open_workspace(self.path)
                try:
                    if first:
                        _interrupted(conn)
                    first = False
                    due = drain(conn, self)
                    if due is not None:
                        pause = max(0.01, min(IDLE, due - time.time()))
                finally:
                    conn.close()
            except Exception as exc:   # never a reason for the service to stop; the next look tries again
                print(f'write-back sender: {type(exc).__name__}', file=sys.stderr, flush=True)
                pause = 1.0
