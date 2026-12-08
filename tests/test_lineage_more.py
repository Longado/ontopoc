"""A8: a fuller lineage, and the explorer's pivot through many-to-many relations. Walked through the real service on invented data: the dosing-pump controller
of tests/fixtures/dosing (a specification, its vocabulary and state map, its rule items, a case set and executed records), and the articles and tags of
tests/test_relations_many (a link table joins them).

- Lineage draws rule items with the clause each comes from (and its document) and the vocabulary terms each uses; case sets with what their cases cite and the
  dataset version they ran against; and who uses a derived property (views, boards, watches). An AI-generated derived property is drawn as derived, marked AI. Each edge is computed from what is stored; a case citing what no rule item
  of the document held when the check ran is listed as "can't trace", with the reason, never drawn.
- What a change touches is asked of the existing impact route ({touches: a node of the lineage}): a clause lights its rule items, the items that refer to them,
  and the cases citing any of them.
- A type hidden from the reader is not drawn, nor is anything resting on it; the count of hidden types stays the existing one.
- The explorer pivots through a many-to-many relation (link table): the objects reached equal a hand-written SQL join, with counts per side and the overlap;
  a pivot over a relation nobody confirmed yet is grey and says who can confirm it.
Expected numbers are counted from the rows written here or by SQL over them, never from the service."""
import csv
import io
import re
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock
from urllib.parse import quote as url_quote

from ontology_poc_generator import ontology_graph
from ontology_poc_generator.grammars import plain
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_ai_property import AiPropertyCase
from tests.test_case_check import CASES_TEXT, NO_FORM, RECORDS_TEXT
from tests.test_pipeline_llm import RowModel
from tests.test_relations_many import ARTICLES, LINKS, TAGS, ManyCase
from tests.test_rule_items import ITEMS, DosingCase, part

LINEAGE = '/api/workspace/graph/lineage'
IMPACT = '/api/workspace/impact'
UNKNOWN_CLAUSE = 'R99.9'
EXTRA_CASE = f'X01,line_pressure at 8.5 held for 3 s enters Fault,{UNKNOWN_CLAUSE},1,line_pressure=8.5 for 3 s,pump_state=Fault\n'


WRITES = re.compile(r'\s*(CREATE|INSERT|UPDATE|DELETE|REPLACE|DROP|ALTER)\b', re.I)
TEMP = re.compile(r'\bTEMP(ORARY)?\b|\btemp\.', re.I)   # a scratch table of the connection's own: no lock on the file


@contextmanager
def no_writes_in_lineage(test):
    """Every statement the lineage runs inside its read transaction, traced: none may write the file (a write there takes the write lock from every other
    request until the listing ends, or fails when another writer holds it)."""
    seen, real = [], ontology_graph._lineage_graph

    def traced(conn, user):
        conn.set_trace_callback(lambda sql: seen.append(sql) if WRITES.match(sql) and not TEMP.search(sql) else None)
        try:
            return real(conn, user)
        finally:
            conn.set_trace_callback(None)
    with mock.patch.object(ontology_graph, '_lineage_graph', traced):
        yield
    test.assertEqual(seen, [])


def cases_citing(text: str, clauses: set[str]) -> list[str]:
    """The ids of the cases whose requirements name any of these clauses, read from the CSV as the plain grammar reads it."""
    return sorted(c['id'] for c in (plain.read_case(r) for r in csv.DictReader(io.StringIO(text))) if set(c['requirements']) & clauses)


class RuleLineageTests(DosingCase):
    def prepare(self, cases_text=CASES_TEXT):
        self.start()
        for e in ITEMS:
            self.propose(e['clause'])
            if e['clause'] != NO_FORM:
                self.confirm(e['clause'])
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('external-cases.csv', cases_text), part('executed-records.csv', RECORDS_TEXT)]}))
        self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': 'external-cases', 'records': 'executed-records'}))

    def lineage(self, who):
        return self.ok(who.get(LINEAGE))

    @staticmethod
    def node(graph, node_id):
        return next(n for n in graph['nodes'] if n['id'] == node_id)

    def test_a_changed_clause_lights_its_items_and_the_cases_citing_them(self):
        self.prepare()
        with no_writes_in_lineage(self):
            graph = self.lineage(self.bob)
        item = self.node(graph, self.ids['R4.1'])
        self.assertEqual((item['kind'], item['clause']), ('rule_item', 'R4.1'))
        clause = next(e['from'] for e in graph['edges'] if e['to'] == item['id'] and e['from'].startswith('clause:'))
        self.assertEqual(self.node(graph, clause)['kind'], 'clause')
        self.assertIn({'from': self.doc['id'], 'to': clause}, graph['edges'])   # the clause comes from its document
        self.assertIn({'from': 'term:term:line_pressure', 'to': item['id']}, graph['edges'])   # a vocabulary term the item uses
        touched = self.ok(self.bob.post(IMPACT, {'touches': clause}))
        lit = set(touched['touched'])
        reached = {self.ids[c] for c in ('R4.1', 'R9.1', 'R9.2')}   # R9.1 refers to R4.1, R9.2 to R9.1
        self.assertLessEqual(reached, lit)
        self.assertNotIn(self.ids['R2.1'], lit)
        self.assertIn('caseset:external-cases', lit)
        self.assertEqual(touched['cases'], {'external-cases': cases_citing(CASES_TEXT, {'R4.1', 'R9.1', 'R9.2'})})
        self.assertEqual(self.bob.post(IMPACT, {'touches': 'clause:nothing-here'})[0], 404)

    def test_a_case_citing_an_unknown_clause_shows_cant_trace_and_is_not_drawn(self):
        self.prepare(CASES_TEXT + EXTRA_CASE)
        graph = self.lineage(self.bob)
        cases = self.node(graph, 'caseset:external-cases')
        self.assertEqual(cases['kind'], 'case_set')
        self.assertEqual((cases['ran_on']['dataset'], cases['ran_on']['version']), ('external-cases', 1))
        self.assertIn({'from': 'dataset:external-cases', 'to': 'caseset:external-cases'}, graph['edges'])
        (unknown,) = cases['cant_trace']
        self.assertEqual((unknown['case'], unknown['cited']), ('X01', UNKNOWN_CLAUSE))
        self.assertTrue(unknown['reason'])
        self.assertFalse(any(UNKNOWN_CLAUSE in e['from'] for e in graph['edges']))   # nothing is drawn for it
        cited = {c['clause'] for c in cases['cites']}
        self.assertIn('R4.1', cited)
        self.assertNotIn(UNKNOWN_CLAUSE, cited)

    def test_a_hidden_type_is_not_drawn_nor_what_rests_on_it(self):
        self.prepare()
        users = {u['username']: u['id'] for u in self.ok(self.admin.get('/api/users'))['users']}
        self.ok(self.admin.post('/api/workspace/permissions', {'type': 'term', 'visible_to': [users['ann'], users['bob']]}))
        graph = self.lineage(self.carl)
        drawn = {n['id'] for n in graph['nodes']}
        self.assertNotIn('objtype:term', drawn)
        self.assertFalse([n for n in graph['nodes'] if n['kind'] in ('rule_item', 'clause', 'term', 'case_set')])
        self.assertFalse([e for e in graph['edges'] if 'term' in e['from'] or e['from'].startswith(('reqrule:', 'clause:'))])
        self.assertEqual(graph['hidden_types'], 1)   # the count the lineage already gives, and nothing more
        self.assertEqual(self.carl.post(IMPACT, {'touches': self.ids['R4.1']})[0], 404)
        self.assertIn(self.ids['R4.1'], {n['id'] for n in self.lineage(self.bob)['nodes']})   # bob still sees it


class DerivedLineageTests(ManyCase):
    def test_a_derived_propertys_dependants_are_drawn(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            ann, bob = team['ann'], team['bob']
            self.ok(ann.post('/api/workspace/types/derived', {'type': 'article', 'english_name': 'double_words', 'name': 'Double words', 'kind': 'function', 'expression': 'words * 2'}))
            line = next(d for d in self.ok(bob.get('/api/workspace/types/article/derived'))['derived'] if d['id'] == 'double_words')
            self.ok(bob.post('/api/workspace/types/derived/confirm', {'type': 'article', 'english_name': 'double_words', 'version': line['version'], 'seen': line['seen']}))
            self.ok(ann.post('/api/workspace/types/views', {'name': 'Long reads', 'type': 'article', 'filters': [], 'derived': [{'property': 'double_words', 'op': 'more_than', 'value': 300}]}))
            board = self.ok(ann.post('/api/workspace/dashboards', {'name': 'Articles', 'scope': 'everyone', 'spec': {'components': [
                {'id': 'w', 'title': 'Words', 'query': {'type': 'article'}, 'chart': {'kind': 'number', 'measure': 'derived:double_words', 'fn': 'sum'}},
                {'id': 'n', 'title': 'Tags', 'query': {'type': 'tag'}, 'chart': {'kind': 'number', 'fn': 'count'}}]}}))
            graph = self.ok(ann.get(LINEAGE))
            derived = 'derived:article:double_words'
            self.assertIn({'from': 'objtype:article', 'to': derived}, graph['edges'])   # what it reads
            self.assertIn({'from': derived, 'to': 'objview:Long reads'}, graph['edges'])   # who uses it: a view
            self.assertIn({'from': derived, 'to': f'board:{board["id"]}'}, graph['edges'])   # and a board card
            board_node = next(n for n in graph['nodes'] if n['id'] == f'board:{board["id"]}')
            self.assertEqual((board_node['kind'], board_node['cards']), ('board', 2))
            self.assertIn({'from': 'objtype:tag', 'to': f'board:{board["id"]}'}, graph['edges'])
            self.assertNotIn({'from': 'objtype:tag', 'to': derived}, graph['edges'])
            touched = set(self.ok(bob.post(IMPACT, {'touches': derived}))['touched'])
            self.assertEqual(touched, {'objview:Long reads', f'board:{board["id"]}'})

    def test_a_watch_reading_a_derived_property_uses_it(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            ann, bob = team['ann'], team['bob']
            self.ok(ann.post('/api/workspace/types/derived', {'type': 'article', 'english_name': 'double_words', 'name': 'Double words', 'kind': 'function', 'expression': 'words * 2'}))
            line = next(d for d in self.ok(bob.get('/api/workspace/types/article/derived'))['derived'] if d['id'] == 'double_words')
            self.ok(bob.post('/api/workspace/types/derived/confirm', {'type': 'article', 'english_name': 'double_words', 'version': line['version'], 'seen': line['seen']}))
            made = self.ok(ann.post('/api/workspace/watches', {'name': 'Words written', 'type': 'article', 'measure': 'derived:double_words', 'fn': 'sum',
                                                               'when': {'op': 'gt', 'value': 1000}, 'channel': 'in_app', 'recipients': []}))
            with no_writes_in_lineage(self):
                graph = self.ok(ann.get(LINEAGE))
                touched = self.ok(bob.post(IMPACT, {'touches': 'derived:article:double_words'}))['touched']
            derived, watch = 'derived:article:double_words', f'watch:{made["id"]}'
            node = next(n for n in graph['nodes'] if n['id'] == watch)
            self.assertEqual((node['kind'], node['name'], node['state']), ('watch', 'Words written', 'confirmed'))
            self.assertIn({'from': derived, 'to': watch}, graph['edges'])   # the number it watches reads the derived property
            self.assertIn({'from': 'objtype:article', 'to': watch}, graph['edges'])
            self.assertIn(watch, touched)

    def test_a_board_whose_stored_spec_cannot_be_read_is_listed_as_cant_trace_and_the_rest_is_drawn(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            ann, bob = team['ann'], team['bob']
            spec = {'components': [{'id': 'n', 'title': 'Tags', 'query': {'type': 'tag'}, 'chart': {'kind': 'number', 'fn': 'count'}}]}
            good = self.ok(ann.post('/api/workspace/dashboards', {'name': 'Fine', 'scope': 'everyone', 'spec': spec}))
            bad = self.ok(ann.post('/api/workspace/dashboards', {'name': 'Edited by hand', 'scope': 'everyone', 'spec': spec}))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            with conn:
                conn.execute('UPDATE dashboard SET spec_json = ? WHERE id = ?', ('{"components": [', bad['id']))
            conn.close()
            graph = self.ok(ann.get(LINEAGE))
            self.assertIn({'from': 'objtype:tag', 'to': f'board:{good["id"]}'}, graph['edges'])
            broken = next(n for n in graph['nodes'] if n['id'] == f'board:{bad["id"]}')   # its owner sees that it is there and could not be read
            self.assertEqual((broken['kind'], broken['name'], len(broken['cant_trace'])), ('board', 'Edited by hand', 1))
            self.assertFalse([e for e in graph['edges'] if f'board:{bad["id"]}' in (e['from'], e['to'])])
            others = self.ok(bob.get(LINEAGE))   # someone else cannot tell who may open it: it is not drawn for them
            self.assertNotIn(f'board:{bad["id"]}', {n['id'] for n in others['nodes']})
            self.assertIn(f'board:{good["id"]}', {n['id'] for n in others['nodes']})

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]


def sql_tags_reached(words_at_most: int) -> tuple[int, int, int, int]:
    """(tags reached, articles picked, articles reaching more than one tag, tags reached from more than one article) by a hand-written join over the rows."""
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE articles (id TEXT, title TEXT, words TEXT)')
    db.execute('CREATE TABLE tags (tag TEXT, label TEXT)')
    db.execute('CREATE TABLE article_tags (article TEXT, tag TEXT)')
    db.executemany('INSERT INTO articles VALUES (:id, :title, :words)', ARTICLES)
    db.executemany('INSERT INTO tags VALUES (:tag, :label)', TAGS)
    db.executemany('INSERT INTO article_tags VALUES (:article, :tag)', LINKS)
    pairs = ('SELECT DISTINCT a.id AS article, t.tag AS tag FROM articles a JOIN article_tags l ON l.article = a.id JOIN tags t ON t.tag = l.tag '
             'WHERE CAST(a.words AS INTEGER) <= ?')
    reached = db.execute(f'SELECT COUNT(DISTINCT tag) FROM ({pairs})', (words_at_most,)).fetchone()[0]
    picked = db.execute('SELECT COUNT(*) FROM articles WHERE CAST(words AS INTEGER) <= ?', (words_at_most,)).fetchone()[0]
    several = db.execute(f'SELECT COUNT(*) FROM (SELECT article FROM ({pairs}) GROUP BY article HAVING COUNT(*) > 1)', (words_at_most,)).fetchone()[0]
    shared = db.execute(f'SELECT COUNT(*) FROM (SELECT tag FROM ({pairs}) GROUP BY tag HAVING COUNT(*) > 1)', (words_at_most,)).fetchone()[0]
    return reached, picked, several, shared


class ManyPivotTests(ManyCase):
    QUERY = {'type': 'tag', 'pivot': {'relation': 'article_tag', 'side': 'from', 'source': {'type': 'article', 'filters': [{'field': 'words', 'op': 'le', 'value': '300'}]}}}

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def test_a_many_to_many_pivot_count_equals_hand_written_sql(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.confirm(team, 'article_tag')
            got = self.ok(team['ann'].post('/api/workspace/explore/table', {'query': self.QUERY, 'page': 1}))
            reached, picked, several, shared = sql_tags_reached(300)
            self.assertEqual(got['total'], reached)
            pivot = got['pivot']
            self.assertEqual((pivot['sides']['source']['objects'], pivot['sides']['target']['objects']), (picked, reached))
            self.assertEqual((pivot['overlap']['sources'], pivot['overlap']['targets']), (several, shared))
            self.assertTrue(pivot['confirmed'])
            offered = {r['id']: r for r in self.ok(team['ann'].get('/api/workspace/explore/tag'))['relations']}
            self.assertEqual(offered['article_tag']['cardinality'], 'many_to_many')

    def test_a_pivot_over_an_unconfirmed_relation_is_grey_with_who_can_confirm(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)   # proposed by Ann, not confirmed
            got = self.ok(team['ann'].post('/api/workspace/explore/table', {'query': self.QUERY, 'page': 1}))
            self.assertFalse(got['standing']['confirmed'])
            self.assertFalse(got['pivot']['confirmed'])
            self.assertIn('Bob', got['pivot']['who_can_confirm'])
            self.assertNotIn('Ann', got['pivot']['who_can_confirm'])
            offered = {r['id']: r for r in self.ok(team['ann'].get('/api/workspace/explore/tag'))['relations']}
            self.assertFalse(offered['article_tag']['confirmed'])
            self.assertIn('Bob', offered['article_tag']['who_can_confirm'])


class AiLineageTests(AiPropertyCase):
    def test_an_ai_property_is_drawn_as_derived_and_labelled_ai(self):
        with self.service(gateway=RowModel()) as (base, _):
            team = self.team(base)
            self.create(team['ann'])
            status, graph = team['bob'].get(LINEAGE)
            self.assertEqual(status, 200, graph)
            node = next(n for n in graph['nodes'] if n['id'] == 'derived:ticket:issue_class')
            self.assertEqual((node['kind'], node['derived_kind'], node.get('ai_generated')), ('derived', 'ai', True))
            self.assertIn({'from': 'objtype:ticket', 'to': node['id']}, graph['edges'])
            plain_ones = [n for n in graph['nodes'] if n['kind'] == 'derived' and n['derived_kind'] != 'ai']
            self.assertFalse(any('ai_generated' in n for n in plain_ones))


class LineageReadLockTests(unittest.TestCase):
    """The lineage reads in one read transaction and writes nothing inside it, on a workspace where no board was ever made too: another request may take the
    write lock while it reads, and a writer holding the lock does not make it fail."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'workspace.sqlite'
        open_workspace(self.path).close()

    def other(self):
        conn = sqlite3.connect(self.path, isolation_level=None, timeout=0.2)
        self.addCleanup(conn.close)
        return conn

    def test_another_writer_may_take_the_lock_while_the_lineage_lists_boards(self):
        real, took = ontology_graph._board_nodes, []

        def listing(conn, user, ids):
            out = real(conn, user, ids)
            other = self.other()
            other.execute('BEGIN IMMEDIATE')   # refused as locked if the boards' part wrote
            other.execute('ROLLBACK')
            took.append(True)
            return out
        conn = open_workspace(self.path)
        self.addCleanup(conn.close)
        with mock.patch.object(ontology_graph, '_board_nodes', listing), no_writes_in_lineage(self):
            ontology_graph.lineage_graph(conn, None)
        self.assertEqual(took, [True])

    def test_a_writer_holding_the_lock_does_not_fail_the_lineage(self):
        real, other = ontology_graph._board_nodes, self.other()

        def listing(conn, user, ids):
            other.execute('BEGIN IMMEDIATE')   # another request takes the write lock between the lineage's first reads and its boards, and holds it
            return real(conn, user, ids)
        conn = open_workspace(self.path)
        self.addCleanup(conn.close)
        with mock.patch.object(ontology_graph, '_board_nodes', listing):
            graph = ontology_graph.lineage_graph(conn, None)
        other.execute('COMMIT')   # its commit waits for the lineage's read to end (rollback journal), which it now has
        self.assertEqual(graph['nodes'], [])
