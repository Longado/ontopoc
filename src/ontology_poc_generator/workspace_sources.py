"""Live data sources: a PostgreSQL, MySQL or SQL Server connection, or a REST API endpoint (source_rest), an admin sets up, the tables a builder reads from it as datasets,
and the log of every pull. A REST source has one table, `records`: every page of its endpoint, read whole before anything is written.

A pulled table goes through the same door as an uploaded file (plan_upload, apply_upload, recheck_after_write in workspace_store and object_types): the rows
become a new dataset version, typed from their text, and whatever was confirmed on the version before is checked against it, so a pull that moves the data
sends the confirmed definitions that read it to needs_look with the cause 数据变了. The version says where it came from: origin `source:<name>/<table>` and the
time it was pulled.

Who sees what. The password is sealed (source_vault) and appears nowhere else. The connection details (host, port, database, account, what the driver said when it
failed) are an admin's. Everything a person reads of a pull, a table or a schedule is filtered by what they may see of the dataset or pipeline it concerns
(dataset_hidden, pipeline_visible): what is kept from them is not named, not counted, and its keys and changes are not quoted.
"""
from __future__ import annotations

from ontology_poc_generator.lang import TrMap, tr
from ontology_poc_generator import company_sources
from ontology_poc_generator.name_text import refusal, refused_column, refused_in_name, stored_form, twin
import contextlib
import ipaddress
import json
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path

from ontology_poc_generator.object_actions import overwritten_by_upload
from ontology_poc_generator.object_types import recheck_after_write
from ontology_poc_generator.source_connect import (
    DEFAULT_PORTS, generic_failure, KINDS, TLS_MODES, SourceError, check_ca, connect, describe, screen_host)
from ontology_poc_generator import heavy_work, import_limits, import_staging, log_chain, rights, source_connect, source_rest
from ontology_poc_generator.source_vault import seal, unseal
from ontology_poc_generator.type_access import dataset_hidden
from ontology_poc_generator.workspace_store import (
    UPLOAD_MODES, apply_upload, current_dataset, dataset_records, log_write, now_text, plan_upload)

NAME_LIMIT = 60
TEXT_LIMIT = 253
LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1', '[::1]'}
SOURCE_KINDS = {**KINDS, 'rest': 'REST API'}
STATUS_WORDS = TrMap({'untested': ('未测试', 'Not tested'), 'ok': ('正常', 'OK'), 'failed': ('失败', 'Failed')})
ORIGIN_PREFIX = 'source:'
RUN_LIST_LIMIT = 50
TABLE_CACHE_SECONDS = 600   # a builder's look at the table list is the database's answer of up to ten minutes ago; an admin's test is always fresh
def hidden_error() -> str:
    return tr('这个数据集你看不到，细节只给能看它的人', 'You cannot see this dataset; the details go only to people who can')
def internal_error() -> str:
    return tr('读取时出了内部错误，详情见服务日志', 'An internal error happened while reading; see the service log for details')

_active: set[tuple] = set()   # what is being pulled or run right now, by (kind, target, item): a second one for the same thing does not start
_active_lock = threading.Lock()
_table_cache: dict[str, tuple[float, list]] = {}   # source name -> (when, the database's table list)


@contextlib.contextmanager
def claimed(key: tuple):
    """Yields whether this caller got the key; the key is free again when the block ends."""
    with _active_lock:
        got = key not in _active
        if got:
            _active.add(key)
    try:
        yield got
    finally:
        if got:
            with _active_lock:
                _active.discard(key)


class NotFound(ValueError):
    """Nothing of that name for this person: the same words whether it does not exist or is kept from them, so asking is no way to find out which."""


def is_admin(user: dict | None) -> bool:
    return user is None or user['role'] == 'admin'


def origin_of(source: str, table: str) -> str:
    return f'{ORIGIN_PREFIX}{source}/{table}'


def _directory(conn) -> Path | None:
    """Where the workspace file lives (the key of the sealed passwords is beside it); None for a workspace in memory."""
    path = conn.execute('PRAGMA database_list').fetchone()[2]
    return Path(path).parent if path else None


def _row(conn, name) -> dict:
    cursor = conn.execute('SELECT * FROM data_source WHERE name = ?', (str(name or ''),))
    found = cursor.fetchone()
    if found is None:
        raise KeyError(name)
    return dict(zip([c[0] for c in cursor.description], found))


def _bound(conn, source_id: int) -> list[dict]:
    cursor = conn.execute('SELECT table_name, dataset, mode, key_json FROM source_table WHERE source_id = ? ORDER BY table_name', (source_id,))
    return [{'table': t, 'dataset': d, 'mode': m, 'key_columns': json.loads(k) if k else None} for t, d, m, k in cursor]


def bound_for(conn, source_id: int, user: dict | None) -> list[dict]:
    """The tables of a source read as datasets, leaving out the ones whose dataset is kept from this person."""
    return [b for b in _bound(conn, source_id) if not dataset_hidden(conn, b['dataset'], user)]


def _binding(conn, source_id: int, table: str) -> dict | None:
    found = conn.execute('SELECT dataset, mode, key_json FROM source_table WHERE source_id = ? AND table_name = ?', (source_id, table)).fetchone()
    return None if found is None else {'dataset': found[0], 'mode': found[1], 'key_columns': json.loads(found[2]) if found[2] else None}


def _bound_elsewhere(conn, source_id: int, table: str, dataset: str) -> bool:
    """Whether this dataset is already the reading of another table (or another source): two sources cannot feed one dataset, their versions would mix."""
    return conn.execute('SELECT 1 FROM source_table WHERE dataset = ? AND NOT (source_id = ? AND table_name = ?)', (dataset, source_id, table)).fetchone() is not None


def public_source(conn, row: dict, user: dict | None) -> dict:
    """A source as a page reads it. Whoever may use it sees its name, kind, whether it works (a status word and, when it failed, a general reason), whether the
    connection is encrypted and the tables they may see read as datasets. The connection details, what the driver said and which privileges the account has are an
    admin's. Never the password, not even sealed: `has_password` says one is kept."""
    admin = is_admin(user)
    failed = row['status'] == 'failed'
    rest = row['kind'] == 'rest'
    out = {'name': row['name'], 'kind': row['kind'], 'kind_label': SOURCE_KINDS[row['kind']], 'status': row['status'], 'status_label': STATUS_WORDS[row['status']],
           'status_at': row['status_at'], 'status_note': row['status_note'] if admin else (generic_failure() if failed else None),
           'can_write': None if row['can_write'] is None else bool(row['can_write']), 'tls': row['tls'] or 'required', 'tables': bound_for(conn, row['id'], user)}
    if admin and rest:   # the settings, and whether a token or key is kept: never the token
        config = json.loads(row['rest_json'])
        out |= {'url': config['url'], 'host': row['host'], 'port': row['port'], 'auth': config['auth'], 'header_name': config.get('header_name'), 'query_param': config.get('query_param'),
                'has_secret': config['auth'] != 'none', 'records_path': config['records_path'], 'paging': config['paging'], 'on_cap': config['on_cap'],
                **{field: config.get(field, default) for field, (default, _, _) in source_rest.LIMITS.items()}, 'created_by': row['created_by'], 'created_at': row['created_at']}
    elif admin:
        out |= {'write_note': row['write_note'], 'host': row['host'], 'port': row['port'], 'database': row['database'], 'username': row['username'], 'has_password': True,
                'local': row['host'].strip('[]').lower() in LOCAL_HOSTS, 'created_by': row['created_by'], 'created_at': row['created_at'],
                'custom_ca': bool(row.get('ca_pem'))}   # whether the source carries its own CA, never the certificate
    return out


def list_sources(conn, user: dict | None) -> list[dict]:
    cursor = conn.execute('SELECT * FROM data_source ORDER BY name')
    columns = [c[0] for c in cursor.description]
    return [public_source(conn, dict(zip(columns, r)), user) for r in cursor.fetchall()]


def source_detail(conn, name: str, user: dict | None) -> dict | None:
    try:
        row = _row(conn, name)
    except KeyError:
        return None
    return {**public_source(conn, row, user), 'runs': refresh_runs(conn, 'source', row['name'], user=user), 'schedules': _schedules_of(conn, row['name'], user)}


def _schedules_of(conn, name: str, user: dict | None) -> list[dict]:
    from ontology_poc_generator.workspace_schedules import list_schedules   # workspace_schedules reads this module
    return [s for s in list_schedules(conn, user) if s['kind'] == 'source' and s['target'] == name]


# --- setting a source up ---------------------------------------------------------------------------------------------------------------------------

def _text(payload: dict, field: str, label: str, limit: int = TEXT_LIMIT, required: bool = True) -> str | None:
    value = payload.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(tr(f'要填{label}', f'{label} is required'))
        return None
    if not isinstance(value, str):
        raise ValueError(tr(f'{label}要写成文字', f'{label} must be text'))
    if len(value.strip()) > limit:
        raise ValueError(tr(f'{label}不能超过 {limit} 个字符', f'{label} must be at most {limit} characters'))
    return value.strip()


def _ipv6(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.strip('[]')).version == 6
    except ValueError:
        return False


def _connection_fields(payload: dict, kind: str) -> dict:
    host = _text(payload, 'host', tr('主机', 'The host'))
    if re.search(r'[\s/@?#]', host) or '://' in host:
        raise ValueError(tr('主机只写地址，例如 db.example.com 或 10.0.0.5，不要带协议、路径或账号', 'Write only the address as the host, for example db.example.com or 10.0.0.5, without protocol, path or account'))
    if ':' in host and not _ipv6(host):
        raise ValueError(tr('主机里不要写端口，端口有单独的一格（例如主机写 db.example.com，端口写 3306）', 'Do not put the port in the host; the port has its own box (for example host db.example.com, port 3306)'))
    port = payload.get('port', DEFAULT_PORTS[kind])
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(tr('端口要写成 1 到 65535 的整数', 'The port must be a whole number from 1 to 65535'))
    try:
        screen_host(host, port)
    except SourceError as exc:
        raise ValueError(str(exc)) from None
    return {'host': host, 'port': port, 'database': _text(payload, 'database', tr('数据库名', 'The database name')), 'username': _text(payload, 'username', tr('账号', 'The username'))}


def _tls(payload: dict, host: str, current: str | None = None) -> str:
    """The encryption setting: what the request says, else what the source had, else "required" unless the database is on this machine."""
    tls = payload.get('tls', current if current is not None else ('none' if host.strip('[]').lower() in LOCAL_HOSTS else 'required'))
    if tls not in TLS_MODES:
        raise ValueError(tr('加密只能选“必须”（核对证书，默认）或“不用”（密码和数据会明文过网络）', 'Encryption can only be "Required" (checks the certificate; the default) or "Off" (the password and data cross the network in clear text)'))
    return tls


def _ca(payload: dict, tls: str, current: str | None = None) -> str | None:
    """The source's own CA certificate: what the request says ('' takes it away), else what the source had. Only with encryption on: turning it off drops
    the saved CA, and a CA sent together with "none" is refused."""
    if tls != 'required' and not payload.get('ca_pem'):
        return None
    ca = payload.get('ca_pem', current)
    if ca in (None, ''):
        return None
    try:
        check_ca(ca)
    except SourceError as exc:
        raise ValueError(str(exc)) from None
    if tls != 'required':
        raise ValueError(tr('不加密时用不上 CA 证书：要按这张证书核对数据库，加密选“必须”', 'A CA certificate is not used without encryption: to check the database against it, set encryption to "Required"'))
    return ca


def _name_taken(conn, name: str) -> bool:
    return twin(name, [r[0] for r in conn.execute('SELECT name FROM data_source')]) is not None   # in any spelling that reads the same (name_text.twin)


def create_source(conn, payload: dict, who: str | None) -> dict:
    """{name, kind, host, port?, database, username, password, tls?}: save a source, status 未测试. The password is sealed on the way in."""
    name = _text(payload, 'name', tr('数据源的名字', 'The source name'), NAME_LIMIT)
    if (code := refused_in_name(name)):
        raise ValueError(refusal(tr('数据源的名字', 'The source name'), code))
    name = stored_form(name)
    if re.search(r'[/@\\]', name):
        raise ValueError(tr('数据源的名字里不能有 / @ \\（它会写进数据集的来源里）', 'A source name cannot contain / @ \\ (it is written into the source of a dataset)'))
    kind = payload.get('kind')
    if kind == 'rest':
        return _create_rest(conn, name, payload, who)
    if kind not in KINDS:
        raise ValueError(tr('数据库类型只能选 PostgreSQL、MySQL 或 SQL Server', 'The database type can only be PostgreSQL, MySQL or SQL Server'))
    source_connect.refuse_without_driver(kind)   # a type this server cannot reach is not saved: the same check the readiness answer makes (readiness.py)
    fields = _connection_fields(payload, kind)
    tls = _tls(payload, fields['host'])
    ca = _ca(payload, tls)
    password = payload.get('password')
    if not isinstance(password, str) or not password:
        raise ValueError(tr('要填密码', 'The password is required'))
    if _name_taken(conn, name):
        raise ValueError(tr(f'已经有叫“{name}”的数据源', f'There is already a source named "{name}"'))
    stamp, signer = now_text(), str(who or '').strip() or tr('未署名', 'unsigned')
    sealed = seal(_directory(conn), password)   # (it may make the key file beside the workspace) before the write lock is taken
    with log_chain.atomic(conn):   # the source with its sealed password and its line: both or neither
        try:
            conn.execute('INSERT INTO data_source(name, kind, host, port, database, username, secret, tls, ca_pem, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (name, kind, fields['host'], fields['port'], fields['database'], fields['username'], sealed, tls, ca, signer, stamp, stamp))
        except sqlite3.IntegrityError:   # another request made the same name between the check and the write
            raise ValueError(tr(f'已经有叫“{name}”的数据源', f'There is already a source named "{name}"')) from None
        log_write(conn, signer, f'source:{name}', 'created', {'kind': kind, 'host': fields['host'], 'port': fields['port'], 'database': fields['database'], 'tls': tls, 'custom_ca': bool(ca)})
    return public_source(conn, _row(conn, name), None)


def _rest_fields(payload: dict, current: dict | None = None) -> tuple[dict, tuple]:
    """(the REST settings checked, (scheme, host, port) of the URL). ValueError in words: a URL off the allow list is refused here, before it is saved."""
    try:
        config = source_rest.clean_config(payload, current)
        source_rest.screen_url(config['url'])
        return config, source_rest.origin(config['url'])
    except SourceError as exc:
        raise ValueError(str(exc)) from None


def _create_rest(conn, name: str, payload: dict, who: str | None) -> dict:
    """{name, kind: rest, url, auth, header_name?, secret?, records_path, paging, max_pages, on_cap, timeout_seconds, deadline_seconds, max_bytes}: save a REST source,
    status 未测试. The token or key is sealed on the way in, like a database password."""
    config, (scheme, host, port) = _rest_fields(payload)
    secret = payload.get('secret') if config['auth'] != 'none' else ''
    if config['auth'] != 'none':
        source_rest.check_secret(secret)
    if _name_taken(conn, name):
        raise ValueError(tr(f'已经有叫“{name}”的数据源', f'There is already a source named "{name}"'))
    stamp, signer = now_text(), str(who or '').strip() or tr('未署名', 'unsigned')
    sealed = seal(_directory(conn), secret)   # before the write lock is taken
    with log_chain.atomic(conn):   # the source with its sealed token and its line: both or neither
        try:
            conn.execute('INSERT INTO data_source(name, kind, host, port, database, username, secret, tls, ca_pem, created_by, created_at, updated_at, rest_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (name, 'rest', host, port, '', '', sealed, 'required' if scheme == 'https' else 'none', None, signer, stamp, stamp,
                          json.dumps(config, ensure_ascii=False)))
        except sqlite3.IntegrityError:
            raise ValueError(tr(f'已经有叫“{name}”的数据源', f'There is already a source named "{name}"')) from None
        log_write(conn, signer, f'source:{name}', 'created', {'kind': 'rest', 'url': config['url'], 'auth': config['auth'], 'paging': config['paging']['mode']})
    return public_source(conn, _row(conn, name), None)


def _update_rest(conn, row: dict, payload: dict, who: str | None) -> dict:
    """Change a REST source's settings; what is left out stays. A new token replaces the saved one; the saved one is kept only while the URL's scheme, host and port,
    the way it is sent and the header name are what they were: a saved token is not sent to a new place without being typed again."""
    current = json.loads(row['rest_json'])
    config, (scheme, host, port) = _rest_fields(payload, current)
    secret = payload.get('secret')
    if secret not in (None, ''):
        source_rest.check_secret(secret)
    moved = source_rest.origin(current['url']) != (scheme, host, port) or (config['auth'], config.get('header_name'), config.get('query_param')) != (current['auth'], current.get('header_name'), current.get('query_param'))
    if config['auth'] == 'none':
        sealed = seal(_directory(conn), '')
    elif secret:
        sealed = seal(_directory(conn), secret)
    elif moved or current['auth'] == 'none':
        raise ValueError(tr('改了地址的主机、端口或协议，或改了认证方式，要重新填令牌：保存的令牌不会自己送到新的地方去',
                            'You changed the host, port or scheme of the address, or the way it authenticates, so enter the token again: the saved token is not sent to a new place on its own'))
    else:
        sealed = row['secret']
    signer = str(who or '').strip() or tr('未署名', 'unsigned')
    with log_chain.atomic(conn):   # the change and its line: both or neither
        conn.execute("UPDATE data_source SET host = ?, port = ?, secret = ?, tls = ?, rest_json = ?, status = 'untested', status_at = NULL, status_note = NULL, updated_at = ? WHERE id = ?",
                     (host, port, sealed, 'required' if scheme == 'https' else 'none', json.dumps(config, ensure_ascii=False), now_text(), row['id']))
        log_write(conn, signer, f'source:{row["name"]}', 'updated', {'url': config['url'], 'auth': config['auth'], 'paging': config['paging']['mode'], 'secret_changed': bool(secret)})
    return public_source(conn, _row(conn, row['name']), None)


def update_source(conn, payload: dict, who: str | None) -> dict:
    """{name, host, port, database, username, password?, tls?}: change the connection. The name stays (datasets say where they came from by it). A blank password
    keeps the one saved, but only while the host, port, database and account are what they were: the saved password is not sent to a new place without its owner
    typing it again. The status goes back to 未测试."""
    try:
        row = _row(conn, payload.get('name'))
    except KeyError:
        raise ValueError(tr('没有这个数据源', 'There is no such source')) from None
    if row['kind'] == 'rest':
        return _update_rest(conn, row, payload, who)
    fields = _connection_fields({**{k: row[k] for k in ('host', 'port', 'database', 'username')}, **{k: v for k, v in payload.items() if k in ('host', 'port', 'database', 'username')}}, row['kind'])
    password = payload.get('password')
    if password is not None and not isinstance(password, str):
        raise ValueError(tr('密码要写成文字', 'The password must be text'))
    moved = [label for key, label in (('host', tr('主机', 'the host')), ('port', tr('端口', 'the port')), ('database', tr('数据库名', 'the database name')), ('username', tr('账号', 'the username'))) if fields[key] != row[key]]
    if moved and not password:
        raise ValueError(tr(f'改了{tr("、", ", ").join(moved)}，要重新填密码：保存的密码不会自己送到新的地方去', f'You changed {", ".join(moved)}, so enter the password again: the saved password is not sent to a new place on its own'))
    tls = _tls(payload, fields['host'], row['tls'] or 'required')
    ca = _ca(payload, tls, row.get('ca_pem'))
    secret = seal(_directory(conn), password) if password else row['secret']
    signer = str(who or '').strip() or tr('未署名', 'unsigned')
    with log_chain.atomic(conn):   # the change and its line: both or neither
        conn.execute("UPDATE data_source SET host = ?, port = ?, database = ?, username = ?, secret = ?, tls = ?, ca_pem = ?, status = 'untested', status_at = NULL, status_note = NULL, "
                     'can_write = NULL, write_note = NULL, updated_at = ? WHERE id = ?', (fields['host'], fields['port'], fields['database'], fields['username'], secret, tls, ca, now_text(), row['id']))
        log_write(conn, signer, f'source:{row["name"]}', 'updated', {'host': fields['host'], 'port': fields['port'], 'database': fields['database'], 'tls': tls, 'custom_ca': bool(ca), 'password_changed': bool(password)})
    _table_cache.pop(row['name'], None)   # after the commit: a cache is not part of the write
    return public_source(conn, _row(conn, row['name']), None)


def delete_source(conn, name: str, who: str | None) -> dict:
    """Refused (ValueError naming the datasets) while any dataset comes from it; its schedules go with it. The check and the delete are one transaction: a pull that
    finishes in between cannot leave a dataset pointing at a source that is gone. Returns {'name', 'schedules'}."""
    row = _row(conn, name)   # KeyError: no such source
    signer = str(who or '').strip() or tr('未署名', 'unsigned')
    with log_chain.atomic(conn):   # the check, the delete and its line: all or none
        bound = [d for (d,) in conn.execute('SELECT dataset FROM source_table WHERE source_id = ? ORDER BY dataset', (row['id'],))]
        if bound:
            raise ValueError(tr(f'有 {len(bound)} 个数据集来自“{row["name"]}”：' + tr('、', ', ').join(f'「{d}」' for d in bound) + '。先删掉它们，再删数据源', f'{len(bound)} datasets come from "{row["name"]}": ' + ', '.join(f'"{d}"' for d in bound) + '. Delete them first, then delete the source'))
        gone = conn.execute("DELETE FROM schedule WHERE kind = 'source' AND target = ?", (row['name'],)).rowcount
        conn.execute('DELETE FROM data_source WHERE id = ?', (row['id'],))
        log_write(conn, signer, f'source:{row["name"]}', 'deleted', {'schedules': gone})
    _table_cache.pop(row['name'], None)   # after the commit
    return {'name': row['name'], 'schedules': gone}


# --- talking to the database -----------------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _open(conn, row: dict):
    """An open connection to the source, with every failure turned into a SourceError whose text holds no password (and whose `public` text holds nothing of the database)."""
    password = unseal(_directory(conn), row['secret'])
    if row['kind'] == 'rest':   # nothing is dialled until a page is asked for; every failure is a RestError with no server text
        try:
            yield source_rest.RestSource(json.loads(row['rest_json']), password)
        except (SourceError, import_staging.NoRoom, import_staging.TooWide):   # ours, in words for everyone
            raise
        except Exception as exc:   # not ours: its text is not kept (it could hold what the server sent), only what kind it was, in the service's log
            print(f'REST source “{row["name"]}” stopped with {type(exc).__name__}', file=sys.stderr, flush=True)
            raise SourceError(internal_error()) from None
        return
    live = connect(row['kind'], row['host'], row['port'], row['database'], row['username'], password, row['tls'] or 'required', row.get('ca_pem'))
    try:
        yield live
    except (SourceError, import_staging.NoRoom, import_staging.TooWide):   # ours, in words for everyone: the disk, a table too wide to store
        raise
    except Exception as exc:
        raise SourceError(describe(exc, password), generic_failure()) from None
    finally:
        with contextlib.suppress(Exception):   # a close that fails has nothing to say the person needs
            live.close()


def _annotated(conn, row: dict, tables: list[dict], user: dict | None) -> list[dict]:
    """The table list with the dataset each is already read as; a table read as a dataset this person may not see says only that (hidden)."""
    bound = {b['table']: b['dataset'] for b in _bound(conn, row['id'])}
    out = []
    for t in tables:
        dataset = bound.get(t['name'])
        hidden = dataset is not None and dataset_hidden(conn, dataset, user)
        out.append({**t, 'dataset': None if hidden else dataset, 'hidden': hidden})
    return out


def test_source(conn, name: str, who: str | None) -> dict:
    """Connect, list the tables (the database's own row estimates) and check whether the account can write. The result is kept on the source (正常 or 失败 and when).
    Returns {status, status_label, note, tables, can_write, write_note}; a failure comes back as status 失败 with its reason, not as an error. An admin's call."""
    row = _row(conn, name)
    if row['kind'] == 'rest':
        return _test_rest(conn, row, who)
    result = {'status': 'failed', 'tables': [], 'can_write': None, 'write_note': None}
    try:
        with _open(conn, row) as live:
            tables = live.tables()
            writes, why = live.writes()
        _table_cache[row['name']] = (time.monotonic(), tables)
        result = {'status': 'ok', 'tables': tables, 'can_write': writes, 'write_note': why or None}
        note = None if not writes else tr(f'这个账号不是只读的：{why}。建议换一个只有 SELECT 权限的账号', f'This account is not read-only: {why}. Use an account that has only SELECT rights')
    except (SourceError, ValueError) as exc:
        note = str(exc)
        _table_cache.pop(row['name'], None)   # what a failed look found is that the last list can no longer be trusted
    with log_chain.atomic(conn):   # what the test found and its line (the connection to the database is closed by now): both or neither
        conn.execute('UPDATE data_source SET status = ?, status_at = ?, status_note = ?, can_write = ?, write_note = ? WHERE id = ?',
                     (result['status'], now_text(), note, None if result['can_write'] is None else int(result['can_write']), result['write_note'], row['id']))
        log_write(conn, str(who or '').strip() or tr('未署名', 'unsigned'), f'source:{row["name"]}', 'tested', {'status': result['status']})
    return {**result, 'status_label': STATUS_WORDS[result['status']], 'note': note, 'tables': _annotated(conn, row, result['tables'], None)}


def _test_rest(conn, row: dict, who: str | None) -> dict:
    """The test fetch of a REST source: page 1 only, read and flattened. Returns what test_source returns, with the first page's columns, how many records it held
    and which fields are arrays (kept as JSON text)."""
    result = {'status': 'failed', 'tables': [], 'can_write': None, 'write_note': None, 'columns': [], 'records': None, 'arrays': {}}
    try:
        with _open(conn, row) as live:
            first = live.first_page()
            result = {**result, 'status': 'ok', 'tables': live.tables(), **first}
        note = None
    except (SourceError, ValueError) as exc:
        note = str(exc)
    with log_chain.atomic(conn):   # what the test found and its line (the fetch is over): both or neither
        conn.execute('UPDATE data_source SET status = ?, status_at = ?, status_note = ? WHERE id = ?', (result['status'], now_text(), note, row['id']))
        log_write(conn, str(who or '').strip() or tr('未署名', 'unsigned'), f'source:{row["name"]}', 'tested', {'status': result['status']})
    return {**result, 'status_label': STATUS_WORDS[result['status']], 'note': note, 'tables': _annotated(conn, row, result['tables'], None)}


def source_tables(conn, name: str, user: dict | None) -> list[dict]:
    """The tables a builder can pick from a source: the database's own row estimates, as they were up to TABLE_CACHE_SECONDS ago (one look at the database serves every
    click), each with the dataset it is already read as. While one look is under way another asks to wait, or gets the last answer. SourceError otherwise."""
    row = _row(conn, name)
    if row['kind'] == 'rest':   # one table, whatever the endpoint answers: nothing to ask it
        return _annotated(conn, row, source_rest.RestSource(json.loads(row['rest_json']), None).tables(), user)
    cached = _table_cache.get(row['name'])
    if cached is None or time.monotonic() - cached[0] >= TABLE_CACHE_SECONDS:
        with claimed(('source', row['name'], '')) as got:
            if got:
                with _open(conn, row) as live:
                    cached = (time.monotonic(), live.tables())
                _table_cache[row['name']] = cached
            elif cached is None:
                raise SourceError(tr('另一个请求正在读这个数据源的表列表，稍等几秒再试', 'Another request is reading the table list of this source. Wait a few seconds and try again'))
    return _annotated(conn, row, cached[1], user)


# --- pulling ---------------------------------------------------------------------------------------------------------------------------------------

def _run_view(row: dict) -> dict:
    """A run as the log holds it: every field, the error for an admin and the one for everyone else, the changes, the definitions it sent back."""
    detail = json.loads(row['detail_json']) if row['detail_json'] else None
    return {'id': row['id'], 'kind': row['kind'], 'target': row['target'], 'item': row['item'], 'schedule_id': row['schedule_id'], 'reason': row['reason'], 'who': row['who'],
            'status': row['status'], 'started_at': row['started_at'], 'finished_at': row['finished_at'], 'rows': row['rows'], 'dataset': row['dataset'], 'version': row['version'],
            'changed': None if row['changed'] is None else bool(row['changed']), 'error': row['error'], 'error_public': row['error_public'] or row['error'], 'detail': detail}


def visible_run(conn, run: dict, user: dict | None) -> dict | None:
    """What this person may read of a run. Everything for an admin. For anyone else: nothing at all of a pipeline's run when the pipeline is kept from them; of a run
    that wrote a dataset kept from them only that it happened (no dataset, rows, version, changes, keys, error); of the rest the changes with their keys, the number of
    definitions it sent back (not which) and the general reason it failed, not the database's words."""
    if is_admin(user):
        return {k: v for k, v in run.items() if k != 'error_public'}
    if run['kind'] == 'pipeline':
        from ontology_poc_generator.object_types import element_row
        from ontology_poc_generator.workspace_pipelines import pipeline_visible
        pipeline = element_row(conn, f'pipeline:{run["target"]}')
        if pipeline is None or not pipeline_visible(conn, pipeline, user):
            return None
    detail = run['detail'] or {}
    if run['kind'] == 'source':
        names = [run['dataset']] if run['dataset'] else []
        if run['item']:
            # A running or interrupted pull may have only the physical table name. Check its current binding too.
            binding = conn.execute('SELECT t.dataset FROM source_table t JOIN data_source s ON s.id = t.source_id '
                                   'WHERE s.name = ? AND t.table_name = ?', (run['target'], run['item'])).fetchone()
            if binding:
                names.append(binding[0])
            elif not names and run['schedule_id'] is not None:
                names.append(None)   # a scheduled pull uses an existing binding that can no longer be verified
    else:
        names = [w['dataset'] for w in detail.get('outputs') or []] or [n for n in (run['dataset'] or '').split('、') if n] or list(detail.get('stored_refusal') or [])
    out = {k: v for k, v in run.items() if k != 'error_public'}
    if any(n is None or dataset_hidden(conn, n, user) for n in set(names)):
        return {**out, 'item': '', 'dataset': None, 'rows': None, 'version': None, 'changed': None, 'detail': None, 'hidden': True, 'error': hidden_error() if run['error'] else None}
    shown = {k: v for k, v in detail.items() if k not in ('flagged', 'recheck_error')}
    if detail.get('recheck_error'):
        shown['recheck_error'] = tr('有一步检查出了错，请让管理员看详情', 'One of the checks failed. Ask an admin to look at the details')
    return {**out, 'error': run['error_public'], 'detail': shown or None, 'hidden': False}


def refresh_runs(conn, kind: str | None = None, target: str | None = None, schedule_id: int | None = None, limit: int = RUN_LIST_LIMIT, user: dict | None = None) -> list[dict]:
    """The log, newest first, as this person may read it (visible_run); `user` None is the local admin."""
    where = [c for c, v in (('kind = ?', kind), ('target = ?', target), ('schedule_id = ?', schedule_id)) if v is not None]
    args = [v for v in (kind, target, schedule_id) if v is not None]
    cursor = conn.execute(f'SELECT * FROM refresh_run {"WHERE " + " AND ".join(where) if where else ""} ORDER BY id DESC LIMIT ?', (*args, limit))
    return list(_visible_runs(conn, cursor, user))


def _visible_runs(conn, cursor, user):
    columns = [c[0] for c in cursor.description]
    for row in cursor:
        shown = visible_run(conn, _run_view(dict(zip(columns, row))), user)
        if shown is not None:
            yield shown


def latest_schedule_run(conn, schedule_id: int, user: dict | None, *, changed_only: bool = False) -> dict | None:
    """The newest run or change visible to this reader, independent of the recent history page."""
    condition = ' AND changed = 1' if changed_only else ''
    cursor = conn.execute(f'SELECT * FROM refresh_run WHERE schedule_id = ?{condition} ORDER BY id DESC', (schedule_id,))
    with contextlib.closing(cursor):
        return next((r for r in _visible_runs(conn, cursor, user) if not changed_only or r['changed']), None)


def start_run(conn, kind: str, target: str, item: str, reason: str, who: str, schedule_id: int | None = None) -> int:
    return conn.execute('INSERT INTO refresh_run(kind, target, item, schedule_id, reason, who, status, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                        (kind, target, item, schedule_id, reason, who, 'running', now_text())).lastrowid


def finish_run(conn, run_id: int, status: str, *, rows=None, dataset=None, version=None, changed=None, error=None, error_public=None, detail=None) -> dict:
    """Close a run in the log and return it as the log holds it (the raw view: filter it with visible_run before a person reads it)."""
    conn.execute('UPDATE refresh_run SET status = ?, finished_at = ?, rows = ?, dataset = ?, version = ?, changed = ?, error = ?, error_public = ?, detail_json = ? WHERE id = ?',
                 (status, now_text(), rows, dataset, version, None if changed is None else int(changed), error, error_public if error_public is not None else error,
                  None if detail is None else json.dumps(detail, ensure_ascii=False), run_id))
    cursor = conn.execute('SELECT * FROM refresh_run WHERE id = ?', (run_id,))
    return _run_view(dict(zip([c[0] for c in cursor.description], cursor.fetchone())))


def interrupted_runs(conn) -> int:
    """Called when the service starts: a run still marked running belongs to a process that is gone."""
    return conn.execute("UPDATE refresh_run SET status = 'failed', finished_at = ?, error = '服务重启，这次没有跑完', error_public = '服务重启，这次没有跑完' WHERE status = 'running'", (now_text(),)).rowcount


def _confirmed(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT element_id FROM element_state WHERE state = 'confirmed'")}


def _plan_for(conn, dataset: str, mode: str, key_columns, records: list[dict]) -> dict:
    """What writing these rows under this name does: a new dataset when the name is free, else the mode the table was set up with."""
    existing = current_dataset(conn, dataset)
    return plan_upload(conn, dataset, records, mode=mode if existing else None, key_columns=key_columns if existing and mode == 'update_by_key' else None, rows_in=len(records))


def too_many_rows(table: str, cap: int) -> str:
    return tr(f'“{table}”超过 {cap:,} 行，一次读不完。在数据库里建一个只含需要的行和列的视图，再读那个视图', f'"{table}" has more than {cap:,} rows and cannot be read in one go. Create a view with only the rows and columns you need in the database, and read that view')


def _taken_text(dataset: str) -> str:
    return tr(f'数据集“{dataset}”已经从另一张表读来，不能再写进去；换一个名字', f'The dataset "{dataset}" was read from another table and cannot be written to again. Pick another name')


def refresh_table(conn, source: dict, table: str, dataset: str, mode: str, key_columns: list[str] | None, who: str, reason: str, lock, *,
                  schedule_id: int | None = None, user: dict | None = None) -> dict:
    """Pull one table into a dataset: read the rows (no lock held while the database answers), then write them as the next version, and the binding of the table to the
    dataset with it, in one transaction under `lock`. The run is logged either way: start, end, rows, version, error. A pull that moves what confirmed definitions read
    sends them to needs_look (cause 数据变了); `detail` counts them. Returns the run as the log holds it (raw: visible_run before a person reads it). A second pull of the
    same table while one runs is not started: refused (manual) or logged as skipped (scheduled). Nothing raises but a manual refusal; an error nobody expected is a
    failed run that says so and is printed to the service's log."""
    key = ('source', source['name'], table)
    with claimed(key) as got:
        if not got:
            if reason == 'manual':
                raise ValueError(tr(f'“{table}”正在拉取，等这一次结束再试', f'"{table}" is being pulled. Wait for this one to finish and try again'))
            return finish_run(conn, start_run(conn, 'source', source['name'], table, reason, who, schedule_id), 'skipped', dataset=dataset, error=tr('上一次拉取还没结束，这次跳过', 'The last pull has not finished, so this one was skipped'))
        run_id = start_run(conn, 'source', source['name'], table, reason, who, schedule_id)
        staged = None
        try:
            update = mode == 'update_by_key' and current_dataset(conn, dataset) is not None and not dataset_hidden(conn, dataset, user)   # a name kept from them is not there for them; an update merges in Python: it stays at the old cap
            cap = min(import_limits.pull_max_rows(), source_connect.MAX_PULL_ROWS) if update else import_limits.pull_max_rows()
            folder = import_staging.directory_of(conn)
            with _open(conn, source) as live:
                counted = live.count(table, cap)   # a table over the cap is refused before a row of it is read
                if counted is not None and counted > cap:
                    raise SourceError(too_many_rows(table, cap))
                # room for what was counted (a source that cannot count: a little); the staging file checks again each time it doubles (Staged.add)
                import_staging.ensure_room(folder, min(import_limits.pull_max_bytes(), max(import_staging.GROWTH_FLOOR, (counted or 0) * import_staging.ROW_BYTES)),
                                           reserve=(counted or 0) > source_connect.MAX_PULL_ROWS)   # past the old row cap: the reserve holds too
                columns, batches = live.stream(table, cap + 1)
                held = current_dataset(conn, dataset) if not dataset_hidden(conn, dataset, user) and rights.may_write_dataset(conn, user, dataset).ok else None   # the one this person may write
                held_columns = [r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ?', (held['id'],))] if held else []
                found = refused_column(columns, held_columns)
                if found:   # a column named so that it reads otherwise than it is stored: the pull stops before anything is staged or written, saying only where and what
                    getattr(batches, 'close', lambda: None)()
                    raise SourceError(refusal(tr(f'表“{table}”第 {found[0]} 列的名字', f'The name of column {found[0]} of "{table}"'), found[1]))
                names = company_sources.pulled_names(columns, held_columns)   # NFC, and two spellings of one name are two columns (_2), not one over the other
                try:
                    staged, left_out = import_staging.stage_pull(folder, columns, batches, cap, lambda n: SourceError(too_many_rows(table, n)), names=names)
                except import_staging.TooWide as exc:   # said of the table, not of a file
                    raise SourceError(import_staging.too_wide_table_text(table, exc.columns, exc.most)) from None
                fetched = getattr(live, 'report', None)   # a REST pull: pages read, the page cap, array fields, cells redacted
            if not len(staged) or not staged.names:
                raise SourceError(tr(f'“{table}”里没有数据行或没有能读成文字的列', f'"{table}" has no data rows or no column that can be read as text') + (tr(f'（二进制列没读：{tr("、", ", ").join(left_out)}）', f' (binary columns were not read: {", ".join(left_out)})') if left_out else ''))
            records = list(staged) if update else staged
            heavy = len(staged) > source_connect.MAX_PULL_ROWS   # above the old cap: what reads the dataset after the write may read it whole in Python, so it waits its turn
            with (heavy_work.slot(heavy_work.who_of(user), refused=lambda exc: ValueError(heavy_work.busy_text(exc.retry, exc.mine))) if heavy else contextlib.nullcontext()), \
                    (staged.attached(conn) if not update else contextlib.nullcontext()):
                if not update:
                    staged.precopy(conn)   # with ONTOPOC_IMPORT_COPY_ROWS: in pieces, before the lock; else nothing here
                with lock:   # the lock an upload takes: the check of what reads the dataset and the write it stands on are not split by other new data
                    if dataset_hidden(conn, dataset, user):
                        raise ValueError(tr(f'没有叫“{dataset}”的数据集可以写入，也不能用这个名字新建', f'There is no dataset named "{dataset}" to write to, and it cannot be created with this name'))
                    rights.refuse_dataset(conn, user, [dataset])   # again under the lock: an edit list set since the pull was asked for holds (a failed run that says why)
                    if _bound_elsewhere(conn, source['id'], table, dataset):
                        raise ValueError(_taken_text(dataset))
                    if mode == 'update_by_key' and not update and current_dataset(conn, dataset) is not None:   # made since the rows were read, for a new dataset: an update merges in Python and stays at the old cap
                        raise ValueError(tr(f'数据集“{dataset}”在拉取的时候被建好了，请再拉取一次', f'The dataset "{dataset}" was made while this pull was reading. Pull again'))
                    plan = _plan_for(conn, dataset, mode, key_columns, records)
                    plan['changes'] = {**plan['changes'], 'source': {'name': source['name'], 'table': table, 'left_out': left_out}}
                    current = current_dataset(conn, dataset)
                    incoming = plan['records']
                    overwrites = overwritten_by_upload(conn, dataset, current, lambda: iter(incoming), user=user) if current and not plan['unchanged'] else []
                    before = _confirmed(conn)
                    conn.execute('BEGIN IMMEDIATE')   # apply_upload joins a transaction its caller holds: the version and the binding stand or fall together
                    try:
                        done = apply_upload(conn, plan, who, origin=origin_of(source['name'], table))
                        if not _binding(conn, source['id'], table):
                            conn.execute('INSERT INTO source_table(source_id, table_name, dataset, mode, key_json) VALUES (?, ?, ?, ?, ?)',
                                         (source['id'], table, dataset, mode, json.dumps(key_columns, ensure_ascii=False) if key_columns else None))
                        log_write(conn, who, f'source:{source["name"]}', 'pulled', {'table': table, 'dataset': dataset, 'version': done['dataset']['version'], 'created_version': done['created']})
                        conn.execute('COMMIT')
                    except sqlite3.IntegrityError:   # another pull bound this dataset between the check and the write: the version is taken back with the binding
                        conn.execute('ROLLBACK')
                        raise ValueError(_taken_text(dataset)) from None
                    except BaseException:
                        conn.execute('ROLLBACK')
                        raise
                    if done['created']:
                        staged.copied = None   # the version and its binding committed together
                    problem = recheck_after_write(conn, dataset, who) if done['created'] else None
                    flagged = sorted(before - _confirmed(conn))
            detail = {'changes': {k: v for k, v in done['changes'].items() if k not in ('source', 'pipeline')}, 'left_out': left_out, 'flagged': flagged, 'flagged_count': len(flagged),
                      'recheck_error': problem, 'overwritten_action_rows': len(overwrites) if done['created'] else 0, **({'fetch': fetched} if fetched else {})}
            return finish_run(conn, run_id, 'success', rows=len(staged), dataset=dataset, version=done['dataset']['version'], changed=done['created'], detail=detail)
        except (SourceError, ValueError) as exc:   # a REST failure says which page and why (detail)
            return _pull_failed(conn, run_id, source, table, dataset, who, str(exc), getattr(exc, 'public', str(exc)), getattr(exc, 'detail', None))
        except Exception as exc:   # not ours: the run is not left "running", the person is told something went wrong, and what it was is in the service's log
            print(f'pull of “{table}” from “{source["name"]}” stopped with {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
            return _pull_failed(conn, run_id, source, table, dataset, who, internal_error(), None, None)
        finally:
            if staged is not None:
                staged.close(conn)   # the staging file, and a table a copy in pieces left when no version was made


def _pull_failed(conn, run_id: int, source: dict, table: str, dataset: str, who: str, error: str, public: str | None, detail) -> dict:
    """A failed pull's run closed, and its line in the workspace log (who tried which table, and what they were told), together."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        run = finish_run(conn, run_id, 'failed', dataset=dataset, error=error, error_public=public, detail=detail)
        log_write(conn, who, f'source:{source["name"]}', 'pull_failed', {'table': table, 'dataset': dataset, 'error': run['error_public']})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return run


def pull_table(conn, payload: dict, who: str | None, user: dict | None, lock) -> dict:
    """{source, table, name?, mode?, key_columns?}: read a table of a source as a dataset (named like the table unless `name` says), the first time or again. The
    refresh mode (overwrite, or update_by_key with its key columns) is kept with the table and used by every later refresh. A name that is already a dataset needs
    its mode said, like an upload: what to do with a dataset that exists is never guessed. Refused in words, before anything is read or written, when the dataset is kept
    from this person, backs a type they may not edit (rights.may_write_dataset: RightsRefused) or already comes from another table. Returns the run, raw (visible_run before a person reads it)."""
    try:
        source = _row(conn, payload.get('source'))
    except KeyError:
        raise ValueError(tr('没有这个数据源', 'There is no such source')) from None
    table = payload.get('table')
    if not isinstance(table, str) or not table:
        raise ValueError(tr('要写明读哪张表（table）', 'Say which table to read (table)'))
    signer = str(who or '').strip() or tr('未署名', 'unsigned')
    bound = _binding(conn, source['id'], table)
    if bound and dataset_hidden(conn, bound['dataset'], user):
        raise ValueError(tr('这张表现在不能由你读成数据集', 'You cannot read this table into a dataset now'))
    mode = payload.get('mode') or (bound['mode'] if bound else 'overwrite')
    keys = payload.get('key_columns') if payload.get('key_columns') is not None else (bound['key_columns'] if bound else None)
    if bound and payload.get('name') not in (None, '', bound['dataset']):
        raise ValueError(tr(f'“{table}”已经读成数据集“{bound["dataset"]}”了；要更新它请用刷新', f'"{table}" was already read into the dataset "{bound["dataset"]}"; to update it, use refresh'))
    if mode not in UPLOAD_MODES:
        raise ValueError(tr('刷新方式只有按主键更新（update_by_key）和覆盖（overwrite）两种', 'The refresh mode can only be update by key (update_by_key) or overwrite (overwrite)'))
    if mode == 'update_by_key' and not (isinstance(keys, list) and keys and all(isinstance(c, str) and c for c in keys)):
        raise ValueError(tr('按主键更新要先选出主键列（key_columns），例如 ["订单号"]', 'Updating by key needs the key columns (key_columns) chosen first, for example ["Order ID"]'))
    name = bound['dataset'] if bound else str(payload.get('name') or (source['name'] if source['kind'] == 'rest' else table.rsplit('.', 1)[-1])).strip()
    if not name or len(name) > 100:
        raise ValueError(tr('数据集名字要写 1 到 100 个字', 'The dataset name must be 1 to 100 characters'))
    if dataset_hidden(conn, name, user):
        raise ValueError(tr(f'没有叫“{name}”的数据集可以写入，也不能用这个名字新建', f'There is no dataset named "{name}" to write to, and it cannot be created with this name'))
    rights.refuse_dataset(conn, user, [name])   # the rows of a type follow its edit list: 403 with the code, before the database is read
    if _bound_elsewhere(conn, source['id'], table, name):
        raise ValueError(_taken_text(name))
    if not bound and current_dataset(conn, name) and not payload.get('mode'):
        raise ValueError(tr(f'已经有叫“{name}”的数据集。要把这张表写进去，请指定方式：按主键更新或覆盖；要新建，请换一个名字', f'There is already a dataset named "{name}". To write this table into it, pick a mode (update by key or overwrite); to create a new one, pick another name'))
    return refresh_table(conn, source, table, name, mode, keys, signer, 'manual', lock, user=user)


def refresh_dataset(conn, payload: dict, who: str | None, user: dict | None, lock) -> dict:
    """{dataset}: pull again the table this dataset was read from, the way it was set up. The same words for a dataset that does not come from a source and one kept from the asker."""
    name = payload.get('dataset')
    found = conn.execute('SELECT s.table_name, d.name FROM source_table s JOIN data_source d ON d.id = s.source_id WHERE s.dataset = ?', (str(name or ''),)).fetchone()
    if found is None or dataset_hidden(conn, name, user):
        raise ValueError(tr('这不是从数据源读来的数据集，或者你看不到它', 'This is not a dataset read from a source, or you cannot see it'))
    return pull_table(conn, {'source': found[1], 'table': found[0]}, who, user, lock)
