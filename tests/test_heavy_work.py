"""G6.2b review: at 500,000 rows and 20 people asking at once the service read every table for each of them and was killed at 10 GB. Now only so many answers
are worked out on the rows at once (heavy_work: ONTOPOC_HEAVY_SLOTS, default 2); the others wait their turn in a queue of ONTOPOC_HEAVY_QUEUE (default 32)
for at most ONTOPOC_HEAVY_WAIT seconds (default 120), and past either are refused with 503, a sentence in the asker's language and Retry-After. An ask
refused so is not counted against the person's hourly questions. The model is never asked while a slot is held: the catalog it reads and the answer it
gets each take one.

Each answer reads its rows in one read transaction: all of an OntoPoc Query's, and an ask's in two, the catalog the model reads and the answer, so that no
read transaction stays open while the model is asked.

Second review: one person (through the page or a token of theirs) may have only ONTOPOC_HEAVY_PER_PERSON answers worked out or waiting at once (default 4),
past which they are told so with 503 and Retry-After while others go on. An ask refused for want of a slot after the model has answered is counted: the
model was asked. A board whose card finds no slot says so with 503, to its author and to anyone else. The fallbacks to the Python engine, the SQLite
version's ordering and the gate's settings are on the readiness answer for an admin, and a fallback is logged as a warning.

Third review: every other read of a whole table during a request takes the same slot when it reads (heavy_work.need), keeps it until the request has its
answer, and gives it back before a model is asked; a read with no slot coming is a 503 with Retry-After on whichever route it reached. A thread holding the
upload lock reads without one, so a write never waits for a slot while it holds the lock."""
from __future__ import annotations

import sqlite3
import threading
import time
import unittest
from unittest import mock

from ontology_poc_generator import accounts, heavy_work, query_sql, workspace_questions as wq
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_board_query import WHO, BoardCase, card, spec
from tests.test_object_types import shifted_orders_csv
from tests.test_workspace_questions import CANCELLED, QUESTION, AskModel, QuestionTests, cancelled

QUERY = 'SELECT count(o) FROM (o:订单) WHERE o.状态码 = 2'


class GateTests(unittest.TestCase):
    def test_slots_then_a_queue_in_order_then_a_refusal(self):
        gate = heavy_work.Gate(slots=1, queue=2, wait=5)
        gate.enter()
        order, entered = [], threading.Event()

        def waiter(name):
            gate.enter()
            order.append(name)
            entered.set()
            gate.leave()
        first = threading.Thread(target=waiter, args=('first',))
        first.start()
        while gate.waiting() < 1:
            time.sleep(0.005)
        second = threading.Thread(target=waiter, args=('second',))
        second.start()
        while gate.waiting() < 2:
            time.sleep(0.005)
        with self.assertRaises(heavy_work.Full) as refused:   # the queue is full: refused at once, with a time to come back
            gate.enter()
        self.assertGreaterEqual(refused.exception.retry, 1)
        self.assertEqual(order, [])
        gate.leave()
        first.join(5)
        second.join(5)
        self.assertEqual(order, ['first', 'second'])   # in the order they came
        self.assertEqual((gate.running(), gate.waiting()), (0, 0))

    def test_a_wait_longer_than_allowed_is_refused_and_leaves_the_queue(self):
        gate = heavy_work.Gate(slots=1, queue=4, wait=0.2)
        gate.enter()
        started = time.perf_counter()
        with self.assertRaises(heavy_work.Full):
            gate.enter()
        self.assertGreaterEqual(time.perf_counter() - started, 0.2)
        self.assertEqual(gate.waiting(), 0)
        gate.leave()
        gate.enter()   # the slot is free again
        gate.leave()

    def test_the_settings_come_from_the_environment_with_defaults(self):
        made = heavy_work.from_environment({})
        self.assertEqual((made.slots, made.queue, made.wait, made.per_person), (heavy_work.SLOTS, heavy_work.QUEUE, heavy_work.WAIT, heavy_work.PER_PERSON))
        made = heavy_work.from_environment({'ONTOPOC_HEAVY_SLOTS': '3', 'ONTOPOC_HEAVY_QUEUE': '0', 'ONTOPOC_HEAVY_WAIT': '7.5', 'ONTOPOC_HEAVY_PER_PERSON': '2'})
        self.assertEqual((made.slots, made.queue, made.wait, made.per_person), (3, 0, 7.5, 2))
        made = heavy_work.from_environment({'ONTOPOC_HEAVY_SLOTS': '0', 'ONTOPOC_HEAVY_QUEUE': '-1', 'ONTOPOC_HEAVY_WAIT': 'soon', 'ONTOPOC_HEAVY_PER_PERSON': '0'})   # not usable: the defaults
        self.assertEqual((made.slots, made.queue, made.wait, made.per_person), (heavy_work.SLOTS, heavy_work.QUEUE, heavy_work.WAIT, heavy_work.PER_PERSON))

    def test_one_person_has_only_so_many_answers_running_or_waiting(self):
        gate = heavy_work.Gate(slots=1, queue=8, wait=5, per_person=2)
        gate.enter(('user:1', 'token:9'))
        waiting = threading.Thread(target=lambda: (gate.enter(('user:1',)), gate.leave(('user:1',))))
        waiting.start()
        while gate.waiting() < 1:
            time.sleep(0.005)
        with self.assertRaises(heavy_work.Full) as refused:   # their own two places are taken: refused at once, whatever the queue has room for
            gate.enter(('user:1',))
        self.assertTrue(refused.exception.mine)
        self.assertGreaterEqual(refused.exception.retry, 1)
        other = threading.Thread(target=lambda: (gate.enter(('user:2',)), gate.leave(('user:2',))))   # someone else still waits their turn
        other.start()
        while gate.waiting() < 2:
            time.sleep(0.005)
        gate.leave(('user:1', 'token:9'))
        waiting.join(5)
        other.join(5)
        self.assertEqual((gate.running(), gate.waiting()), (0, 0))
        gate.enter(('user:1',))   # their places are free again
        gate.leave(('user:1',))
        gate = heavy_work.Gate(slots=1, queue=0, wait=0.1, per_person=1)
        gate.enter(('token:9',))
        with self.assertRaises(heavy_work.Full) as refused:   # a token has its own count too
            gate.enter(('user:3', 'token:9'))
        self.assertTrue(refused.exception.mine)
        with self.assertRaises(heavy_work.Full) as refused:   # past the queue for anyone else: not their own count
            gate.enter(('user:4',))
        self.assertFalse(refused.exception.mine)
        gate.leave(('token:9',))
        gate.enter(())   # nobody signed in: no count of their own
        gate.leave(())

    def test_an_answer_inside_an_answer_does_not_wait_for_itself(self):
        heavy_work.GATE = heavy_work.Gate(slots=1, queue=0, wait=0.1)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        with wq._heavy():
            with wq._heavy():   # the same thread: its own slot
                self.assertEqual(heavy_work.GATE.running(), 1)
        self.assertEqual(heavy_work.GATE.running(), 0)


class BusyService(QuestionTests):
    def hold_every_slot(self):
        heavy_work.GATE = gate = heavy_work.Gate(slots=1, queue=0, wait=1)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        gate.enter()   # another answer being worked out
        return gate

    def test_a_query_and_a_question_over_the_limit_are_refused_with_retry_after_in_the_askers_language(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/query', {'text': QUERY})[1]['answer']['total'], CANCELLED)
            self.assertEqual(self.ask(ann)[0], 200)
            gate = self.hold_every_slot()
            status, body = ann.post('/api/workspace/query', {'text': QUERY})
            self.assertEqual(status, 503, body)
            self.assertIn('同时', body['error'])
            self.assertGreaterEqual(int(ann.last_headers['Retry-After']), 1)
            status, body = ann.post('/api/workspace/query', {'text': QUERY}, headers={'Accept-Language': 'en'})
            self.assertEqual(status, 503, body)
            self.assertIn('at once', body['error'])
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                counted = lambda: conn.execute("SELECT COUNT(*) FROM ask_budget WHERE who LIKE 'user:%'").fetchone()[0]
                before = counted()
                status, body = self.ask(ann)
                self.assertEqual(status, 503, body)
                self.assertGreaterEqual(int(ann.last_headers['Retry-After']), 1)
                self.assertEqual(counted(), before)   # a refused ask is not one of the person's questions
            finally:
                conn.close()
            gate.leave()   # the other answer is done
            status, body = self.ask(ann)
            self.assertEqual((status, body['answer']['total']), (200, CANCELLED), body)


class FairAndCounted(QuestionTests):
    def gate(self, **settings):
        heavy_work.GATE = gate = heavy_work.Gate(**settings)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        return gate

    def test_one_person_over_their_share_is_refused_in_their_language_and_the_others_go_on(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            conn = open_workspace(out / 'workspace.sqlite')
            ann_id = conn.execute("SELECT id FROM user WHERE username = 'ann'").fetchone()[0]
            conn.close()
            gate = self.gate(slots=2, queue=4, wait=1, per_person=1)
            gate.enter((f'user:{ann_id}',))   # another answer of Ann's, being worked out
            status, body = team['ann'].post('/api/workspace/query', {'text': QUERY})
            self.assertEqual(status, 503, body)
            self.assertIn('你已有', body['error'])
            self.assertGreaterEqual(int(team['ann'].last_headers['Retry-After']), 1)
            status, body = team['ann'].post('/api/workspace/query', {'text': QUERY}, headers={'Accept-Language': 'en'})
            self.assertEqual(status, 503, body)
            self.assertIn('You already have', body['error'])
            status, body = team['bob'].post('/api/workspace/query', {'text': QUERY})   # Bob is not held back by Ann's work
            self.assertEqual((status, body['answer']['total']), (200, CANCELLED), body)
            gate.leave((f'user:{ann_id}',))
            self.assertEqual(team['ann'].post('/api/workspace/query', {'text': QUERY})[0], 200)

    def test_an_ask_refused_for_a_slot_after_the_model_answered_is_counted(self):
        gate, armed = self.gate(slots=1, queue=0, wait=0.2), []

        class Meanwhile(AskModel):   # while the model is asked, another answer takes the last slot
            def complete_json(self, **kwargs):
                if armed:
                    gate.enter()
                return super().complete_json(**kwargs)
        with self.service(gateway=Meanwhile(cancelled())) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            self.assertEqual(self.ask(team['ann'])[0], 200)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                counted = lambda: conn.execute("SELECT COUNT(*) FROM ask_budget WHERE who LIKE 'user:%'").fetchone()[0]
                before = counted()
                armed.append(True)
                status, body = self.ask(team['ann'])
                self.assertEqual(status, 503, body)
                self.assertIn('同时', body['error'])
                self.assertEqual(counted(), before + 1)   # the model was asked: one of Ann's questions
            finally:
                conn.close()
            gate.leave()


class BusyBoard(BoardCase):
    def test_a_board_whose_card_finds_no_slot_says_so_with_503_to_everyone(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            board = self.make(team['ann'], spec=spec(card('who', WHO)), scope='everyone')
            heavy_work.GATE = gate = heavy_work.Gate(slots=1, queue=0, wait=0.2)
            self.addCleanup(setattr, heavy_work, 'GATE', None)
            gate.enter()
            for who in ('bob', 'ann'):   # not "closed to you" for someone else, nor a broken card for its author
                status, body = team[who].post('/api/workspace/dashboards/data', {'id': board['id'], 'bar': {}, 'params': {}})
                self.assertEqual(status, 503, (who, body))
                self.assertIn('同时', body['error'])
                self.assertGreaterEqual(int(team[who].last_headers['Retry-After']), 1)
            gate.leave()
            status, body = team['bob'].post('/api/workspace/dashboards/data', {'id': board['id'], 'bar': {}, 'params': {}})
            self.assertEqual((status, self.card(body, 'who')['status']), (200, 'ok'), body)


class FallbacksSeen(QuestionTests):
    def test_a_fallback_is_a_warning_and_an_admin_reads_the_counts_and_the_ordering_on_readiness(self):
        with self.assertLogs('ontology_poc_generator.query_sql', 'WARNING') as logged:
            query_sql.fell_back('run_query', 'a test reason')
        self.assertIn('a test reason', logged.output[0])
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            self.assertEqual(team['ann'].post('/api/workspace/query', {'text': QUERY})[0], 200)
            status, body = team['admin'].get('/api/workspace/readiness')
            self.assertEqual(status, 200, body)
            engine = body['query_engine']
            self.assertEqual(engine['sqlite'], sqlite3.sqlite_version)
            self.assertEqual(engine['ordered_aggregates'], sqlite3.sqlite_version_info >= (3, 44, 0))
            self.assertGreaterEqual(engine['fallbacks']['run_query: a test reason'], 1)
            self.assertGreaterEqual(sum(engine['in_sql'].values()), 1)
            self.assertEqual({k: engine['heavy_work'][k] for k in ('slots', 'queue', 'per_person')}, {'slots': heavy_work.SLOTS, 'queue': heavy_work.QUEUE, 'per_person': heavy_work.PER_PERSON})
            status, body = team['ann'].get('/api/workspace/readiness')
            self.assertNotIn('query_engine', body)   # an admin's


class OneReadPerAnswer(QuestionTests):
    def test_the_rows_of_an_answer_are_read_in_one_read_transaction(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                ann = accounts.get_user(conn, conn.execute("SELECT id FROM user WHERE username = 'ann'").fetchone()[0])
                tables = [t for (t,) in conn.execute('SELECT table_name FROM dataset')]
                seen = []
                conn.set_trace_callback(lambda sql: seen.append((sql.strip(), conn.in_transaction)))

                def reads():
                    begun, out = 0, []
                    for sql, inside in seen:
                        if sql.upper().startswith('BEGIN'):
                            begun += 1
                        elif sql.split(None, 1)[0].upper() in ('SELECT', 'WITH') and any(f'"{t}"' in sql for t in tables):
                            out.append((begun, inside))
                    return out
                for on in (True, False):
                    from ontology_poc_generator import query_sql
                    query_sql.ON = on
                    try:
                        seen.clear()
                        self.assertEqual(wq.run_text(conn, ann, QUERY)['answer']['total'], CANCELLED)
                        got = reads()
                        self.assertTrue(got)
                        self.assertEqual({inside for _, inside in got}, {True}, seen)
                        self.assertEqual(len({n for n, _ in got}), 1, seen)   # one transaction
                        seen.clear()
                        self.assertEqual(wq.ask(conn, AskModel(cancelled()), ann, QUESTION, keep=False)['answer']['total'], CANCELLED)
                        got = reads()
                        self.assertEqual({inside for _, inside in got}, {True}, seen)
                        self.assertLessEqual(len({n for n, _ in got}), 2, seen)   # the catalog's, the answer's
                    finally:
                        query_sql.ON = True
                    self.assertFalse(conn.in_transaction)
            finally:
                conn.set_trace_callback(None)
                conn.close()


class OneSlotPerRequest(unittest.TestCase):
    def setUp(self):
        heavy_work.GATE = self.gate = heavy_work.Gate(slots=1, queue=0, wait=0.1)
        self.addCleanup(setattr, heavy_work, 'GATE', None)

    def test_a_read_during_a_request_takes_one_slot_and_keeps_it_until_the_request_ends(self):
        heavy_work.need()   # not serving a request: nothing is taken
        self.assertEqual(self.gate.running(), 0)
        with heavy_work.request(lambda: ('user:7',)):
            self.assertEqual(self.gate.running(), 0)   # nothing read yet
            heavy_work.need()
            self.assertEqual((self.gate.running(), self.gate._mine), (1, {'user:7': 1}))
            heavy_work.need()   # a second read keeps it
            with wq._heavy({'id': 7}):   # so does an answer inside the request: one slot, never a second waited for
                self.assertEqual(self.gate.running(), 1)
            self.assertEqual(self.gate.running(), 1)   # still the request's
        self.assertEqual((self.gate.running(), self.gate._mine), (0, {}))

    def test_with_no_slot_coming_a_read_is_too_busy_which_no_ordinary_handler_takes_for_a_failure(self):
        self.gate.enter()
        with heavy_work.request(lambda: ()):
            with self.assertRaises(heavy_work.TooBusy) as caught:
                try:
                    heavy_work.need()
                except Exception:   # a route's own "something went wrong" does not swallow it
                    self.fail('TooBusy was taken for an ordinary failure')
        self.assertEqual((caught.exception.status, caught.exception.wait), (503, 1))
        self.assertIn('同时', str(caught.exception))
        self.gate.leave()

    def test_the_slot_a_read_took_is_given_back_before_a_model_is_asked_and_an_answers_is_not(self):
        later = wq._Later(lambda: [1])
        with heavy_work.request(lambda: ()):
            heavy_work.need()
            list(later)
            heavy_work.before_model()
            self.assertEqual(self.gate.running(), 0)
            self.assertIsNone(later._got)   # what was read in it is let go
            with wq._heavy():
                heavy_work.before_model()
                self.assertEqual(self.gate.running(), 1)
            self.assertEqual(self.gate.running(), 0)

    def test_a_batch_of_model_calls_starts_after_the_request_gave_its_slot_back_seen_from_the_workers(self):
        from ontology_poc_generator import pipeline_llm
        seen = []

        def judge(gateway, eff, request):
            seen.append((heavy_work.request_holds(), threading.current_thread() is not threading.main_thread()))
            return {'status': 'ok', 'values': ['x'], 'message': None, 'request_failed': False}
        with mock.patch.object(pipeline_llm, 'judge', judge), heavy_work.request(lambda: ()):
            heavy_work.need()   # the rows of an AI property, read in the request's slot
            self.assertTrue(heavy_work.request_holds())
            pipeline_llm.call_many(None, {}, {'a': {}, 'b': {}})
            self.assertEqual(self.gate.running(), 0)
        self.assertEqual(seen, [(False, True), (False, True)])   # each call, in a worker thread, saw its request hold no slot

    def test_a_slot_a_read_takes_inside_for_the_read_is_given_back_at_its_end_even_on_an_error_and_one_held_before_stays(self):
        with heavy_work.request(lambda: ('user:7',)):
            with heavy_work.for_the_read():
                heavy_work.need()
                self.assertEqual((self.gate.running(), self.gate._mine), (1, {'user:7': 1}))   # the read is gated and counted for its person
            self.assertEqual((self.gate.running(), self.gate._mine, heavy_work.request_holds()), (0, {}, False))
            with self.assertRaises(ValueError), heavy_work.for_the_read():
                heavy_work.need()
                raise ValueError('the read failed')
            self.assertEqual(self.gate.running(), 0)
            heavy_work.need()   # a read before it: the request keeps that slot, as need says
            with heavy_work.for_the_read():
                heavy_work.need()
            self.assertEqual(self.gate.running(), 1)
        self.assertEqual(self.gate.running(), 0)

    def test_inside_for_the_read_a_read_still_waits_for_the_gate_and_the_persons_count(self):
        heavy_work.GATE = gate = heavy_work.Gate(slots=2, queue=0, wait=0.1, per_person=1)
        gate.enter(('user:7',))   # the person's one answer elsewhere
        with heavy_work.request(lambda: ('user:7',)), heavy_work.for_the_read():
            with self.assertRaises(heavy_work.TooBusy) as caught:
                heavy_work.need()
        self.assertTrue(caught.exception.mine)
        gate.leave(('user:7',))
        gate.enter(), gate.enter()   # every slot taken
        with heavy_work.request(lambda: ('user:8',)), heavy_work.for_the_read():
            self.assertRaises(heavy_work.TooBusy, heavy_work.need)
        gate.leave(), gate.leave()
        self.assertEqual((gate.running(), gate._mine), (0, {}))

    def test_a_builds_key_check_gives_its_slot_back_before_the_model_work_after_it_even_when_the_check_fails(self):
        from ontology_poc_generator import workspace_store
        from tests.test_workspace_store import PLANTED_DRAFT, planted_bundle
        bundle = planted_bundle()
        check, during = workspace_store.check_bundle, []

        def checked(*args, **kwargs):
            try:
                return check(*args, **kwargs)
            finally:
                during.append(self.gate.running())
        with heavy_work.request(lambda: ('user:7',)):
            with mock.patch.object(workspace_store, 'check_bundle', checked):
                workspace_store.key_errors(PLANTED_DRAFT, bundle)
            self.assertEqual(during, [1])   # the rows were read in a slot
            self.assertEqual((self.gate.running(), heavy_work.request_holds()), (0, False))   # and none is held as the build's other runs ask the model

            def failing(*args, **kwargs):
                heavy_work.need()
                raise RuntimeError('the read failed')
            with mock.patch.object(workspace_store, 'check_bundle', failing), self.assertRaises(RuntimeError):
                workspace_store.key_errors(PLANTED_DRAFT, bundle)
            self.assertEqual((self.gate.running(), heavy_work.request_holds()), (0, False))

    def test_under_the_upload_lock_a_read_takes_no_slot_and_never_waits_for_one(self):
        lock = heavy_work.Serial()
        self.gate.enter()   # every slot taken
        with heavy_work.request(lambda: ()):
            with lock:
                self.assertTrue(heavy_work.holding())
                heavy_work.need()   # would be TooBusy outside the lock
                with wq._heavy():
                    self.assertEqual(self.gate.running(), 1)
            self.assertFalse(heavy_work.holding())
            self.assertRaises(heavy_work.TooBusy, heavy_work.need)
        self.gate.leave()
        self.assertFalse(lock.locked())


class BusyReads(BoardCase):
    def test_a_list_read_with_no_slot_is_503_with_retry_after_and_an_upload_does_not_wait(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            bob, ann = team['bob'], team['ann']
            heavy_work.GATE = gate = heavy_work.Gate(slots=1, queue=0, wait=0.2)
            self.addCleanup(setattr, heavy_work, 'GATE', None)
            gate.enter()
            for path, payload in (('/api/workspace/explore/table', {'query': {'type': 'order', 'view': '有效订单'}, 'page': 1}),
                                  ('/api/workspace/explore/chart', {'query': {'type': 'order', 'view': '有效订单'}, 'chart': {'kind': 'bar', 'group': '状态码', 'fn': 'count'}})):
                status, body = bob.post(path, payload)
                self.assertEqual(status, 503, (path, body))
                self.assertIn('同时', body['error'])
                self.assertGreaterEqual(int(bob.last_headers['Retry-After']), 1)
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)   # reads the old rows under the upload lock
            self.assertEqual(gate.running(), 1)
            gate.leave()
            status, body = bob.post('/api/workspace/explore/table', {'query': {'type': 'order', 'view': '有效订单'}, 'page': 1})
            self.assertEqual(status, 200, body)
            # given back when the request ended: the server's thread leaves the gate just after it wrote the reply, so the client can read the reply first
            deadline = time.monotonic() + 2.0
            while gate.running() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(gate.running(), 0)


def load_tests(loader, standard, pattern):   # BusyService and OneReadPerAnswer borrow QuestionTests' world, not its tests
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(GateTests))
    suite.addTests(loader.loadTestsFromTestCase(OneSlotPerRequest))
    suite.addTest(BusyReads('test_a_list_read_with_no_slot_is_503_with_retry_after_and_an_upload_does_not_wait'))
    suite.addTest(BusyService('test_a_query_and_a_question_over_the_limit_are_refused_with_retry_after_in_the_askers_language'))
    suite.addTest(FairAndCounted('test_one_person_over_their_share_is_refused_in_their_language_and_the_others_go_on'))
    suite.addTest(FairAndCounted('test_an_ask_refused_for_a_slot_after_the_model_answered_is_counted'))
    suite.addTest(BusyBoard('test_a_board_whose_card_finds_no_slot_says_so_with_503_to_everyone'))
    suite.addTest(FallbacksSeen('test_a_fallback_is_a_warning_and_an_admin_reads_the_counts_and_the_ordering_on_readiness'))
    suite.addTest(OneReadPerAnswer('test_the_rows_of_an_answer_are_read_in_one_read_transaction'))
    return suite


if __name__ == '__main__':
    unittest.main()
