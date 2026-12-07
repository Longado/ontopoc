"""C2: a many-to-many relation through a declared link dataset, and a relation keyed on several column pairs. Walked through the real service with two builders
on invented tables (articles, tags and the article_tags table that joins them; slots keyed by site + slot, and the parcels that name one). Expected numbers
are counted from the rows written here, or by a hand-written SQL join over them, never from the service.

  articles      A1..A5            A5 is named by no link row
  tags          T1..T4            T4 is named by no link row
  article_tags  7 rows            A1-T1, A1-T2, A2-T1, A3-T3 find both ends; A4-T9 misses its tag, A9-T1 its article, A8-T8 both
"""
import base64
import io
import csv
import sqlite3
import unittest

from tests.test_two_person import SigningTestCase


def table(name: str, rows: list[dict], **part) -> dict:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return {'filename': f'{name}.csv', 'content_base64': base64.b64encode(out.getvalue().encode('utf-8')).decode(), **part}


ARTICLES = [{'id': f'A{i}', 'title': f'title {i}', 'words': str(100 * i)} for i in range(1, 6)]
TAGS = [{'tag': f'T{i}', 'label': f'label {i}'} for i in range(1, 5)]
LINKS = [{'article': a, 'tag': t} for a, t in (('A1', 'T1'), ('A1', 'T2'), ('A2', 'T1'), ('A3', 'T3'), ('A4', 'T9'), ('A9', 'T1'), ('A8', 'T8'))]
ARTICLE = {'english_name': 'article', 'name': 'Article', 'dataset': 'articles', 'key': ['id'], 'properties': [{'column': 'id'}, {'column': 'title'}, {'column': 'words'}]}
TAG = {'english_name': 'tag', 'name': 'Tag', 'dataset': 'tags', 'key': ['tag'], 'properties': [{'column': 'tag'}, {'column': 'label'}]}
TAGGED = {'english_name': 'article_tag', 'name': 'Article has tag', 'from': 'article', 'to': 'tag', 'cardinality': 'many_to_many',
          'from_column': 'id', 'to_column': 'tag', 'link': {'dataset': 'article_tags', 'from_column': 'article', 'to_column': 'tag'}}

# slots are told apart by site and slot together: slot 1 is on both sites, so a join on one column would put a parcel in two slots
SLOTS = [{'site': s, 'slot': n, 'zone': z} for s, n, z in (('N', '1', 'cold'), ('N', '2', 'dry'), ('S', '1', 'dry'), ('S', '3', 'cold'))]
PARCELS = [{'parcel': f'P{i}', 'site': s, 'slot': n, 'weight': str(w)} for i, (s, n, w) in enumerate(
    (('N', '1', 5), ('N', '1', 7), ('S', '1', 2), ('N', '2', 4), ('S', '2', 9), ('S', '3', 1), ('N', '3', 6), ('', '1', 3)), 1)]   # S-2 and N-3 are no slot; one parcel has no site
SLOT = {'english_name': 'slot', 'name': 'Slot', 'dataset': 'slots', 'key': ['site', 'slot'], 'properties': [{'column': 'site'}, {'column': 'slot'}, {'column': 'zone'}]}
PARCEL = {'english_name': 'parcel', 'name': 'Parcel', 'dataset': 'parcels', 'key': ['parcel'], 'properties': [{'column': 'parcel'}, {'column': 'site'}, {'column': 'slot'}, {'column': 'weight'}]}
IN_SLOT = {'english_name': 'parcel_slot', 'name': 'Parcel sits in slot', 'from': 'parcel', 'to': 'slot', 'cardinality': 'many_to_one',
           'from_column': ['site', 'slot'], 'to_column': ['site', 'slot']}


def sql_join() -> sqlite3.Connection:
    """The parcels and slots in a plain SQLite database, for the join a person would write by hand."""
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE parcels (parcel TEXT, site TEXT, slot TEXT, weight TEXT)')
    db.execute('CREATE TABLE slots (site TEXT, slot TEXT, zone TEXT)')
    db.executemany('INSERT INTO parcels VALUES (:parcel, :site, :slot, :weight)', PARCELS)
    db.executemany('INSERT INTO slots VALUES (:site, :slot, :zone)', SLOTS)
    return db


class ManyCase(SigningTestCase):
    def team(self, base, files, types):
        team = self.people(base, 'ann', 'bob')
        status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': files})
        self.assertEqual(status, 200, body)
        for payload in types:
            status, body = team['ann'].post('/api/workspace/types', payload)
            self.assertEqual(status, 200, body)
            shown = team['bob'].get(f'/api/workspace/types/{payload["english_name"]}')[1]
            status, body = team['bob'].post('/api/workspace/types/confirm', {'id': payload['english_name'], 'version': shown['version'], 'seen': shown['seen']})
            self.assertEqual(status, 200, body)
        return team

    def propose(self, team, payload):
        status, body = team['ann'].post('/api/workspace/relations', payload)
        self.assertEqual(status, 200, body)
        return body

    def detail(self, client, name):
        status, body = client.get(f'/api/workspace/relations/{name}')
        self.assertEqual(status, 200, body)
        return body

    def confirm(self, team, name):
        d = self.detail(team['bob'], name)
        status, body = team['bob'].post('/api/workspace/relations/confirm', {'id': name, 'version': d['version'], 'seen': d['check']['signature']})
        self.assertEqual(status, 200, body)

    def tagged(self, base):
        team = self.team(base, [table('articles', ARTICLES), table('tags', TAGS), table('article_tags', LINKS)], [ARTICLE, TAG])
        self.propose(team, TAGGED)
        return team


class ManyToManyTests(ManyCase):
    def test_a_many_to_many_relation_reports_matched_rows_per_side_and_the_link_rows_that_match_neither(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            check = self.detail(team['bob'], 'article_tag')['check']
            self.assertEqual(check['problems'], [])
            sides = check['sides']
            self.assertEqual({k: sides['from'][k] for k in ('rows', 'matched', 'unmatched', 'empty', 'unlinked')}, {'rows': 7, 'matched': 5, 'unmatched': 2, 'empty': 0, 'unlinked': 1})
            self.assertEqual({k: sides['to'][k] for k in ('rows', 'matched', 'unmatched', 'empty', 'unlinked')}, {'rows': 7, 'matched': 5, 'unmatched': 2, 'empty': 0, 'unlinked': 1})
            self.assertEqual(sorted(s['key'] for s in sides['from']['samples']), ['A8', 'A9'])
            self.assertEqual(sorted(s['key'] for s in sides['to']['samples']), ['T8', 'T9'])
            self.assertEqual((check['link']['dataset'], check['link']['rows'], check['link']['neither']), ('article_tags', 7, 1))
            self.assertEqual((check['numbers']['rows'], check['numbers']['matched'], check['numbers']['unmatched']), (7, 4, 3))   # both ends found, at least one missing
            lines = ' '.join(line['text'] for line in self.detail(team['bob'], 'article_tag')['lines'])
            self.assertIn('article_tags', lines)
            self.assertIn('A9', lines)

    def test_a_many_to_many_relation_is_confirmed_on_the_counts_and_reads_its_link_dataset(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.assertEqual(team['ann'].post('/api/workspace/relations/confirm', {'id': 'article_tag', 'version': 1, 'seen': self.detail(team['ann'], 'article_tag')['check']['signature']})[0], 403)   # the proposer may not (two-person confirmation)
            self.confirm(team, 'article_tag')
            reads = {r[0] for r in self.db(out).execute("SELECT depends_on FROM element_dep WHERE element_id = 'relation:article_tag'")}
            self.assertIn('dataset:article_tags', reads)

    def test_a_changed_link_dataset_sends_the_relation_back(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.confirm(team, 'article_tag')
            self.assertEqual(self.detail(team['bob'], 'article_tag')['state'], 'confirmed')
            moved = [*LINKS, {'article': 'A5', 'tag': 'T7'}]   # one more link row, whose tag is not there
            status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [table('article_tags', moved, target='article_tags', mode='overwrite')]})
            self.assertEqual(status, 200, body)
            after = self.detail(team['bob'], 'article_tag')
            self.assertEqual(after['state'], 'needs_look', after)
            self.assertIn('article_tags', after['reason'])

    def test_a_link_dataset_whose_columns_are_not_there_is_refused(self):
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('articles', ARTICLES), table('tags', TAGS), table('article_tags', LINKS)], [ARTICLE, TAG])
            status, body = team['ann'].post('/api/workspace/relations', {**TAGGED, 'link': {**TAGGED['link'], 'to_column': 'nope'}})
            self.assertEqual(status, 409, body)
            self.assertIn('nope', body['error'])
            status, body = team['ann'].post('/api/workspace/relations', {**TAGGED, 'link': {**TAGGED['link'], 'dataset': 'no_such'}})
            self.assertGreaterEqual(status, 400, body)

    def test_a_sum_and_a_count_across_a_many_to_many_relation_say_an_article_is_in_several_groups(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.confirm(team, 'article_tag')
            text = 'SELECT g.label, sum(a.words) AS total FROM (a:article)-[:article_tag]->(g:tag) GROUP BY g.label'
            status, body = team['ann'].post('/api/workspace/query', {'text': text})
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            groups = {g[0]: g[1] for g in body['answer']['groups']}
            self.assertEqual(groups, {'label 1': 300, 'label 2': 100, 'label 3': 300})   # A1 and A2 under T1, A1 under T2, A3 under T3
            self.assertEqual(body['answer']['measure']['value'], 1500)   # every article once (A4 and A5 reach no tag but are still articles)
            overlap = body['evidence']['overlap']
            self.assertEqual((overlap['objects'], overlap['examples']), (1, ['A1']))   # A1 is added into two groups
            self.assertEqual(overlap['relations'], ['Article has tag'])
            counted = team['ann'].post('/api/workspace/query', {'text': 'SELECT g.label, count(a) FROM (a:article)-[:article_tag]->(g:tag) GROUP BY g.label'})[1]
            self.assertEqual(counted['evidence']['overlap']['objects'], 1)
            # counting the tags the articles reach counts each tag once (a filter on the articles makes them the start)
            reached = team['ann'].post('/api/workspace/query', {'text': "SELECT count(g) FROM (a:article)-[:article_tag]->(g:tag) WHERE a.title <> 'none'"})[1]
            self.assertEqual((reached['status'], reached['answer']['total']), ('answered', 3), reached)
            self.assertIn('article_tags', [d['dataset'] for d in body['data_as_of']])   # the answer says which version of the link table it read

    def test_a_graph_draws_the_many_to_many_edges(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.confirm(team, 'article_tag')
            status, body = team['ann'].post('/api/workspace/query', {'text': "SELECT GRAPH FROM (a:article)-[:article_tag]->(g:tag) WHERE a.id = 'A1'"})
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            g = body['answer']['graph']
            self.assertEqual(sorted(n['key'] for n in g['nodes'] if n['type'] == 'tag'), ['T1', 'T2'])
            self.assertEqual(len(g['edges']), 2)
            edge = next(e for e in team['bob'].get('/api/workspace/graph/relations')[1]['edges'] if e['key'] == 'article_tag')
            self.assertEqual((edge['cardinality'], edge['arrow_to'], edge['link']['dataset']), ('many_to_many', None, 'article_tags'))


    def test_a_link_key_that_matches_only_in_another_letter_case_is_a_near_miss_and_is_not_joined(self):
        with self.service(gateway=None) as (base, out):
            # an upload trims every cell, so a spelling that survives it is a number's: "10.0" is the key 10, joined as every surface reads a key, and counted
            articles = [*ARTICLES, {'id': '10', 'title': 'title 10', 'words': '1'}]
            team = self.team(base, [table('articles', articles), table('tags', TAGS), table('article_tags', [*LINKS, {'article': 'a2', 'tag': 'T3'}, {'article': '10.0', 'tag': 'T1'}])], [ARTICLE, TAG])
            self.propose(team, TAGGED)
            side = self.detail(team['bob'], 'article_tag')['check']['sides']['from']
            self.assertEqual((side['rows'], side['matched'], side['unmatched'], side['if_trimmed'], side['respelled']), (9, 6, 3, 1, 1))   # a2 is not A2: a near miss, not joined


# Many to many with no link table: two tables that both carry the composite key variable + value, many rows on each side sharing one. A cell that starts
# with "=" is text. answers a5 (Q2 + x) finds labels l5 (Q2 + X) only when letter case is ignored: a near miss on each side, not a join.
ANSWERS = [{'aid': f'a{i}', 'variable': v, 'value': x, 'score': str(s)} for i, (v, x, s) in enumerate(
    (('Q1', '1', 10), ('Q1', '1', 20), ('Q1', '2', 5), ('Q2', '=V1', 7), ('Q2', 'x', 3), ('Q3', '9', 1)), 1)]
LABELS = [{'lid': f'l{i}', 'variable': v, 'value': x, 'label': w} for i, (v, x, w) in enumerate(
    (('Q1', '1', 'low'), ('Q1', '1', 'bottom'), ('Q1', '2', 'high'), ('Q2', '=V1', 'equals'), ('Q2', 'X', 'ex'), ('Q4', '4', 'none')), 1)]
ANSWER = {'english_name': 'answer', 'name': 'Answer', 'dataset': 'answers', 'key': ['aid'], 'properties': [{'column': c} for c in ('aid', 'variable', 'value', 'score')]}
LABEL = {'english_name': 'label', 'name': 'Label', 'dataset': 'labels', 'key': ['lid'], 'properties': [{'column': c} for c in ('lid', 'variable', 'value', 'label')]}
LABELLED = {'english_name': 'answer_label', 'name': 'Answer reads as label', 'from': 'answer', 'to': 'label', 'cardinality': 'many_to_many',
            'from_column': ['variable', 'value'], 'to_column': ['variable', 'value']}


class SharedKeyManyToManyTests(ManyCase):
    def labelled(self, base):
        team = self.team(base, [table('answers', ANSWERS), table('labels', LABELS)], [ANSWER, LABEL])
        self.propose(team, LABELLED)
        return team

    def test_a_many_to_many_on_a_shared_composite_key_reports_each_side_and_the_near_misses(self):
        with self.service(gateway=None) as (base, out):
            team = self.labelled(base)
            check = self.detail(team['bob'], 'answer_label')['check']
            self.assertEqual(check['problems'], [])
            self.assertNotIn('link', check)
            for end in ('from', 'to'):
                side = check['sides'][end]
                self.assertEqual({k: side[k] for k in ('rows', 'matched', 'unmatched', 'empty', 'if_trimmed')}, {'rows': 6, 'matched': 4, 'unmatched': 2, 'empty': 0, 'if_trimmed': 1}, end)
            self.assertEqual(sorted(s['key'] for s in check['sides']['from']['samples']), ['Q2 + x', 'Q3 + 9'])
            self.assertEqual(check['numbers']['pairs'], 6)   # Q1 + 1: two answers by two labels; Q1 + 2 and Q2 + =V1: one by one
            lines = ' '.join(line['text'] for line in self.detail(team['bob'], 'answer_label')['lines'])
            self.assertIn('忽略大小写', lines)   # the service speaks Chinese with no Accept-Language header

    def test_a_cell_that_starts_with_an_equals_sign_is_a_text_key(self):
        with self.service(gateway=None) as (base, out):
            team = self.labelled(base)
            status, rows = team['ann'].get('/api/workspace/datasets/answers')
            self.assertEqual(status, 200, rows)
            self.assertIn('=V1', str(rows))
            self.confirm(team, 'answer_label')
            graph = team['ann'].post('/api/workspace/query', {'text': "SELECT GRAPH FROM (a:answer)-[:answer_label]->(l:label) WHERE a.aid = 'a4'"})[1]
            self.assertEqual([n['key'] for n in graph['answer']['graph']['nodes'] if n['type'] == 'label'], ['l4'])

    def test_a_sum_across_a_shared_key_many_to_many_is_flagged(self):
        with self.service(gateway=None) as (base, out):
            team = self.labelled(base)
            self.confirm(team, 'answer_label')
            status, body = team['ann'].post('/api/workspace/query', {'text': 'SELECT l.label, sum(a.score) AS total FROM (a:answer)-[:answer_label]->(l:label) GROUP BY l.label'})
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual({g[0]: g[1] for g in body['answer']['groups']}, {'low': 30, 'bottom': 30, 'high': 5, 'equals': 7})
            self.assertEqual(body['answer']['measure']['value'], 46)
            self.assertEqual((body['evidence']['overlap']['objects'], sorted(body['evidence']['overlap']['examples'])), (2, ['a1', 'a2']))

    def test_a_changed_side_sends_a_shared_key_many_to_many_back(self):
        with self.service(gateway=None) as (base, out):
            team = self.labelled(base)
            self.confirm(team, 'answer_label')
            status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [table('labels', [*LABELS, {'lid': 'l7', 'variable': 'Q3', 'value': '9', 'label': 'late'}], target='labels', mode='overwrite')]})
            self.assertEqual(status, 200, body)
            self.assertEqual(self.detail(team['bob'], 'answer_label')['state'], 'needs_look')


class SeveralColumnTests(ManyCase):
    def slotted(self, base):
        team = self.team(base, [table('slots', SLOTS), table('parcels', PARCELS)], [SLOT, PARCEL])
        self.propose(team, IN_SLOT)
        return team

    def test_a_two_column_key_matches_the_join_written_by_hand(self):
        db = sql_join()
        matched = db.execute('SELECT COUNT(*) FROM parcels p JOIN slots s ON p.site = s.site AND p.slot = s.slot').fetchone()[0]
        filled = db.execute("SELECT COUNT(*) FROM parcels WHERE site <> '' AND slot <> ''").fetchone()[0]
        by_zone = sorted(db.execute('SELECT s.zone, COUNT(*) FROM parcels p JOIN slots s ON p.site = s.site AND p.slot = s.slot GROUP BY s.zone').fetchall())
        on_slot_alone = db.execute('SELECT COUNT(*) FROM parcels p JOIN slots s ON p.slot = s.slot').fetchone()[0]
        self.assertNotEqual(on_slot_alone, matched)   # the fixture tells one column from two
        with self.service(gateway=None) as (base, out):
            team = self.slotted(base)
            check = self.detail(team['bob'], 'parcel_slot')['check']
            self.assertEqual(check['problems'], [])
            n = check['numbers']
            self.assertEqual((n['rows'], n['matched'], n['unmatched'], check['empty']), (len(PARCELS), matched, filled - matched, len(PARCELS) - filled))
            self.assertEqual(sorted(s['key'] for s in check['samples']), ['N + 3', 'S + 2'])
            self.assertEqual(check['warnings'], [])   # it joins the whole key of a slot
            self.confirm(team, 'parcel_slot')
            status, body = team['ann'].post('/api/workspace/query', {'text': 'SELECT s.zone, count(p) FROM (p:parcel)-[:parcel_slot]->(s:slot) GROUP BY s.zone'})
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual(sorted((g[0], g[1]) for g in body['answer']['groups']), by_zone)
            self.assertNotIn('overlap', body.get('evidence') or {})

    def test_a_key_pair_list_of_different_lengths_is_refused(self):
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('slots', SLOTS), table('parcels', PARCELS)], [SLOT, PARCEL])
            status, body = team['ann'].post('/api/workspace/relations', {**IN_SLOT, 'to_column': ['site']})
            self.assertEqual(status, 400, body)


class OneKeyUnchangedTests(ManyCase):
    def test_a_single_key_relation_is_stored_and_checked_as_before(self):
        one = {'english_name': 'parcel_site', 'name': 'Parcel on slot row', 'from': 'parcel', 'to': 'slot', 'cardinality': 'many_to_one', 'from_column': 'slot', 'to_column': 'slot'}
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('slots', SLOTS), table('parcels', PARCELS)], [SLOT, PARCEL])
            self.propose(team, one)
            import json
            stored = json.loads(self.db(out).execute("SELECT content_json FROM element_state WHERE element_id = 'relation:parcel_site'").fetchone()[0])
            self.assertEqual(stored, {**one, 'description': ''})
            check = self.detail(team['bob'], 'parcel_site')['check']
            self.assertEqual(list(check['numbers']), ['rows', 'matched', 'unmatched', 'fan_keys', 'extra_rows', 'many_repeats'])
            self.assertEqual((check['many']['column'], check['one']['column']), ('slot', 'slot'))
            self.assertNotIn('link', check)


if __name__ == '__main__':
    unittest.main()


class ReviewFollowUpTests(ManyCase):
    """The review of 8d979427: a link table cannot be deleted from under its relation; what a many-to-many relation relates changing sends it back even when the
    match counts do not move (D24: sending back too often is safe, too rarely is not); a shared key with too many pairs is refused in words."""

    def test_a_link_dataset_a_relation_reads_cannot_be_deleted_and_the_refusal_names_the_relation(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.confirm(team, 'article_tag')
            status, body = team['ann'].post('/api/workspace/datasets/delete', {'name': 'article_tags'})
            self.assertEqual(status, 409, body)
            self.assertIn('Article has tag', str(body))
            self.assertEqual(self.detail(team['bob'], 'article_tag')['state'], 'confirmed')
            asked = team['ann'].post('/api/workspace/query', {'text': 'SELECT g.label, count(a) FROM (a:article)-[:article_tag]->(g:tag) GROUP BY g.label'})[1]
            self.assertEqual(asked['status'], 'answered', asked)

    def test_link_rows_swapped_to_other_pairs_with_the_same_counts_send_the_relation_back(self):
        swapped = [r if (r['article'], r['tag']) != ('A1', 'T2') else {'article': 'A2', 'tag': 'T2'} for r in LINKS]   # A1-T2 becomes A2-T2: every count is the same
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.confirm(team, 'article_tag')
            before = self.detail(team['bob'], 'article_tag')['check']['numbers']
            status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [table('article_tags', swapped, target='article_tags', mode='overwrite')]})
            self.assertEqual(status, 200, body)
            after = self.detail(team['bob'], 'article_tag')
            self.assertEqual(after['check']['numbers'], before)
            self.assertEqual(after['state'], 'needs_look', after)
            self.assertIn('article_tags', after['reason'])

    def test_a_shared_key_whose_pairs_grow_while_both_sides_stay_connected_is_sent_back(self):
        answers = [{'aid': 'a1', 'variable': 'Q1', 'value': '1', 'score': '1'}]
        labels = [{'lid': 'l1', 'variable': 'Q1', 'value': '1', 'label': 'one'}]
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('answers', answers), table('labels', labels)], [ANSWER, LABEL])
            self.propose(team, LABELLED)
            self.confirm(team, 'answer_label')
            grown = [{**answers[0], 'aid': f'a{i}'} for i in range(1, 5)]   # four answers on the one key: 1 pair becomes 4, every row still matched
            status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [table('answers', grown, target='answers', mode='overwrite')]})
            self.assertEqual(status, 200, body)
            after = self.detail(team['bob'], 'answer_label')
            self.assertEqual((after['check']['numbers']['pairs'], after['check']['numbers']['unmatched']), (4, 0))
            self.assertEqual(after['state'], 'needs_look', after)

    def test_a_shared_key_with_more_pairs_than_a_question_may_read_is_refused_in_words(self):
        from unittest import mock
        from ontology_poc_generator import workspace_questions
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('answers', ANSWERS), table('labels', LABELS)], [ANSWER, LABEL])
            self.propose(team, LABELLED)
            self.confirm(team, 'answer_label')
            with mock.patch.object(workspace_questions, 'MAX_SHARED_PAIRS', 3):   # the fixture makes 6 pairs
                status, body = team['ann'].post('/api/workspace/query', {'text': 'SELECT l.label, count(a) FROM (a:answer)-[:answer_label]->(l:label) GROUP BY l.label'})
            self.assertEqual((status, body['status']), (200, 'refused'), body)
            self.assertIn('Answer reads as label', body['reason'])
            self.assertIn('3', body['reason'])
