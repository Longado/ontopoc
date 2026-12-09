"""G6.2b review: at 500,000 rows and 20 people asking at once the service read every table for each of them and was killed at 10 GB. Now only so many answers
are worked out on the rows at once (heavy_work: ONTOPOC_HEAVY_SLOTS, default 2); the others wait their turn in a queue of ONTOPOC_HEAVY_QUEUE (default 32)
for at most ONTOPOC_HEAVY_WAIT seconds (default 120), and past either are refused with 503, a sentence in the asker's language and Retry-After. An ask
refused so is not counted against the person's hourly questions. The model is never asked while a slot is held: the catalog it reads and the answer it
gets each take one.

Each answer reads its rows in one read transaction: all of an OntoPoc Query's, and an ask's in two, the catalog the model reads and the answer, so that no
read transaction stays open while the model is asked."""
from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

from ontology_poc_generator import accounts, heavy_work, workspace_questions as wq
from ontology_poc_generator.workspace_store import open_workspace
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
        self.assertEqual((made.slots, made.queue, made.wait), (heavy_work.SLOTS, heavy_work.QUEUE, heavy_work.WAIT))
        made = heavy_work.from_environment({'ONTOPOC_HEAVY_SLOTS': '3', 'ONTOPOC_HEAVY_QUEUE': '0', 'ONTOPOC_HEAVY_WAIT': '7.5'})
        self.assertEqual((made.slots, made.queue, made.wait), (3, 0, 7.5))
        made = heavy_work.from_environment({'ONTOPOC_HEAVY_SLOTS': '0', 'ONTOPOC_HEAVY_QUEUE': '-1', 'ONTOPOC_HEAVY_WAIT': 'soon'})   # not usable: the defaults
        self.assertEqual((made.slots, made.queue, made.wait), (heavy_work.SLOTS, heavy_work.QUEUE, heavy_work.WAIT))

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


def load_tests(loader, standard, pattern):   # BusyService and OneReadPerAnswer borrow QuestionTests' world, not its tests
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(GateTests))
    suite.addTest(BusyService('test_a_query_and_a_question_over_the_limit_are_refused_with_retry_after_in_the_askers_language'))
    suite.addTest(OneReadPerAnswer('test_the_rows_of_an_answer_are_read_in_one_read_transaction'))
    return suite


if __name__ == '__main__':
    unittest.main()
