"""Demo mode: a public demo site where a visitor clicks "Try the demo" and gets a guest account that can only read.

Guests are viewers with provider 'demo' and no password. They are limited per address (GUEST_PER_ADDRESS an hour) and in total (ONTOPOC_DEMO_MAX_GUESTS
live ones), and cleanup() removes the ones older than a day with everything keyed by them. `python -m ontology_poc_generator.demo seed --data-dir DIR`
builds the ready workspace the guests look at (no model key needed).
"""
from __future__ import annotations

import argparse
import base64
import http.cookiejar
import ipaddress
import json
import os
import secrets
import shutil
import stat
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError

from ontology_poc_generator import accounts
from ontology_poc_generator.accounts import AccountError, transaction
from ontology_poc_generator.lang import tr

PROVIDER = 'demo'
GUEST_PER_ADDRESS = 5   # new guests one address may make in an hour
GUEST_AGE = timedelta(hours=24)
CLEANUP_EVERY = 3600   # seconds
MARKER = '.ontopoc-demo'
PASSWORD_FILE = 'demo-admin-password.txt'   # the seed writes the admin's password here (mode 0600, before READY) and does not print it
READY = '.ontopoc-demo-ready'   # written last: a seed that stopped halfway has the marker but not this
def sample_dir() -> Path:
    """docs/pilot/sample: beside the source in a checkout, or under the working folder in an installed copy (the image has it at /app/docs/pilot)."""
    for root in (Path(__file__).resolve().parents[2], Path.cwd()):
        if (root / 'docs' / 'pilot' / 'sample' / 'orders.csv').is_file():
            return root / 'docs' / 'pilot' / 'sample'
    raise SystemExit('docs/pilot/sample was not found: run the seed from the repository folder')

OTHER_NAMES = {   # the Chinese names of the demo's definitions, put forward with them and confirmed with them, so a question in Chinese names what it means
    'types': {'order': ['订单'], 'customer': ['客户']},
    'properties': {'order': {'order_id': ['订单号'], 'customer_id': ['客户号'], 'order_date': ['下单日期'], 'amount': ['金额'], 'status_code': ['状态']},
                   'customer': {'customer_id': ['客户号'], 'name': ['客户名称'], 'city': ['城市'], 'tier': ['等级']}},
    'meanings': {'New': ['新建'], 'Paid': ['已付款'], 'Shipped': ['已发货'], 'Delivered': ['已送达'], 'Cancelled': ['已取消'], 'Refunded': ['已退款']},
    'views': {'Valid orders': ['有效订单']},
}


def _named(kind: str, key: str) -> dict:
    """{'other_names': [...]} for this definition of the demo, or {} when it has none."""
    names = OTHER_NAMES.get(kind, {}).get(key)
    return {'other_names': names} if names else {}


def _properties(type_key: str, columns, codes=()) -> list[dict]:
    """The properties of one of the demo's types, each with its other names when it has some."""
    names = OTHER_NAMES.get('properties', {}).get(type_key, {})
    return [{'column': c, **({'enum': True} if c in codes else {}), **({'other_names': names[c]} if names.get(c) else {})} for c in columns]


SCHEMA = 'CREATE TABLE IF NOT EXISTS demo_guest (user_id INTEGER PRIMARY KEY, client TEXT NOT NULL, at REAL NOT NULL)'


def max_guests() -> int:
    try:
        return int(os.environ.get('ONTOPOC_DEMO_MAX_GUESTS', '300'))
    except ValueError:
        return 300


def not_in_demo() -> str:
    return tr('演示里不能做这个', 'Not in the demo')


def is_guest(user: dict | None) -> bool:
    return bool(user) and user.get('provider') == PROVIDER


def guests_per_hour() -> int:
    try:
        return int(os.environ.get('ONTOPOC_DEMO_GUESTS_PER_HOUR', '60'))
    except ValueError:
        return 60


def address_key(client: str) -> str:
    """What the per-address limit counts by: an IPv4 address as is, an IPv6 one by its /64 (one household or server holds a whole /64)."""
    try:
        address = ipaddress.ip_address(client.strip('[]'))
    except ValueError:
        return client[:64]
    if address.version == 6:
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f'{address}/64', strict=False))
    return str(address)


def create_guest(conn, client: str, now: float | None = None) -> dict:
    """A new read-only guest for this address, or AccountError 429 when the address or the whole demo has had enough."""
    now = time.time() if now is None else now
    conn.execute(SCHEMA)
    client = address_key(client)
    with transaction(conn):
        recent = conn.execute('SELECT COUNT(*) FROM demo_guest WHERE client = ? AND at > ?', (client, now - 3600)).fetchone()[0]
        if recent >= GUEST_PER_ADDRESS:
            raise AccountError(tr(f'这个地址一小时内最多能开 {GUEST_PER_ADDRESS} 个访客账号，请稍后再试', f'This address can open at most {GUEST_PER_ADDRESS} guest accounts an hour. Try again later'), 429)
        if conn.execute('SELECT COUNT(*) FROM demo_guest WHERE at > ?', (now - 3600,)).fetchone()[0] >= guests_per_hour():   # many addresses at once cannot fill the demo in minutes
            raise AccountError(tr('演示现在人太多了，请稍后再来', 'The demo is full right now. Come back a little later'), 429)
        live = conn.execute('SELECT COUNT(*) FROM user WHERE provider = ?', (PROVIDER,)).fetchone()[0]
        if live >= max_guests():
            raise AccountError(tr('演示现在人太多了，请稍后再来', 'The demo is full right now. Come back a little later'), 429)
        user = None
        for _ in range(20):
            digits = f'{secrets.randbelow(10000):04d}'
            try:
                user = accounts.create_user(conn, f'guest-{secrets.token_hex(4)}', tr(f'访客 {digits}', f'Guest {digits}'), 'viewer', None, 'demo',
                                            must_change=False, provider=PROVIDER)
                break
            except AccountError as exc:
                if exc.status != 409:
                    raise
        if user is None:
            raise AccountError(tr('演示现在人太多了，请稍后再来', 'The demo is full right now. Come back a little later'), 429)
        conn.execute('INSERT INTO demo_guest(user_id, client, at) VALUES (?, ?, ?)', (user['id'], client, now))
    return user


def cleanup(conn, now: datetime | float | None = None) -> int:
    """Delete guests older than GUEST_AGE and everything keyed by them; returns how many guests went."""
    if now is None:
        now = datetime.now(timezone.utc)
    elif not isinstance(now, datetime):
        now = datetime.fromtimestamp(now, timezone.utc)
    cutoff = (now - GUEST_AGE).isoformat(timespec='seconds')
    conn.execute(SCHEMA)
    with transaction(conn):
        ids = [r[0] for r in conn.execute('SELECT id FROM user WHERE provider = ? AND created_at < ?', (PROVIDER, cutoff))]
        for uid in ids:
            tokens = [r[0] for r in conn.execute('SELECT id FROM api_token WHERE user_id = ?', (uid,))]
            for (table,) in (('session',), ('api_token',)):
                conn.execute(f'DELETE FROM {table} WHERE user_id = ?', (uid,))
            for table in ('notice', 'qa_question', 'assistant_turn'):
                conn.execute(f'DELETE FROM {table} WHERE user_id = ?', (uid,))
            keys = [f'user:{uid}'] + [f'token:{t}' for t in tokens]
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ask_budget'").fetchone():
                conn.executemany('DELETE FROM ask_budget WHERE who = ?', [(k,) for k in keys])
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'qa_thread'").fetchone():   # a guest's shared threads are theirs alone (ask_threads)
                conn.execute('DELETE FROM qa_thread_turn WHERE user_id = ? OR thread_id IN (SELECT id FROM qa_thread WHERE user_id = ?)', (uid, uid))
                conn.execute('DELETE FROM qa_thread WHERE user_id = ?', (uid,))
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dashboard_last'").fetchone():
                conn.execute('DELETE FROM dashboard_last WHERE reader = ?', (uid,))   # a later account can be given this id: it must not find this guest's board results
            # the guest's log lines stay (the log is chained, audit_log): the audit page names them a removed account; the id is never given out again (_never_reuse_ids)
            conn.execute('DELETE FROM demo_guest WHERE user_id = ?', (uid,))
            conn.execute('DELETE FROM user WHERE id = ?', (uid,))
        conn.execute('DELETE FROM demo_guest WHERE user_id NOT IN (SELECT id FROM user)')
    return len(ids)


def cleanup_loop(open_conn, stop: threading.Event, every: float = CLEANUP_EVERY) -> None:
    """Run cleanup now and then every hour until stop is set."""
    while not stop.is_set():
        try:
            conn = open_conn()
            try:
                cleanup(conn)
            finally:
                conn.close()
        except Exception as exc:   # the demo keeps serving; the next round tries again
            print(f'demo cleanup failed: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        stop.wait(every)


# seed

class _Client:
    def __init__(self, base: str, username: str, password: str):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, body = self.req('POST', '/api/auth/login', {'username': username, 'password': password})
        if status != 200:
            raise RuntimeError(f'sign-in of {username} failed: {body}')

    def req(self, method: str, path: str, body=None):
        request = urllib.request.Request(self.base + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                         headers={'Content-Type': 'application/json', 'Origin': self.base, 'Accept-Language': 'en'})
        try:
            with self.opener.open(request) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.load(exc)

    def must(self, method: str, path: str, body=None) -> dict:
        status, payload = self.req(method, path, body)
        if status != 200:
            raise RuntimeError(f'{method} {path} -> {status}: {json.dumps(payload, ensure_ascii=False)[:300]}')
        return payload


def _password() -> str:
    return secrets.token_urlsafe(18)


def _confirm(builder: _Client, type_id: str, column: str | None = None) -> None:
    t = builder.must('GET', f'/api/workspace/types/{type_id}')
    node = next(p for p in t['properties'] if p['column'] == column)['meanings'] if column else t
    body = {'id': type_id, 'version': node['version'], 'seen': node['seen']}
    builder.must('POST', '/api/workspace/types/confirm', {**body, 'column': column} if column else body)


def _check_password_slot(data_dir: Path) -> bool:
    """Whether the password file's place holds a regular file this seed wrote (owned by this user, mode 0600); False when it is free. Stops, touching nothing, at
    a symlink, a directory or any other file: they are never followed, overwritten or removed. It removes nothing: the file is replaced only when the new one is
    written (_write_password), so a seed that stops earlier leaves what was there."""
    file = data_dir / PASSWORD_FILE
    try:
        found = file.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(found.st_mode):
        raise SystemExit(f'{file} is a symlink; the seed will not write the admin password through it. Remove it and run the seed again')
    if not stat.S_ISREG(found.st_mode) or found.st_uid != os.getuid() or stat.S_IMODE(found.st_mode) != 0o600:
        raise SystemExit(f'{file} exists and is not a file this seed wrote (a regular file of this user, mode 0600). Move it away and run the seed again')
    return True


def _write_password(data_dir: Path, password: str) -> Path:
    """Writes the admin's password to PASSWORD_FILE, mode 0600: created new (O_EXCL), never through a symlink (O_NOFOLLOW)."""
    if _check_password_slot(data_dir):   # a stale file of an earlier seed that stopped: replaced now, once the new password is ready to be written
        (data_dir / PASSWORD_FILE).unlink()
    file = data_dir / PASSWORD_FILE
    try:
        descriptor = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except (FileExistsError, OSError) as exc:
        if isinstance(exc, FileExistsError) or file.is_symlink():
            raise SystemExit(f'{file} appeared while the seed ran; it will not write the admin password into it. Remove it and run the seed again') from None
        raise
    with os.fdopen(descriptor, 'w') as handle:
        handle.write(password + '\n')
    return file


def seed(data_dir: Path, admin_name: str = 'demo-admin', force_fresh: bool = False) -> dict:
    """Builds the demo workspace in data_dir and returns {'admin': name, 'password': password, 'data_dir': path}. What a visitor meets: Order with its status
    meanings, the view Valid orders and the board Orders overview, all confirmed; and Customer, confirmed and then sent back to needs_look by a later customers
    extract (customers_update.csv) that lists one customer twice, so a guest's question naming it is refused, saying who it waits for. The names are English,
    each with its Chinese other names (OTHER_NAMES), put forward and confirmed with the definition."""
    from ontology_poc_generator.ontology_server import make_server
    from ontology_poc_generator.workspace_store import open_workspace
    data_dir = Path(data_dir)
    if force_fresh and data_dir.exists() and any(data_dir.iterdir()):
        if not (data_dir / MARKER).is_file():
            raise SystemExit(f'{data_dir} was not made by this seed (no {MARKER} file in it), so --force-fresh will not wipe it')
        for child in data_dir.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    data_dir.mkdir(parents=True, exist_ok=True)
    _check_password_slot(data_dir)   # before anything is made: a place that cannot hold the password stops the seed at once (nothing is removed here)
    db = data_dir / 'workspace.sqlite'
    conn = open_workspace(db)
    try:
        if accounts.user_count(conn):
            raise SystemExit(f'{data_dir} already has accounts; seed only builds a fresh demo (use --force-fresh to start over in a demo folder)')
        (data_dir / MARKER).write_text('made by ontopoc.demo seed\n')   # before the first account: a seed that stops after this can be started over with --force-fresh
        admin_pw, builder_pw = _password(), _password()
        admin_id = accounts.create_user(conn, admin_name, admin_name, 'admin', admin_pw, 'demo-seed', must_change=False)['id']
        builder_id = accounts.create_user(conn, 'demo-builder', 'Demo builder', 'builder', builder_pw, 'demo-seed', must_change=False)['id']
    finally:
        conn.close()
    server = make_server(port=0, gateway=None, output_dir=data_dir)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True)
    thread.start()
    try:
        base = f'http://127.0.0.1:{server.server_port}'
        admin, builder = _Client(base, admin_name, admin_pw), _Client(base, 'demo-builder', builder_pw)
        sample = sample_dir()
        part = lambda n: {'filename': n, 'content_base64': base64.b64encode((sample / n).read_bytes()).decode()}
        admin.must('POST', '/api/workspace/datasets/upload', {'files': [part('orders.csv'), part('customers.csv')]})
        meanings = [{'value': v, 'label': l, **_named('meanings', l)} for v, l in (('0', 'New'), ('1', 'Paid'), ('2', 'Shipped'), ('3', 'Delivered'), ('4', 'Cancelled'), ('5', 'Refunded'))]
        admin.must('POST', '/api/workspace/types', {'english_name': 'order', 'name': 'Order', **_named('types', 'order'), 'dataset': 'orders', 'key': ['order_id'],
                   'properties': _properties('order', ('order_id', 'customer_id', 'order_date', 'amount', 'status_code'), codes=('status_code',)),
                   'enums': {'status_code': meanings}})
        _confirm(builder, 'order', 'status_code')
        _confirm(builder, 'order')
        admin.must('POST', '/api/workspace/types/views', {'name': 'Valid orders', 'type': 'order', **_named('views', 'Valid orders'),
                   'filters': [{'column': 'status_code', 'op': 'is_not', 'label': l} for l in ('New', 'Cancelled', 'Refunded')]})
        view = next(v for v in builder.must('GET', '/api/workspace/types/order/views')['views'] if v['name'] == 'Valid orders')
        builder.must('POST', '/api/workspace/types/views/confirm', {'id': 'Valid orders', 'version': view['version'], 'seen': view['seen']})
        admin.must('POST', '/api/workspace/types', {'english_name': 'customer', 'name': 'Customer', **_named('types', 'customer'), 'dataset': 'customers', 'key': ['customer_id'],
                   'properties': _properties('customer', ('customer_id', 'name', 'city', 'tier'))})
        _confirm(builder, 'customer')
        admin.must('POST', '/api/workspace/relations', {'english_name': 'order_customer', 'name': 'Order belongs to customer', 'from': 'order', 'to': 'customer',
                                                        'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'})
        relation = builder.must('GET', '/api/workspace/relations/order_customer')
        builder.must('POST', '/api/workspace/relations/confirm', {'id': 'order_customer', 'version': relation['version'], 'seen': relation['check']['signature']})
        # a later customers extract lists C012 twice (they moved city), so the key no longer holds: Customer and the relation go back to needs_look. A guest
        # (a viewer) is shown only that Customer waits and for whom, and a question naming it is refused before the model with just that; no board card reads it
        admin.must('POST', '/api/workspace/datasets/upload', {'files': [{**part('customers_update.csv'), 'target': 'customers', 'mode': 'overwrite'}]})
        if admin.must('GET', '/api/workspace/types/customer')['state'] != 'needs_look':
            raise RuntimeError('the customers update did not send Customer back for a second look')
        types = [t['id'] for t in admin.must('GET', '/api/workspace/types')['types']]
        # boards for every viewer, guests included: only confirmed definitions, worked out without a model
        valid, every = {'type': 'order', 'view': 'Valid orders'}, {'type': 'order'}
        admin.must('POST', '/api/workspace/dashboards', {'name': 'Orders overview', 'scope': 'everyone', 'spec': {'components': [
            {'id': 'valid_amount', 'title': 'Valid order amount', 'query': valid, 'chart': {'kind': 'number', 'measure': 'amount', 'fn': 'sum'}},
            {'id': 'valid_count', 'title': 'Valid orders', 'query': valid, 'chart': {'kind': 'number'}},
            {'id': 'all_amount', 'title': 'All orders amount', 'query': every, 'chart': {'kind': 'number', 'measure': 'amount', 'fn': 'sum'}},
            {'id': 'by_status', 'title': 'Valid order amount by status', 'query': valid, 'chart': {'kind': 'bar', 'group': 'status_code', 'measure': 'amount', 'fn': 'sum'}}],
            'filters': []}})
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    conn = open_workspace(db)
    try:   # the builder only confirmed: nobody signs in as them afterwards
        accounts.set_disabled(conn, accounts.get_user(conn, admin_id), builder_id, True)
    finally:
        conn.close()
    _write_password(data_dir, admin_pw)   # before the ready marker: a seeded volume without its password never reads as finished
    (data_dir / READY).write_text('the demo seed finished\n')
    return {'admin': admin_name, 'password': admin_pw, 'data_dir': str(data_dir), 'types': types}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Demo workspace tools.')
    sub = parser.add_subparsers(dest='command', required=True)
    s = sub.add_parser('seed', help='build a ready demo workspace from docs/pilot/sample (no model key needed)')
    s.add_argument('--data-dir', type=Path, required=True)
    s.add_argument('--admin-name', default='demo-admin')
    s.add_argument('--force-fresh', action='store_true', help='wipe the folder first, only when an earlier seed made it')
    args = parser.parse_args(argv)
    result = seed(args.data_dir, args.admin_name, args.force_fresh)
    print(f'Demo workspace built in {result["data_dir"]} (datasets orders, customers; types {", ".join(result["types"])}).')
    print(f'Admin account: {result["admin"]}')
    file = Path(result['data_dir']) / PASSWORD_FILE   # written by the seed, not the log: a container's log is read by whoever may read logs
    print(f'Admin password: written to {file} (readable by its owner only); it is not printed here.')
    print(f'Serve it:  ONTOPOC_DEMO=1 python -m ontology_poc_generator.ontology_server --demo --data-dir {result["data_dir"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
