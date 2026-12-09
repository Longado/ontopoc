"""The outbound side of a data source: which addresses may be dialled, the PostgreSQL, MySQL and SQL Server connections (read-only, TLS by default), the table
list, the privilege check and one table's rows as text. Nothing here knows about datasets or the workspace file.

The drivers (pg8000 for PostgreSQL, PyMySQL for MySQL, python-tds for SQL Server) are pure Python (PyMySQL also takes `cryptography` for MySQL 8 logins without
TLS) and optional: `pip install "ontopoc[sources]"`. They are imported when a connection is opened, so a service without them runs; kinds() says which are missing
(looked for, not imported) and the source page offers those types as unavailable, with the package to install.

Passwords: every message that leaves this module (and so reaches a page, a refresh log or a log line) has the password taken out of it first (scrub); the
connection arguments are never put in a message or kept in an exception.

Two sentences per failure: `str(error)` is for an admin (it may say what the driver said, scrubbed), `error.public` is for everyone else and carries nothing of the
database's address, account or server text.
"""
from __future__ import annotations

from ontology_poc_generator.import_limits import pull_max_bytes, statement_seconds
from ontology_poc_generator.lang import tr
import contextlib
import importlib
import importlib.util
import ipaddress
import json
import re
import socket
import ssl
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from time import monotonic
from uuid import UUID

KINDS = {'postgresql': 'PostgreSQL', 'mysql': 'MySQL', 'sqlserver': 'SQL Server'}
DEFAULT_PORTS = {'postgresql': 5432, 'mysql': 3306, 'sqlserver': 1433}
DRIVERS = {'postgresql': ('pg8000', 'pg8000'), 'mysql': ('pymysql', 'PyMySQL'), 'sqlserver': ('pytds', 'python-tds')}   # (the module imported, the package to install)
TLS_MODES = ('required', 'none')
CONNECT_SECONDS = 10
LIST_SECONDS = 10   # the whole table list: the database stops it after this
STATEMENT_SECONDS = 60   # the default of ONTOPOC_STATEMENT_SECONDS (import_limits.statement_seconds, the value in force)
CANCEL_SECONDS = 5   # how long a cancelled statement's acknowledgement is waited for (SQL Server)
MAX_TABLES = 500
MAX_PULL_ROWS = 500_000   # the default of ONTOPOC_PULL_MAX_ROWS (import_limits): rows one pull reads into memory; more is refused, with the count, rather than cut
MAX_PULL_BYTES = 200 * 1024 * 1024   # the default of ONTOPOC_PULL_MAX_BYTES (import_limits): the payload one pull reads (the text and bytes of the cells, counted as they arrive); more is refused
FETCH_ROWS = 2000
GENERIC = '连不上这个数据源，或读取时出了错。请让管理员看详情'   # what the tests and the Chinese page read

def generic_failure() -> str:
    return tr(GENERIC, 'Cannot connect to this source, or an error happened while reading. Ask an admin to look at the details')

# Addresses a data source may never point at: a cloud's metadata service hands out the machine's credentials to whoever asks. localhost is allowed (this is a
# local tool and a database on the same machine is the common case), but the page says so.
_BLOCKED_NETWORKS = tuple(ipaddress.ip_network(n) for n in ('169.254.0.0/16', 'fe80::/10'))
_BLOCKED_ADDRESSES = frozenset(ipaddress.ip_address(a) for a in ('fd00:ec2::254', '100.100.100.200', '168.63.129.16', '192.0.0.192'))
_BLOCKED_NAMES = frozenset({'metadata', 'metadata.google.internal', 'metadata.goog', 'instance-data', 'instance-data.ec2.internal'})
_NAT64 = ipaddress.ip_network('64:ff9b::/96')
_COMPATIBLE = ipaddress.ip_network('::/96')


class SourceError(ValueError):
    """A source problem. str() is a sentence safe to show an admin and to log (no password, no connection string); `public` is the one for everyone else, which
    by default is the same sentence: raise with a `public` of your own when the sentence carries the driver's or the network's own words."""

    def __init__(self, message: str, public: str | None = None):
        super().__init__(message)
        self.public = message if public is None else public


def _embedded(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list:
    """The address itself and any IPv4 address it carries: mapped (::ffff:a.b.c.d), compatible (::a.b.c.d), NAT64 (64:ff9b::a.b.c.d) and 6to4 (2002:aabb:ccdd::)."""
    if isinstance(address, ipaddress.IPv4Address):
        return [address]
    out = [address]
    if address.ipv4_mapped:
        out.append(address.ipv4_mapped)
    elif address in _NAT64 or (address in _COMPATIBLE and int(address) > 1):
        out.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    elif address.sixtofour:
        out.append(address.sixtofour)
    return out


def _check_address(address) -> None:
    for each in _embedded(address):
        if each in _BLOCKED_ADDRESSES or any(each in net for net in _BLOCKED_NETWORKS):
            raise SourceError(tr('这个地址是云服务商的内部地址（元数据服务，169.254 开头一类），机器用它领取自己的凭据，不能当数据源。换成数据库自己的地址', 'This address is the cloud provider\'s internal address (the metadata service, one starting with 169.254); machines use it to fetch their own credentials, so it cannot be a source. Use the database\'s own address'))


def check_host(host: str) -> None:
    """The early check, with no lookup: an address written out, or a metadata name. connect() checks again on what the name resolves to."""
    name = host.strip().lower().rstrip('.')
    if name in _BLOCKED_NAMES or name.endswith('.metadata.google.internal'):
        raise SourceError(tr('这个主机名是云服务商的内部服务（元数据服务），机器用它领取自己的凭据，不能当数据源。换成数据库自己的地址', 'This host name is the cloud provider\'s internal service (the metadata service); machines use it to fetch their own credentials, so it cannot be a source. Use the database\'s own address'))
    try:
        literal = ipaddress.ip_address(name.strip('[]'))
    except ValueError:
        return
    _check_address(literal)


def _checked_addresses(host: str, port: int) -> list:
    """Every address the host looks up to, each checked (socket.gaierror when it looks up to nothing). A number such as 2852039166 or 0xa9fea9fe and a name such as
    169.254.169.254.nip.io only show what they are here."""
    found = socket.getaddrinfo(host.strip('[]'), port, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(info[4][0].split('%')[0]) for info in found]
    for address in addresses:
        _check_address(address)
    return addresses


def screen_host(host: str, port: int) -> None:
    """The check when a source is saved: the written-out address and the metadata names (check_host), then what the host looks up to. A name that looks up to nothing is
    let through: it may not be in DNS yet, and the connection test says so when it is tried."""
    check_host(host)
    try:
        _checked_addresses(host, port)
    except socket.gaierror:
        return


def resolve(host: str, port: int) -> str:
    """The address to dial: the host looked up once and every answer checked, and that address (not the name) is what is connected to, so a name that answers
    differently the second time cannot move the connection onto a blocked address."""
    try:
        check_host(host)
        try:
            addresses = _checked_addresses(host, port)
        except socket.gaierror:
            raise SourceError(tr('找不到这个主机名：名字解析不出地址', 'Could not resolve this host name: it does not map to an address')) from None
    except SourceError as exc:
        raise SourceError(str(exc), generic_failure()) from None
    return str(min(addresses, key=lambda a: a.version))   # IPv4 first: a database published on 127.0.0.1 is not always on ::1


def scrub(text: object, *secrets: str) -> str:
    """The text with each secret taken out. A secret of three characters or more is replaced wherever it occurs; a shorter one only where it stands alone, so a
    one-letter password does not turn the whole message into stars."""
    out = str(text)
    for secret in secrets:
        if not secret:
            continue
        out = out.replace(secret, '***') if len(secret) >= 3 else re.sub(rf'(?<!\w){re.escape(secret)}(?!\w)', '***', out)
    return out


def _missing(kind: str, package: str) -> str:
    return tr(f"这台服务器还连不了 {KINDS[kind]}：少了连接它用的程序包 {package}。请运维人员在服务器上执行 pip install 'ontopoc[sources]'（或单独 pip install {package}），装好后重启服务", f"This server cannot reach {KINDS[kind]} yet: the driver package {package} is missing. Ask your operator to run pip install 'ontopoc[sources]' (or pip install {package} alone) on the server, then restart the service")


def _driver(module: str, package: str, kind: str):
    try:
        return importlib.import_module(module)
    except ImportError:
        raise SourceError(_missing(kind, package)) from None


def driver_missing(kind: str) -> str | None:
    """'no_driver' when this server has not the driver package of a database type (looked for, not imported: nothing of it runs), else None. The one check that
    kinds(), saving a source of that type (workspace_sources.create_source) and the readiness answer (readiness.py) make."""
    try:
        return None if importlib.util.find_spec(DRIVERS[kind][0]) is not None else 'no_driver'
    except (ImportError, ValueError):
        return 'no_driver'


def refuse_without_driver(kind: str) -> None:
    """SourceError (the sentence saying what an operator installs) when driver_missing says so."""
    if driver_missing(kind):
        raise SourceError(_missing(kind, DRIVERS[kind][1]))


def kinds() -> list[dict]:
    """[{kind, label, port, available, note}] for every database type: whether this server has its driver (driver_missing) and, when it does not, the sentence
    that says what an operator installs."""
    out = []
    for kind, label in KINDS.items():
        here = driver_missing(kind) is None
        out.append({'kind': kind, 'label': label, 'port': DEFAULT_PORTS[kind], 'available': here, 'note': None if here else _missing(kind, DRIVERS[kind][1])})
    return out


def describe(exc: BaseException, password: str) -> str:
    """One sentence for a driver or network failure, for an admin. Where the driver gives a code that says what happened the sentence is ours; otherwise the
    driver's text, scrubbed."""
    if isinstance(exc, SourceError):
        return str(exc)
    told = _tds_message(exc)
    if told is not None:
        return _tds_words(*told, password)
    cause = exc
    while (cause.__cause__ or cause.__context__) is not None:   # pg8000 chains the socket error to its own InterfaceError (cause), PyMySQL to its OperationalError (context)
        cause = cause.__cause__ or cause.__context__
    if isinstance(cause, ssl.SSLCertVerificationError):
        return tr(f'TLS 证书验证没通过，连接已拒绝：{scrub(cause.verify_message or cause, password)}。用公认机构签的证书，或在服务所在的机器上把签发机构加进信任（SSL_CERT_FILE）', f'The TLS certificate check failed and the connection was stopped: {scrub(cause.verify_message or cause, password)}. Use a certificate signed by a public authority, or add the issuing authority to the trusted list on the machine that runs the service (SSL_CERT_FILE)')
    if isinstance(cause, ssl.SSLError):
        return tr(f'TLS 握手失败：{scrub(cause, password)}', f'The TLS handshake failed: {scrub(cause, password)}')
    arg = exc.args[0] if exc.args else None
    if isinstance(arg, str) and 'refuses SSL' in arg:
        return tr('数据库不支持 TLS：让 DBA 开启它，或把这个数据源的加密改成“不用”（密码和数据会明文过网络）', 'The database does not support TLS: ask your DBA to turn it on, or set this source\'s encryption to "Off" (the password and data would cross the network in clear text)')
    if isinstance(arg, dict):   # pg8000: the server's error fields, C is the SQLSTATE and M the message
        code, message = str(arg.get('C', '')), str(arg.get('M', ''))
        if code in ('28P01', '28000'):
            return tr('用户名或密码不对，或这个账号不让从这台机器登录', 'Wrong username or password, or this account may not sign in from this machine')
        if code == '3D000':
            return tr('没有这个数据库', 'No such database')
        if code == '57014':
            return tr(f'查询超过时限，已被数据库停掉', f'The query ran past the time limit and the database stopped it')
        return tr(f'数据库说：{scrub(message, password)}', f'The database said: {scrub(message, password)}')
    if isinstance(cause, (TimeoutError, socket.timeout)):   # before the (number, text) branch below: an OS error has args of that shape too
        return tr(f'连接超时或读取超时（连接 {CONNECT_SECONDS} 秒、读取 {statement_seconds()} 秒没有应答）', f'The connection or the read timed out (no answer within {CONNECT_SECONDS} seconds to connect or {statement_seconds()} seconds to read)')
    if isinstance(cause, ConnectionRefusedError):
        return tr('连接被对方拒绝：地址或端口不对，或数据库没有在听', 'The other side refused the connection: the address or port is wrong, or the database is not listening')
    if isinstance(arg, int) and len(exc.args) > 1:   # PyMySQL: (error number, message)
        if arg == 1045:
            return tr('用户名或密码不对，或这个账号不让从这台机器登录', 'Wrong username or password, or this account may not sign in from this machine')
        if arg == 1049:
            return tr('没有这个数据库', 'No such database')
        if arg in (2003, 2002, 2013):
            return tr('连不上：对方没有应答，或连接中途断了', 'Cannot connect: no answer from the other side, or the connection dropped midway')
        if arg in (3024, 1317, 1969):
            return tr('查询超过时限，已被数据库停掉', 'The query ran past the time limit and the database stopped it')
        return tr(f'数据库说：{scrub(exc.args[1], password)}', f'The database said: {scrub(exc.args[1], password)}')
    text = scrub(cause, password)
    if 'required by server' in text:   # pytds, encryption off and a SQL Server that insists on it
        return _encryption_required()
    if 'not supported by server' in text:   # pytds, encryption required and a SQL Server with none
        return tr('数据库不支持 TLS：让 DBA 开启它，或把这个数据源的加密改成“不用”（密码和数据会明文过网络）', 'The database does not support TLS: ask your DBA to turn it on, or set this source\'s encryption to "Off" (the password and data would cross the network in clear text)')
    if 'cryptography' in text:
        return tr('这个账号用 caching_sha2_password 认证，PyMySQL 在不加密的连接上需要 cryptography 包才能登录：把加密设成“必须”，或 pip install cryptography，或让 DBA 给这个账号改用 mysql_native_password', 'This account uses caching_sha2_password authentication, and PyMySQL needs the cryptography package to sign in over an unencrypted connection: set encryption to "Required", or pip install cryptography, or ask your DBA to switch the account to mysql_native_password')
    return tr(f'{type(cause).__name__}：{text}', f'{type(cause).__name__}: {text}')


def _encryption_required() -> str:
    return tr('数据库要求加密：把这个数据源的加密改成“必须”', 'The database requires encryption: set this source\'s encryption to "Required"')


def _tds_message(exc: BaseException) -> tuple[int, str] | None:
    """(number, text) of the first SQL Server message in the chain: pytds's errors carry them as msg_no and text, and its retry wraps a failed login in a TimeoutError."""
    seen = exc
    while seen is not None:
        number = getattr(seen, 'msg_no', None)
        if isinstance(number, int) and not isinstance(number, bool) and number:
            return number, str(getattr(seen, 'text', '') or '')
        seen = seen.__cause__ or seen.__context__
    return None


def _tds_words(number: int, text: str, password: str) -> str:
    if number in (18456, 18452):   # login failed; login from a domain the server does not trust
        return tr('用户名或密码不对，或这个账号不让从这台机器登录', 'Wrong username or password, or this account may not sign in from this machine')
    if number in (18470, 18486, 18487, 18488):   # disabled, locked out, password expired, password must change
        return tr('这个账号被停用或锁定，或它的密码过期了：让 DBA 看一下', 'This account is disabled or locked, or its password has expired: ask your DBA')
    if number == 4060:   # cannot open the database the login asked for: it is not there, or the account has no way in
        return tr('没有这个数据库，或这个账号进不去它', 'No such database, or this account cannot open it')
    return tr(f'数据库说：{scrub(text, password)}', f'The database said: {scrub(text, password)}')


def text_of(value) -> str | None:
    """One cell as the text the workspace stores. Dates and times as ISO text, decimals written out in full (never 1E+2), a timestamp with a zone as UTC, a
    boolean as true / false, JSON as JSON; the workspace infers each column's type from this text."""
    if value is None:
        return None
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, Decimal):
        return format(value, 'f')
    if isinstance(value, float):
        return format(Decimal(repr(value)), 'f') if repr(value) not in ('nan', 'inf', '-inf') else repr(value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat(sep=' ')
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):   # a MySQL TIME (-838:59:59 to 838:59:59), which PyMySQL hands over as a timedelta: the clock reading, not '34 days, 22:59:59'
        hours, rest = divmod(abs(value // timedelta(microseconds=1)), 3_600_000_000)
        minutes, rest = divmod(rest, 60_000_000)
        seconds, micro = divmod(rest, 1_000_000)
        return f'{"-" if value < timedelta(0) else ""}{hours:02d}:{minutes:02d}:{seconds:02d}' + (f'.{micro:06d}' if micro else '')
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, UUID):
        return str(value)
    return str(value)


def records_of(columns: list[str], rows: list[tuple]) -> tuple[list[dict], list[str]]:
    """(the rows as {column: text or None}, the columns left out). A column that holds bytes is left out whole and named: raw bytes have no text form that is
    not a guess, and a column dropped in silence is the failure this product refuses."""
    binary = {i for i in range(len(columns)) if any(isinstance(r[i], (bytes, bytearray, memoryview)) for r in rows)}
    keep = [(i, c) for i, c in enumerate(columns) if i not in binary]
    return [{c: text_of(r[i]) for i, c in keep} for r in rows], [columns[i] for i in sorted(binary)]


def _weigh(row) -> int:
    """About how many bytes of payload a row carries: the text and bytes of its cells, a fixed few for the rest."""
    return 8 * len(row) + sum(len(v) if isinstance(v, (str, bytes, bytearray, memoryview)) else 16 for v in row)


class Connection:
    """What the rest of the service uses of a database: tables(), writes(), read(), close(). The two classes below are the real ones; a test brings its own."""

    def tables(self) -> list[dict]:
        """[{name, kind ('表' or '视图'), rows (the database's own estimate, None when it has none), approx (True), supported, note}], at most MAX_TABLES. A table whose
        schema or name has a dot or a quote in it is listed with supported False and cannot be read: its name cannot be told apart from another table's."""
        raise NotImplementedError

    def writes(self) -> tuple[bool, str]:
        """(whether this account can change data or structure, in words)."""
        raise NotImplementedError

    def read(self, table: str, limit: int) -> tuple[list[str], list[tuple]]:
        """(the column names, up to `limit` rows) of a table named in tables(); SourceError past MAX_PULL_BYTES."""
        raise NotImplementedError

    def count(self, table: str, cap: int) -> int | None:
        """How many rows the table has, counted no further than cap + 1, so a table over the cap is told before a row of it is read; None when this
        connection cannot count (then the stream itself stops at the cap)."""
        return None

    def stream(self, table: str, limit: int):
        """(the column names, an iterator of lists of rows): up to `limit` rows as they come, never the whole table at once. Closing the iterator ends the
        read. Here, read() a batch at a time; the database connections stream from their cursor."""
        columns, rows = self.read(table, limit)

        def batches():
            for at in range(0, len(rows), FETCH_ROWS):
                yield rows[at:at + FETCH_ROWS]
        return columns, batches()

    def close(self) -> None:
        raise NotImplementedError


class _Sql(Connection):
    """Shared by the drivers: the cursor work. A subclass says how to list, estimate, quote, stream and check privileges."""

    def __init__(self, raw, password: str):
        self.raw, self.password = raw, password

    def _query(self, sql: str) -> tuple[list[str], list[tuple]]:
        cursor = self.raw.cursor()
        try:
            cursor.execute(sql)
            if not cursor.description:   # a statement with no result (SET): nothing to fetch, and pg8000 refuses to try
                return [], []
            return [d[0] for d in cursor.description], list(cursor.fetchall())
        finally:
            cursor.close()

    def _listed(self) -> list[dict]:
        """[{'name': what the page shows, 'parts': what is quoted, 'kind': 'TABLE' | 'VIEW', 'rows': estimate or None}]"""
        raise NotImplementedError

    def _quoted(self, parts: tuple) -> str:
        raise NotImplementedError

    def _select(self, quoted: str, limit: int) -> str:
        return f'SELECT * FROM {quoted} LIMIT {limit}'

    def _counted(self, quoted: str, cap: int) -> str:
        return f'SELECT COUNT(*) FROM (SELECT 1 FROM {quoted} LIMIT {cap}) AS counted'

    def _batches(self, sql: str):
        """(column names, an iterator of lists of rows): the rows as they come, never the whole result at once. Closing the iterator ends the statement."""
        raise NotImplementedError

    def _within(self, seconds: int) -> None:
        """The database's own time limit for the statements that follow."""
        raise NotImplementedError

    def tables(self) -> list[dict]:
        self._within(LIST_SECONDS)
        try:
            found = self._listed()[:MAX_TABLES]
        finally:
            self._within(statement_seconds())
        return [{'name': t['name'], 'kind': tr('视图', 'View') if t['kind'] == 'VIEW' else tr('表', 'Table'), 'rows': t['rows'], 'approx': True, 'supported': self._supported(t['parts']),
                 'note': None if self._supported(t['parts']) else tr('模式名或表名里有点或引号，分不清是哪张表，不支持读取', 'The schema or table name has a dot or a quote, so it is unclear which table it is, and reading it is not supported')} for t in found]

    def _supported(self, parts: tuple) -> bool:
        return not any('.' in p or '"' in p or '`' in p for p in parts)

    def _found(self, table: str) -> str:
        """The table quoted for SQL: only a name the database itself listed is ever put into SQL. Looked up once per connection (count, then stream)."""
        known = getattr(self, '_known', None)
        if known is not None and known[0] == table:
            return known[1]
        found = next((t for t in self._listed() if t['name'] == table), None)
        if found is None or not self._supported(found['parts']):
            raise SourceError(tr(f'数据源里没有“{table}”这张表，或这个账号读不了它，或它的名字里有点或引号，不支持读取', f'The source has no table "{table}", or this account cannot read it, or its name has a dot or a quote, which is not supported'))
        self._known = (table, self._quoted(found['parts']))
        return self._known[1]

    def count(self, table: str, cap: int) -> int | None:
        return int(self._query(self._counted(self._found(table), int(cap) + 1))[1][0][0])

    def stream(self, table: str, limit: int):
        """As Connection.stream, from the cursor, with the byte cap (ONTOPOC_PULL_MAX_BYTES) counted as the batches arrive: past it SourceError, and the
        statement is closed."""
        columns, batches = self._batches(self._select(self._found(table), int(limit)))
        cap = pull_max_bytes()

        def weighed():
            weight = 0
            try:
                for batch in batches:
                    weight += sum(_weigh(r) for r in batch)
                    if weight > cap:
                        raise SourceError(tr(f'“{table}”超过约 {cap // 1024 // 1024} MB，一次读不完。在数据库里建一个只含需要的行和列的视图，再读那个视图', f'"{table}" is over about {cap // 1024 // 1024} MB and cannot be read in one go. Create a view with only the rows and columns you need in the database, and read that view'))
                    yield batch
            finally:
                batches.close()
        return columns, weighed()

    def read(self, table: str, limit: int) -> tuple[list[str], list[tuple]]:
        columns, batches = self.stream(table, limit)
        rows = []
        try:
            for batch in batches:
                rows.extend(batch)
        finally:
            batches.close()
        return columns, rows

    def close(self) -> None:
        self.raw.close()


def _dial(address: str, port: int) -> socket.socket:
    """A connected socket to the address that was checked, with the read time limit as a last stop behind the database's own."""
    sock = socket.create_connection((address, port), CONNECT_SECONDS)
    sock.settimeout(statement_seconds() + 5)
    return sock


MAX_CA = 64 * 1024   # a CA certificate, or a short chain of them, is a few KB


def check_ca(pem) -> None:
    """SourceError in words unless `pem` is one or more PEM certificates a TLS context can load."""
    if not isinstance(pem, str) or len(pem) > MAX_CA or '-----BEGIN CERTIFICATE-----' not in pem:
        raise SourceError(tr('CA 证书要贴 PEM 格式的文字（以 -----BEGIN CERTIFICATE----- 开头，至多 64 KB）', 'Paste the CA certificate as PEM text (starting with -----BEGIN CERTIFICATE-----, at most 64 KB)'))
    if 'PRIVATE KEY' in pem:
        raise SourceError(tr('这段文字里有私钥：只贴 CA 证书（BEGIN CERTIFICATE 那几段），私钥不要贴到这里', 'This text contains a private key. Paste only the CA certificate (the BEGIN CERTIFICATE parts), never a private key'))
    try:
        ssl.create_default_context(cadata=pem)
    except (ssl.SSLError, ValueError):
        raise SourceError(tr('这段 CA 证书读不出来：请贴完整的 PEM 证书，不要贴私钥', 'This CA certificate cannot be read. Paste the whole PEM certificate, not a private key')) from None


def _tls_context(ca_pem: str | None = None) -> ssl.SSLContext:
    """Certificate and host name are checked: against the system's CAs, or, for a source that carries its own CA, against that CA only."""
    return ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl.create_default_context()


class Postgres(_Sql):
    _SYSTEM = "('pg_catalog', 'information_schema')"

    @classmethod
    def open(cls, host: str, address: str, port: int, database: str, user: str, password: str, tls: str, ca_pem: str | None = None) -> 'Postgres':
        driver = _driver('pg8000.dbapi', 'pg8000', 'postgresql')
        sock = _dial(address, port)   # the checked address is dialled; the name is only what the certificate is checked against
        try:
            raw = driver.connect(host=host, port=port, database=database, user=user, password=password, sock=sock,
                                                                        ssl_context=_tls_context(ca_pem) if tls == 'required' else False, application_name='ontopoc')
        except BaseException:
            sock.close()
            raise
        raw.autocommit = True
        conn = cls(raw, password)
        conn._query('SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY')   # a write is refused by the server, whatever the account may do
        conn._within(statement_seconds())
        return conn

    def _within(self, seconds: int) -> None:
        self._query(f'SET statement_timeout = {seconds * 1000}')

    def _listed(self) -> list[dict]:
        rows = self._query(
            "SELECT t.table_schema, t.table_name, t.table_type, c.reltuples::bigint FROM information_schema.tables t "
            "LEFT JOIN pg_namespace n ON n.nspname = t.table_schema LEFT JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = t.table_name "
            f"WHERE t.table_type IN ('BASE TABLE', 'VIEW') AND t.table_schema NOT IN {self._SYSTEM} AND t.table_schema NOT LIKE 'pg\\_%' ORDER BY 1, 2")[1]
        return [{'name': f'{schema}.{name}', 'parts': (schema, name), 'kind': 'VIEW' if kind == 'VIEW' else 'TABLE',
                 'rows': None if kind == 'VIEW' or estimate is None or estimate < 0 else int(estimate)} for schema, name, kind, estimate in rows]   # -1: never analysed

    def _quoted(self, parts: tuple) -> str:
        return '.'.join('"' + p.replace('"', '""') + '"' for p in parts)

    def _batches(self, sql: str):
        cursor = self.raw.cursor()
        cursor.execute('BEGIN READ ONLY')
        cursor.execute(f'DECLARE ontopoc_pull NO SCROLL CURSOR FOR {sql}')   # the server hands over rows a batch at a time: a wide table is stopped by the byte cap, not by memory
        cursor.execute(f'FETCH {FETCH_ROWS} FROM ontopoc_pull')
        columns = [d[0] for d in cursor.description]
        first = list(cursor.fetchall())

        def batches():
            try:
                batch = first
                while batch:
                    yield batch
                    cursor.execute(f'FETCH {FETCH_ROWS} FROM ontopoc_pull')
                    batch = list(cursor.fetchall())
            finally:
                cursor.execute('ROLLBACK')
                cursor.close()
        return columns, batches()

    def writes(self) -> tuple[bool, str]:
        found = self._query(
            "SELECT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS super, "
            "EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN ('r', 'p') "
            f"AND n.nspname NOT IN {self._SYSTEM} AND n.nspname NOT LIKE 'pg\\_%' AND (has_table_privilege(c.oid, 'INSERT') OR has_table_privilege(c.oid, 'UPDATE') "
            "OR has_table_privilege(c.oid, 'DELETE') OR has_table_privilege(c.oid, 'TRUNCATE'))) AS tables, "
            f"EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname NOT IN {self._SYSTEM} AND n.nspname NOT LIKE 'pg\\_%' AND has_schema_privilege(n.oid, 'CREATE')) AS schemas")[1][0]
        super_user, on_tables, on_schemas = (bool(v) for v in found)
        reasons = [r for r, on in ((tr('是超级用户', 'it is a superuser'), super_user), (tr('能改某些表的数据', 'it can change data in some tables'), on_tables), (tr('能在某个模式里建表', 'it can create tables in a schema'), on_schemas)) if on]
        return bool(reasons), tr('、', ', ').join(reasons)


class MySql(_Sql):
    _WRITE = {'ALL PRIVILEGES', 'INSERT', 'UPDATE', 'DELETE', 'CREATE', 'DROP', 'ALTER', 'TRUNCATE', 'FILE', 'SUPER', 'GRANT OPTION'}

    @classmethod
    def open(cls, host: str, address: str, port: int, database: str, user: str, password: str, tls: str, ca_pem: str | None = None) -> 'MySql':
        driver = _driver('pymysql', 'PyMySQL', 'mysql')
        sock = _dial(address, port)
        try:
            raw = driver.connect(host=host, port=port, database=database, user=user, password=password, charset='utf8mb4', connect_timeout=CONNECT_SECONDS,
                                 read_timeout=statement_seconds() + 5, write_timeout=statement_seconds() + 5, autocommit=True, defer_connect=True,
                                 **({'ssl': _tls_context(ca_pem)} if tls == 'required' else {'ssl_disabled': True}))
            raw.connect(sock)
        except BaseException:
            sock.close()
            raise
        conn = cls(raw, password)
        conn._cursors = importlib.import_module('pymysql.cursors')
        conn._query('SET SESSION TRANSACTION READ ONLY')
        conn._within(statement_seconds())
        return conn

    def _within(self, seconds: int) -> None:
        try:
            self._query(f'SET SESSION max_execution_time = {seconds * 1000}')   # MySQL 5.7.8 and later: the server stops a SELECT that runs longer
        except Exception:
            self._query(f'SET SESSION max_statement_time = {seconds}')   # MariaDB, in seconds; when neither exists the socket read time limit is what stops it

    def _listed(self) -> list[dict]:
        rows = self._query("SELECT table_name, table_type, table_rows FROM information_schema.tables WHERE table_schema = DATABASE() "
                           "AND table_type IN ('BASE TABLE', 'VIEW') ORDER BY 1")[1]
        return [{'name': str(name), 'parts': (str(name),), 'kind': 'VIEW' if kind == 'VIEW' else 'TABLE', 'rows': None if kind == 'VIEW' or estimate is None else int(estimate)}
                for name, kind, estimate in rows]

    def _quoted(self, parts: tuple) -> str:
        return '`' + parts[0].replace('`', '``') + '`'

    def _batches(self, sql: str):
        cursor = self.raw.cursor(self._cursors.SSCursor)   # streams: rows are read off the wire as they are asked for
        cursor.execute(sql)
        columns = [d[0] for d in cursor.description]

        def batches():
            try:
                while True:
                    batch = list(cursor.fetchmany(FETCH_ROWS))
                    if not batch:
                        return
                    yield batch
            finally:
                # An unfinished streamed result would be read to its end before the cursor closes: closing the connection is what stops it. PyMySQL would still try to
                # drain what is left (when the cursor is collected) off the closed socket and print a traceback, so it is told there is nothing left to drain.
                if getattr(cursor, '_result', None) is not None:
                    cursor._result.unbuffered_active = False
                self.raw.close()
        return columns, batches()

    def writes(self) -> tuple[bool, str]:
        granted = set()
        for (line,) in self._query('SHOW GRANTS FOR CURRENT_USER()')[1]:
            found = re.match(r'GRANT (.+?) ON ', str(line))
            if found:
                granted |= {p.strip().upper() for p in found.group(1).split(',')}
            if 'WITH GRANT OPTION' in str(line):
                granted.add('GRANT OPTION')
        write = sorted(granted & self._WRITE)
        return bool(write), tr('、', ', ').join(write)


# --- SQL Server ----------------------------------------------------------------------------------------------------------------------------------------
# SQL Server has no read-only session a connection can ask for. What keeps it read-only here: every statement SqlServer sends is first checked to be one SELECT
# that writes nothing (one_select); the login asks for read-only intent (ApplicationIntent=ReadOnly); autocommit is off, so whatever ran sits in a transaction that
# is never committed and ends with the connection; a statement has a wall-clock limit. All of it is defence in depth: the boundary is the login's rights
# (db_datareader, or SELECT on the needed objects only), and the source test says when the account can write.

_SELECT_WORDS = frozenset((   # the reserved words one SELECT may use; any other reserved word refuses the statement
    'SELECT TOP PERCENT DISTINCT AS FROM WHERE AND OR NOT IN IS NULL LIKE ESCAPE BETWEEN EXISTS JOIN INNER LEFT RIGHT FULL OUTER CROSS ON GROUP BY HAVING ORDER '
    'ASC DESC CASE WHEN THEN ELSE END COALESCE NULLIF CONVERT TRY_CONVERT').split())
_RESERVED = frozenset((   # T-SQL's reserved keywords
    'ADD ALL ALTER AND ANY AS ASC AUTHORIZATION BACKUP BEGIN BETWEEN BREAK BROWSE BULK BY CASCADE CASE CHECK CHECKPOINT CLOSE CLUSTERED COALESCE COLLATE COLUMN '
    'COMMIT COMPUTE CONSTRAINT CONTAINS CONTAINSTABLE CONTINUE CONVERT CREATE CROSS CURRENT CURRENT_DATE CURRENT_TIME CURRENT_TIMESTAMP CURRENT_USER CURSOR '
    'DATABASE DBCC DEALLOCATE DECLARE DEFAULT DELETE DENY DESC DISK DISTINCT DISTRIBUTED DOUBLE DROP DUMP ELSE END ERRLVL ESCAPE EXCEPT EXEC EXECUTE EXISTS EXIT '
    'EXTERNAL FETCH FILE FILLFACTOR FOR FOREIGN FREETEXT FREETEXTTABLE FROM FULL FUNCTION GOTO GRANT GROUP HAVING HOLDLOCK IDENTITY IDENTITY_INSERT IDENTITYCOL IF '
    'IN INDEX INNER INSERT INTERSECT INTO IS JOIN KEY KILL LEFT LIKE LINENO LOAD MERGE NATIONAL NOCHECK NONCLUSTERED NOT NULL NULLIF OF OFF OFFSETS ON OPEN '
    'OPENDATASOURCE OPENQUERY OPENROWSET OPENXML OPTION OR ORDER OUTER OVER PERCENT PIVOT PLAN PRECISION PRIMARY PRINT PROC PROCEDURE PUBLIC RAISERROR READ '
    'READTEXT RECONFIGURE REFERENCES REPLICATION RESTORE RESTRICT RETURN REVERT REVOKE RIGHT ROLLBACK ROWCOUNT ROWGUIDCOL RULE SAVE SCHEMA SECURITYAUDIT SELECT '
    'SEMANTICKEYPHRASETABLE SEMANTICSIMILARITYDETAILSTABLE SEMANTICSIMILARITYTABLE SESSION_USER SET SETUSER SHUTDOWN SOME STATISTICS SYSTEM_USER TABLE '
    'TABLESAMPLE TEXTSIZE THEN TO TOP TRAN TRANSACTION TRIGGER TRUNCATE TRY_CONVERT TSEQUAL UNION UNIQUE UNPIVOT UPDATE UPDATETEXT USE USER VALUES VARYING VIEW '
    'WAITFOR WHEN WHERE WHILE WITH WITHIN WRITETEXT').split())
_VALUE_WORDS = frozenset('NULL ASC DESC END COALESCE NULLIF CONVERT TRY_CONVERT LEFT RIGHT'.split())   # reserved words after which a value is complete (a function word
# is followed by its "(", which a value may be)
_STAR_AFTER = frozenset({'SELECT', 'DISTINCT', 'PERCENT', '(', ',', '.', 'TOP)'})   # what a select-all * follows; after anything else * is a product
_TOKEN = re.compile(r"(?P<space>\s+)|(?P<name>\[(?:[^\]]|\]\])*\]|\"(?:[^\"]|\"\")*\")|(?P<text>N?'(?:[^']|'')*')|(?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
                    r"|(?P<word>[A-Za-z_]\w*)|(?P<mark>[(),.*=<>!+\-/%])")


def one_select(sql: str) -> str:
    """The statement, unchanged, when it is one SELECT that writes nothing; SourceError otherwise, and it is not sent. Defence in depth: the boundary is what the
    login may do. Read token by token outside [names], "names" and 'text': the first word is SELECT; a reserved word must be one a single SELECT uses (not INTO,
    WITH, UNION, FOR, SET, EXEC, OPENROWSET, WAITFOR …); another SELECT only inside brackets (a subquery); a name right after a complete value (a name, a number, text, NULL, ASC, DESC, END, a function word, a closing bracket, a select-all *) is refused, since
    T-SQL needs no semicolon between statements (SELECT 1 DISABLE TRIGGER …, SELECT 1 RECEIVE …) and an alias needs AS here. A semicolon, a comment, a @variable,
    a #temp table, an unclosed quote or bracket refuses it too."""
    refused = SourceError(tr('发给 SQL Server 的只能是一条只读的 SELECT：这条不是，没有发出去', 'Only one read-only SELECT may be sent to SQL Server; this statement is not one and was not sent'))
    at, words, after_value, after_open, last, opened = 0, 0, False, False, '', []   # opened: what each open bracket followed
    while at < len(sql):
        if sql.startswith(('--', '/*'), at):
            raise refused
        found = _TOKEN.match(sql, at)
        if found is None:
            raise refused
        at, kind, text = found.end(), found.lastgroup, found.group()
        if kind == 'space':
            continue
        if kind == 'word' and text.upper() in _RESERVED:
            word = text.upper()
            if word not in _SELECT_WORDS or (word == 'SELECT' and (words if not opened else not after_open)) or (words == 0 and word != 'SELECT'):
                raise refused
            after_value, last = word in _VALUE_WORDS, word
        elif kind == 'mark':
            if words == 0:
                raise refused
            if text == '(':
                opened.append(last)
                after_value, last = False, '('
            elif text == ')':
                if not opened:
                    raise refused
                after_value, last = True, 'TOP)' if opened.pop() == 'TOP' else ')'
            elif text == '*' and last in _STAR_AFTER:   # select-all: a complete value
                after_value, last = True, '*'
            else:
                after_value, last = False, text
        else:   # a name, a number, a text: a value. Two values in a row are two statements, or an alias without AS
            if words == 0 or after_value:
                raise refused
            after_value, last = True, 'value'
        after_open = kind == 'mark' and text == '('
        words += 1
    if words == 0 or opened:
        raise refused
    return sql


class _NoDial:
    """The socket module as pytds sees it: everything but dialling. connect() hands pytds the socket it dialled to the checked address; pytds dials by itself only
    when the server answers the login with a route to another server (read-only routing, a redirect), and that address was never checked, so the password is not
    sent there."""

    def __getattr__(self, name):
        return getattr(socket, name)

    @staticmethod
    def create_connection(*args, **kwargs):
        raise SourceError(tr('数据库要把连接转到另一台服务器（只读路由或重定向）。OntoPoc 不跟着转：那个地址没有核对过。请直接连那台服务器的地址',
                             'The database asked to move the connection to another server (read-only routing or a redirect). OntoPoc does not follow it, since that address was never checked. Connect to that server\'s address directly'))


def _tds_tls_context(ca_pem: str | None = None) -> ssl.SSLContext:
    """The context the other engines use (_tls_context: the certificate and the host name checked), held to TLS 1.2: TDS 7.4 carries the handshake inside its own
    packets, and SQL Server speaks TLS 1.3 only over TDS 8."""
    context = _tls_context(ca_pem)
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    return context


class _TdsTls:
    """The connection's socket once TLS is up: what pytds writes is encrypted on its way out, what arrives is decrypted on its way in (the standard library's
    ssl, over memory buffers)."""

    def __init__(self, transport, tls: ssl.SSLObject, incoming: ssl.MemoryBIO, outgoing: ssl.MemoryBIO):
        self.transport, self.tls, self.incoming, self.outgoing = transport, tls, incoming, outgoing

    def gettimeout(self):
        return self.transport.gettimeout()

    def settimeout(self, seconds) -> None:
        self.transport.settimeout(seconds)

    def sendall(self, data, flags: int = 0) -> None:
        self.tls.write(bytes(data))
        self.transport.sendall(self.outgoing.read())

    def recv(self, size: int, flags: int = 0) -> bytes:
        while True:
            try:
                data = self.tls.read(size)
            except ssl.SSLWantReadError:
                more = self.transport.recv(65536)
                if not more:
                    return b''
                self.incoming.write(more)
                continue
            except ssl.SSLZeroReturnError:
                return b''
            if self.outgoing.pending:   # what reading made TLS want to say back
                self.transport.sendall(self.outgoing.read())
            return data

    def recv_into(self, buffer, size: int = 0, flags: int = 0) -> int:
        data = self.recv(size or len(buffer))
        buffer[:len(data)] = data
        return len(data)

    def close(self) -> None:
        self.transport.close()

    def shutdown(self, how: int = 0) -> None:
        pass


_PRELOGIN = 18   # the TDS packet type the TLS handshake travels in


def _tds_channel(session) -> None:
    """pytds's TLS step (pytds.tls.establish_channel), done with the standard library instead of pyOpenSSL: the handshake goes back and forth inside PRELOGIN
    packets, then the connection's socket is swapped for one that encrypts. The context is the one SqlServer.open made (_tds_tls_context), handed to pytds as its CA.
    A source set to no encryption has no context: a server that wants the login encrypted all the same is told to turn it on."""
    login = session.conn._login
    context = login.tls_ctx
    if not isinstance(context, ssl.SSLContext):
        raise SourceError(_encryption_required())
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = context.wrap_bio(incoming, outgoing, server_hostname=login.server_name)
    writer, reader = session._writer, session._reader

    def send(data: bytes) -> None:
        writer.begin_packet(_PRELOGIN)
        writer.write(data)
        writer.flush()
    while True:
        try:
            tls.do_handshake()
            break
        except ssl.SSLWantReadError:
            pending = outgoing.read()
            if pending:
                send(pending)
            answer = reader.begin_response()
            if answer.type != _PRELOGIN:
                raise SourceError(tr(f'TLS 握手时数据库回的包不对（类型 {answer.type}）', f'The database answered the TLS handshake with the wrong packet (type {answer.type})'))
            while not reader.stream_finished():
                incoming.write(reader.recv(4096))
    if outgoing.pending:   # TLS 1.2 ends on the server's message; anything left goes out the same way
        send(outgoing.read())
    wrapped = _TdsTls(session.conn.sock, tls, incoming, outgoing)
    session.conn.sock = wrapped
    writer._transport = wrapped
    reader._transport = wrapped


def _tds_driver():
    """pytds, held to this module's rules (once per process; nothing else here uses it): it dials nothing by itself (_NoDial), and its TLS step is _tds_channel,
    so it needs no pyOpenSSL and takes the context SqlServer.open passes as its CA."""
    driver = _driver('pytds', 'python-tds', 'sqlserver')
    if not getattr(driver, '_ontopoc_guarded', False):
        driver.socket = _NoDial()
        driver.tls.OPENSSL_AVAILABLE = True
        driver.tls.create_context = lambda context: context
        driver.tls.establish_channel = _tds_channel
        driver._ontopoc_guarded = True
    return driver


class SqlServer(_Sql):
    @classmethod
    def open(cls, host: str, address: str, port: int, database: str, user: str, password: str, tls: str, ca_pem: str | None = None) -> 'SqlServer':
        driver = _tds_driver()
        context = _tds_tls_context(ca_pem) if tls == 'required' else None
        sock = _dial(address, port)   # the checked address is dialled; the name is only what the certificate is checked against
        try:
            raw = driver.connect(dsn=host, port=port, database=database, user=user, password=password, sock=sock, cafile=context, login_timeout=CONNECT_SECONDS,
                                 timeout=statement_seconds(), autocommit=False, readonly=True, appname='ontopoc', disable_connect_retry=True)
        except BaseException:
            sock.close()
            raise
        conn = cls(raw, password)
        conn._within(statement_seconds())
        return conn

    def _query(self, sql: str) -> tuple[list[str], list[tuple]]:
        return super()._query(one_select(sql))

    def _within(self, seconds: int) -> None:
        """SQL Server has no time limit a session can set on itself: the limit is the driver's. When it runs out pytds stops waiting and sends the server a
        cancel (attention) for the statement."""
        tds = getattr(self.raw, '_tds_socket', None)
        if tds is not None:
            tds.query_timeout = seconds
            tds.sock.settimeout(seconds)

    def _listed(self) -> list[dict]:
        rows = self._query(
            "SELECT s.name, o.name, CASE WHEN o.type = 'V' THEN 'VIEW' ELSE 'TABLE' END, "
            "(SELECT SUM(p.rows) FROM sys.partitions AS p WHERE p.object_id = o.object_id AND p.index_id IN (0, 1)) "
            "FROM sys.objects AS o JOIN sys.schemas AS s ON s.schema_id = o.schema_id WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0 ORDER BY 1, 2")[1]
        return [{'name': f'{schema}.{name}', 'parts': (str(schema), str(name)), 'kind': 'VIEW' if kind == 'VIEW' else 'TABLE',
                 'rows': None if kind == 'VIEW' or estimate is None else int(estimate)} for schema, name, kind, estimate in rows]

    def _supported(self, parts: tuple) -> bool:
        return super()._supported(parts) and not any('[' in p or ']' in p for p in parts)

    def _quoted(self, parts: tuple) -> str:
        return '.'.join('[' + p.replace(']', ']]') + ']' for p in parts)

    def _select(self, quoted: str, limit: int) -> str:
        return f'SELECT TOP ({limit}) * FROM {quoted}'

    def _counted(self, quoted: str, cap: int) -> str:
        return f'SELECT COUNT(*) FROM (SELECT TOP ({cap}) * FROM {quoted}) AS counted'   # one_select takes no constant after TOP (…): * it is

    def _wait(self, seconds: float) -> None:
        tds = getattr(self.raw, '_tds_socket', None)
        if tds is not None:
            tds.sock.settimeout(seconds)

    def _batches(self, sql: str):
        """The rows a row at a time, under a wall-clock limit for the whole statement (STATEMENT_SECONDS from when it is sent): the driver's limit is per receive, so
        a server that sends a row now and then would never trip it. Each receive may wait only for what is left; past the limit the statement is cancelled and the
        read refused, so the pull fails and writes no version."""
        sql = one_select(sql)
        deadline = monotonic() + statement_seconds()
        late = SourceError(tr(f'查询超过时限（{statement_seconds()} 秒），已经取消', f'The query ran past the time limit ({statement_seconds()} seconds) and was cancelled'))
        cursor = self.raw.cursor()

        def left() -> None:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise late
            self._wait(remaining)
        try:
            left()
            cursor.execute(sql)
        except (TimeoutError, socket.timeout):
            self.raw.close()
            raise late from None
        columns = [d[0] for d in cursor.description]

        def batches():
            try:
                while True:
                    batch = []
                    while len(batch) < FETCH_ROWS:
                        left()
                        row = cursor.fetchone()
                        if row is None:
                            break
                        batch.append(row)
                    if batch:
                        yield batch
                    if len(batch) < FETCH_ROWS:
                        return
            except (SourceError, TimeoutError, socket.timeout) as exc:
                with contextlib.suppress(Exception):   # the server is told to stop; a cancel that does not come back in a few seconds is not waited for
                    self._wait(CANCEL_SECONDS)
                    cursor.cancel()
                if isinstance(exc, SourceError):
                    raise
                raise late from None
            finally:
                self.raw.close()   # rows still unread are not drained: closing ends the statement, and the transaction with it, never committed
        return columns, batches()

    def writes(self) -> tuple[bool, str]:
        found = self._query(
            "SELECT IS_SRVROLEMEMBER('sysadmin'), "
            "CASE WHEN EXISTS (SELECT 1 FROM sys.tables AS t WHERE HAS_PERMS_BY_NAME(QUOTENAME(SCHEMA_NAME(t.schema_id)) + '.' + QUOTENAME(t.name), 'OBJECT', 'INSERT') = 1 "
            "OR HAS_PERMS_BY_NAME(QUOTENAME(SCHEMA_NAME(t.schema_id)) + '.' + QUOTENAME(t.name), 'OBJECT', 'UPDATE') = 1 "
            "OR HAS_PERMS_BY_NAME(QUOTENAME(SCHEMA_NAME(t.schema_id)) + '.' + QUOTENAME(t.name), 'OBJECT', 'DELETE') = 1) THEN 1 ELSE 0 END, "
            "CASE WHEN EXISTS (SELECT 1 FROM fn_my_permissions(NULL, 'DATABASE') AS m WHERE m.permission_name IN ('CONTROL', 'ALTER', 'CREATE TABLE', 'ALTER ANY SCHEMA', 'TAKE OWNERSHIP')) "
            "THEN 1 ELSE 0 END")[1][0]
        sysadmin, on_tables, on_structure = (bool(v) for v in found)
        reasons = [r for r, on in ((tr('是超级用户（sysadmin）', 'it is a superuser (sysadmin)'), sysadmin), (tr('能改某些表的数据', 'it can change data in some tables'), on_tables),
                                   (tr('能建表或改表结构', 'it can create tables or change their structure'), on_structure)) if on]
        return bool(reasons), tr('、', ', ').join(reasons)


OPENERS = {'postgresql': Postgres.open, 'mysql': MySql.open, 'sqlserver': SqlServer.open}   # a test replaces an entry with a function that returns its own Connection


def connect(kind: str, host: str, port: int, database: str, user: str, password: str, tls: str = 'required', ca_pem: str | None = None) -> Connection:
    """An open, read-only connection; SourceError (a safe sentence, and a public one) for anything that stops it."""
    if kind not in OPENERS:
        raise SourceError(tr(f'不认识的数据库类型“{kind}”，只有 PostgreSQL、MySQL 和 SQL Server', f'Unknown database type "{kind}"; only PostgreSQL, MySQL and SQL Server are supported'))
    if tls not in TLS_MODES:
        raise SourceError(tr('加密只能选“必须”或“不用”', 'Encryption can only be "Required" or "Off"'))
    address = resolve(host, port)
    try:
        return OPENERS[kind](host, address, port, database, user, password, tls, ca_pem=ca_pem)
    except SourceError:
        raise
    except Exception as exc:   # nothing of the driver's own exception travels on: its arguments can carry the password
        raise SourceError(describe(exc, password), generic_failure()) from None
