"""Three open items of the row-rule checkpoint (card row-rule-checkpoint, O2, O3 and O4), on the invented data of test_row_rule_leaks: five customers C1 to
C5 and six orders; the builder lim (and, for the watch, the builder lena) reads only the north-region orders (O1, O2, O4). Ann reads every order.

O2. A watch on the orders goes to waiting when an upload brings a status code nobody gave a meaning to. Whether that code came in a row lena cannot read or
    in one she can, her notice and her e-mail say only that the watch waits: the two are the same, byte for byte.
O3. The question tally a row-limited reader is shown leaves out every question whose saved answer reads a type a rule limits for them (its outcome is a
    statistic over rows they may not read), in every period and in held_back, and says so with the limited note. Others' questions on data they read in
    full are counted as before.
O4. An input of an outside tool goes out only when it is in the asker's own words of this question, or a value of a cell they read and may send (through the
    profile's scope). Anything else is refused, the same way whether a hidden row holds it, a column kept from them holds it, or no row holds it."""
import email
import email.policy
import json
import re
import sqlite3
import unittest
from unittest import mock

from tests.test_ask_in_steps import PlanModel
from tests.test_notify_more import Sink
from tests.test_object_relations import table_csv
from tests.test_outside_mcp import ENV, FakeMcp, SECRET, calling
from tests.test_row_rule_leaks import CUSTOMERS, ORDERS, LeakCase
from tests.test_workspace_questions import AskModel


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (WatchNoticeTests, TallyTests, OutsideInputTests) for name in vars(cls) if name.startswith('test_'))


def without(body: dict, *keys) -> dict:
    return {k: v for k, v in body.items() if k not in keys}


def timeless(value) -> str:
    """As text, with the times and the milliseconds a step took written alike: two services' uploads and runs happen at different times."""
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = re.sub(r'\d{4}-\d\d-\d\d[T ][\d:.]+(\+00:00|Z)?', 'T', text)
    return re.sub(r'"ms": \d+', '"ms": 0', text)


class WatchNoticeTests(LeakCase):
    def test_a_watch_waiting_notice_and_email_to_lena_carry_only_the_state_whether_hidden_or_visible_rows_flipped_it(self):
        said = {}
        for world, region in (('hidden', 'south'), ('visible', 'north')):
            with Sink() as sink, self.service() as (base, out):
                team = self.world(base)
                admin = team['admin']
                status, body = admin.post('/api/users', {'username': 'lena', 'display_name': 'Lena', 'role': 'builder', 'password': 'first password 1'})
                self.assertEqual(status, 200, body)
                ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
                from tests.test_access import Client
                from tests.test_two_person import GOOD
                lena = Client(base)
                lena.login('lena', 'first password 1')
                lena.post('/api/auth/password', {'current': 'first password 1', 'new': GOOD})
                rules = [{'column': 'region', 'value': 'north', 'user_ids': [ids['lim'], ids['lena']]}, {'column': '', 'value': '', 'user_ids': [ids['ann']]}]
                self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
                self.assertEqual(admin.post('/api/users/update', {'id': ids['lena'], 'attrs': {'email': 'lena@example.test'}})[0], 200)
                status, body = admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': sink.port, 'from_address': 'ontopoc@example.test', 'tls': 'none',
                                                                     'username': 'mailer', 'password': SECRET}})
                self.assertEqual(status, 200, body)
                status, watch = team['ann'].post('/api/workspace/watches', {'name': 'Order count', 'type': 'order', 'fn': 'count', 'when': {'op': 'gt', 'value': 0},
                                                                           'channel': 'both', 'recipients': [ids['lena']]})
                self.assertEqual(status, 200, watch)
                # one order more, with a status code nobody gave a meaning to: in the south (kept from lena) or in the north (hers)
                more = [*ORDERS, {'order_id': 'O7', 'customer_id': 'C4', 'region': region, 'amount': '70', 'status': '7', 'placed': '2026-01-07'}]
                self.assertEqual(admin.post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', more, target='orders', mode='overwrite')]})[0], 200)
                self.drained(out)
                shown = lena.get('/api/workspace/watches')[1]['watches']
                self.assertEqual([w['state'] for w in shown], ['waiting'])
                notices = lena.get('/api/workspace/notices')[1]['notices']
                conn = sqlite3.connect(out / 'workspace.sqlite')
                try:
                    mails = conn.execute("SELECT channel, outcome, reason, address, subject, text FROM notify_delivery WHERE user_id = ? ORDER BY id", (ids['lena'],)).fetchall()
                finally:
                    conn.close()
                sent = [email.message_from_string(m['data'], policy=email.policy.default) for m in sink.messages if m['to'] == ['lena@example.test']]
                said[world] = {'watches': shown, 'notices': [without(n, 'id') for n in notices], 'deliveries': mails,
                               'mail': [(m['Subject'], m.get_content()) for m in sent]}
        self.assertTrue(said['hidden']['notices'] and said['hidden']['mail'], said['hidden'])   # she was told, in the app and by e-mail
        self.assertEqual(timeless(said['hidden']), timeless(said['visible']))

    def drained(self, out, within=15.0):
        import time
        end = time.monotonic() + within
        while time.monotonic() < end:
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                left = conn.execute("SELECT COUNT(*) FROM notify_delivery WHERE outcome IN ('queued', 'sending')").fetchone()[0]
            except sqlite3.OperationalError:
                left = 0
            finally:
                conn.close()
            if not left:
                return
            time.sleep(0.05)
        self.fail('queued e-mails were not dealt with in time')


ORDERS_ITEM = {'reasoning': 'orders', 'query': {'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}, 'definitions_used': []}
BROKEN_ORDERS_ITEM = {'reasoning': 'orders', 'query': {'start': 'order', 'where': [{'field': 'order.no_such_column', 'op': 'eq', 'value': 'x'}], 'via': [],
                                                       'group_by': None, 'share': None, 'measure': None}, 'definitions_used': []}
CUSTOMERS_ITEM = {'reasoning': 'customers', 'query': {'start': 'customer', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}, 'definitions_used': []}


class TallyTests(LeakCase):
    def test_the_tally_counts_for_a_limited_reader_only_questions_on_data_they_read_in_full(self):
        """Ann's question on the orders ends answered in one world and not in the other; her question on the customers (which no rule limits) is answered in
        both. lim's tally is the same in both worlds and counts the customers' question only; admin's counts both, as before."""
        said, statuses = {}, {}
        for world, item in (('answered', ORDERS_ITEM), ('unanswered', BROKEN_ORDERS_ITEM)):
            model = AskModel({})
            with self.service(gateway=model) as (base, out):
                team = self.world(base, model)
                ann = team['ann']
                model.item = item
                status, asked = ann.post('/api/workspace/ask', {'question': 'How many orders?'})
                self.assertEqual(status, 200, asked)
                model.item = CUSTOMERS_ITEM
                status, other = ann.post('/api/workspace/ask', {'question': 'How many customers?'})
                self.assertEqual((status, other.get('status')), (200, 'answered'), other)
                statuses[world] = asked.get('status')
                said[world] = {who: team[who].get('/api/workspace/ask/tally')[1] for who in ('lim', 'admin')}
        self.assertEqual(statuses['answered'], 'answered')
        self.assertNotIn(statuses['unanswered'], ('answered', 'no_data'))   # the two worlds really differ for Ann
        self.assertEqual(json.dumps(said['answered']['lim'], sort_keys=True), json.dumps(said['unanswered']['lim'], sort_keys=True))
        lim = said['answered']['lim']['last_7_days']
        self.assertEqual((lim['asked'], lim['answered']), (1, 1))   # the customers' question only
        self.assertIn('limited_note', said['answered']['lim'])
        self.assertEqual(said['answered']['admin']['last_7_days']['asked'], 2)   # admin reads every row: both, as before
        self.assertNotIn('limited_note', said['answered']['admin'])
        self.assertNotEqual(json.dumps(said['answered']['admin']['last_7_days']), json.dumps(said['unanswered']['admin']['last_7_days']))


class OutsideInputTests(LeakCase):
    def setUp(self):
        super().setUp()
        self.mcp = FakeMcp()
        self.addCleanup(self.mcp.close)
        env = mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{self.mcp.port}'})
        env.start()
        self.addCleanup(env.stop)

    def tooled(self, team, types=('order', 'customer')):
        """The server registered and tested by the admin; a profile over `types` with its tool, put forward by Ann and confirmed by Bob."""
        admin = team['admin']
        status, body = admin.post('/api/workspace/mcp-servers', {'name': 'depot', 'url': self.mcp.base + '/mcp', 'transport': 'streamable', 'auth': 'bearer', 'secret': SECRET,
                                                                 'timeout_seconds': 2, 'deadline_seconds': 5, 'max_bytes': 20000, 'read_only': ['depot_note']})
        self.assertEqual(status, 200, body)
        self.assertEqual(admin.post('/api/workspace/mcp-servers/test', {'name': 'depot'})[1].get('status'), 'ok')
        relations = ['order_customer'] if 'customer' in types else []
        status, made = team['ann'].post('/api/workspace/profiles', {'english_name': 'desk', 'name': 'Desk', 'instructions': 'Answer about orders.', 'skills': ['ask_steps'],
                                                                    'tools': ['depot:depot_note'], 'style': {'language': 'en', 'brevity': 'short', 'units': 'CNY'},
                                                                    'scope': {'types': list(types), 'relations': relations, 'views': [], 'measures': []}})
        self.assertEqual(status, 200, made)
        status, done = team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})
        self.assertEqual(status, 200, done)
        return done['id']

    def ask(self, who, value, question='How many orders?', types=('order', 'customer'), dont_send=False):
        """`who` asks `question` through the profile; the question writer asks the tool for the line `value`. The amount column is kept from lim in every
        world (Ann alone reads it), and the customers' names are marked "don't send values" when `dont_send`. (the answer, the call as answered)"""
        orders = {'reasoning': 'count the orders', 'steps': [{'purpose': 'orders', 'query': 'SELECT count(o) FROM (o:Order)'}]}
        model = PlanModel(calling(('depot:depot_note', {'line': value})), orders)
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            admin = team['admin']
            profile = self.tooled(team, types)
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': 'amount', 'visible_to': [ids['ann']]})[0], 200)
            if dont_send:
                self.assertEqual(admin.post('/api/workspace/types/privacy', {'id': 'customer', 'column': 'name', 'hide_values': True})[0], 200)
            status, body = team[who].post('/api/workspace/ask', {'question': question, 'profile': profile})
            self.assertEqual(status, 200, body)
            sent = [c['params']['arguments'] for c in self.mcp.calls('depot_note')]
            self.mcp.seen.clear()
        call = {k: v for k, v in body['outside']['calls'][0].items() if k not in ('call', 'ms', 'bytes', 'text')}
        return body, call, sent

    def test_an_outside_tool_input_goes_out_only_from_the_askers_readable_cells_or_own_words_and_is_refused_alike_whether_a_hidden_row_a_hidden_column_or_no_row_holds_it(self):
        refused = {}
        for kind, value in (('hidden_row', 'O3'), ('hidden_column', '100'), ('no_row', 'O9'), ('made_up', '2026-01')):
            body, call, sent = self.ask('lim', value)
            self.assertEqual((call['code'], sent), ('not_sendable', []), (kind, call))
            refused[kind] = (call, timeless(without(body, 'id', 'asked_at', 'outside')))
        self.assertEqual(len({json.dumps(c, sort_keys=True) for c, _ in refused.values()}), 1, refused)   # the same refusal, whatever holds the value
        self.assertEqual(len({a for _, a in refused.values()}), 1)   # and the same answer
        # what lim reads, and what lim wrote, goes out
        for value, question in (('O1', 'How many orders?'), ('C4', 'How many orders?'), ('O9', 'How many orders like O9 are there?'),
                                ('2026-01', 'How many orders in 2026-01?')):
            body, call, sent = self.ask('lim', value, question)
            self.assertEqual((call['code'], sent), (None, [{'line': value}]), (value, question, call))
        # Ann reads the hidden row and the amount: both go out for her
        for value in ('O3', '100'):
            body, call, sent = self.ask('ann', value)
            self.assertEqual((call['code'], sent), (None, [{'line': value}]), (value, call))
        # a don't-send value lim reads is refused, unless lim wrote it in the question
        self.assertEqual(self.ask('lim', 'Customer C4', dont_send=True)[1]['code'], 'not_sendable')
        self.assertEqual(self.ask('lim', 'Customer C4', 'What does the depot say about Customer C4?', dont_send=True)[2], [{'line': 'Customer C4'}])
        # a type the profile leaves out reads as no rows
        self.assertEqual(self.ask('lim', 'Customer C4', types=('order',))[1]['code'], 'not_sendable')
        self.assertEqual(self.ask('lim', 'Customer C4')[2], [{'line': 'Customer C4'}])

    def test_the_values_an_input_may_carry_are_read_through_the_askers_reader_with_the_profile(self):
        """Card I2 (security review of be66b118, point 4): what an outside-tool input may carry is read through reader_rows.reader_of(asker, profile), so the
        profile's scope holds there by itself: given a scope wider than the profile (customer as well as order), no customer's value comes back, and nothing
        of a column marked "don't send values" either."""
        from ontology_poc_generator import outside_mcp, reader_rows, workspace_questions
        from ontology_poc_generator.accounts import get_user
        from ontology_poc_generator.workspace_store import open_workspace
        with self.service() as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.assertEqual(admin.post('/api/workspace/types/privacy', {'id': 'order', 'column': 'placed', 'hide_values': True})[0], 200)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                lim = get_user(conn, self.ids['lim'])
                wide = workspace_questions.scope(conn, lim)   # order and customer, as lim may ask about them
                profile = {'scope': {'types': ['order'], 'relations': [], 'views': [], 'measures': []}}
                made = []
                real = reader_rows.reader_of
                with mock.patch.object(reader_rows, 'reader_of', side_effect=lambda c, u, p=None: made.append(p) or real(c, u, p)):
                    allowed = outside_mcp.sendable(conn, lim, wide, profile)
            finally:
                conn.close()
        self.assertIn(profile, made)
        self.assertIn(outside_mcp._norm('O1'), allowed)   # lim's own order
        self.assertFalse({outside_mcp._norm(c['name']) for c in CUSTOMERS} & allowed)   # the profile leaves customers out
        self.assertNotIn(outside_mcp._norm('2026-01-01'), allowed)   # O1's placed date: a don't-send column

    def test_the_strict_rule_applies_only_to_an_asker_something_is_hidden_from(self):
        """Leader's ruling on O4: for an asker nothing is hidden from (no row rule or kept column on any type, a profile that cuts nothing), the input check
        is main's (a don't-send value is refused, kept_value; anything else goes out), which tells them nothing they cannot read. Which rule runs depends only
        on the asker's own limits."""
        body, call, sent = self.ask('ann', '2026-01')   # a value Ann did not write and no row holds
        self.assertEqual((call['code'], sent), (None, [{'line': '2026-01'}]), call)
        self.assertEqual(self.ask('ann', 'Customer C4', 'What does the depot say about Customer C4?', dont_send=True)[1]['code'], 'kept_value')   # as on main, even when she wrote it
        # a profile that leaves out a type she reads hides nothing from her: main's rule, which refuses a value of that type (kept_value), not the strict one
        self.assertEqual(self.ask('ann', 'Customer C4', types=('order',))[1]['code'], 'kept_value')
        self.assertEqual(self.ask('lim', 'Customer C4', types=('order',))[1]['code'], 'not_sendable')


if __name__ == '__main__':
    unittest.main()
