"""The outbound side of a REST API source: which hosts may be asked (the operator's allow list), one JSON endpoint read page by page, and its records flattened
into rows of text. Nothing here knows about datasets or the workspace file; workspace_sources turns the rows into a dataset version like a database pull.

The allow list is ONTOPOC_REST_HOSTS on the host (comma separated: host names, IP addresses, CIDR networks), read at every request. A host must be named on it;
every address it resolves to is checked, and a private, loopback or link-local address must be named on it as well (an address or a network), so 127.0.0.1 is
allowed only when the list says 127.0.0.1. The cloud metadata addresses are refused whatever the list says. The checked address is the one dialled. Each redirect
and each next-page link is checked the same way; the credential goes only to the origin that was configured.

The credential (a bearer token or a header key) is never put in a message: every failure is one of the reason codes below, said in our own words with the page
number, never the server's text. A server that writes the credential back into what it answers gets it replaced by *** in every cell and field name, plain or
base64, and the count is reported.
"""
from __future__ import annotations

from ontology_poc_generator.lang import tr
import base64
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

from ontology_poc_generator.source_connect import MAX_PULL_BYTES, Connection, SourceError, _check_address, _embedded, text_of

ALLOW_ENV = 'ONTOPOC_REST_HOSTS'
TABLE = 'records'   # a REST source has one table: the records of its endpoint
AUTH_MODES = ('none', 'bearer', 'header')
PAGING_MODES = ('none', 'page', 'offset', 'next')
CAP_MODES = ('error', 'report')
LIMITS = {   # field -> (default, lowest, highest)
    'timeout_seconds': (20, 1, 60),
    'deadline_seconds': (120, 1, 600),
    'max_bytes': (10 * 1024 * 1024, 1024, 50 * 1024 * 1024),
    'max_pages': (100, 1, 1000),
}
MAX_REDIRECTS = 5
MAX_FIELDS = 500
SECRET_MIN = 8
_HEADER_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,62}')
_RESERVED_HEADERS = {'host', 'content-length', 'transfer-encoding', 'connection', 'cookie', 'accept', 'user-agent', 'accept-encoding'}
_PARAM = re.compile(r'[A-Za-z0-9_.\-\[\]]{1,60}')

_REASONS = {   # code -> (Chinese, English): what happened, never what the server said
    'bad_url': ('地址要写成 http:// 或 https:// 开头的完整网址', 'The address must be a full URL starting with http:// or https://'),
    'not_listed': (f'主机不在允许名单上（{ALLOW_ENV}）', f'The host is not on the allow list ({ALLOW_ENV})'),
    'private_address': ('主机解析到内网、本机或链路本地地址，允许名单没有点名这个地址', 'The host resolves to a private, loopback or link-local address that the allow list does not name'),
    'metadata': ('地址是云服务商的元数据服务，不能当数据源', 'The address is the cloud provider\'s metadata service and cannot be a source'),
    'no_dns': ('主机名解析不出地址', 'The host name does not resolve to an address'),
    'connect': ('连不上：对方没有应答或拒绝了连接', 'Cannot connect: no answer, or the connection was refused'),
    'tls': ('TLS 握手或证书验证没通过', 'The TLS handshake or the certificate check failed'),
    'timeout': ('超过每次请求的时限没有答完', 'No complete answer within the time limit for one request'),
    'deadline': ('整次拉取超过了总时限', 'The whole pull ran past its total time limit'),
    'http_status': ('服务器回答的不是成功状态', 'The server did not answer with a success status'),
    'too_large': ('回答超过了大小上限', 'The answer is over the size limit'),
    'total_too_large': (f'所有页加起来超过约 {MAX_PULL_BYTES // 1024 // 1024} MB', f'All pages together are over about {MAX_PULL_BYTES // 1024 // 1024} MB'),
    'not_json': ('回答不是 JSON', 'The answer is not JSON'),
    'no_records': ('在记录路径上找不到记录数组', 'No records array at the records path'),
    'not_objects': ('记录数组里有不是 JSON 对象的项', 'The records array holds items that are not JSON objects'),
    'too_many_fields': (f'展开后超过 {MAX_FIELDS} 个字段', f'More than {MAX_FIELDS} fields after flattening'),
    'field_clash': ('两个字段展开后同名（例如 a.b 和 a 里的 b）', 'Two fields have the same name after flattening (for example a.b and b inside a)'),
    'redirect_off_list': ('被重定向到允许名单以外的地址，已拒绝', 'Redirected to an address off the allow list; refused'),
    'redirect_downgrade': ('被从 https 重定向到 http，已拒绝', 'Redirected from https to http; refused'),
    'too_many_redirects': (f'重定向超过 {MAX_REDIRECTS} 次', f'More than {MAX_REDIRECTS} redirects'),
    'bad_redirect': ('重定向的地址不是 http(s) 网址', 'The redirect does not point at an http(s) URL'),
    'bad_next': ('下一页链接不是 http(s) 网址', 'The next-page link is not an http(s) URL'),
    'next_loop': ('下一页链接回到了已经读过的页', 'The next-page link points back at a page already read'),
    'page_cap': ('到了最多页数，后面还有页', 'The page cap was reached and there are more pages'),
    'bad_response': ('回答的格式读不了', 'The answer could not be read as HTTP'),
}


class RestError(SourceError):
    """A REST failure: a reason code, the page it happened on (None before any page), the HTTP status when there was one. The sentence is ours and the same for
    everyone: it carries no server text, so it can go to a builder and into the run record."""

    def __init__(self, code: str, page: int | None = None, status: int | None = None, host: str | None = None):
        zh, en = _REASONS[code]
        if status is not None:
            zh, en = f'{zh}（HTTP {status}）', f'{en} (HTTP {status})'
        if host:
            zh, en = f'{zh}：{host}', f'{en}: {host}'
        message = tr(f'第 {page} 页：{zh}（{code}）', f'Page {page}: {en} ({code})') if page else tr(f'{zh}（{code}）', f'{en} ({code})')
        super().__init__(message)
        self.code, self.page, self.status = code, page, status
        self.detail = {'failed_page': page, 'reason': code, **({'http_status': status} if status is not None else {})}


# --- the allow list -------------------------------------------------------------------------------------------------------------------------------

def allow_list() -> tuple[set, list]:
    """(the host names and addresses named, the networks named), from ONTOPOC_REST_HOSTS now."""
    names, networks = set(), []
    for item in os.environ.get(ALLOW_ENV, '').replace(';', ',').split(','):
        item = item.strip().lower().rstrip('.').strip('[]')
        if not item:
            continue
        if '/' in item:
            try:
                networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                pass
            continue
        names.add(item)
    return names, networks


def _named(address, names: set, networks: list) -> bool:
    return str(address) in names or any(address.version == n.version and address in n for n in networks)


def _host_listed(host: str, names: set, networks: list) -> bool:
    if host in names:
        return True
    try:
        return _named(ipaddress.ip_address(host), names, networks)
    except ValueError:
        return False


def lookup(host: str, port: int) -> list[str]:
    """Every address the host resolves to (socket.gaierror when none); a test replaces this."""
    return [info[4][0].split('%')[0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def _split(url: str) -> tuple[str, str, int, str]:
    """(scheme, host in lower case, port, path with query); RestError bad_url."""
    try:
        parts = urlsplit(str(url or '').strip())
        port = parts.port
    except ValueError:
        raise RestError('bad_url') from None
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password or any(c.isspace() for c in str(url)):
        raise RestError('bad_url')
    host = parts.hostname.lower().rstrip('.')
    target = quote((parts.path or '/') + (f'?{parts.query}' if parts.query else ''), safe="/?&=%:@!$'()*+,;~-._[]")   # a path in Chinese is sent percent-encoded
    return parts.scheme, host, port or (443 if parts.scheme == 'https' else 80), target


def _checked(host: str, port: int, page: int | None, *, redirect: bool = False, show_host: bool = True, allow_unresolved: bool = False) -> str | None:
    """The address to dial for this host: on the list, resolved, every answer checked. None only when allow_unresolved and the name does not resolve yet.
    show_host: the host is named in the message only when an admin typed it (a redirect's or a next link's host is the server's text)."""
    names, networks = allow_list()
    if not _host_listed(host, names, networks):
        raise RestError('redirect_off_list' if redirect else 'not_listed', page, host=host if show_host and not redirect else None)
    try:
        found = [ipaddress.ip_address(a) for a in lookup(host, port)]
    except (socket.gaierror, UnicodeError, ValueError):
        if allow_unresolved:
            return None
        raise RestError('no_dns', page) from None
    if not found:
        raise RestError('no_dns', page)
    for address in found:
        try:
            _check_address(address)
        except SourceError:
            raise RestError('metadata', page) from None
        for each in _embedded(address):
            if not each.is_global and not _named(each, names, networks) and not _named(address, names, networks):
                raise RestError('private_address', page)
    return str(min(found, key=lambda a: a.version))


def screen_url(url: str) -> None:
    """The check when a source is saved: an http(s) URL, the host on the list, and what it resolves to now (a name not in DNS yet is left to the test fetch)."""
    scheme, host, port, _ = _split(url)
    _checked(host, port, None, allow_unresolved=True)


# --- the configuration ----------------------------------------------------------------------------------------------------------------------------

def _int(value, field: str) -> int:
    default, low, high = LIMITS[field]
    if value is None or value == '':
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(tr(f'{field} 要写成 {low} 到 {high} 的整数', f'{field} must be a whole number from {low} to {high}'))
    return value


def _param(value, default: str, label: str) -> str:
    value = default if value in (None, '') else value
    if not isinstance(value, str) or not _PARAM.fullmatch(value):
        raise ValueError(tr(f'{label}只能用字母、数字和 _ . - [ ]，至多 60 个字符', f'{label} may use only letters, digits and _ . - [ ], at most 60 characters'))
    return value


def path_parts(path) -> list[str]:
    """A records path or a next-link field as its steps: 'data.items', '$.data.items', '' or '$' for the top."""
    if path is None:
        return []
    if not isinstance(path, str) or len(path) > 200:
        raise ValueError(tr('路径要写成文字，例如 data.items', 'A path must be text, for example data.items'))
    text = path.strip()
    text = text[1:] if text.startswith('$') else text
    text = text[1:] if text.startswith('.') else text
    return [p for p in text.split('.') if p] if text else []


def clean_config(payload: dict, current: dict | None = None) -> dict:
    """The REST settings of a request, checked, merged over the ones saved (current). ValueError in words. The secret is not part of it."""
    base = dict(current or {})
    pick = lambda key: payload[key] if key in payload else base.get(key)
    url = pick('url')
    _split(url)   # RestError (a SourceError) is turned into a ValueError by the caller
    auth = pick('auth') or 'none'
    if auth not in AUTH_MODES:
        raise ValueError(tr('认证只能选：无、Bearer 令牌、请求头密钥', 'Authentication can only be none, a bearer token or a header key'))
    header_name = pick('header_name') if auth == 'header' else None
    if auth == 'header' and (not isinstance(header_name, str) or not _HEADER_NAME.fullmatch(header_name) or header_name.lower() in _RESERVED_HEADERS):
        raise ValueError(tr('请求头名只能用字母、数字和 -，例如 X-Api-Key，不能是 Host、Cookie 这类', 'The header name may use only letters, digits and -, for example X-Api-Key; not Host, Cookie and the like'))
    path_parts(pick('records_path'))
    paging = pick('paging') or {'mode': 'none'}
    if not isinstance(paging, dict) or paging.get('mode', 'none') not in PAGING_MODES:
        raise ValueError(tr('翻页只能选：不翻页、按页码、按偏移量、按下一页链接', 'Paging can only be none, page number, offset and limit, or a next-link field'))
    mode = paging.get('mode', 'none')
    if mode == 'page':
        start = paging.get('start', 1)
        if isinstance(start, bool) or not isinstance(start, int) or not 0 <= start <= 1_000_000:
            raise ValueError(tr('起始页码要写成 0 或更大的整数', 'The first page number must be a whole number, 0 or more'))
        size = paging.get('size')
        if size is not None and (isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 10_000):
            raise ValueError(tr('每页条数要写成 1 到 10000 的整数', 'The page size must be a whole number from 1 to 10000'))
        paging = {'mode': mode, 'page_param': _param(paging.get('page_param'), 'page', tr('页码参数', 'The page parameter')), 'start': start,
                  'size_param': _param(paging.get('size_param'), 'per_page', tr('每页条数参数', 'The page size parameter')) if size is not None else None, 'size': size}
    elif mode == 'offset':
        limit = paging.get('limit', 100)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError(tr('每次条数（limit）要写成 1 到 10000 的整数', 'The limit must be a whole number from 1 to 10000'))
        paging = {'mode': mode, 'offset_param': _param(paging.get('offset_param'), 'offset', tr('偏移参数', 'The offset parameter')),
                  'limit_param': _param(paging.get('limit_param'), 'limit', tr('条数参数', 'The limit parameter')), 'limit': limit}
    elif mode == 'next':
        if not path_parts(paging.get('next_field')):
            raise ValueError(tr('按下一页链接翻页要写明链接所在的字段，例如 links.next', 'Next-link paging needs the field that holds the link, for example links.next'))
        paging = {'mode': mode, 'next_field': paging['next_field'].strip()}
    else:
        paging = {'mode': 'none'}
    on_cap = pick('on_cap') or 'error'
    if on_cap not in CAP_MODES:
        raise ValueError(tr('到了最多页数时只能选：报错停下，或照读并在记录里说明', 'At the page cap the choice is to stop with an error, or to keep what was read and say so'))
    return {'url': str(url).strip(), 'auth': auth, 'header_name': header_name, 'records_path': (pick('records_path') or '').strip(), 'paging': paging,
            'on_cap': on_cap, **{field: _int(pick(field), field) for field in LIMITS}}


def check_secret(secret) -> None:
    if not isinstance(secret, str) or len(secret) < SECRET_MIN or len(secret) > 4096 or not secret.isascii() or not secret.isprintable():
        raise ValueError(tr(f'令牌或密钥要写成至少 {SECRET_MIN} 个字符的一行英文字符（不含空白以外的控制字符）', f'The token or key must be one line of plain ASCII characters, at least {SECRET_MIN} long'))


def origin(url: str) -> tuple:
    """(scheme, host, port): where the credential may go."""
    scheme, host, port, _ = _split(url)
    return scheme, host, port


# --- reading --------------------------------------------------------------------------------------------------------------------------------------

def secret_forms(secret: str, header_value: str) -> list[str]:
    """The credential as a server might echo it: plain, and base64 (standard and URL-safe, with or without padding) of it and of the header value."""
    out = set()
    for text in {secret, header_value}:
        if not text:
            continue
        out.add(text)
        for encoded in (base64.b64encode(text.encode()).decode(), base64.urlsafe_b64encode(text.encode()).decode()):
            out |= {encoded, encoded.rstrip('=')}
    return sorted((f for f in out if len(f) >= 3), key=len, reverse=True)


class _Http(http.client.HTTPConnection):
    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout)
        self._address = address

    def connect(self):   # the address that was checked, not the name again
        self.sock = socket.create_connection((self._address, self.port), self.timeout)


class _Https(http.client.HTTPSConnection):
    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self):   # dial the checked address; the certificate is checked against the host name
        sock = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _walk(body, steps: list[str]):
    for step in steps:
        if isinstance(body, dict) and step in body:
            body = body[step]
        elif isinstance(body, list) and step.isdigit() and int(step) < len(body):
            body = body[int(step)]
        else:
            return None
    return body


def _scalar(value) -> str | None:
    if isinstance(value, str):
        return value
    return text_of(value)


class RestSource(Connection):
    """One configured endpoint, read with the credential. first_page() is the test fetch; read() is a pull: every page or RestError, never part of them.
    After read(), `report` says how many pages were read, whether the page cap was reached, the array fields and how many cells were redacted."""

    def __init__(self, config: dict, secret: str | None):
        self.config, self.secret = config, secret or ''
        auth = config.get('auth', 'none')
        if auth == 'bearer' and self.secret:
            self.header = ('Authorization', f'Bearer {self.secret}')
        elif auth == 'header' and self.secret:
            self.header = (config['header_name'], self.secret)
        else:
            self.header = None
        self.forms = secret_forms(self.secret, self.header[1]) if self.header else []
        self.home = origin(config['url'])
        self.report = None
        self._started = None
        self._bytes = 0

    # what the rest of the service uses of a source
    def tables(self) -> list[dict]:
        return [{'name': TABLE, 'kind': 'REST', 'rows': None, 'approx': True, 'supported': True, 'note': None}]

    def writes(self) -> tuple[bool, str]:
        return False, ''

    def close(self) -> None:
        pass

    def scrub(self, text: str | None) -> tuple[str | None, bool]:
        if text is None or not self.forms:
            return text, False
        out = text
        for form in self.forms:
            out = out.replace(form, '***')
        return out, out != text

    # one request
    def _left(self) -> float:
        return self.config['deadline_seconds'] - (time.monotonic() - self._started)

    def _get(self, url: str, page: int) -> bytes:
        """The body of one 2xx answer to this URL, redirects followed (each checked), within the time and size limits."""
        for hop in range(MAX_REDIRECTS + 1):
            scheme, host, port, target = _split(url)
            address = _checked(host, port, page, redirect=hop > 0, show_host=(scheme, host, port) == self.home)
            left = self._left()
            if left <= 0:
                raise RestError('deadline', page)
            limit = min(self.config['timeout_seconds'], left)
            by_deadline = left < self.config['timeout_seconds']
            headers = {'Accept': 'application/json', 'User-Agent': 'ontopoc-rest-source', 'Accept-Encoding': 'identity'}
            if self.header and (scheme, host, port) == self.home:   # the credential goes only to the origin it was configured for
                headers[self.header[0]] = self.header[1]
            conn = (_Https if scheme == 'https' else _Http)(host, port, address, limit)
            begun = time.monotonic()
            try:
                conn.request('GET', target, headers=headers)
                answer = conn.getresponse()
                if 300 <= answer.status < 400 and answer.getheader('Location'):
                    following = urljoin(url, answer.getheader('Location'))
                    try:
                        next_scheme = _split(following)[0]
                    except RestError:
                        raise RestError('bad_redirect', page) from None
                    if scheme == 'https' and next_scheme == 'http':
                        raise RestError('redirect_downgrade', page)
                    url = following
                    continue
                if not 200 <= answer.status < 300:
                    raise RestError('http_status', page, status=answer.status)
                declared = answer.getheader('Content-Length')
                if declared and declared.isdigit() and int(declared) > self.config['max_bytes']:
                    raise RestError('too_large', page)
                chunks, size = [], 0
                while True:
                    chunk = answer.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > self.config['max_bytes']:
                        raise RestError('too_large', page)
                    if time.monotonic() - begun > limit:
                        raise RestError('deadline' if by_deadline else 'timeout', page)
                    chunks.append(chunk)
                self._bytes += size
                if self._bytes > MAX_PULL_BYTES:
                    raise RestError('total_too_large', page)
                return b''.join(chunks)
            except RestError:
                raise
            except (TimeoutError, socket.timeout):
                raise RestError('deadline' if by_deadline else 'timeout', page) from None
            except ssl.SSLError:
                raise RestError('tls', page) from None
            except (http.client.HTTPException, ValueError, UnicodeError):
                raise RestError('bad_response', page) from None
            except OSError:
                raise RestError('connect', page) from None
            finally:
                conn.close()
        raise RestError('too_many_redirects', page)

    def _records(self, body: bytes, page: int) -> tuple[list, object]:
        try:
            parsed = json.loads(body.decode('utf-8'))
        except (ValueError, UnicodeError, RecursionError):
            raise RestError('not_json', page) from None
        records = _walk(parsed, path_parts(self.config.get('records_path')))
        if not isinstance(records, list):
            raise RestError('no_records', page)
        if any(not isinstance(r, dict) for r in records):
            raise RestError('not_objects', page)
        return records, parsed

    def _page_urls(self):
        """The URL of page n (1, 2, ...) for page and offset paging."""
        scheme, netloc, path, query, fragment = urlsplit(self.config['url'])
        kept = parse_qsl(query, keep_blank_values=True)
        paging = self.config['paging']

        def at(n: int) -> str:
            if paging['mode'] == 'page':
                more = {paging['page_param']: str(paging['start'] + n - 1), **({paging['size_param']: str(paging['size'])} if paging.get('size') else {})}
            else:
                more = {paging['offset_param']: str((n - 1) * paging['limit']), paging['limit_param']: str(paging['limit'])}
            return urlunsplit((scheme, netloc, path, urlencode([(k, v) for k, v in kept if k not in more] + list(more.items())), fragment))
        return at

    def pages(self, limit_records: int | None = None, only_first: bool = False):
        """Read the pages: (records of every page in order, pages read, whether the cap was reached with more to come)."""
        self._started, self._bytes = time.monotonic(), 0
        paging, cap = self.config['paging'], self.config['max_pages']
        at = self._page_urls() if paging['mode'] in ('page', 'offset') else None
        url, seen, every, page = self.config['url'], set(), [], 0
        while True:
            page += 1
            if at is not None:
                url = at(page)
            seen.add(url)
            records, body = self._records(self._get(url, page), page)
            every.extend(records)
            if only_first or (limit_records is not None and len(every) >= limit_records):
                return every, page, False
            mode = paging['mode']
            if mode == 'none':
                more = False
            elif mode == 'page':
                more = bool(records) and (not paging.get('size') or len(records) >= paging['size'])
            elif mode == 'offset':
                more = len(records) >= paging['limit']
            else:
                link = _walk(body, path_parts(paging['next_field']))
                more = link not in (None, '')
                if more:
                    if not isinstance(link, str):
                        raise RestError('bad_next', page)
                    following = urljoin(url, link)
                    try:
                        _split(following)
                    except RestError:
                        raise RestError('bad_next', page) from None
                    if following in seen:
                        raise RestError('next_loop', page)
            if not more:
                return every, page, False
            if page >= cap:
                if self.config['on_cap'] == 'error':
                    raise RestError('page_cap', page)
                return every, page, True
            if mode == 'next':
                url = following

    def flatten(self, records: list[dict]) -> tuple[list[str], list[tuple], dict, int]:
        """(columns in first-seen order, rows of text, {array field: cells}, cells redacted). Nested objects become dotted names; arrays stay JSON text."""
        columns, rows, arrays, redacted = {}, [], {}, 0
        for record in records:
            flat = {}
            self._flat(record, '', flat, arrays)
            row = {}
            for name, value in flat.items():
                name, hit_name = self.scrub(name)
                value, hit_value = self.scrub(value)
                redacted += hit_name + hit_value
                if name in row:
                    raise RestError('field_clash')
                row[name] = value
                if name not in columns:
                    columns[name] = len(columns)
                    if len(columns) > MAX_FIELDS:
                        raise RestError('too_many_fields')
            rows.append(row)
        names = list(columns)
        scrubbed_arrays = {}
        for name, count in arrays.items():
            scrubbed_arrays[self.scrub(name)[0]] = scrubbed_arrays.get(self.scrub(name)[0], 0) + count
        return names, [tuple(r.get(c) for c in names) for r in rows], scrubbed_arrays, redacted

    def _flat(self, value, prefix: str, out: dict, arrays: dict) -> None:
        if isinstance(value, dict) and (value or not prefix):   # an empty record is a row with no fields, not a field named ''
            for key, inner in value.items():
                name = f'{prefix}.{key}' if prefix else str(key)
                self._flat(inner, name, out, arrays)
            return
        if prefix in out:
            raise RestError('field_clash')
        if isinstance(value, list):
            out[prefix] = json.dumps(value, ensure_ascii=False)
            arrays[prefix] = arrays.get(prefix, 0) + 1
        elif isinstance(value, dict):
            out[prefix] = '{}'
        else:
            out[prefix] = _scalar(value)

    def first_page(self) -> dict:
        """The test fetch: page 1 only. {columns, records, arrays}."""
        records, _, _ = self.pages(only_first=True)
        try:
            columns, _, arrays, _ = self.flatten(records)
        except RecursionError:
            raise RestError('not_json', 1) from None
        return {'columns': columns, 'records': len(records), 'arrays': arrays}

    def read(self, table: str, limit: int) -> tuple[list[str], list[tuple]]:
        if table != TABLE:
            raise SourceError(tr(f'REST 数据源只有一张表“{TABLE}”', f'A REST source has one table, "{TABLE}"'))
        records, pages, capped = self.pages(limit_records=limit)
        try:
            columns, rows, arrays, redacted = self.flatten(records)
        except RecursionError:
            raise RestError('not_json', pages) from None
        self.report = {'pages': pages, 'max_pages': self.config['max_pages'], 'page_cap_reached': capped, 'arrays': arrays, 'redacted': redacted}
        return columns, rows
