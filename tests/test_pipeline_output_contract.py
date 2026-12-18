"""What a pipeline's output does to the data it writes to (stage 7 item B, slice 1): the `write` field of an output (replace, the default; upsert; append), the failed run
that keeps the previous rows, and the replace that is one switch. Invented data only. Counts are taken here with plain SQL or plain loops, not from the code under test."""
import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ontology_poc_generator import lang, workspace_pipelines as wp
from ontology_poc_generator.pipeline_funcs import register
from ontology_poc_generator.workspace_pipelines import create_pipeline, diff_specs, output_states, run_detail, run_now, update_pipeline
from ontology_poc_generator.workspace_store import apply_upload, current_dataset, dataset_records, import_records, open_workspace, plan_upload, records_sha256
from ontology_poc_generator.object_types import TypeRefused


def rows_of(n: int, start: int = 0) -> list[dict]:
    return [{'id': f'k{i:05d}', 'name': f'name {i}', 'qty': str(i % 50)} for i in range(start, start + n)]


def spec_of(write=None, *, key=('id',), columns=None, name='out', extra=()):
    out = {'id': 'out', 'type': 'output', 'from': 'in', 'name': name, **({'key': {'columns': list(key)}} if key else {}), **({'write': write} if write else {}),
           **({'columns': columns} if columns else {})}
    return {'steps': [{'id': 'in', 'type': 'input', 'dataset': 'src'}, out, *extra]}


class ContractCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / 'ws.sqlite'
        self.conn = open_workspace(self.path)
        register(self.conn)
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.close)
        self.source(rows_of(10))

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def source(self, rows):
        return import_records(self.conn, 'src', rows, 't', records_sha256(rows))

    def make(self, spec, name='p'):
        return create_pipeline(self.conn, {'name': name, 'description': 'd', 'spec': spec}, 'ann', None)

    def change(self, spec, name='p'):
        version = self.conn.execute('SELECT version FROM element_state WHERE element_id = ?', (f'pipeline:{name}',)).fetchone()[0]
        return update_pipeline(self.conn, {'id': name, 'version': version, 'spec': spec}, 'ann', None)

    def go(self, name='p', **payload):
        return run_now(self.conn, self.conn, {'id': name, **payload}, 'ann', None)

    def person(self, dataset, rows, key='id', who='bob'):
        """A person's update by key, as an upload makes it."""
        plan = plan_upload(self.conn, dataset, rows, mode='update_by_key', key_columns=[key])
        done = apply_upload(self.conn, plan, who)
        self.conn.commit()
        return done

    def state(self, name='out'):
        cur = current_dataset(self.conn, name)
        if cur is None:
            return None
        body = self.conn.execute(f'SELECT * FROM "{cur["table_name"]}"').fetchall()
        return {'id': cur['id'], 'version': cur['version'], 'rows': len(body), 'hash': hashlib.sha256(json.dumps(body).encode()).hexdigest()}

    def stored(self, name='out'):
        return dataset_records(self.conn, current_dataset(self.conn, name))

    def versions(self, name='out'):
        return self.conn.execute('SELECT COUNT(*) FROM dataset WHERE name = ?', (name,)).fetchone()[0]

    def tables(self):
        return sorted(r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'ds\\_%' ESCAPE '\\'"))

    def english(self):
        token = lang.use('en')
        self.addCleanup(lang._LANG.reset, token)


class FailureKeepsRows(ContractCase):
    """Characterisation: a run that fails anywhere leaves the previous version, its rows and the tables as they were."""

    def failing_run(self):
        """A run that must fail with the output, its rows and the stored tables as they were just before it."""
        before, tables = self.state(), self.tables()
        run = self.go()
        self.assertEqual(run['status'], 'failed', run)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.tables(), tables)
        return run

    def test_each_failure_point_keeps_the_previous_version(self):
        self.make(spec_of())
        self.assertEqual(self.go()['status'], 'success')
        # (a) no rows
        self.source([{'id': 'x', 'name': 'x', 'qty': '1'}])
        self.change({'steps': [{'id': 'in', 'type': 'input', 'dataset': 'src'},
                               {'id': 'f', 'type': 'transform', 'from': 'in', 'operators': [{'op': 'filter', 'where': {'column': 'qty', 'cmp': 'gt', 'value': 1000}}]},
                               {'id': 'out', 'type': 'output', 'from': 'f', 'name': 'out', 'key': {'columns': ['id']}}]})
        self.failing_run()
        # (b) a key that repeats
        self.source([{'id': 'a', 'name': 'x', 'qty': '1'}, {'id': 'a', 'name': 'y', 'qty': '2'}])
        self.change(spec_of())
        self.failing_run()
        # (d) a column the dataset has is missing
        self.source(rows_of(10))
        self.change(spec_of(columns=['id', 'name']))
        self.failing_run()
        # (e) the second of two outputs fails
        self.source([{**r, 'qty': '1'} for r in rows_of(10)])
        second = {'id': 'out2', 'type': 'output', 'from': 'in', 'name': 'out2', 'key': {'columns': ['qty']}}
        self.change(spec_of(extra=[second]))
        self.failing_run()
        self.assertIsNone(self.state('out2'))

    def test_an_exception_inside_the_write_of_the_second_output_takes_the_first_back(self):
        second = {'id': 'out2', 'type': 'output', 'from': 'in', 'name': 'out2', 'key': {'columns': ['id']}}
        self.make(spec_of(extra=[second]))
        self.assertEqual(self.go()['status'], 'success')
        self.source(rows_of(10, 100))
        before, before2, tables = self.state(), self.state('out2'), self.tables()
        real, calls = wp.apply_upload, []

        def flaky(*a, **k):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError('the disk said no')
            return real(*a, **k)
        with mock.patch.object(wp, 'apply_upload', flaky), self.assertRaises(RuntimeError):
            self.go()
        self.assertEqual((self.state(), self.state('out2'), self.tables()), (before, before2, tables))
        self.assertEqual(self.conn.execute("SELECT status FROM pipeline_run ORDER BY id DESC LIMIT 1").fetchone()[0], 'failed')

    def test_killed_between_outputs_leaves_nothing(self):
        second = {'id': 'out2', 'type': 'output', 'from': 'in', 'name': 'out2', 'key': {'columns': ['id']}}
        self.make(spec_of(extra=[second]))
        self.assertEqual(self.go()['status'], 'success')
        before, count = self.state(), self.conn.execute('SELECT COUNT(*) FROM dataset').fetchone()[0]
        self.source(rows_of(10, 100))
        count += 1   # the new version of the source
        real, calls = wp.apply_upload, []

        def dies(*a, **k):
            calls.append(1)
            if len(calls) == 2:
                self.conn.close()   # the process goes between the outputs
                raise RuntimeError('killed')
            return real(*a, **k)
        with mock.patch.object(wp, 'apply_upload', dies), self.assertRaises(Exception):
            self.go()
        self.conn = open_workspace(self.path)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM dataset').fetchone()[0], count)

    def test_a_failed_run_says_the_previous_rows_were_kept(self):
        self.make(spec_of())
        self.go()
        before = self.state()
        self.source([{'id': 'a', 'name': 'x', 'qty': '1'}, {'id': 'a', 'name': 'y', 'qty': '2'}])
        run = self.go()
        self.assertEqual(run['status'], 'failed')
        self.assertEqual(run['kept'], [{'dataset': 'out', 'version': before['version'], 'rows': 10}])
        self.assertIn('第 1 版仍是当前版本，10 行，没有变化', run['kept_text'][0])
        self.english()
        self.assertIn('Version 1 is still current, 10 rows, unchanged', run_detail(self.conn, 'p', run['id'], None)['kept_text'][0])
        self.assertNotIn('kept', run_detail(self.conn, 'p', self.conn.execute("SELECT MIN(id) FROM pipeline_run").fetchone()[0], None))   # a success is as before


class ReplaceIsOneSwitch(ContractCase):
    def test_a_reader_sees_the_old_version_or_the_new_never_none_never_a_mix(self):
        big = rows_of(20000)
        self.source(big)
        self.make(spec_of())
        self.assertEqual(self.go()['status'], 'success')
        self.source([{**r, 'name': 'new ' + r['name']} for r in big])
        seen, stop = set(), threading.Event()

        def poll():
            reader = sqlite3.connect(self.path, timeout=30)
            while not stop.is_set():
                seen.add(reader.execute("SELECT d.version, d.rows_stored FROM dataset d WHERE d.id = (SELECT dataset_id FROM current_dataset WHERE name = 'out')").fetchone())
            reader.close()
        thread = threading.Thread(target=poll)
        thread.start()
        try:
            self.assertEqual(self.go()['status'], 'success')
        finally:
            stop.set()
            thread.join()
        self.assertNotIn(None, seen)
        self.assertLessEqual(seen, {(1, 20000), (2, 20000)})
        self.assertEqual(self.state()['version'], 2)


class WriteField(ContractCase):
    def test_replace_is_the_default_and_a_definition_without_write_keeps_its_bytes(self):
        self.make(spec_of())
        self.assertNotIn('write', json.dumps(spec_of()))
        self.go()
        self.source(rows_of(8))   # two rows gone
        self.assertEqual(self.go()['status'], 'success')
        self.assertEqual(self.state()['rows'], 8)

    def test_the_first_run_of_any_mode_creates_the_dataset(self):
        for mode in ('upsert', 'append'):
            with self.subTest(mode):
                self.make(spec_of(mode, name=f'out_{mode}'), name=f'p_{mode}')
                run = self.go(f'p_{mode}')
                self.assertEqual(run['status'], 'success', run)
                self.assertEqual(self.state(f'out_{mode}')['rows'], 10)

    def test_upsert_needs_a_key_and_a_known_write_value_in_both_languages(self):
        for bad, key, zh, en in ((None, None, None, None), ('upsert', None, '按主键更新', 'needs a key'), ('merge', ('id',), '只能是', 'must be')):
            if bad is None:
                continue
            with self.subTest(bad):
                with self.assertRaises(TypeRefused) as caught:
                    self.make(spec_of(bad, key=key, name=f'o1_{bad}'), name=f'bad_{bad}_{bool(key)}')
                self.assertIn(zh, str(caught.exception))
                self.english()
                with self.assertRaises(TypeRefused) as caught:
                    self.make(spec_of(bad, key=key, name=f'o2_{bad}'), name=f'bad2_{bad}_{bool(key)}')
                self.assertIn(en, str(caught.exception))
                lang._LANG.set('zh')

    def test_changing_write_is_a_definition_change_that_shows_in_the_diff(self):
        self.make(spec_of())
        before = self.conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', ('pipeline:p',)).fetchone()[0]
        result = self.change(spec_of('upsert'))
        self.assertTrue(result['changed'])
        self.assertEqual(result['definition_version'], 2)
        shown = diff_specs(json.loads(before)['spec'], spec_of('upsert'))
        self.assertEqual([(d['id'], d['change'], d['after'].get('write')) for d in shown], [('out', 'MOD', 'upsert')])

    def test_the_key_must_be_the_declared_key(self):
        self.make(spec_of(), name='first')
        self.go('first')
        # an object type on the output that declares the key (id): an upsert on another key is refused, in both languages
        self.declare('out', ['id'])
        with self.assertRaises(TypeRefused) as caught:
            self.change(spec_of('upsert', key=('name',)), 'first')
        self.assertIn('主键', str(caught.exception))
        self.english()
        with self.assertRaises(TypeRefused) as caught:
            self.change(spec_of('append', key=('name',)), 'first')
        self.assertIn('declare the key', str(caught.exception))

    def declare(self, dataset, key):
        content = json.dumps({'name': 't', 'dataset': dataset, 'key': key, 'properties': []})
        self.conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES ('objtype:t', 'confirmed', 1, ?)", (content,))
        self.conn.execute("INSERT INTO element_dep(element_id, depends_on) VALUES ('objtype:t', ?)", (f'dataset:{dataset}',))
        self.conn.commit()


class Upsert(ContractCase):
    def test_upsert_updates_carried_columns_and_keeps_the_rest(self):
        base = rows_of(2000)
        self.source(base)
        self.make(spec_of('upsert'))
        self.assertEqual(self.go()['status'], 'success')
        # people: a column of their own on 200 rows, three rows of their own
        self.person('out', [{'id': r['id'], 'note': 'seen'} for r in base[:200]])
        self.person('out', [{'id': f'own{i}', 'name': 'ours', 'qty': '1'} for i in range(3)])
        # the source: 5 rows gone, one value changed, one new row
        changed = [{**r, 'qty': '99'} if r['id'] == 'k01000' else r for r in base[5:]] + [{'id': 'new1', 'name': 'n', 'qty': '5'}]
        self.source(changed)
        run = self.go()
        self.assertEqual(run['status'], 'success', run)
        got = {r['id']: r for r in self.stored()}
        self.assertEqual(sum(1 for r in got.values() if r.get('note') == 'seen'), 200)
        self.assertEqual(sum(1 for k in got if k.startswith('own')), 3)
        self.assertTrue(all(f'k{i:05d}' in got for i in range(5)))   # the source dropped them, they stay
        self.assertEqual(got['k01000']['qty'], '99')
        self.assertIn('new1', got)
        self.assertEqual(len(got), 2000 + 3 + 1)

    def test_keys_are_matched_as_an_upload_matches_them(self):
        self.source([{'id': '3', 'name': 'three', 'qty': '1'}])
        self.make(spec_of('upsert'))
        self.go()
        self.source([{'id': '3.00', 'name': 'three again', 'qty': '1'}])
        self.assertEqual(self.go()['status'], 'success')
        self.assertEqual([r['name'] for r in self.stored()], ['three again'])   # one row: 3 and 3.00 are one key

    def test_a_null_from_the_run_is_written(self):
        self.source([{'id': 'a', 'name': 'x', 'qty': '1'}, {'id': 'b', 'name': 'y', 'qty': '2'}])
        self.make(spec_of('upsert'))
        self.go()
        self.source([{'id': 'a', 'name': '', 'qty': '1'}, {'id': 'b', 'name': 'y', 'qty': '2'}])
        self.assertEqual(self.go()['status'], 'success')
        self.assertIn(dict(zip(('id', 'name', 'qty'), ('a', None, '1'))), [{k: (v or None) for k, v in r.items()} for r in self.stored()])

    def test_uploads_keep_a_blank_that_leaves_the_stored_cell(self):
        self.source([{'id': 'a', 'name': 'x', 'qty': '1'}])
        self.person('src', [{'id': 'a', 'name': '', 'qty': '1'}])
        self.assertEqual(dataset_records(self.conn, current_dataset(self.conn, 'src'))[0]['name'], 'x')

    def test_an_upsert_of_unchanged_data_writes_no_version_for_every_column_type(self):
        rows = [{'id': 'a', 'n': '3', 'd': '2026-01-05', 'x': '2.50', 'ok': 'true', 'e': '', 'w': '3.0'},
                {'id': 'b', 'n': '4', 'd': '2026-02-07', 'x': '1.25', 'ok': 'false', 'e': '', 'w': 'z'}]
        self.source(rows)
        self.make(spec_of('upsert'))
        self.go()
        count = self.versions()
        for _ in range(10):
            self.assertEqual(self.go()['status'], 'success')
        self.assertEqual(self.versions(), count)

    def test_an_empty_run_is_a_no_op_for_upsert_and_append_and_still_refused_for_replace(self):
        empty = [{'id': 'a', 'name': 'x', 'qty': '1'}]
        for mode, expect in (('upsert', 'success'), ('append', 'success'), (None, 'failed')):
            with self.subTest(mode):
                name = f'o_{mode}'
                self.source(rows_of(5))
                self.make(spec_of(mode, name=name), name=f'p_{mode}')
                self.go(f'p_{mode}')
                self.source(empty)
                self.change({'steps': [{'id': 'in', 'type': 'input', 'dataset': 'src'},
                                       {'id': 'f', 'type': 'transform', 'from': 'in', 'operators': [{'op': 'filter', 'where': {'column': 'qty', 'cmp': 'gt', 'value': 1000}}]},
                                       {'id': 'out', 'type': 'output', 'from': 'f', 'name': name, 'key': {'columns': ['id']}, **({'write': mode} if mode else {})}]}, f'p_{mode}')
                before = self.state(name)
                run = self.go(f'p_{mode}')
                self.assertEqual(run['status'], expect, run)
                self.assertEqual(self.state(name), before)

    def test_a_person_added_column_survives_upsert_and_append(self):
        for mode in ('upsert', 'append'):
            with self.subTest(mode):
                name = f'o_{mode}'
                self.source(rows_of(5))
                self.make(spec_of(mode, name=name), name=f'p_{mode}')
                self.go(f'p_{mode}')
                self.person(name, [{'id': 'k00001', 'flag': 'mine'}])
                self.source(rows_of(5, 5 if mode == 'append' else 0))
                run = self.go(f'p_{mode}')
                self.assertEqual(run['status'], 'success', run)
                self.assertEqual([r.get('flag') for r in self.stored(name) if r['id'] == 'k00001'], ['mine'])

    def test_marks_carry_by_content_in_upsert(self):
        self.source(rows_of(5))
        self.make(spec_of('upsert', columns=['id', 'name']))
        self.go()
        self.person('out', [{'id': r['id'], 'summary': f'a model wrote a long sentence about item {r["id"]} in prose'} for r in rows_of(5)])
        cur = current_dataset(self.conn, 'out')
        self.conn.execute("INSERT INTO column_mark(dataset_id, column_name, mark) VALUES (?, 'summary', 'ai')", (cur['id'],))
        self.conn.commit()
        self.source([{**r, 'name': r['name'] + '!'} for r in rows_of(5)])
        self.assertEqual(self.go()['status'], 'success')
        now = current_dataset(self.conn, 'out')
        self.assertEqual([m for (m,) in self.conn.execute("SELECT mark FROM column_mark WHERE dataset_id = ? AND column_name = 'summary'", (now['id'],))], ['ai'])

    def test_upsert_over_the_stored_cap_is_refused_with_the_number(self):
        self.make(spec_of('upsert'))
        self.go()
        with mock.patch.object(wp, 'OUTPUT_STORED_CAP', 5):
            run = self.go()
        self.assertEqual(run['status'], 'failed')
        self.assertIn('5', run['error'])
        self.assertEqual(self.state()['rows'], 10)


class Append(ContractCase):
    def test_append_adds_rows_and_refuses_a_repeated_key_writing_nothing(self):
        self.make(spec_of('append'))
        self.go()
        self.source(rows_of(5, 10))
        run = self.go()
        self.assertEqual(run['status'], 'success', run)
        self.assertEqual(self.state()['rows'], 15)
        before = self.state()
        self.source(rows_of(5, 12))   # 12, 13, 14 are here already
        run = self.go()
        self.assertEqual(run['status'], 'failed')
        self.assertIn('3', run['error'])
        self.assertIn('k00012', run['error'])
        self.assertEqual(self.state(), before)

    def test_append_without_a_key_adds_the_rows_twice(self):
        self.make(spec_of('append', key=None))
        self.go()
        self.go()
        self.assertEqual(self.state()['rows'], 20)

    def test_append_over_a_stored_dataset_above_the_per_run_cap_with_a_people_edit_is_not_held(self):
        self.make(spec_of('append'))
        self.go()   # 10 rows stored
        self.person('out', [{'id': 'k00001', 'name': 'edited'}])
        self.source(rows_of(2, 10))
        with mock.patch.object(wp, 'OUTPUT_CAP', 3):   # the stored version is above what one run may hold; the run is not
            run = self.go()
        self.assertEqual(run['status'], 'success', run)
        self.assertEqual(self.state()['rows'], 12)
        self.assertEqual([r['name'] for r in self.stored() if r['id'] == 'k00001'], ['edited'])   # nothing was rewritten of the edit


class KeyAndSchemaChanges(ContractCase):
    def test_changing_the_key_holds_the_run_for_a_one_time_replace(self):
        self.make(spec_of('upsert'))
        self.go()
        self.person('out', [{'id': 'k00001', 'name': 'edited'}])
        self.change(spec_of('upsert', key=('name',)))
        before = self.state()
        run = self.go()
        self.assertEqual(run['status'], 'failed')
        self.assertIn('主键', run['error'])
        self.assertEqual(self.state(), before)
        self.english()
        run = self.go()
        self.assertIn('key of the output "out" changed', run['error'])
        again = self.go(replace_once=True)
        self.assertEqual(again['status'], 'success', again)
        self.assertEqual(sorted(r['name'] for r in self.stored()), sorted(r['name'] for r in rows_of(10)))   # written as a replace, once
        self.assertEqual(self.go()['status'], 'success')   # and the next run merges on the new key

    def test_a_stored_version_with_a_repeated_key_is_a_held_run_with_words(self):
        self.make(spec_of('upsert'))
        self.go()
        self.person('out', [{'id': 'zz', 'name': 'a', 'qty': '1'}])
        cur = current_dataset(self.conn, 'out')
        rows = self.stored()
        rows.append({**rows[0]})   # a person's duplicate row
        plan = plan_upload(self.conn, 'out', rows, mode='overwrite')
        apply_upload(self.conn, plan, 'bob')
        self.conn.commit()
        before = self.state()
        run = self.go()
        self.assertEqual(run['status'], 'failed')
        self.assertIn('主键', run['error'])
        self.assertEqual(self.state(), before)

    def test_a_definition_that_drops_an_output_column_is_held_for_a_one_time_replace(self):
        for mode in ('upsert', 'append'):
            with self.subTest(mode):
                name = f'o_{mode}'
                self.source(rows_of(5))
                self.make(spec_of(mode, name=name), name=f'p_{mode}')
                self.go(f'p_{mode}')
                self.change(spec_of(mode, name=name, columns=['id', 'name']), f'p_{mode}')
                before = self.state(name)
                run = self.go(f'p_{mode}')
                self.assertEqual(run['status'], 'failed')
                self.assertIn('qty', run['error'])
                self.assertEqual(self.state(name), before)
                done = self.go(f'p_{mode}', replace_once=True)
                self.assertEqual(done['status'], 'success', done)
                self.assertEqual(list(self.stored(name)[0]), ['id', 'name'])


class KeylessToKeyed(ContractCase):
    def keyless(self, mode):
        self.make(spec_of('append', key=None), name='p')
        self.go()
        self.source(rows_of(5, 10))
        self.go()   # 15 rows, every id different
        self.change(spec_of(mode))

    def test_a_keyless_append_that_gets_a_key_goes_on_when_the_stored_values_are_unique_and_filled(self):
        for mode in ('upsert', 'append'):
            with self.subTest(mode):
                self.tearDown()
                self.setUp()
                self.keyless(mode)
                self.source(rows_of(5, 20))
                run = self.go()
                self.assertEqual(run['status'], 'success', run)
                self.assertEqual(self.state()['rows'], 20)

    def test_a_keyless_append_that_gets_a_key_is_held_when_the_stored_values_repeat(self):
        self.make(spec_of('append', key=None), name='p')
        self.go()
        self.go()   # the same ten rows twice
        self.change(spec_of('upsert'))
        before = self.state()
        run = self.go()
        self.assertEqual(run['status'], 'failed')
        self.assertIn('replace_once', run['error'])
        self.assertEqual(self.state(), before)
        self.assertEqual(run['hold'], [{'dataset': 'out', 'reason': 'key'}])

    def test_a_held_run_says_what_it_is_held_for_and_a_run_that_was_not_says_nothing(self):
        self.make(spec_of('append'), name='p')
        ok = self.go()
        self.assertNotIn('hold', ok)
        self.change(spec_of('append', columns=['id', 'name']))
        run = self.go()
        self.assertEqual(run['hold'], [{'dataset': 'out', 'reason': 'columns'}])
        self.assertNotIn('hold', run_detail(self.conn, 'p', ok['id'], None))


class PageLines(ContractCase):
    def test_the_page_says_what_upsert_and_append_do_and_that_edits_are_not_yet_guarded(self):
        self.make(spec_of('upsert'), name='pu')
        self.make(spec_of('append', name='o2'), name='pa')
        self.make(spec_of(name='o3'), name='pr')
        shown = {s['dataset']: s for p in ('pu', 'pa', 'pr') for s in output_states(self.conn, wp.element_row(self.conn, f'pipeline:{p}'))}
        self.assertEqual((shown['out']['write'], shown['o2']['write']), ('upsert', 'append'))
        self.assertNotIn('write', shown['o3'])   # replace: the JSON is what it was
        self.assertNotIn('write_text', shown['o3'])
        self.assertIn('按主键更新', shown['out']['write_text'])
        self.assertIn('还没有', shown['out']['write_text'])
        self.assertIn('追加', shown['o2']['write_text'])
        self.english()
        shown = {s['dataset']: s for p in ('pu', 'pa') for s in output_states(self.conn, wp.element_row(self.conn, f'pipeline:{p}'))}
        self.assertIn('Update by key (id)', shown['out']['write_text'])
        self.assertIn('not yet protected', shown['out']['write_text'])
        self.assertIn('Append (key id)', shown['o2']['write_text'])


class KeptForReaders(ContractCase):
    """What a failed run says it kept is read through what the reader may see: a dataset kept from them is not named, as if it did not exist."""

    def fail_once(self):
        self.make(spec_of(), name='p')
        self.go()
        self.source([{'id': 'a', 'name': 'x', 'qty': '1'}, {'id': 'a', 'name': 'y', 'qty': '2'}])
        return self.go()['id']

    def type_on(self, dataset, rule=True):
        content = json.dumps({'english_name': 't', 'name': 't', 'dataset': dataset, 'key': ['id'], 'properties': []})
        self.conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES ('objtype:t', 'confirmed', 1, ?)", (content,))
        self.conn.execute("INSERT INTO element_dep(element_id, depends_on) VALUES ('objtype:t', ?)", (f'dataset:{dataset}',))
        if rule:
            self.conn.execute("INSERT INTO row_rule(type_id, column_name, value, user_ids_json) VALUES ('objtype:t', 'name', 'name 1', '[7]')")
        self.conn.commit()

    def test_a_reader_kept_from_the_rows_does_not_get_kept_and_the_answer_is_the_same_as_without_the_dataset(self):
        run = self.fail_once()
        builder, admin = {'id': 5, 'role': 'builder', 'username': 'cy', 'display_name': 'Cy'}, {'id': 1, 'role': 'admin', 'username': 'ann', 'display_name': 'Ann'}
        self.assertEqual(run_detail(self.conn, 'p', run, builder)['kept'], [{'dataset': 'out', 'version': 1, 'rows': 10}])   # no rule yet
        self.type_on('out')
        said = run_detail(self.conn, 'p', run, builder)
        self.assertNotIn('kept', said)
        self.assertNotIn('kept_text', said)
        self.assertNotIn('"out"', json.dumps({k: v for k, v in said.items() if k != 'error'}))
        self.assertEqual(run_detail(self.conn, 'p', run, admin)['kept'], [{'dataset': 'out', 'version': 1, 'rows': 10}])   # whoever holds every row is told the size
        # a world where the dataset was never written: the same answer, field for field
        twin = ContractCase()
        twin.setUp()
        try:
            self.addCleanup(twin.dir.cleanup)
            twin.make(spec_of(), name='p')
            twin.source([{'id': 'a', 'name': 'x', 'qty': '1'}, {'id': 'a', 'name': 'y', 'qty': '2'}])
            gone = run_detail(twin.conn, 'p', twin.go()['id'], builder)
        finally:
            twin.conn.close()
        drop = ('id', 'started_at', 'finished_at', 'duration_ms')
        self.assertEqual({k: v for k, v in said.items() if k not in drop}, {k: v for k, v in gone.items() if k not in drop})

    def test_a_reader_kept_from_a_type_by_its_access_list_does_not_get_kept_either(self):
        run = self.fail_once()
        self.type_on('out', rule=False)
        self.conn.execute("INSERT INTO user(id, username, display_name, role, created_at) VALUES (9, 'x', 'x', 'builder', '2026-01-01')")
        from ontology_poc_generator import type_access
        type_access.set_access(self.conn, 't', [9], 'Admin')
        said = run_detail(self.conn, 'p', run, {'id': 5, 'role': 'builder', 'username': 'cy', 'display_name': 'Cy'})
        self.assertNotIn('kept', said)
        self.assertEqual(run_detail(self.conn, 'p', run, {'id': 9, 'role': 'builder', 'username': 'x', 'display_name': 'x'})['kept'][0]['rows'], 10)


class RedactedForReadersKeptFromTheOutput(KeptForReaders):
    """Security review of 84aa9e4e: a failed run's error, a successful run's outputs, and what a one-time replace leaves behind."""
    BUILDER = {'id': 5, 'role': 'builder', 'username': 'cy', 'display_name': 'Cy'}
    ADMIN = {'id': 1, 'role': 'admin', 'username': 'ann', 'display_name': 'Ann'}

    def stored_failure(self, mode, keys):
        """A run of `mode` on 'out' that fails on the data the output already holds; the stored keys are the ones given."""
        self.source([{'id': k, 'name': 'x', 'qty': '1'} for k in keys])
        self.make(spec_of(mode), name='p')
        self.go()
        if mode == 'upsert':   # a person gave the stored rows a repeated key
            rows = self.stored()
            plan = plan_upload(self.conn, 'out', [*rows, {**rows[0]}], mode='overwrite')
            apply_upload(self.conn, plan, 'bob')
            self.conn.commit()
        return self.go()

    def world(self):
        """A fresh workspace for one case."""
        other = type(self)('test_append_over_the_stored_cap_is_refused_with_the_number')
        other.setUp()
        self.addCleanup(other.close)
        self.addCleanup(other.dir.cleanup)
        return other

    def test_a_stored_data_error_does_not_tell_a_reader_kept_from_the_output_what_it_holds(self):
        said = {}
        for mode, patch in (('append', None), ('upsert', None), ('append', 'cap'), ('upsert', 'cap')):
            for keys in (['k00000', 'k00001', 'k00002'], ['z9', 'z8', 'z7']):
                with self.subTest(mode=mode, patch=patch, keys=keys[0]):
                    w = self.world()
                    w.source([{'id': k, 'name': 'x', 'qty': '1'} for k in keys])
                    w.make(spec_of(mode), name='p')
                    w.go()
                    if patch is None and mode == 'upsert':   # a person gave the stored rows a repeated key
                        rows = w.stored()
                        apply_upload(w.conn, plan_upload(w.conn, 'out', [*rows, {**rows[0]}], mode='overwrite'), 'bob')
                        w.conn.commit()
                    with mock.patch.object(wp, 'OUTPUT_STORED_CAP', 2 if patch else 1_000_000):
                        run = w.go()
                    self.assertEqual(run['status'], 'failed', run)
                    w.type_on('out')
                    full = run_detail(w.conn, 'p', run['id'], self.ADMIN)['error']
                    self.assertTrue(any(k in full for k in keys) or '3' in full, full)   # an admin reads the detail
                    cy = run_detail(w.conn, 'p', run['id'], self.BUILDER)['error']
                    for k in keys:
                        self.assertNotIn(k, cy)
                    self.assertNotRegex(cy, r'\d')   # no count, no row number
                    said.setdefault((mode, patch), set()).add(cy)
        self.assertTrue(all(len(v) == 1 for v in said.values()), said)   # the same words whatever the stored data was

    def test_a_held_runs_words_do_not_name_the_output_or_its_columns_to_a_reader_kept_from_it(self):
        said = set()
        for column in ('qty', 'amount'):
            for mode_change in ('columns', 'key'):
                with self.subTest(column=column, held=mode_change):
                    w = self.world()
                    w.source([{'id': f'k{i}', 'name': f'n{i}', column: str(i)} for i in range(5)])
                    w.make(spec_of('append'), name='p')
                    w.go()
                    w.change(spec_of('append', columns=['id', 'name']) if mode_change == 'columns' else spec_of('append', key=('name',)))
                    run = w.go()
                    self.assertEqual(run['status'], 'failed', run)
                    self.assertTrue(run['hold'])
                    w.type_on('out')
                    admin = run_detail(w.conn, 'p', run['id'], self.ADMIN)
                    self.assertTrue(admin['hold'] and ('out' in admin['error']))   # whoever may see the output reads the detail
                    cy = run_detail(w.conn, 'p', run['id'], self.BUILDER)
                    self.assertNotIn('hold', cy)
                    for word in ('out', column, 'name', 'replace_once'):
                        self.assertNotIn(word, cy['error'])
                    said.add(cy['error'])
        self.assertEqual(len(said), 1, said)

    def test_a_successful_runs_outputs_leave_out_a_dataset_kept_from_the_reader(self):
        self.make(spec_of(), name='p')
        run = self.go()
        self.assertEqual([o['dataset'] for o in run_detail(self.conn, 'p', run['id'], self.BUILDER)['outputs']], ['out'])
        self.type_on('out')
        self.assertEqual(run_detail(self.conn, 'p', run['id'], self.BUILDER)['outputs'], [])
        self.assertNotIn('"out"', json.dumps(run_detail(self.conn, 'p', run['id'], self.BUILDER)['outputs']))
        self.assertEqual([o['dataset'] for o in run_detail(self.conn, 'p', run['id'], self.ADMIN)['outputs']], ['out'])

    def test_a_one_time_replace_is_noted_in_the_run_the_version_and_the_audit_with_who_sent_it(self):
        self.make(spec_of('upsert'))
        self.go()
        self.change(spec_of('upsert', key=('name',)))
        self.source([{**r, 'qty': '7'} for r in rows_of(10)])   # a changed result, or the replace writes no version
        run = self.go(replace_once=True)
        self.assertEqual(run['status'], 'success', run)
        self.assertEqual([o.get('replace_once') for o in run['outputs']], [True])
        changes = json.loads(self.conn.execute('SELECT changes_json FROM dataset WHERE id = ?', (current_dataset(self.conn, 'out')['id'],)).fetchone()[0])
        self.assertEqual(changes['pipeline']['replace_once'], 'ann')
        lines = [json.loads(a) for (a,) in self.conn.execute("SELECT after_json FROM log WHERE change = 'run' AND element_id = 'pipeline:p'")]
        self.assertEqual([l.get('replace_once') for l in lines if l.get('run') == run['id']], ['ann'])

    def test_append_over_the_stored_cap_is_refused_with_the_number(self):
        self.make(spec_of('append'))
        self.go()
        with mock.patch.object(wp, 'OUTPUT_STORED_CAP', 5):
            self.source(rows_of(5, 10))
            run = self.go()
        self.assertEqual(run['status'], 'failed')
        self.assertIn('5', run['error'])
        self.assertEqual(self.state()['rows'], 10)


from tests import test_dataset_rights as rights_cases   # the module, so its test classes are not collected a second time here
from tests.test_sources import COLUMNS


class ScheduledFailure(rights_cases.DatasetRightsCase):
    """A scheduled run of an output that updates by key or appends, which fails: nothing is written, the schedule shows it failed, the pipeline is not confirmed away."""

    def scheduled(self, base, write, name):
        team, ids = self.world(base, listed=False)
        ann, bob = team['ann'], team['bob']
        spec = {'steps': [{'id': 'o', 'type': 'input', 'dataset': '订单'}, {'id': 'out', 'type': 'output', 'from': 'o', 'name': name, 'write': write, 'key': {'columns': ['订单号']}}]}
        self.ok(ann.post('/api/workspace/pipelines', {'name': name, 'description': 'orders as they are', 'spec': spec}))
        self.assertEqual(self.ok(ann.post('/api/workspace/pipelines/run', {'id': name}))['status'], 'success')
        shown = self.ok(bob.get(f'/api/workspace/pipelines/{name}'))
        self.ok(bob.post('/api/workspace/pipelines/confirm', {'id': name, 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}))   # a second person confirms
        self.ok(ann.post('/api/workspace/schedules', {'name': f'{name} after orders', 'kind': 'pipeline', 'target': name, 'cadence': 'upstream', 'tz': 'UTC'}))
        return team

    def run_and_look(self, out, team, name):
        before = self.versions(out, name)
        self.db = rights_cases.FakeDb({'orders': (COLUMNS, rights_cases.orders(codes=(1,) * 12))})
        self.ok(team['ann'].post('/api/workspace/sources/refresh', {'dataset': '订单'}))
        runs = self.server.run_schedules()
        self.assertEqual([(r['status'], r['kind']) for r in runs], [('failed', 'pipeline')], runs)
        self.assertEqual(self.versions(out, name), before)   # the previous rows stay
        latest = self.ok(team['ann'].get('/api/workspace/schedules'))['schedules'][0]['latest_run']
        self.assertEqual(latest['status'], 'failed')
        self.assertTrue(latest['error'])
        return runs[0]

    def test_a_scheduled_append_that_would_repeat_a_key_fails_and_keeps_the_rows(self):
        with self.service() as (base, out):
            team = self.scheduled(base, 'append', 'order_log')
            run = self.run_and_look(out, team, 'order_log')
            self.assertIn('A000', run['error'])
            self.assertEqual(run['detail']['pipeline_run'] > 0, True)

    def test_a_scheduled_upsert_over_data_a_person_gave_a_repeated_key_fails_and_keeps_the_rows(self):
        with self.service() as (base, out):
            team = self.scheduled(base, 'upsert', 'order_sync')
            twice = rights_cases.csv_part('order_sync', [{'订单号': 'A000', '金额': '1'}, {'订单号': 'A000', '金额': '2'}], target='order_sync', mode='overwrite')
            self.ok(team['bob'].post('/api/workspace/datasets/upload', {'files': [twice]}))
            self.run_and_look(out, team, 'order_sync')

    def test_a_scheduled_runs_stored_data_error_is_read_in_full_only_by_who_may_see_the_output(self):
        from ontology_poc_generator import type_access
        with self.service() as (base, out):
            team = self.scheduled(base, 'append', 'order_log')
            ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
            self.ok(team['ann'].post('/api/workspace/types', {'english_name': 'order_log', 'name': 'Order log', 'dataset': 'order_log', 'key': ['订单号'], 'properties': [{'column': '订单号'}]}))
            run = self.run_and_look(out, team, 'order_log')   # the maker (Ann) reads the failure of the run she can see the output of
            conn = rights_cases.open_workspace(out / 'workspace.sqlite')
            try:
                type_access.set_access(conn, 'order_log', [ids['ann'], ids['bob']], 'Admin')   # Carl is kept from the type, so from its dataset
            finally:
                conn.close()
            seen = lambda who: json.dumps([team[who].get('/api/workspace/schedules')[1]['schedules'][0]['latest_run'],
                                           *team[who].get(f'/api/workspace/schedules/{run["schedule_id"]}/runs')[1]['runs']], ensure_ascii=False) \
                if run.get('schedule_id') else json.dumps(team[who].get('/api/workspace/schedules')[1]['schedules'][0]['latest_run'], ensure_ascii=False)
            for who in ('ann', 'bob', 'admin'):
                self.assertIn('A000', seen(who), who)
            self.assertNotIn('A000', seen('carl'))

    def test_a_scheduled_held_run_is_read_in_the_general_words_by_a_reader_kept_from_the_output(self):
        from ontology_poc_generator import type_access
        with self.service() as (base, out):
            team = self.scheduled(base, 'upsert', 'order_sync')
            ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
            self.ok(team['ann'].post('/api/workspace/types', {'english_name': 'order_sync', 'name': 'Order sync', 'dataset': 'order_sync', 'key': ['订单号'], 'properties': [{'column': '订单号'}]}))
            conn = rights_cases.open_workspace(out / 'workspace.sqlite')
            try:
                type_access.set_access(conn, 'order_sync', [ids['ann'], ids['bob']], 'Admin')
            finally:
                conn.close()
            kept = [{c: f'{c}{i}' for c in COLUMNS[:2]} for i in range(2)]   # the source loses columns: the output would no longer write them
            self.ok(team['bob'].post('/api/workspace/datasets/upload', {'files': [rights_cases.csv_part('订单', kept, target='订单', mode='overwrite')]}))
            runs = self.server.run_schedules()
            self.assertEqual([(r['status'], r['kind']) for r in runs], [('failed', 'pipeline')], runs)
            latest = lambda who: team[who].get('/api/workspace/schedules')[1]['schedules'][0]['latest_run']
            self.assertIn('order_sync', latest('ann')['error'])
            self.assertTrue(latest('carl')['hidden'])
            self.assertNotIn('order_sync', latest('carl')['error'])   # (the pipeline's own name is its target)
            self.assertIsNone(latest('carl')['detail'])


if __name__ == '__main__':
    unittest.main()
