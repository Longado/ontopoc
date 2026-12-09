"""G6.2b second review: everything that reads a whole table into Python does so while its thread holds a slot of heavy_work, on every path that reads rows
for an answer: OntoPoc Query, an ask (a structured query, OntoPoc Query text, a plan in steps), an answer worked out again, a board and its draft, a needed
question, a checked number, an outside tool. The review found 31 of 69 reads of rows outside a slot: the rows, the confirmed views' rows, the derived
properties and the pairs of a many-to-many relation on a shared key were all read in workspace_questions._inputs, before any slot was taken.

The check wraps what reads the rows (_readable_rows), what works a derived property out over every row (evaluate_derived), what picks a view's rows
(kept_positions) and what builds the object graph (build_graph), and runs the tests of those paths with it: none may run without a slot. What was read
into Python is let go when the slot is given back (_Later.forget), so nothing read stays while the model is asked or while a request waits for a slot."""
from __future__ import annotations

import io
import threading
import unittest
from unittest import mock

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from ontology_poc_generator import heavy_work, workspace_questions as wq

PATHS = ('tests.test_views_in_query_text', 'tests.test_derived_view_exact', 'tests.test_relations_many', 'tests.test_workspace_questions', 'tests.test_ask_in_steps',
         'tests.test_board_drafter', 'tests.test_dashboards', 'tests.test_checked_numbers', 'tests.test_outside_mcp')
WATCHED = ('_readable_rows', 'evaluate_derived', 'kept_positions', 'build_graph')


class EveryReadHoldsASlot(unittest.TestCase):
    def test_no_whole_table_is_read_without_a_slot_on_any_path_that_answers(self):
        calls, outside = {name: 0 for name in WATCHED}, []
        lock = threading.Lock()

        def watched(name, fn):
            def run(*args, **kwargs):
                with lock:
                    calls[name] += 1
                    if getattr(wq._HEAVY, 'held', None) is None:
                        outside.append((name, threading.current_thread().name))
                return fn(*args, **kwargs)
            return run
        loader = unittest.TestLoader()
        suite = unittest.TestSuite(loader.loadTestsFromName(name) for name in PATHS)
        with mock.patch.multiple(wq, **{name: watched(name, getattr(wq, name)) for name in WATCHED}):
            result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        self.assertTrue(result.wasSuccessful(), [str(t) for t, _ in result.failures + result.errors][:5])
        self.assertGreater(calls['_readable_rows'], 50, calls)
        self.assertGreater(calls['evaluate_derived'], 5, calls)
        self.assertGreater(calls['kept_positions'], 5, calls)
        self.assertEqual(outside, [], f'{len(outside)} of {sum(calls.values())} reads without a slot: {calls}')


class ReadRowsAreLetGo(unittest.TestCase):
    def test_what_was_read_in_a_slot_is_let_go_when_the_slot_is_given_back(self):
        heavy_work.GATE = heavy_work.Gate(slots=1, queue=0, wait=0.1)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        read = []
        later = wq._Later(lambda: read.append(1) or [(1, {'a': '1'})])
        with wq._heavy():
            self.assertEqual(list(later), [(1, {'a': '1'})])
            self.assertEqual(len(later), 1)   # read once while the slot is held
            self.assertEqual(read, [1])
        self.assertIsNone(later._got)   # let go with the slot
        with wq._heavy():
            self.assertEqual(len(later), 1)   # read again in the next slot
        self.assertEqual(read, [1, 1])

    def test_inside_a_kept_slot_the_first_slot_taken_is_kept_until_the_end(self):
        heavy_work.GATE = gate = heavy_work.Gate(slots=1, queue=0, wait=0.1)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        later = wq._Later(lambda: [1])
        with wq._kept_slot():
            self.assertEqual(gate.running(), 0)   # nothing taken yet: the model may be asked
            with wq._heavy():
                list(later)
            self.assertEqual(gate.running(), 1)   # the answer's slot stays for what comes after it
            self.assertEqual(later._got, [1])
            with wq._heavy():
                self.assertEqual(gate.running(), 1)
        self.assertEqual(gate.running(), 0)
        self.assertIsNone(later._got)


if __name__ == '__main__':
    unittest.main()
