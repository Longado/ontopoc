"""The explorer's field list (card G6 step 2, slice 6): the values a filter can be picked from, read for every field with at most OPTION_LIMIT values in one
statement over the rows the person may read, where each field took a statement of its own.

Which fields go into the one statement is chosen by the import profile ("column".distinct_count, the distinct stored values of the whole table): the
distinct values one person reads (row_text of a value, over their rows) are never more. The profile only chooses the statement, never the answer: a field the
statement finds more values in than OPTION_LIMIT gets no options, as it did, and a field whose values hold a NaN is read in the order of its rows, as it
was. Every writer of a dataset version keeps the profile an upper bound, checked at the moment each version is written: the upload (FieldList's own
world), and in WriterBound a pull, a pipeline output and a write-back through an action (a dbt import writes no rows)."""
from __future__ import annotations

import json
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import accounts, explorer, query_sql, workspace_store
from ontology_poc_generator.reader_rows import whole_marker
from ontology_poc_generator.workspace_store import _quote, open_workspace
from tests import test_query_sql as world


class _Bound:
    """workspace_store.import_records, checked: after each version is written (inside the writer's own transaction), each column's distinct stored values,
    and the distinct values a page reads of them (explorer._row_text), are no more than its profile says."""

    def __init__(self):
        self.real, self.origins, self.broken = workspace_store.import_records, [], []

    def __call__(self, conn, name, records, origin, *args, **kwargs):
        dataset = self.real(conn, name, records, origin, *args, **kwargs)
        self.origins.append(origin)
        table = _quote(dataset['table_name'])
        read = f'{table} {whole_marker(dataset, "write")}'   # the version this write makes: read in that write (reader_probe WHOLE_DATA_SITES)
        for column, distinct in conn.execute('SELECT name, distinct_count FROM "column" WHERE dataset_id = ?', (dataset['id'],)).fetchall():
            values = [v for (v,) in conn.execute(f'SELECT DISTINCT {_quote(column)} FROM {read} WHERE {_quote(column)} IS NOT NULL')]
            shown = {t for v in values if (t := explorer._row_text(v)) is not None}
            if len(values) > distinct or len(shown) > distinct:
                self.broken.append((origin, name, column, distinct, len(values), len(shown)))
        return dataset


class WriterBound(unittest.TestCase):
    """Each writer's own test, run with import_records checked; the upload is FieldList's world, uploaded under the same check."""

    def ran(self, test_id: str) -> _Bound:
        bound = _Bound()
        with mock.patch.object(workspace_store, 'import_records', bound):
            result = unittest.TestResult()
            unittest.TestLoader().loadTestsFromName(test_id).run(result)
        self.assertEqual(result.failures + result.errors, [], test_id)
        self.assertEqual(bound.broken, [])
        return bound

    def test_a_pull_keeps_the_profile_an_upper_bound(self):
        got = self.ran('tests.test_sources.SourceServerTests.test_a_scheduled_pull_that_shifts_the_status_codes_sends_the_confirmed_meanings_back_for_another_look')
        self.assertTrue(any(o.startswith('source:') for o in got.origins), got.origins)

    def test_a_pipeline_output_keeps_the_profile_an_upper_bound(self):
        got = self.ran('tests.test_pipeline_server.PipelineServerTests.test_a_left_join_of_orders_to_tickets_has_169_rows_and_the_run_names_the_customer_whose_total_is_counted_twice')
        self.assertTrue(any(o.startswith('pipeline:') for o in got.origins), got.origins)

    def test_a_write_back_through_an_action_keeps_the_profile_an_upper_bound(self):
        got = self.ran('tests.test_action_kinds.KindTests.test_a_create_action_adds_the_object_only_after_another_builder_approves')
        self.assertTrue(any(o.startswith('action:') for o in got.origins), got.origins)

    def test_a_dbt_import_writes_no_rows(self):
        got = self.ran('tests.test_dbt_import.DbtImportTests.test_apply_puts_them_forward_as_the_form_would_marked_as_imported_and_a_second_import_adds_nothing')
        self.assertFalse(any(o.startswith(('pipeline:', 'action:', 'source:')) or o == 'dbt' for o in got.origins), got.origins)


def outcome(read):
    """What a reading gives, or the error it stops on: a stored value that is not UTF-8 stops either reading (which column is met first may differ)."""
    try:
        return read()
    except sqlite3.OperationalError as exc:
        return {'error': str(exc).split(' column ')[0]}


class FieldList(world.QueryWorld):
    test_query_and_qa_answer_as_the_python_engine_does = None

    @classmethod
    def setUpClass(cls):
        """test_query_sql's regex-worker start budget (its setUpModule), held for this class itself: WriterBound runs other modules' tests inside this
        one, and their module tear-down would end a module-level patch before this class runs."""
        super().setUpClass()
        cls.enterClassContext(mock.patch.object(world.pipeline_regex, 'BUDGET_PREVIEW', world.INCIDENTAL_PATTERN_BUDGET))

    def options_each(self, conn, user, english):
        """Every field's options as _options reads them one field at a time (the reading before this slice)."""
        frame = explorer._frame(conn, user, english)
        return {f['key']: (None if f.get('ai_text') else explorer._options(conn, frame, f)) for f in frame['fields']}

    def test_the_fields_with_few_values_are_read_in_one_statement_and_give_the_options_one_at_a_time_gives(self):
        """Uploaded under _Bound (the upload keeps the profile an upper bound); then, for each person and state, the options of one statement are those
        of one statement per field, and each field-list read is counted once in SQL."""
        with self.service() as (base, out):
            bound = _Bound()
            with mock.patch.object(workspace_store, 'import_records', bound):
                ids = self.build(base)
            self.assertIn('upload', bound.origins)
            self.assertEqual(bound.broken, [])
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                askers = [None, *(accounts.get_user(conn, ids[u]) for u in ('ann', 'rita', 'esme', 'hank', 'vic'))]
                table, dataset_id = conn.execute("SELECT d.table_name, d.id FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id WHERE d.name = 'things'").fetchone()
                profile = dict(conn.execute('SELECT name, distinct_count FROM "column" WHERE dataset_id = ?', (dataset_id,)).fetchall())
                for state in ('as uploaded', 'stale profile', 'odd'):
                    if state == 'stale profile':   # values written in place: the profile no longer bounds them (no writer does this; the answer holds all the same)
                        self.made_values(conn, 1209)
                    elif state == 'odd':
                        self.made_values(conn, 1213, odd_bytes='and text')
                    for user in askers:
                        seen, counted = [], query_sql.counts()['in_sql'].get('field_list', 0)
                        conn.set_trace_callback(seen.append)
                        try:
                            with mock.patch.object(explorer, 'list_views', lambda *a: []):   # a view's check on the team's data stops on a value that is not UTF-8 itself
                                meta = outcome(lambda: explorer.explore_meta(conn, user, 'thing'))
                        finally:
                            conn.set_trace_callback(None)
                        each = outcome(lambda: self.options_each(conn, user, 'thing'))
                        got = meta if 'error' in meta else {f['key']: f['options'] for f in meta['fields']}
                        self.assertEqual(json.dumps(got, ensure_ascii=False), json.dumps(each, ensure_ascii=False), (state, user and user['username']))
                        if state == 'as uploaded':   # one statement for the fields the profile says have few values, one each for the others
                            self.assertEqual(query_sql.counts()['in_sql'].get('field_list', 0), counted + 1)
                            many = [f['key'] for f in meta['fields'] if not f['derived'] and profile[f['key']] > explorer.OPTION_LIMIT]
                            reads = [s for s in seen if table in s and 'DISTINCT' in s and 'MIN(' not in s]
                            self.assertEqual(len(reads), 1 + len(many), (user and user['username'], many, [r[:80] for r in reads]))
                            self.assertLess(len(many), len([f for f in meta['fields'] if not f['derived']]) - 1)
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
