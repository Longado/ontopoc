"""SQL Server as a live source, through python-tds (pytds), with no SQL Server here: the driver is a stand-in, the TLS step runs against a server end written below.

What PostgreSQL and MySQL do, SQL Server does too: the service tests of test_sources run again with the source saved as SQL Server (a pull is a new version, a pull that
moves the codes sends the meanings back, the password is in no page, log or file). What is SQL Server's own: there is no read-only session to ask for, so every
statement is checked to be one SELECT that writes nothing before it leaves; the driver never dials by itself (a server that routes the login elsewhere is refused,
since that address was never checked); TLS is the standard library's, with the same context as the other engines; the driver's errors are worded and scrubbed."""
import shutil
import socket
import sqlite3
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID
from unittest import mock

from ontology_poc_generator import source_connect
from ontology_poc_generator.source_connect import SourceError, describe, records_of, text_of
from ontology_poc_generator.workspace_store import open_workspace
from tests import test_sources as base
from tests.test_sources import PASSWORD

PRELOGIN = 18


class SqlServerServerTests(base.SourceServerTests):
    """Every service test of the PostgreSQL and MySQL sources, with the source saved as SQL Server."""
    KIND = 'sqlserver'

    def test_the_source_is_saved_and_listed_as_sql_server_with_its_own_port(self):
        with self.service() as (base_url, out):
            team = self.team(base_url)
            admin = team['admin']
            listed = self.ask(admin, 'get', '/api/workspace/sources')[1]['sources'][0]
            self.assertEqual((listed['kind'], listed['kind_label']), ('sqlserver', 'SQL Server'))
            fields = {'name': 'mssql', 'kind': 'sqlserver', 'host': 'localhost', 'database': 'd', 'username': 'u', 'password': 'p'}
            status, made = self.ask(admin, 'post', '/api/workspace/sources', fields)
            self.assertEqual((status, made['port']), (200, 1433))


class FakeTds:
    """What SqlServer uses of pytds: connect(), a socket module, and the TLS hooks of pytds.tls."""

    def __init__(self):
        self.made, self.socket = [], socket
        self.tls = SimpleNamespace(OPENSSL_AVAILABLE=False, create_context=None, establish_channel=None)

    def connect(self, **kwargs):
        raw = mock.Mock()
        raw.kwargs = kwargs
        raw._tds_socket = SimpleNamespace(sock=mock.Mock(), query_timeout=None)
        self.made.append(raw)
        return raw


class OpenTests(unittest.TestCase):
    def open(self, tls, ca_pem=None):
        fake = FakeTds()
        sock = object()
        with mock.patch.object(source_connect, '_driver', return_value=fake) as driver, mock.patch.object(source_connect, '_dial', return_value=sock) as dial:
            live = source_connect.SqlServer.open('db.example.com', '10.0.0.5', 1433, 'shop', 'reader', PASSWORD, tls, ca_pem=ca_pem)
        driver.assert_called_once_with('pytds', 'python-tds', 'sqlserver')
        dial.assert_called_once_with('10.0.0.5', 1433)
        return fake, sock, live

    def test_the_driver_gets_the_checked_address_dialled_the_name_for_the_certificate_read_only_intent_and_no_commit(self):
        fake, sock, live = self.open('required')
        kwargs = fake.made[0].kwargs
        self.assertEqual((kwargs['dsn'], kwargs['port'], kwargs['database'], kwargs['user'], kwargs['password'], kwargs['sock']), ('db.example.com', 1433, 'shop', 'reader', PASSWORD, sock))
        self.assertIs(kwargs['readonly'], True)   # ApplicationIntent=ReadOnly: the nearest SQL Server has to a read-only session
        self.assertIs(kwargs['autocommit'], False)   # everything runs in a transaction that is never committed
        self.assertEqual((kwargs['login_timeout'], kwargs['timeout']), (source_connect.CONNECT_SECONDS, source_connect.STATEMENT_SECONDS))
        self.assertIs(kwargs['disable_connect_retry'], True)   # one attempt, on the socket that was dialled
        context = kwargs['cafile']   # pytds turns TLS on when it is given a CA; here it is the context itself (create_context hands it back)
        self.assertIsInstance(context, ssl.SSLContext)
        self.assertEqual((context.verify_mode, context.check_hostname), (ssl.CERT_REQUIRED, True))
        self.assertEqual(context.maximum_version, ssl.TLSVersion.TLSv1_2)   # TDS 7.4 carries the handshake in its own packets: TLS 1.3 is TDS 8's
        self.assertIsInstance(live, source_connect.SqlServer)
        self.assertEqual(fake.made[0]._tds_socket.sock.settimeout.call_args.args, (source_connect.STATEMENT_SECONDS,))

    def test_encryption_off_gives_the_driver_no_context(self):
        fake, _, _ = self.open('none')
        self.assertIsNone(fake.made[0].kwargs['cafile'])

    def test_the_sources_own_ca_is_the_one_trusted(self):
        from tests.test_source_ca import ca_pem, common_names
        fake, _, _ = self.open('required', ca_pem())
        self.assertEqual(common_names(fake.made[0].kwargs['cafile']), ['OntoPoc Test CA'])

    def test_the_driver_is_held_to_the_guard_it_dials_nothing_itself_and_tls_is_the_standard_librarys(self):
        fake, _, _ = self.open('required')
        context = ssl.create_default_context()
        self.assertIs(fake.tls.create_context(context), context)
        self.assertIs(fake.tls.establish_channel, source_connect._tds_channel)
        self.assertTrue(fake.tls.OPENSSL_AVAILABLE)   # pytds checks for pyOpenSSL before it uses the context: it is not needed
        self.assertEqual(fake.socket.gethostname(), socket.gethostname())   # the rest of the socket module is the real one
        with mock.patch.object(socket, 'create_connection') as dialled:
            with self.assertRaises(SourceError) as caught:   # a login answered with a route to another server (read-only routing, a redirect)
                fake.socket.create_connection(('169.254.169.254', 1433), 5)
        dialled.assert_not_called()
        self.assertIn('另一台服务器', str(caught.exception))
        self.assertNotIn('169.254', str(caught.exception))

    def test_a_missing_driver_is_named_with_what_an_operator_installs(self):
        with mock.patch.object(source_connect.importlib, 'import_module', side_effect=ImportError('no module')):
            with self.assertRaises(SourceError) as caught:
                source_connect.connect('sqlserver', 'localhost', 1433, 'd', 'u', 'p')
        text = str(caught.exception)
        self.assertIn('这台服务器还连不了 SQL Server', text)
        self.assertIn('python-tds', text)
        self.assertIn("pip install 'ontopoc[sources]'", text)

    def test_a_name_that_resolves_to_a_metadata_address_is_refused_before_the_driver_is_called(self):
        answer = [(2, 1, 6, '', ('169.254.169.254', 1433))]
        opener = mock.Mock()
        with mock.patch.object(source_connect.socket, 'getaddrinfo', return_value=answer), mock.patch.dict(source_connect.OPENERS, {'sqlserver': opener}):
            with self.assertRaises(SourceError):
                source_connect.connect('sqlserver', 'db.example.com', 1433, 'd', 'u', 'p')
        opener.assert_not_called()


class KindsTests(unittest.TestCase):
    def test_each_type_says_whether_its_driver_is_here_and_what_to_install_when_not(self):
        real = source_connect.importlib.util.find_spec
        with mock.patch.object(source_connect.importlib.util, 'find_spec', side_effect=lambda name, *a: None if name == 'pytds' else real(name, *a)):
            kinds = {k['kind']: k for k in source_connect.kinds()}
        self.assertEqual(list(kinds), ['postgresql', 'mysql', 'sqlserver'])
        self.assertEqual((kinds['sqlserver']['label'], kinds['sqlserver']['port'], kinds['sqlserver']['available']), ('SQL Server', 1433, False))
        self.assertIn('python-tds', kinds['sqlserver']['note'])
        self.assertIn("pip install 'ontopoc[sources]'", kinds['sqlserver']['note'])
        with mock.patch.object(source_connect.importlib.util, 'find_spec', return_value=object()):
            self.assertTrue(all(k['available'] and k['note'] is None for k in source_connect.kinds()))


class KindsServiceTests(base.SourceCase):
    def test_an_admin_reads_which_database_types_this_server_can_reach_and_a_builder_does_not(self):
        with self.service() as (base_url, out):
            team = self.team(base_url)
            with mock.patch.object(source_connect.importlib.util, 'find_spec', return_value=None):
                body = self.ask(team['admin'], 'get', '/api/workspace/sources')[1]
            self.assertEqual([(k['kind'], k['available']) for k in body['kinds']], [('postgresql', False), ('mysql', False), ('sqlserver', False)])
            self.assertNotIn('kinds', self.ask(team['ann'], 'get', '/api/workspace/sources')[1])


class OneSelectTests(unittest.TestCase):
    def test_one_select_that_writes_nothing_passes_and_names_and_text_are_read_past(self):
        for sql in ('SELECT 1', '  select TOP (10) * FROM [dbo].[orders]', "SELECT 'a;b -- c /* d */ INSERT' AS x", 'SELECT [we]];ird] FROM [s].[t]', 'SELECT "into" FROM t',
                    'SELECT (SELECT 1) AS x', 'SELECT a, b FROM t WHERE a = 1 AND b IN (1, 2) ORDER BY a DESC', "SELECT N'中' AS x", 'SELECT COUNT(*) FROM t AS u JOIN v ON u.id = v.id'):
            self.assertEqual(source_connect.one_select(sql), sql)

    def test_anything_else_is_refused_before_it_is_sent(self):
        for sql in ('DELETE FROM t', 'UPDATE t SET a = 1', 'SELECT 1; DROP TABLE t', 'SELECT 1;', 'SELECT * INTO copy FROM t', 'SELECT 1 -- x', 'SELECT 1 /* x */',
                    'EXEC sp_who', "SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'SELECT 1')", "WAITFOR DELAY '0:0:5'", 'WITH x AS (SELECT 1) DELETE FROM t',
                    'SELECT [unclosed FROM t', "SELECT 'unclosed", 'SET NOCOUNT ON', 'BEGIN TRAN', 'SELECT NEXT VALUE FOR s', ''):
            with self.subTest(sql=sql), self.assertRaises(SourceError):
                source_connect.one_select(sql)

    def test_a_second_statement_is_refused_wherever_it_starts_and_only_the_words_of_one_select_are_let_through(self):
        """T-SQL needs no semicolon between statements: a word that starts one, after a complete SELECT, is a second statement. A bare word right after a value
        (an alias without AS) is refused for the same reason; so is any reserved word a single SELECT does not use."""
        for sql in ('SELECT 1 DISABLE TRIGGER ALL ON dbo.t', 'SELECT 1 SELECT 2', 'SELECT a FROM t SELECT b FROM u', 'RECEIVE * FROM q', "WRITETEXT t.c @p 'x'", 'SETUSER',
                    "RAISERROR('x', 16, 1) WITH LOG", 'SELECT 1 RECEIVE * FROM q', "SELECT 1 WRITETEXT t.c @p 'x'", 'SELECT 1 SETUSER', "SELECT 1 RAISERROR('x', 16, 1) WITH LOG",
                    'SELECT 1 x', 'SELECT a FROM t u', 'SELECT 1 [x]', 'SELECT @@VERSION', 'SELECT * FROM #tmp', 'SELECT 1 UNION SELECT 2', 'SELECT 1)', 'SELECT (1',
                    'SELECT * FROM t WITH (NOLOCK)', 'SELECT 1 FOR XML PATH', 'SELECT * FROM t AS u ENABLE TRIGGER x ON t', 'SELECT CASE WHEN 1 = 1 THEN 1 END x'):
            with self.subTest(sql=sql), self.assertRaises(SourceError):
                source_connect.one_select(sql)

    def test_every_token_that_ends_a_value_refuses_a_statement_word_after_it(self):
        """NULL, ASC, DESC, END, a function word, a number with a trailing point, text, a closing bracket and a select-all star each end a value: a word after one is
        a second statement. A star between two values is a product, so a value after it stands."""
        after = ' RECEIVE TOP (1) * FROM dbo.q'
        for head in ('SELECT NULL', 'SELECT 1.', 'SELECT .5', 'SELECT 1e3', "SELECT N'x'", 'SELECT a FROM t ORDER BY 1 DESC', 'SELECT a FROM t ORDER BY 1 ASC',
                     'SELECT CASE WHEN 1 = 1 THEN 1 END', 'SELECT (1)', 'SELECT *', 'SELECT TOP (1) *', 'SELECT TOP (5) PERCENT *', 'SELECT t.*', 'SELECT COUNT(*)',
                     'SELECT a, *', 'SELECT COALESCE', 'SELECT a FROM t AS u LEFT'):
            with self.subTest(sql=head + after), self.assertRaises(SourceError):
                source_connect.one_select(head + after)
        for sql in ('SELECT a * b FROM t', 'SELECT (1) * 2', 'SELECT TOP (1) * FROM t', 'SELECT TOP (5) PERCENT * FROM t', 'SELECT t.* FROM t', 'SELECT COUNT(*) FROM t',
                    'SELECT 1. AS x', 'SELECT NULL AS x', 'SELECT COALESCE(a, 0) FROM t', 'SELECT a FROM t AS u LEFT JOIN v ON u.id = v.id ORDER BY 1 DESC, 2 ASC',
                    'SELECT a, * FROM t', 'SELECT LEFT(a, 2) FROM t'):
            self.assertEqual(source_connect.one_select(sql), sql)

    def test_the_connection_refuses_a_statement_that_is_not_one_without_touching_the_driver(self):
        raw = mock.Mock()
        live = source_connect.SqlServer(raw, PASSWORD)
        with self.assertRaises(SourceError):
            live._query('DELETE FROM t')
        with self.assertRaises(SourceError):
            live._batches('SELECT * INTO x FROM t')
        raw.cursor.assert_not_called()


class Raw:
    """A pytds connection as far as SqlServer uses it: cursors that answer each statement from `answers`, in order."""

    def __init__(self, *answers, description=(('a',),), delay=0.0):
        self.answers, self.statements, self.closed, self.description, self.delay, self.cancelled = list(answers), [], 0, description, delay, 0
        self._tds_socket = SimpleNamespace(sock=mock.Mock(), query_timeout=None)

    def cursor(self):
        raw = self

        class Cursor:
            description = raw.description

            def execute(self, sql):
                raw.statements.append(sql)
                self.rows = list(raw.answers.pop(0)) if raw.answers else []

            def fetchall(self):
                return self.rows

            def fetchmany(self, n):
                out, self.rows = self.rows[:n], self.rows[n:]
                return out

            def fetchone(self):   # a server that sends a row every `delay` seconds
                time.sleep(raw.delay)
                return self.rows.pop(0) if self.rows else None

            def cancel(self):
                raw.cancelled += 1

            def close(self):
                pass
        return Cursor()

    def close(self):
        self.closed += 1


class ReadTests(unittest.TestCase):
    def test_the_list_is_the_catalogue_estimate_with_schema_and_name_and_a_name_with_a_bracket_dot_or_quote_is_refused(self):
        raw = Raw([('dbo', 'orders', 'TABLE', 1200), ('dbo', 'v_open', 'VIEW', None), ('sales', 'a.b', 'TABLE', 3), ('x', 'we]ird', 'TABLE', 1), ('dbo', 'empty', 'TABLE', None)])
        found = source_connect.SqlServer(raw, PASSWORD).tables()
        self.assertEqual([(t['name'], t['kind'], t['rows'], t['supported']) for t in found],
                         [('dbo.orders', '表', 1200, True), ('dbo.v_open', '视图', None, True), ('sales.a.b', '表', 3, False), ('x.we]ird', '表', 1, False), ('dbo.empty', '表', None, True)])
        self.assertFalse(any('COUNT(' in s.upper() for s in raw.statements))
        self.assertEqual([c.args for c in raw._tds_socket.sock.settimeout.call_args_list], [(source_connect.LIST_SECONDS,), (source_connect.STATEMENT_SECONDS,)])

    def test_a_read_asks_for_the_top_rows_of_the_listed_name_in_brackets_and_closing_early_drops_the_connection(self):
        raw = Raw([('dbo', 'orders', 'TABLE', 3)], [(1,), (2,), (3,)])
        live = source_connect.SqlServer(raw, PASSWORD)
        columns, rows = live.read('dbo.orders', 501)
        self.assertEqual((columns, rows), (['a'], [(1,), (2,), (3,)]))
        self.assertEqual(raw.statements[-1], 'SELECT TOP (501) * FROM [dbo].[orders]')
        self.assertEqual(raw.closed, 1)   # the transaction is ended with the connection, never committed
        with self.assertRaises(SourceError):
            source_connect.SqlServer(Raw([('dbo', 'orders', 'TABLE', 3)]), PASSWORD).read('dbo.other', 5)
        self.assertEqual(source_connect.SqlServer(Raw(), '')._quoted(('d]bo', 'or]ders')), '[d]]bo].[or]]ders]')

    def test_the_account_is_named_not_read_only_when_it_is_sysadmin_can_change_rows_or_can_change_tables(self):
        self.assertEqual(source_connect.SqlServer(Raw([(0, 0, 0)]), '').writes(), (False, ''))
        writes, why = source_connect.SqlServer(Raw([(1, 1, 0)]), '').writes()
        self.assertTrue(writes)
        self.assertIn('sysadmin', why)
        self.assertIn('能改某些表的数据', why)
        raw = Raw([(None, 0, 1)])
        self.assertEqual(source_connect.SqlServer(raw, '').writes(), (True, '能建表或改表结构'))
        source_connect.one_select(raw.statements[0])   # the privilege check is one SELECT too

    def test_a_statement_that_trickles_past_the_time_limit_is_cancelled_and_refused_whatever_each_row_took(self):
        """The driver's limit is per receive; a server that sends a row every quarter second never trips it. The whole statement has a wall-clock limit of its own."""
        raw = Raw([('dbo', 'orders', 'TABLE', 30)], [(i,) for i in range(30)], delay=0.25)
        with mock.patch.object(source_connect, 'STATEMENT_SECONDS', 1):
            began = time.monotonic()
            with self.assertRaises(SourceError) as caught:
                source_connect.SqlServer(raw, PASSWORD).read('dbo.orders', 100)
            took = time.monotonic() - began
        self.assertLess(took, 1.6)
        self.assertIn('超过时限', str(caught.exception))
        self.assertEqual((raw.cancelled, raw.closed), (1, 1))   # the statement is cancelled, then the connection (and its transaction) ends
        waits = [c.args[0] for c in raw._tds_socket.sock.settimeout.call_args_list]
        self.assertTrue(waits and all(0 < w <= 1 for w in waits[:-1]), waits)   # each receive may wait only for what is left of the limit

    def test_the_listing_and_the_privilege_check_pass_the_gate_they_go_through(self):
        listing = Raw([])
        source_connect.SqlServer(listing, '').tables()
        privileges = Raw([(0, 0, 0)])
        source_connect.SqlServer(privileges, '').writes()
        for sql in listing.statements + privileges.statements + ['SELECT TOP (501) * FROM [dbo].[orders]']:
            self.assertEqual(source_connect.one_select(sql), sql)

    def test_sql_server_values_become_text_and_a_rowversion_is_left_out_and_named(self):
        self.assertEqual([text_of(v) for v in (UUID('6f9619ff-8b86-d011-b42d-00c04fc964ff'), Decimal('12.3400'), True, datetime(2026, 1, 5, 8, 30, tzinfo=timezone(timedelta(hours=8))))],
                         ['6f9619ff-8b86-d011-b42d-00c04fc964ff', '12.3400', 'true', '2026-01-05 00:30:00'])
        self.assertEqual(records_of(['id', 'rv'], [(1, b'\x00\x00\x00\x00\x00\x00\x07\xd1')]), ([{'id': '1'}], ['rv']))


class SlowPullTests(base.SourceCase):
    KIND = 'sqlserver'

    def open_db(self, host, address, port, database, user, password, tls, ca_pem=None):
        self.opened.append((address, port, database, user, password, host, tls))
        return source_connect.SqlServer(Raw([('dbo', 'orders', 'TABLE', 30)], [(30,)], [(f'A{i:03d}', i) for i in range(30)], description=(('订单号',), ('金额',)), delay=0.25), password)   # the listing, the capped count, the rows

    def test_a_pull_that_runs_past_the_time_limit_fails_and_writes_no_version(self):
        with self.service() as (base_url, out):
            ann = self.team(base_url)['ann']
            with mock.patch.object(source_connect, 'STATEMENT_SECONDS', 1):
                status, body = self.ask(ann, 'post', '/api/workspace/sources/pull', {'source': '订单库', 'table': 'dbo.orders', 'name': '订单'})
            self.assertEqual(status, 200, body)
            self.assertEqual((body['run']['status'], body['run']['version']), ('failed', None))
            self.assertIn('超过时限', body['run']['error'])
            self.assertEqual(self.ask(ann, 'get', '/api/workspace/datasets/%E8%AE%A2%E5%8D%95')[0], 404)


class TdsError(Exception):
    """The shape of pytds's errors: a server message has its number (msg_no) and its text."""

    def __init__(self, msg_no, text):
        super().__init__(text, None)
        self.msg_no, self.text = msg_no, text


class DescribeTests(unittest.TestCase):
    def test_the_drivers_errors_are_named_for_what_happened(self):
        self.assertEqual(describe(TdsError(18456, "Login failed for user 'reader'."), PASSWORD), '用户名或密码不对，或这个账号不让从这台机器登录')
        self.assertEqual(describe(TdsError(4060, 'Cannot open database "shop" requested by the login. The login failed.'), PASSWORD), '没有这个数据库，或这个账号进不去它')
        self.assertIn('锁定', describe(TdsError(18486, 'locked'), PASSWORD))
        self.assertIn('“必须”', describe(Exception('Client does not have encryption enabled but it is required by server, enable encryption and try connecting again'), PASSWORD))
        self.assertIn('不支持 TLS', describe(Exception('You requested encryption but it is not supported by server'), PASSWORD))
        self.assertIn('超时', describe(socket.timeout('timed out'), PASSWORD))

    def test_a_server_message_wrapped_by_the_drivers_retry_is_still_the_one_named(self):
        try:
            try:
                raise TdsError(4060, 'Cannot open database "shop" requested by the login.')
            except TdsError as inner:
                raise TimeoutError() from inner   # pytds's backoff ends a failed attempt so
        except TimeoutError as outer:
            self.assertEqual(describe(outer, PASSWORD), '没有这个数据库，或这个账号进不去它')

    def test_driver_text_that_echoes_the_connection_string_loses_the_password(self):
        echoed = f'Server=tcp:db.example.com,1433;Database=shop;User ID=reader;Password={PASSWORD};Encrypt=True'
        for failure in (TdsError(50000, f'bad option in {echoed}'), RuntimeError(f'could not parse {echoed}'), Exception(f"Login failed: '{PASSWORD}'")):
            text = describe(failure, PASSWORD)
            self.assertNotIn(PASSWORD, text)
            self.assertIn('***', text)

    def test_connect_keeps_nothing_of_the_drivers_own_exception(self):
        def refusing(host, address, port, database, user, password, tls, ca_pem=None):
            raise TdsError(50000, f'Server={host};Password={password}')
        with mock.patch.dict(source_connect.OPENERS, {'sqlserver': refusing}):
            with self.assertRaises(SourceError) as caught:
                source_connect.connect('sqlserver', 'localhost', 1433, 'd', 'u', PASSWORD)
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertEqual(caught.exception.public, source_connect.generic_failure())
        self.assertTrue(caught.exception.__suppress_context__)


# --- the TLS step, against a server end over a socket pair ---------------------------------------------------------------------------------------------

def send_packet(sock, kind, payload):
    sock.sendall(struct.pack('>BBHHBB', kind, 1, 8 + len(payload), 0, 1, 0) + payload)


def read_exactly(sock, n):
    out = b''
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise ConnectionError('closed')
        out += chunk
    return out


def read_packet(sock):
    kind, _, length, _, _, _ = struct.unpack('>BBHHBB', read_exactly(sock, 8))
    return kind, read_exactly(sock, length - 8)


class Packets:
    """pytds's packet writer and reader, as far as the TLS step uses them: one PRELOGIN packet each way per flight."""

    def __init__(self, sock):
        self.sock, self.buf, self.payload, self.kind = sock, b'', b'', None

    def begin_packet(self, kind):
        self.kind, self.buf = kind, b''

    def write(self, data):
        self.buf += data

    def flush(self):
        send_packet(self.sock, self.kind, self.buf)

    def begin_response(self):
        kind, self.payload = read_packet(self.sock)
        return SimpleNamespace(type=kind)

    def stream_finished(self):
        return not self.payload

    def recv(self, size):
        out, self.payload = self.payload[:size], self.payload[size:]
        return out


class TdsServerEnd(threading.Thread):
    """SQL Server's side of the TLS step: the handshake inside PRELOGIN packets, then TLS records straight on the socket. It answers one message in capitals."""

    def __init__(self, sock, cert, key):
        super().__init__(daemon=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self.sock, self.incoming, self.outgoing = sock, ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = context.wrap_bio(self.incoming, self.outgoing, server_side=True)
        self.error = None

    def run(self):
        try:
            while True:
                _, payload = read_packet(self.sock)
                self.incoming.write(payload)
                try:
                    self.tls.do_handshake()
                    send_packet(self.sock, PRELOGIN, self.outgoing.read())
                    break
                except ssl.SSLWantReadError:
                    send_packet(self.sock, PRELOGIN, self.outgoing.read())
            said = b''
            while not said:
                self.incoming.write(self.sock.recv(65536))
                try:
                    said = self.tls.read(65536)
                except ssl.SSLWantReadError:
                    pass
            self.tls.write(said.upper())
            self.sock.sendall(self.outgoing.read())
        except Exception as exc:   # the client gave up (a refused certificate): nothing more to answer
            self.error = exc


@unittest.skipUnless(shutil.which('openssl'), 'the TLS test makes its certificates with the openssl command')
class TlsChannelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        d = Path(cls.dir.name)

        def run(*args):
            subprocess.run(['openssl', *args], cwd=d, check=True, capture_output=True)
        ec = ['-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes']
        run('req', '-x509', *ec, '-keyout', 'ca.key', '-out', 'ca.pem', '-days', '2', '-subj', '/CN=OntoPoc TDS Test CA',
            '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
        run('req', *ec, '-keyout', 'db.key', '-out', 'db.csr', '-subj', '/CN=db.test')
        (d / 'ext').write_text('subjectAltName=DNS:db.test\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n'
                               'subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n')
        run('x509', '-req', '-in', 'db.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-out', 'db.pem', '-days', '2', '-extfile', 'ext')
        cls.ca, cls.cert, cls.key = (d / 'ca.pem').read_text(), str(d / 'db.pem'), str(d / 'db.key')

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def session(self, context, name='db.test'):
        client, server = socket.socketpair()
        for s in (client, server):
            s.settimeout(5)
        self.addCleanup(client.close)
        self.addCleanup(server.close)
        end = TdsServerEnd(server, self.cert, self.key)
        end.start()
        packets = Packets(client)
        return SimpleNamespace(conn=SimpleNamespace(_login=SimpleNamespace(tls_ctx=context, server_name=name), sock=client), _writer=packets, _reader=packets), end

    def test_the_handshake_goes_inside_prelogin_packets_and_then_the_socket_encrypts(self):
        session, end = self.session(source_connect._tds_tls_context(self.ca))
        source_connect._tds_channel(session)
        wrapped = session.conn.sock
        self.assertIs(session._writer._transport, wrapped)
        self.assertIs(session._reader._transport, wrapped)
        wrapped.sendall(b'select 1')
        self.assertEqual(wrapped.recv(100), b'SELECT 1')
        end.join(5)
        self.assertIsNone(end.error)

    def test_a_certificate_for_another_name_or_from_an_authority_not_trusted_is_refused_and_said_so(self):
        for context, name in ((source_connect._tds_tls_context(self.ca), 'other.test'), (source_connect._tds_tls_context(None), 'db.test')):
            session, _ = self.session(context, name)
            with self.assertRaises(ssl.SSLCertVerificationError) as caught:
                source_connect._tds_channel(session)
            self.assertIn('TLS 证书验证没通过', describe(caught.exception, PASSWORD))

    def test_a_server_that_wants_encryption_from_a_source_set_to_none_is_told_to_turn_it_on(self):
        session = SimpleNamespace(conn=SimpleNamespace(_login=SimpleNamespace(tls_ctx=None, server_name='db.test'), sock=None), _writer=None, _reader=None)
        with self.assertRaises(SourceError) as caught:
            source_connect._tds_channel(session)
        self.assertIn('“必须”', str(caught.exception))


class OldFileTests(unittest.TestCase):
    def test_a_file_made_before_sql_server_sources_opens_with_its_sources_kept_and_takes_one(self):
        with tempfile.TemporaryDirectory() as out:
            path = Path(out) / 'workspace.sqlite'
            conn = open_workspace(path)
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'data_source'").fetchone()[0]
            conn.executescript('PRAGMA legacy_alter_table = ON; DROP TABLE data_source;' + sql.replace(", 'sqlserver'", '') + ';')
            conn.execute("INSERT INTO data_source(id, name, kind, host, port, database, username, secret, created_at, updated_at) VALUES (4, '旧库', 'mysql', 'db', 3306, 'd', 'u', 's', 't', 't')")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO data_source(name, kind, host, port, database, username, secret, created_at, updated_at) VALUES ('x', 'sqlserver', 'db', 1433, 'd', 'u', 's', 't', 't')")
            conn.execute('PRAGMA user_version = 0')   # a file from before versions: opening it runs the old steps
            conn.close()
            conn = open_workspace(path)
            try:
                self.assertEqual(conn.execute('SELECT id, name, kind FROM data_source').fetchall(), [(4, '旧库', 'mysql')])
                made = conn.execute("INSERT INTO data_source(name, kind, host, port, database, username, secret, created_at, updated_at) VALUES ('新库', 'sqlserver', 'db', 1433, 'd', 'u', 's', 't', 't')").lastrowid
                self.assertEqual(made, 5)
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
