"""G6.2b second review: everything that reads a whole table into Python does so while its thread holds a slot of heavy_work, on every path that reads rows
for an answer: OntoPoc Query, an ask (a structured query, OntoPoc Query text, a plan in steps), an answer worked out again, a board and its draft, a needed
question, a checked number, an outside tool. The review found 31 of 69 reads of rows outside a slot: the rows, the confirmed views' rows, the derived
properties and the pairs of a many-to-many relation on a shared key were all read in workspace_questions._inputs, before any slot was taken.

The check wraps what reads the rows (_readable_rows), what works a derived property out over every row (evaluate_derived), what picks a view's rows
(kept_positions) and what builds the object graph (build_graph), and runs the tests of those paths with it: none may run without a slot. What was read
into Python is let go when the slot is given back (_Later.forget), so nothing read stays while the model is asked or while a request waits for a slot.

Third review: the same holds on every route (EveryRouteReadHoldsASlot), with the readers of whole tables the older surfaces use wrapped too.

These checks ran as two tests that ran the tests of 33 modules a second time under the watch (214 s of 1,245 s of the suite on 2026-12-09); they are now on
around those modules' own classes as the suite runs them (tests/heavy_probe.py, turned on by tests/__init__.py), and the tests here check the probe."""
from __future__ import annotations

import collections
import contextlib
import io
import threading
import unittest
from unittest import mock

import tests  # noqa: F401  the package turns check D-1 and the heavy-work probe on (tests/__init__.py)
from ontology_poc_generator import heavy_work, workspace_questions as wq
from tests import heavy_probe
from tests.heavy_probe import PATHS, ROUTES, ProbeFailure

# One or two tests of each route module that between them read through every wrapped reader during a request, ask a model after a read and read through
# workspace_questions' own readers on a path that answers (found by running every module of ROUTES under the probe and listing what each test read).
SAMPLE = ('tests.test_type_meaning_draft.MeaningsDraftTests.test_only_the_types_own_code_columns_are_described_to_the_model',   # dataset_records, then the model
          'tests.test_object_types.ActionTests.test_a_person_under_a_row_rule_confirms_nothing_and_reads_no_count_of_the_whole_data',   # visible_rows
          'tests.test_action_kinds.KindTests.test_a_create_that_asks_for_the_key_alone_needs_no_values',   # object_actions._find
          'tests.test_object_types.ObjectTypeTests.test_a_views_visibility_follows_its_type_and_the_queue_lists_it_for_the_builder_who_can_confirm',   # view_summary
          'tests.test_ai_property.AiPropertyTests.test_7_qa_over_an_unconfirmed_ai_property_is_refused_and_labelled',   # derived_properties.evaluate
          'tests.test_ai_property.ReviewFollowUpTests.test_failed_rows_are_retried_at_most_once_per_data_version',   # a batch of model calls after a read
          'tests.test_published_functions.PublishingTests.test_an_unconfirmed_input_is_refused_by_name_when_it_is_tried_published_or_called',   # read_input, _fetch
          'tests.test_relations_many.SharedKeyManyToManyTests.test_a_sum_across_a_shared_key_many_to_many_is_flagged',   # PATHS: _readable_rows
          'tests.test_derived_view_exact.OrphanRowTests.test_when_every_order_has_its_customer_the_property_still_answers',   # PATHS: evaluate_derived
          'tests.test_checked_numbers.AnswerCheckTests.test_a_checked_answer_whose_view_left_the_askers_scope_refuses_and_is_never_worked_out_over_more_rows',
          # PATHS: kept_positions, which a latest-per-key view still reads in Python (a filter or derived view is a row condition in SQLite: G6 step 2)
          'tests.test_workspace_questions.QuestionTests.test_latest_views_answer_the_latest_snapshot_and_the_latest_commitment_and_the_numbers_are_those_counted_by_hand')


def _run(names) -> tuple:
    """The tests named run as the suite runs them (the probe on around their classes); what they read, as the probes saw it."""
    del heavy_probe.LAST[:]
    suite = unittest.TestSuite(unittest.TestLoader().loadTestsFromName(name) for name in names)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    counts, paths = collections.Counter(), collections.Counter()
    for probe in heavy_probe.LAST:
        counts.update(probe.counts)
        paths.update(probe.paths_counts)
    return result, counts, paths


def _said(result) -> str:
    return ' | '.join(text for _, text in result.failures + result.errors)


class EveryRouteReadHoldsASlot(unittest.TestCase):
    """The second to fourth reviews' checks (tests/heavy_probe.py) are on around every class of every module of ROUTES as the suite runs them: during a request
    no whole table is read without a slot, no statement hands Python more than a page of a dataset's rows outside one, no model is asked while the request
    holds one, and on the paths that answer (PATHS) no read through workspace_questions' readers is made without one on any thread. Each test of those modules
    fails when its own run breaks one. Here: the probe covers every one of them, sees every reader it wraps read, and fails when what it guards is taken out."""

    def test_the_probe_is_on_around_every_class_of_every_route_module(self):
        import tests as package
        self.assertIs(unittest.suite.TestSuite._handleClassSetUp, package._probe_class)
        self.assertIs(unittest.suite.TestSuite._tearDownPreviousClass, package._probe_end_class)
        self.assertIs(unittest.TestCase.run, package._probe_test)
        self.assertEqual(len(set(ROUTES)), len(ROUTES))
        self.assertTrue(set(PATHS) <= set(ROUTES))
        loader = unittest.TestLoader()
        for name in ROUTES:
            classes = {type(t) for t in _flatten(loader.loadTestsFromName(name))}
            self.assertTrue(classes, name)
            for cls in classes:
                self.assertTrue(heavy_probe.probed(cls), (name, cls))
                self.assertTrue(heavy_probe.probed(type(cls.__name__, (), {'__module__': name.split('.', 1)[1]})), name)   # as discover -s tests names it
        self.assertFalse(heavy_probe.probed(type(self)))

    def test_a_thread_a_test_started_is_the_tests_own_however_the_module_was_loaded(self):
        def target():
            pass
        for module in ('tests.test_action_chains', 'test_action_chains'):   # loaded by name, and by discover -s tests (as CI runs the suite)
            target.__module__ = module
            self.assertTrue(heavy_probe._a_tests_own(threading.Thread(target=target)), module)
        target.__module__ = 'ontology_poc_generator.object_actions'
        self.assertFalse(heavy_probe._a_tests_own(threading.Thread(target=target)))

    def test_the_probe_sees_every_reader_read_and_a_model_asked(self):
        result, counts, paths = _run(SAMPLE)
        self.assertTrue(result.wasSuccessful(), _said(result)[:3000])
        for label in ('workspace_store.dataset_records', 'object_types.visible_rows', 'object_actions._find', 'object_views.view_summary', 'derived_properties.evaluate',
                      'explorer._fetch', 'published_functions.read_input'):
            self.assertGreater(counts.get(label, 0), 0, (label, counts))
        for name in ('_readable_rows', 'evaluate_derived', 'kept_positions'):
            self.assertGreater(paths.get(name, 0), 0, (name, paths))

    def test_a_read_without_a_slot_fails_the_test_that_made_it(self):
        with mock.patch.object(heavy_work, 'need', lambda: None):   # the reads of a request take no slot
            result, counts, _ = _run(SAMPLE)
        said = _said(result)
        self.assertFalse(result.wasSuccessful())
        self.assertIn(ProbeFailure.__name__, said)
        self.assertIn('reads of a whole table during a request without a slot', said)
        self.assertIn('statements on a dataset table that handed more than', said)   # the cursor's count, which needs no list of readers

    def test_a_model_asked_while_the_request_holds_a_slot_fails(self):
        with mock.patch.object(heavy_work, 'before_model', lambda: None):   # the slot a read took is kept while the model answers
            result, _, _ = _run(SAMPLE)
        self.assertIn('a model was asked, from some thread, while the request it works for held a slot', _said(result))

    def test_a_read_on_a_path_that_answers_without_a_slot_fails_on_any_thread(self):
        @contextlib.contextmanager
        def no_slot(*args, **kwargs):
            yield
        with mock.patch.object(wq, '_heavy', no_slot), mock.patch.object(heavy_work, 'need', lambda: None):
            result, _, _ = _run([name for name in SAMPLE if name.rsplit('.', 2)[0] in PATHS])
        self.assertIn('reads through workspace_questions without a slot', _said(result))


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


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
