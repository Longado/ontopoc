"""reader_rows, the one place a row a reader is shown is read (card row-rule-checkpoint 2.1, test item 1), on invented data: a table of things in two teams.

- rows and where keep exactly the rows row_rules.keeps keeps, on the D-4 key-spelling table (tests.test_store_queries.SPELLINGS) and on generated text;
- the columns kept from the reader are absent from rows;
- an agent profile narrows and never widens: a dataset no type of its scope reads has no rows, and a "don't send values" column is dropped;
- the marker is keyed on the limit, not the person: row_rules.without_rules(user) and the local no-sign-in person (None) get the key of every row, never a
  limited key; two people with one rule share a key (and so query_sql.KEY_CHECKS entries), two different limits never do;
- the limit is read inside the read transaction the rows are read in (I4): a rule another connection changes between two reads of one Reader is not seen
  by the second, and the first read's rows and limit come from one snapshot."""
import json
import os
import random
import sqlite3
import tempfile
import unittest

from ontology_poc_generator import reader_rows, row_sql
from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.row_rules import keeps, restriction, without_rules
from ontology_poc_generator.workspace_store import _quote, current_dataset, import_records, open_workspace
from tests.test_store_queries import SPELLINGS

LENA = {'id': 2, 'role': 'builder', 'display_name': 'lena'}
OTTO = {'id': 3, 'role': 'builder', 'display_name': 'otto'}
NOAH = {'id': 4, 'role': 'builder', 'display_name': 'noah'}
ADMIN = {'id': 1, 'role': 'admin', 'display_name': 'ann'}


def things(n: int = 60, seed: int = 7) -> list[dict]:
    rnd = random.Random(seed)
    words = ['west', ' west', 'WEST', 'east', '', None, 'we st', 'west ', 'ost', 'Ost']
    return [{'id': f't{i:03d}', 'team': rnd.choice(words + SPELLINGS), 'code': rnd.choice(SPELLINGS + [None, '']), 'secret': f's{i}'} for i in range(n)]


class ReaderRowsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'w.sqlite')
        self.conn = open_workspace(self.path)
        row_sql.register(self.conn)
        self.records = things()
        import_records(self.conn, 'things', self.records, 'test', 'sha')
        import_records(self.conn, 'others', [{'oid': 'o1', 'team': 'west'}], 'test', 'sha2')
        self.dataset = current_dataset(self.conn, 'things')
        for user in (ADMIN, LENA, OTTO, NOAH):
            self.conn.execute("INSERT INTO user(id, username, display_name, role, created_at) VALUES (?, ?, ?, ?, '2026-01-01')",
                              (user['id'], user['display_name'], user['display_name'], user['role']))
        for name, dataset in (('thing', 'things'), ('other', 'others')):
            self.conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES (?, 'confirmed', 1, ?)",
                              (f'objtype:{name}', json.dumps({'english_name': name, 'dataset': dataset, 'key': ['id'], 'properties': []})))

    def tearDown(self):
        self.conn.close()
        self.dir.cleanup()

    def rule(self, column, value, *users):
        self.conn.execute('INSERT INTO row_rule(type_id, column_name, value, user_ids_json) VALUES (?, ?, ?, ?)', ('objtype:thing', column, value, json.dumps([u['id'] for u in users])))

    def kept_by_sql(self, reader) -> list[int]:
        stored = [c[1] for c in self.conn.execute(f'PRAGMA table_info({_quote(self.dataset["table_name"])})')]
        sql, params = reader_rows.where(self.conn, self.dataset, reader, stored, _quote)
        table = _quote(self.dataset['table_name'])
        return [i for i, (x,) in enumerate(self.conn.execute(f'SELECT {sql} FROM {table} ORDER BY {table_row(self.conn, table)}', params), 1) if x]

    def test_rows_and_where_keep_exactly_the_rows_keeps_keeps_on_every_spelling(self):
        values = sorted({v for r in self.records for v in (r['team'], r['code']) if v is not None})
        for value in values[:40]:
            self.conn.execute('DELETE FROM row_rule')
            self.rule('team', value, LENA)
            self.rule('code', value, OTTO)
            for user in (LENA, OTTO, NOAH, ADMIN):
                limit = restriction(self.conn, 'objtype:thing', user)
                wanted = [i for i, r in enumerate(self.records, 1) if keeps({k: v for k, v in r.items()}, limit)]
                reader = reader_rows.reader_of(self.conn, user)
                self.assertEqual([i for i, _ in reader_rows.rows(self.conn, self.dataset, reader)], wanted, (value, user['display_name']))
                self.assertEqual(self.kept_by_sql(reader_rows.reader_of(self.conn, user)), wanted, (value, user['display_name']))

    def test_the_columns_kept_from_the_reader_are_absent(self):
        self.conn.execute('INSERT INTO column_access(type_id, column_name, user_ids_json) VALUES (?, ?, ?)', ('objtype:thing', 'secret', json.dumps([OTTO['id']])))
        got = reader_rows.rows(self.conn, self.dataset, reader_rows.reader_of(self.conn, LENA))
        self.assertEqual(len(got), len(self.records))
        self.assertTrue(all('secret' not in r for _, r in got))
        self.assertTrue(all('secret' in r for _, r in reader_rows.rows(self.conn, self.dataset, reader_rows.reader_of(self.conn, OTTO))))

    def test_a_profile_narrows_and_never_widens(self):
        self.rule('team', 'west', LENA)
        self.conn.execute('INSERT INTO value_privacy(type_id, column_name) VALUES (?, ?)', ('objtype:thing', 'code'))
        alone = reader_rows.rows(self.conn, self.dataset, reader_rows.reader_of(self.conn, LENA))
        through = reader_rows.rows(self.conn, self.dataset, reader_rows.reader_of(self.conn, LENA, {'scope': {'types': ['thing']}}))
        self.assertEqual([i for i, _ in through], [i for i, _ in alone])   # never wider than the person
        self.assertTrue(all('code' not in r for _, r in through))   # a don't-send column is dropped
        self.assertEqual(reader_rows.rows(self.conn, self.dataset, reader_rows.reader_of(self.conn, LENA, {'scope': {'types': ['other']}})), [])   # left out: no rows
        self.assertEqual(self.kept_by_sql(reader_rows.reader_of(self.conn, ADMIN, {'scope': {'types': ['other']}})), [])
        self.assertEqual(len(reader_rows.rows(self.conn, self.dataset, reader_rows.reader_of(self.conn, ADMIN, {'scope': {'types': ['thing']}}))), len(self.records))

    def test_the_marker_is_keyed_on_the_limit_not_the_person(self):
        self.rule('team', 'west', LENA, OTTO)
        key = lambda user, profile=None: reader_rows.reader_of(self.conn, user, profile).limit(self.conn, 'things').key
        everything = key(ADMIN)
        self.assertEqual(key(None), everything)
        self.assertEqual(key(without_rules(LENA)), everything)   # the person's id, the rule dropped: the key of every row, never lena's
        self.assertEqual(key(LENA), key(OTTO))   # one rule, one key
        self.assertNotEqual(key(LENA), everything)
        self.assertNotEqual(key(NOAH), key(LENA))   # no rule names noah: no rows, another limit
        self.assertNotEqual(key(LENA, {'scope': {'types': ['other']}}), key(LENA))
        self.assertEqual(reader_rows.known(key(LENA)[:16]), (((('team', 'west'),),), frozenset()))
        stored = [c[1] for c in self.conn.execute(f'PRAGMA table_info({_quote(self.dataset["table_name"])})')]
        sql, _ = reader_rows.where(self.conn, self.dataset, reader_rows.reader_of(self.conn, OTTO), stored, _quote)
        self.assertTrue(sql.startswith(f'/*reader:{key(LENA)[:16]}:{self.dataset["table_name"]}*/'), sql)

    def test_two_people_with_one_rule_share_key_checks_and_two_limits_never_do(self):
        from ontology_poc_generator import query_sql
        self.rule('team', 'west', LENA, OTTO)
        self.rule('team', 'east', NOAH)

        def keyed(user):   # what query_sql.KEY_CHECKS keys a table's checks on for this person (with the dataset version, the table and the key columns)
            sc = {'types': {'thing': {'dataset': self.dataset, 'limit': restriction(self.conn, 'objtype:thing', user), 'hidden': set()}},
                  'reader': reader_rows.reader_of(self.conn, user)}
            return query_sql.Rows(self.conn, sc, {'things': 'things'}).tables['things']['limit_key']
        self.assertEqual(keyed(LENA), keyed(OTTO))
        self.assertNotEqual(keyed(LENA), keyed(NOAH))
        self.assertEqual(keyed(ADMIN), keyed(without_rules(LENA)))

    def test_the_limit_is_read_in_the_transaction_the_rows_are_read_in(self):
        self.rule('team', 'west', LENA)
        self.conn.commit()
        other = sqlite3.connect(self.path, isolation_level=None)
        try:
            reader = reader_rows.reader_of(self.conn, LENA)
            self.conn.execute('BEGIN')
            first = reader_rows.rows(self.conn, self.dataset, reader)   # the limit is read here, in this transaction
            other.execute("UPDATE row_rule SET value = 'east'")   # another connection widens nothing it can be seen by: the reader keeps the snapshot
            again = reader_rows.rows(self.conn, self.dataset, reader)
            self.conn.execute('COMMIT')
            self.assertEqual(first, again)
            self.assertEqual([i for i, _ in first], [i for i, r in enumerate(self.records, 1) if keeps(r, [[('team', 'west')]])])
        finally:
            other.close()

    def test_everything_reads_every_row_with_its_purpose_and_refuses_any_other(self):
        self.rule('team', 'west', LENA)
        self.assertEqual(len(reader_rows.everything(self.conn, self.dataset, 'integrity')), len(self.records))
        with self.assertRaises(ValueError):
            reader_rows.everything(self.conn, self.dataset, 'shown')

    def test_acting_as_follows_the_work_into_threads_carried_with_it(self):
        import threading
        from ontology_poc_generator import lang
        seen = []
        self.assertEqual(reader_rows.acting(), (False, None))
        with reader_rows.acting_as(LENA):
            t = threading.Thread(target=lang.carry(lambda: seen.append(reader_rows.acting())))
            t.start()
            t.join()
            bare = threading.Thread(target=lambda: seen.append(reader_rows.acting()))
            bare.start()
            bare.join()
        self.assertEqual(seen, [(True, LENA), (False, None)])
        self.assertEqual(reader_rows.acting(), (False, None))


if __name__ == '__main__':
    unittest.main()
