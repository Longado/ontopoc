"""Relations followed in depth: a relation's reverse name; statistics, derived properties and the explorer's pivot over many-to-many relations and relations on
several column pairs, with the doubled-sum flag carried into statistics, the explorer, boards and notices; and the list of people or roles who may use an agent
profile.

Walked through the real service with invented tables. Every number a statistic or a pivot gives is compared with a hand-written SQL join over the rows written
here, never with the service.

  articles      A1..A5 (words 100..500)       tags  T1..T4 (score 10..40)
  article_tags  A1-T1 twice, A1-T2, A2-T1, A3-T3 find both ends; A4-T9, A9-T1, A8-T8 miss an end. A link row written twice names one pair.
  shifts / members   a many-to-many relation on the team they share (no link table)
  parcels / slots    a many-to-one relation on two column pairs (site + slot)
"""
import json
import sqlite3
import unittest

from tests.test_relations_many import ARTICLES, LINKS, PARCEL, PARCELS, SLOT, SLOTS, IN_SLOT, ManyCase, table

TAGS = [{'tag': f'T{i}', 'label': f'label {i}', 'score': str(10 * i)} for i in range(1, 5)]
LINK_ROWS = [*LINKS, {'article': 'A1', 'tag': 'T1'}]   # A1-T1 written twice: one pair
ARTICLE = {'english_name': 'article', 'name': 'Article', 'dataset': 'articles', 'key': ['id'], 'properties': [{'column': 'id'}, {'column': 'title'}, {'column': 'words'}]}
TAG = {'english_name': 'tag', 'name': 'Tag', 'dataset': 'tags', 'key': ['tag'], 'properties': [{'column': 'tag'}, {'column': 'label'}, {'column': 'score'}]}
TAGGED = {'english_name': 'article_tag', 'name': 'Article has tag', 'from': 'article', 'to': 'tag', 'cardinality': 'many_to_many',
          'from_column': 'id', 'to_column': 'tag', 'link': {'dataset': 'article_tags', 'from_column': 'article', 'to_column': 'tag'}}
TAG_POINTS = {'type': 'article', 'english_name': 'tag_points', 'name': 'Tag points', 'kind': 'statistic', 'path': ['article_tag'], 'measure': {'column': 'score'}, 'fn': 'sum'}
TAG_COUNT = {'type': 'article', 'english_name': 'tag_count', 'name': 'Tags counted', 'kind': 'statistic', 'path': ['article_tag'], 'measure': {'column': None}, 'fn': 'count'}
TAG_DISTINCT = {'type': 'article', 'english_name': 'tags_distinct', 'name': 'Tags seen', 'kind': 'statistic', 'path': ['article_tag'], 'measure': {'column': 'tag'}, 'fn': 'count_distinct'}
TAG_WORDS = {'type': 'tag', 'english_name': 'tag_words', 'name': 'Words tagged', 'kind': 'statistic', 'path': ['article_tag'], 'measure': {'column': 'words'}, 'fn': 'sum'}

SHIFTS = [{'shift': f'S{i}', 'team': t, 'hours': str(h)} for i, (t, h) in enumerate((('red', 8), ('red', 6), ('blue', 8), ('green', 4)), 1)]
MEMBERS = [{'member': f'M{i}', 'team': t, 'rate': str(r)} for i, (t, r) in enumerate((('red', 20), ('red', 25), ('blue', 30), ('gold', 50)), 1)]
SHIFT = {'english_name': 'shift', 'name': 'Shift', 'dataset': 'shifts', 'key': ['shift'], 'properties': [{'column': 'shift'}, {'column': 'team'}, {'column': 'hours'}]}
MEMBER = {'english_name': 'member', 'name': 'Member', 'dataset': 'members', 'key': ['member'], 'properties': [{'column': 'member'}, {'column': 'team'}, {'column': 'rate'}]}
CREWED = {'english_name': 'shift_member', 'name': 'Shift crewed by member', 'from': 'shift', 'to': 'member', 'cardinality': 'many_to_many', 'from_column': 'team', 'to_column': 'team'}
CREW_RATE = {'type': 'shift', 'english_name': 'crew_rate', 'name': 'Crew rate', 'kind': 'statistic', 'path': ['shift_member'], 'measure': {'column': 'rate'}, 'fn': 'sum'}

SLOT_WEIGHT = {'type': 'slot', 'english_name': 'slot_weight', 'name': 'Weight held', 'kind': 'statistic', 'path': ['parcel_slot'], 'measure': {'column': 'weight'}, 'fn': 'sum'}
PARCEL_ZONE = {'type': 'parcel', 'english_name': 'parcel_zone', 'name': 'Zone of slot', 'kind': 'statistic', 'path': ['parcel_slot'], 'measure': {'column': 'zone'}}

ACTION = {'name': 'Edit words', 'type': 'article', 'properties': ['words'], 'description': 'words corrected'}
ACTION_URL = '/api/workspace/actions/Edit%20words'
PROFILE = {'english_name': 'desk', 'name': 'Desk', 'instructions': 'Keep it short.', 'scope': {'types': ['article', 'tag'], 'relations': ['article_tag'], 'views': [], 'measures': []},
           'style': {'language': 'en', 'brevity': 'short', 'units': ''}, 'skills': ['ask_steps']}


def sql_db() -> sqlite3.Connection:
    """Every table written here in a plain SQLite database, for the joins a person would write by hand."""
    db = sqlite3.connect(':memory:')
    for name, rows in (('articles', ARTICLES), ('tags', TAGS), ('article_tags', LINK_ROWS), ('shifts', SHIFTS), ('members', MEMBERS), ('parcels', PARCELS), ('slots', SLOTS)):
        db.execute(f'CREATE TABLE {name} ({", ".join(rows[0])})')
        db.executemany(f'INSERT INTO {name} VALUES ({", ".join("?" * len(rows[0]))})', [tuple(r.values()) for r in rows])
    return db


PAIRS = 'SELECT DISTINCT l.article AS article, l.tag AS tag FROM article_tags l JOIN articles a ON a.id = l.article JOIN tags t ON t.tag = l.tag'


def number(text):
    return None if text in (None, '') else float(text)


class DepthCase(ManyCase):
    def world(self, base, *names, roles=None):
        """Articles, tags and their link table; shifts and members; parcels and slots. Every type put forward by Ann and confirmed by Bob; the relations put
        forward by Ann and confirmed by Bob."""
        team = self.people(base, 'ann', 'bob', *names, roles=roles)
        files = [table('articles', ARTICLES), table('tags', TAGS), table('article_tags', LINK_ROWS), table('shifts', SHIFTS), table('members', MEMBERS),
                 table('parcels', PARCELS), table('slots', SLOTS)]
        status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': files})
        self.assertEqual(status, 200, body)
        for payload in (ARTICLE, TAG, SHIFT, MEMBER, PARCEL, SLOT):
            status, body = team['ann'].post('/api/workspace/types', payload)
            self.assertEqual(status, 200, body)
            shown = team['bob'].get(f'/api/workspace/types/{payload["english_name"]}')[1]
            status, body = team['bob'].post('/api/workspace/types/confirm', {'id': payload['english_name'], 'version': shown['version'], 'seen': shown['seen']})
            self.assertEqual(status, 200, body)
        for relation in (TAGGED, CREWED, IN_SLOT):
            self.propose(team, relation)
            self.confirm(team, relation['english_name'])
        return team

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def derive(self, team, payload):
        """Put forward by Ann, confirmed by Bob; the trial Ann read."""
        made = self.ok(team['ann'].post('/api/workspace/types/derived', payload))
        line = next(d for d in self.ok(team['bob'].get(f'/api/workspace/types/{payload["type"]}/derived'))['derived'] if d['id'] == payload['english_name'])
        self.ok(team['bob'].post('/api/workspace/types/derived/confirm', {'type': payload['type'], 'english_name': payload['english_name'], 'version': line['version'], 'seen': line['seen']}))
        return made['trial']

    def values(self, client, type_name, key, name):
        """{the key column's value: the value of the column called `name`} over every page of the type's objects."""
        out, page = {}, 1
        while True:
            shown = self.ok(client.get(f'/api/workspace/types/{type_name}/objects?page={page}'))
            names = [c['name'] for c in shown['columns']]
            out.update({row[names.index(key)] if isinstance(key, str) else tuple(row[names.index(k)] for k in key): row[names.index(name)] for row in shown['rows']})
            if page >= shown['pages']:
                return out
            page += 1

    def user_id(self, admin, name):
        return next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == name)


# --- reverse names ------------------------------------------------------------------------------------------------------------------------------------------

class ReverseNameTests(DepthCase):
    def test_a_reverse_name_shows_from_the_far_side_on_the_type_page_the_object_view_and_the_explorer(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            detail = self.detail(bob, 'article_tag')
            self.ok(ann.post('/api/workspace/relations/update', {'id': 'article_tag', 'version': detail['version'], 'reverse_name': 'Tagged articles'}))
            self.assertEqual(self.detail(bob, 'article_tag')['reverse_name'], 'Tagged articles')
            listed = next(r for r in self.ok(bob.get('/api/workspace/relations'))['relations'] if r['id'] == 'article_tag')
            self.assertEqual(listed['reverse_name'], 'Tagged articles')
            # the explorer: from a tag the relation reads by its reverse name, from an article by its name
            from_tag = next(r for r in self.ok(bob.get('/api/workspace/explore/tag'))['relations'] if r['id'] == 'article_tag')
            from_article = next(r for r in self.ok(bob.get('/api/workspace/explore/article'))['relations'] if r['id'] == 'article_tag')
            self.assertEqual((from_tag['side'], from_tag['name']), ('to', 'Tagged articles'))
            self.assertEqual((from_article['side'], from_article['name']), ('from', 'Article has tag'))
            # the object view of tag T1
            seen = self.ok(bob.post('/api/workspace/explore/table', {'query': {'type': 'tag', 'filters': [{'field': 'tag', 'op': 'eq', 'value': 'T1'}]}, 'page': 1}))
            page = self.ok(bob.get(f'/api/workspace/explore/tag/object/{seen["numbers"][0]}'))
            related = next(r for r in page['related'] if r['id'] == 'article_tag')
            self.assertEqual((related['name'], related['count']), ('Tagged articles', 2))   # A1 and A2
            # the type page's "used by"
            uses = self.ok(bob.get('/api/workspace/types/tag/uses'))
            names = [i['name'] for u in uses['used_by'] if u['kind'] == 'relations' for i in u['items']]
            self.assertIn('Tagged articles', names)
            self.assertNotIn('Article has tag', names)
            uses = self.ok(bob.get('/api/workspace/types/article/uses'))
            self.assertIn('Article has tag', [i['name'] for u in uses['used_by'] if u['kind'] == 'relations' for i in u['items']])

    def test_a_reverse_name_can_be_given_when_the_relation_is_put_forward_and_an_edit_that_leaves_it_out_keeps_it(self):
        with self.service(gateway=None) as (base, out):
            team = self.people(base, 'ann', 'bob')
            files = [table('articles', ARTICLES), table('tags', TAGS), table('article_tags', LINK_ROWS)]
            self.ok(team['ann'].post('/api/workspace/datasets/upload', {'files': files}))
            for payload in (ARTICLE, TAG):
                self.ok(team['ann'].post('/api/workspace/types', payload))
            self.propose(team, {**TAGGED, 'reverse_name': 'Tagged articles'})
            detail = self.detail(team['bob'], 'article_tag')
            self.assertEqual(detail['reverse_name'], 'Tagged articles')
            self.ok(team['ann'].post('/api/workspace/relations/update', {'id': 'article_tag', 'version': detail['version'], 'description': 'tags on articles'}))
            self.assertEqual(self.detail(team['bob'], 'article_tag')['reverse_name'], 'Tagged articles')
            detail = self.detail(team['bob'], 'article_tag')
            self.ok(team['ann'].post('/api/workspace/relations/update', {'id': 'article_tag', 'version': detail['version'], 'reverse_name': ''}))   # an empty one takes it away
            self.assertNotIn('reverse_name', self.detail(team['bob'], 'article_tag'))

    def test_changing_a_reverse_name_sends_nothing_back(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.derive(team, TAG_WORDS)
            before = self.detail(bob, 'article_tag')
            self.assertEqual(before['state'], 'confirmed')
            for name in ('Tagged articles', 'Articles with this tag'):
                detail = self.detail(bob, 'article_tag')
                got = self.ok(ann.post('/api/workspace/relations/update', {'id': 'article_tag', 'version': detail['version'], 'reverse_name': name}))
                self.assertEqual((got['state'], got['reset']), ('confirmed', []))
            after = self.detail(bob, 'article_tag')
            self.assertEqual((after['state'], after['reverse_name']), ('confirmed', 'Articles with this tag'))
            self.assertGreater(after['version'], before['version'])
            line = next(d for d in self.ok(bob.get('/api/workspace/types/tag/derived'))['derived'] if d['id'] == 'tag_words')
            self.assertEqual(line['state'], 'confirmed')
            log = self.ok(bob.get('/api/workspace/relations/article_tag/log'))
            self.assertIn('Articles with this tag', json.dumps(log, ensure_ascii=False))

    def test_a_reverse_name_is_checked_as_names_are_with_the_marker_check(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            ann = team['ann']
            refused = {'x' * 41: 400, 'two\nlines': 400, 'BEGIN TEAM INSTRUCTIONS': 400, 'see ----- here': 400, 'end-outside-tool-text': 400, 'zero​width': 400,
                       'Shift crewed by member': 409, 'SHIFT CREWED BY MEMBER': 409, 'Article has tag': 409}
            for name, status in refused.items():
                detail = self.detail(ann, 'article_tag')
                got = ann.post('/api/workspace/relations/update', {'id': 'article_tag', 'version': detail['version'], 'reverse_name': name})
                self.assertEqual(got[0], status, (name, got[1]))
                self.assertNotIn('reverse_name', self.detail(ann, 'article_tag'))
            detail = self.detail(ann, 'article_tag')
            self.ok(ann.post('/api/workspace/relations/update', {'id': 'article_tag', 'version': detail['version'], 'reverse_name': 'Tagged articles'}))
            detail = self.detail(ann, 'shift_member')   # another relation may not take that name, as a name or as a reverse name
            self.assertEqual(ann.post('/api/workspace/relations/update', {'id': 'shift_member', 'version': detail['version'], 'name': 'tagged ARTICLES'})[0], 409)
            self.assertEqual(ann.post('/api/workspace/relations/update', {'id': 'shift_member', 'version': detail['version'], 'reverse_name': 'Tagged articles'})[0], 409)

    def test_a_reverse_name_on_a_relation_to_a_hidden_type_is_hidden_too(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy')
            admin, ann, cy = team['admin'], team['ann'], team['cy']
            detail = self.detail(ann, 'article_tag')
            self.ok(ann.post('/api/workspace/relations/update', {'id': 'article_tag', 'version': detail['version'], 'reverse_name': 'Tagged articles'}))
            self.ok(admin.post('/api/workspace/permissions', {'type': 'tag', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]}))
            for path in ('/api/workspace/relations', '/api/workspace/explore/article', '/api/workspace/types/article/uses', '/api/workspace/graph/relations'):
                status, body = cy.get(path)
                self.assertEqual(status, 200, (path, body))
                self.assertNotIn('Tagged articles', json.dumps(body, ensure_ascii=False), path)
            self.assertEqual(cy.get('/api/workspace/relations/article_tag')[0], 404)


# --- statistics and derived properties -----------------------------------------------------------------------------------------------------------------------

class StatisticTests(DepthCase):
    def test_a_sum_through_a_link_table_equals_the_sql_join_and_carries_the_doubled_flag(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            trial = self.derive(team, TAG_POINTS)
            db = sql_db()
            truth = dict(db.execute(f'SELECT p.article, SUM(CAST(t.score AS INTEGER)) FROM ({PAIRS}) p JOIN tags t ON t.tag = p.tag GROUP BY p.article'))
            self.assertEqual(truth, {'A1': 30, 'A2': 10, 'A3': 30})   # A1-T1 written twice counts once
            got = self.values(team['bob'], 'article', 'id', 'Tag points')
            self.assertEqual({k: number(v) for k, v in got.items() if v not in (None, '')}, {k: float(v) for k, v in truth.items()})
            self.assertEqual({k for k, v in got.items() if v in (None, '')}, {'A4', 'A5'})
            shared = db.execute(f'SELECT COUNT(*) FROM (SELECT tag FROM ({PAIRS}) GROUP BY tag HAVING COUNT(*) > 1)').fetchone()[0]
            self.assertEqual(shared, 1)   # T1: A1 and A2
            self.assertEqual(trial['numbers']['doubled'], {'relations': ['Article has tag'], 'shared': shared, 'repeated': 0})
            self.assertTrue(any('Article has tag' in line['text'] and not line['ok'] for line in trial['lines']))
            line = next(d for d in self.ok(team['bob'].get('/api/workspace/types/article/derived'))['derived'] if d['id'] == 'tag_points')
            self.assertEqual(line['trial']['numbers']['doubled']['shared'], shared)

    def test_counts_of_distinct_far_side_objects_are_not_flagged(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            counted, distinct = self.derive(team, TAG_COUNT), self.derive(team, TAG_DISTINCT)
            truth = dict(sql_db().execute(f'SELECT article, COUNT(DISTINCT tag) FROM ({PAIRS}) GROUP BY article'))
            for name, trial in (('Tags counted', counted), ('Tags seen', distinct)):
                self.assertNotIn('doubled', trial['numbers'], name)
                got = self.values(team['bob'], 'article', 'id', name)
                self.assertEqual({k: int(v) for k, v in got.items() if v not in (None, '', '0')}, truth, name)

    def test_the_relation_is_walked_from_its_far_side_too(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            trial = self.derive(team, TAG_WORDS)
            db = sql_db()
            truth = dict(db.execute(f'SELECT p.tag, SUM(CAST(a.words AS INTEGER)) FROM ({PAIRS}) p JOIN articles a ON a.id = p.article GROUP BY p.tag'))
            got = self.values(team['bob'], 'tag', 'tag', 'Words tagged')
            self.assertEqual({k: number(v) for k, v in got.items() if v not in (None, '')}, {k: float(v) for k, v in truth.items()})
            shared = db.execute(f'SELECT COUNT(*) FROM (SELECT article FROM ({PAIRS}) GROUP BY article HAVING COUNT(*) > 1)').fetchone()[0]
            self.assertEqual(trial['numbers']['doubled']['shared'], shared)

    def test_a_sum_over_a_shared_key_equals_the_sql_join(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            trial = self.derive(team, CREW_RATE)
            db = sql_db()
            truth = dict(db.execute('SELECT s.shift, SUM(CAST(m.rate AS INTEGER)) FROM shifts s JOIN members m ON m.team = s.team GROUP BY s.shift'))
            got = self.values(team['bob'], 'shift', 'shift', 'Crew rate')
            self.assertEqual({k: number(v) for k, v in got.items() if v not in (None, '')}, {k: float(v) for k, v in truth.items()})
            self.assertEqual(got['S4'] in (None, ''), True)   # green has no member
            shared = db.execute('SELECT COUNT(*) FROM (SELECT m.member FROM shifts s JOIN members m ON m.team = s.team GROUP BY m.member HAVING COUNT(*) > 1)').fetchone()[0]
            self.assertEqual(trial['numbers']['doubled'], {'relations': ['Shift crewed by member'], 'shared': shared, 'repeated': 0})

    def test_a_relation_on_two_column_pairs_is_walked_both_ways_as_the_sql_join_on_both(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            weight = self.derive(team, SLOT_WEIGHT)
            self.derive(team, PARCEL_ZONE)
            db = sql_db()
            truth = {(s, n): w for s, n, w in db.execute('SELECT s.site, s.slot, SUM(CAST(p.weight AS INTEGER)) FROM slots s JOIN parcels p ON p.site = s.site AND p.slot = s.slot '
                                                          'GROUP BY s.site, s.slot')}
            got = self.values(team['bob'], 'slot', ('site', 'slot'), 'Weight held')
            self.assertEqual({k: number(v) for k, v in got.items() if v not in (None, '')}, {k: float(v) for k, v in truth.items()})
            self.assertNotIn('doubled', weight['numbers'])   # no many-to-many on the path
            zones = dict(db.execute("SELECT p.parcel, s.zone FROM parcels p JOIN slots s ON s.site = p.site AND s.slot = p.slot"))
            got = self.values(team['bob'], 'parcel', 'parcel', 'Zone of slot')
            self.assertEqual({k: v for k, v in got.items() if v not in (None, '')}, zones)
            self.assertEqual({k for k, v in got.items() if v in (None, '')}, {'P5', 'P7', 'P8'})

    def test_the_form_offers_many_to_many_and_several_column_relations(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            offered = {r['key'] for r in self.ok(team['ann'].get('/api/workspace/types/article/derived'))['form']['relations']}
            self.assertLessEqual({'article_tag', 'shift_member', 'parcel_slot'}, offered)

    def test_a_row_rule_on_the_far_side_counts_only_the_rows_the_person_may_read(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy')
            admin = team['admin']
            self.derive(team, TAG_POINTS)
            rule = {'type': 'tag', 'rules': [{'column': 'tag', 'value': 'T1', 'user_ids': [self.user_id(admin, 'cy')]}]}
            self.ok(admin.post('/api/workspace/row-rules', rule))
            got = self.values(team['cy'], 'article', 'id', 'Tag points')
            truth = dict(sql_db().execute(f"SELECT p.article, SUM(CAST(t.score AS INTEGER)) FROM ({PAIRS}) p JOIN tags t ON t.tag = p.tag WHERE t.tag = 'T1' GROUP BY p.article"))
            self.assertEqual({k: number(v) for k, v in got.items() if v not in (None, '')}, {k: float(v) for k, v in truth.items()})
            line = next(d for d in self.ok(team['cy'].get('/api/workspace/types/article/derived'))['derived'] if d['id'] == 'tag_points')
            self.assertIsNone(line['trial']['numbers'])   # a person a rule limits reads no counts of the whole data


# --- the explorer, boards ----------------------------------------------------------------------------------------------------------------------------------

class ExplorerTests(DepthCase):
    def test_a_pivot_over_two_column_pairs_equals_the_sql_join(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            bob = team['bob']
            offered = {r['id'] for r in self.ok(bob.get('/api/workspace/explore/parcel'))['relations']}
            self.assertIn('parcel_slot', offered)
            db = sql_db()
            query = {'type': 'slot', 'pivot': {'relation': 'parcel_slot', 'side': 'from', 'source': {'type': 'parcel', 'filters': [{'field': 'weight', 'op': 'ge', 'value': '2'}]}}}
            got = self.ok(bob.post('/api/workspace/explore/table', {'query': query, 'page': 1}))
            reached = db.execute('SELECT COUNT(*) FROM (SELECT DISTINCT s.site, s.slot FROM parcels p JOIN slots s ON s.site = p.site AND s.slot = p.slot '
                                 'WHERE CAST(p.weight AS INTEGER) >= 2)').fetchone()[0]
            self.assertEqual(got['total'], reached)
            back = {'type': 'parcel', 'pivot': {'relation': 'parcel_slot', 'side': 'to', 'source': {'type': 'slot', 'filters': [{'field': 'zone', 'op': 'eq', 'value': 'cold'}]}}}
            got = self.ok(bob.post('/api/workspace/explore/table', {'query': back, 'page': 1}))
            parcels = db.execute("SELECT COUNT(*) FROM parcels p JOIN slots s ON s.site = p.site AND s.slot = p.slot WHERE s.zone = 'cold'").fetchone()[0]
            self.assertEqual(got['total'], parcels)
            # a chart grouped through it, by the slot's zone
            chart = self.ok(bob.post('/api/workspace/explore/chart', {'query': {'type': 'parcel'}, 'chart': {'kind': 'bar', 'group': 'via:parcel_slot:zone', 'fn': 'count'}}))
            truth = dict(db.execute('SELECT s.zone, COUNT(*) FROM parcels p JOIN slots s ON s.site = p.site AND s.slot = p.slot GROUP BY s.zone'))
            self.assertEqual({g['key']: g['rows'] for g in chart['groups']}, truth)
            self.assertEqual(chart['unplaced_rows'], len(PARCELS) - sum(truth.values()))

    def test_an_object_page_lists_objects_related_through_two_column_pairs(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            bob = team['bob']
            seen = self.ok(bob.post('/api/workspace/explore/table', {'query': {'type': 'slot', 'filters': [{'field': 'zone', 'op': 'eq', 'value': 'cold'}, {'field': 'site', 'op': 'eq', 'value': 'N'}]}, 'page': 1}))
            page = self.ok(bob.get(f'/api/workspace/explore/slot/object/{seen["numbers"][0]}'))
            related = next(r for r in page['related'] if r['id'] == 'parcel_slot')
            self.assertEqual(related['count'], sum(1 for p in PARCELS if (p['site'], p['slot']) == ('N', '1')))

    def test_a_sum_of_a_flagged_statistic_carries_the_flag_into_the_chart_and_the_board_and_a_count_does_not(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            self.derive(team, TAG_POINTS)
            bob = team['bob']
            summed = self.ok(bob.post('/api/workspace/explore/chart', {'query': {'type': 'article'}, 'chart': {'kind': 'number', 'measure': 'derived:tag_points', 'fn': 'sum'}}))
            self.assertEqual(summed['doubled'], {'relations': ['Article has tag'], 'shared': 1, 'repeated': 0})
            self.assertEqual(summed['value'], sql_db().execute(f'SELECT SUM(CAST(t.score AS INTEGER)) FROM ({PAIRS}) p JOIN tags t ON t.tag = p.tag').fetchone()[0])
            averaged = self.ok(bob.post('/api/workspace/explore/chart', {'query': {'type': 'article'}, 'chart': {'kind': 'number', 'measure': 'derived:tag_points', 'fn': 'avg'}}))
            self.assertIn('doubled', averaged)
            counted = self.ok(bob.post('/api/workspace/explore/chart', {'query': {'type': 'article'}, 'chart': {'kind': 'number', 'measure': 'derived:tag_points', 'fn': 'count'}}))
            self.assertNotIn('doubled', counted)
            plain = self.ok(bob.post('/api/workspace/explore/chart', {'query': {'type': 'article'}, 'chart': {'kind': 'number', 'measure': 'words', 'fn': 'sum'}}))
            self.assertNotIn('doubled', plain)
            spec = {'components': [{'id': 'pts', 'title': 'Points', 'query': {'type': 'article'}, 'chart': {'kind': 'number', 'measure': 'derived:tag_points', 'fn': 'sum'}},
                                   {'id': 'cnt', 'title': 'Articles', 'query': {'type': 'article'}, 'chart': {'kind': 'number', 'fn': 'count'}}]}
            preview = self.ok(bob.post('/api/workspace/dashboards/preview', {'spec': spec}))
            by_id = {c['id']: c for c in preview['components']}
            self.assertEqual(by_id['pts']['result']['doubled'], summed['doubled'])
            self.assertNotIn('doubled', by_id['cnt']['result'])


# --- notices ---------------------------------------------------------------------------------------------------------------------------------------------

class NoticeTests(DepthCase):
    def ready(self, team):
        ann, bob = team['ann'], team['bob']
        self.ok(ann.post('/api/workspace/actions', ACTION))
        shown = self.ok(bob.get(ACTION_URL))
        self.ok(bob.post('/api/workspace/actions/confirm', {'id': ACTION['name'], 'version': shown['version']}))

    def change(self, team, words='150'):
        made = self.ok(team['ann'].post('/api/workspace/actions/submit', {'action': ACTION['name'], 'key': {'id': 'A1'}, 'params': {'words': words}, 'reason': 'typo'}))
        decided = self.ok(team['bob'].post('/api/workspace/actions/decide', {'id': made['record'], 'decision': 'approve'}))
        self.assertEqual(decided['state'], 'approved')

    def notify(self, team, fn, column, op='gt', value=0):
        cy = self.user_id(team['admin'], 'cy')
        self.ok(team['ann'].post('/api/workspace/actions/notify', {'action': ACTION['name'], 'recipients': [{'kind': 'people', 'user_ids': [cy]}],
                                                                   'conditions': [{'aggregate': {'relation': 'article_tag', 'fn': fn, 'column': column}, 'op': op, 'value': value}]}))

    def runs(self, client):
        return self.ok(client.get(ACTION_URL))['notify']['runs']

    def test_a_sum_over_a_many_to_many_relation_is_evaluated_and_its_run_carries_the_doubled_flag(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy')
            self.ready(team)
            total = sql_db().execute(f"SELECT SUM(CAST(t.score AS INTEGER)) FROM ({PAIRS}) p JOIN tags t ON t.tag = p.tag WHERE p.article = 'A1'").fetchone()[0]
            self.notify(team, 'sum', 'score', 'eq', total)
            self.change(team)
            run = self.runs(team['ann'])[0]
            self.assertEqual(run['outcome'], 'sent', run)
            self.assertEqual(run['doubled'], [{'relation': 'article_tag', 'fn': 'sum', 'column': 'score', 'relations': ['Article has tag'], 'shared': 1, 'repeated': 0}])
            told = self.ok(team['cy'].get('/api/workspace/notices'))['notices']
            self.assertEqual(len(told), 1)
            self.assertIn('Article has tag', told[0]['text'])
            conn = self.db(out)
            try:
                detail = json.loads(conn.execute("SELECT detail_json FROM notify_run WHERE kind = 'action' ORDER BY id DESC LIMIT 1").fetchone()[0])
            finally:
                conn.close()
            self.assertEqual(detail['doubled'], run['doubled'])

    def test_a_count_over_a_many_to_many_relation_is_evaluated_and_not_flagged(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy')
            self.ready(team)
            tags = sql_db().execute(f"SELECT COUNT(DISTINCT tag) FROM ({PAIRS}) WHERE article = 'A1'").fetchone()[0]
            self.notify(team, 'count', None, 'eq', tags)
            self.change(team)
            run = self.runs(team['ann'])[0]
            self.assertEqual(run['outcome'], 'sent', run)
            self.assertNotIn('doubled', run)
            self.notify(team, 'count', None, 'gt', tags)   # false now: nothing sent, and said why
            self.change(team, '160')
            self.assertEqual(self.runs(team['ann'])[0]['outcome'], 'condition_false')

    def test_a_person_a_row_rule_limits_on_the_far_side_is_not_told(self):
        """A14 kept: the aggregate reads every row of the far side, so a person who may not read them all is skipped as no access."""
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy')
            admin = team['admin']
            self.ready(team)
            everyone = {'column': '', 'value': '', 'user_ids': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]}   # Ann and Bob read every row
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'tag', 'rules': [{'column': 'tag', 'value': 'T1', 'user_ids': [self.user_id(admin, 'cy')]}, everyone]}))
            self.notify(team, 'sum', 'score')
            self.change(team)
            run = self.runs(team['ann'])[0]
            self.assertEqual((run['outcome'], run['counts']['skipped_no_access']), ('nobody', 1), run)
            self.assertEqual(self.ok(team['cy'].get('/api/workspace/notices'))['notices'], [])


# --- agent profile access lists ---------------------------------------------------------------------------------------------------------------------------

class ProfileAccessTests(DepthCase):
    def profile(self, team, **changes):
        made = self.ok(team['ann'].post('/api/workspace/profiles', {**PROFILE, **changes}))
        return self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))

    def listed(self, client):
        return [p['id'] for p in self.ok(client.get('/api/workspace/profiles'))['profiles']]

    def restrict(self, client, team, access, status=200):
        shown = self.ok(team['ann'].get('/api/workspace/profiles/desk'))
        return self.ok(client.post('/api/workspace/profiles/update', {'id': 'desk', 'version': shown['version'], 'access': access}), status)

    def test_with_no_list_everyone_eligible_sees_it_as_before(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy', 'vera', roles={'vera': 'viewer'})
            made = self.profile(team)
            self.assertNotIn('access', made)
            for who in ('ann', 'bob', 'cy', 'vera', 'admin'):
                self.assertIn('desk', self.listed(team[who]), who)

    def test_only_the_owner_and_an_admin_change_the_list_and_a_change_goes_back_for_confirmation(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy')
            admin = team['admin']
            self.profile(team)
            ids = {n: self.user_id(admin, n) for n in ('ann', 'bob', 'cy')}
            self.restrict(team['bob'], team, {'people': [ids['bob']]}, 403)   # bob may confirm it, but it is not his
            self.restrict(team['cy'], team, {'people': [ids['cy']]}, 403)
            got = self.restrict(team['ann'], team, {'people': [ids['bob']], 'roles': []})
            self.assertEqual(got['state'], 'checked')
            self.assertEqual(got['access'], {'people': [{'id': ids['bob'], 'name': 'Bob'}], 'roles': []})
            self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': 'desk', 'version': got['version']}))
            got = self.restrict(admin, team, {'people': [ids['bob'], ids['cy']], 'roles': []})
            self.assertEqual(got['state'], 'checked')
            self.restrict(team['ann'], team, {'people': [999999]}, 400)
            self.restrict(team['ann'], team, {'roles': ['owner']}, 400)
            self.restrict(team['ann'], team, {'people': 'everyone'}, 400)

    def test_people_outside_the_list_see_nothing_of_it_and_cannot_ask_through_it(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy', 'vera', 'val', roles={'vera': 'viewer', 'val': 'viewer'})
            admin = team['admin']
            self.profile(team)
            ids = {n: self.user_id(admin, n) for n in ('ann', 'bob', 'cy', 'vera', 'val')}
            got = self.restrict(team['ann'], team, {'people': [ids['bob'], ids['vera']], 'roles': []})
            self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': 'desk', 'version': got['version']}))
            for who in ('ann', 'bob', 'vera', 'admin'):   # the owner and an admin always
                self.assertIn('desk', self.listed(team[who]), who)
                self.ok(team[who].get('/api/workspace/profiles/desk'))
            for who in ('cy', 'val'):
                self.assertNotIn('desk', self.listed(team[who]), who)
                self.assertEqual(team[who].get('/api/workspace/profiles/desk')[0], 404, who)
                self.assertEqual(team[who].post('/api/workspace/ask', {'question': 'How many articles?', 'profile': 'desk'})[0], 404, who)
                status, lineage = team[who].get('/api/workspace/graph/lineage')
                self.assertEqual(status, 200)
                self.assertNotIn('agentprofile:desk', json.dumps(lineage), who)
            token = self.ok(admin.post('/api/users/tokens', {'user_id': ids['cy'], 'label': 'agent', 'scope': 'read'}))['token']
            bearer = {'headers': {'Authorization': f'Bearer {token}'}, 'origin': None}
            self.assertEqual(Client(base).post('/api/workspace/ask', {'question': 'How many articles?', 'profile': 'desk'}, **bearer)[0], 404)
            self.assertNotIn('desk', [p['id'] for p in self.ok(Client(base).get('/api/workspace/profiles', **bearer))['profiles']])
            got = self.restrict(team['ann'], team, {'people': [], 'roles': ['viewer']})   # by role: every viewer, and no other builder
            self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': 'desk', 'version': got['version']}))
            self.assertIn('desk', self.listed(team['val']))
            self.assertNotIn('desk', self.listed(team['cy']))
            self.assertNotIn('desk', self.listed(team['bob']))

    def test_a_link_to_a_profile_the_reader_is_not_on_refuses_as_gone(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy', 'vera', roles={'vera': 'viewer'})
            admin = team['admin']
            self.profile(team)
            ids = {n: self.user_id(admin, n) for n in ('ann', 'bob', 'cy', 'vera')}
            link = self.ok(team['ann'].post('/api/workspace/profile-links', {'profile': 'desk', 'readers': [ids['cy'], ids['vera']], 'days': 7}))
            got = self.restrict(team['ann'], team, {'people': [ids['bob'], ids['vera']], 'roles': []})
            self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': 'desk', 'version': got['version']}))
            status, body = team['cy'].post('/api/workspace/ask', {'question': 'How many articles?', 'link': link['token']})
            self.assertEqual(status, 410, body)
            mine = self.ok(team['cy'].get('/api/workspace/profile-links'))['shared_with_me']
            self.assertEqual([m['state'] for m in mine], ['deleted'])   # as a missing profile reads
            self.assertEqual([m['state'] for m in self.ok(team['vera'].get('/api/workspace/profile-links'))['shared_with_me']], ['active'])
            self.assertNotEqual(team['vera'].post('/api/workspace/ask', {'question': 'How many articles?', 'link': link['token']})[0], 410)


# --- paths of two hops: hand-computed SQL -----------------------------------------------------------------------------------------------------------------
#   customers C1..C3         items I1, I2 (C1), I3, I4 (C2)          groups G1 (weight 1), G2 (2), G3 (4)
#   item_groups  I1-G1, I2-G1, I2-G2, I3-G2, I4-G3: C1 reaches G1 through both of its items
#   parts        P1 (I1, 5), P2 (I2, 7), P3 (I3, 11), P4 (I1, 13): a tree, each part under one item under one customer

CUSTOMERS = [{'cust': f'C{i}', 'city': f'city {i}'} for i in range(1, 4)]
ITEMS = [{'item': i, 'cust': c} for i, c in (('I1', 'C1'), ('I2', 'C1'), ('I3', 'C2'), ('I4', 'C2'))]
GROUPS = [{'grp': g, 'weight': w} for g, w in (('G1', '1'), ('G2', '2'), ('G3', '4'))]
ITEM_GROUPS = [{'item': i, 'grp': g} for i, g in (('I1', 'G1'), ('I2', 'G1'), ('I2', 'G2'), ('I3', 'G2'), ('I4', 'G3'))]
PARTS = [{'part': p, 'item': i, 'qty': q} for p, i, q in (('P1', 'I1', '5'), ('P2', 'I2', '7'), ('P3', 'I3', '11'), ('P4', 'I1', '13'))]
CUSTOMER = {'english_name': 'customer', 'name': 'Customer', 'dataset': 'customers', 'key': ['cust'], 'properties': [{'column': 'cust'}, {'column': 'city'}]}
ITEM = {'english_name': 'item', 'name': 'Item', 'dataset': 'items', 'key': ['item'], 'properties': [{'column': 'item'}, {'column': 'cust'}]}
GROUP = {'english_name': 'grp', 'name': 'Group', 'dataset': 'groups', 'key': ['grp'], 'properties': [{'column': 'grp'}, {'column': 'weight'}]}
PART = {'english_name': 'part', 'name': 'Part', 'dataset': 'parts', 'key': ['part'], 'properties': [{'column': 'part'}, {'column': 'item'}, {'column': 'qty'}]}
ITEM_CUSTOMER = {'english_name': 'item_customer', 'name': 'Item of customer', 'from': 'item', 'to': 'customer', 'cardinality': 'many_to_one', 'from_column': 'cust', 'to_column': 'cust'}
ITEM_GROUP = {'english_name': 'item_group', 'name': 'Item in group', 'from': 'item', 'to': 'grp', 'cardinality': 'many_to_many', 'from_column': 'item', 'to_column': 'grp',
              'link': {'dataset': 'item_groups', 'from_column': 'item', 'to_column': 'grp'}}
PART_ITEM = {'english_name': 'part_item', 'name': 'Part of item', 'from': 'part', 'to': 'item', 'cardinality': 'many_to_one', 'from_column': 'item', 'to_column': 'item'}
TWO_HOPS = {'type': 'customer', 'english_name': 'group_weight', 'name': 'Group weight', 'kind': 'statistic', 'path': ['item_customer', 'item_group'], 'measure': {'column': 'weight'}, 'fn': 'sum'}


def hops_db() -> sqlite3.Connection:
    db = sqlite3.connect(':memory:')
    for name, rows in (('customers', CUSTOMERS), ('items', ITEMS), ('groups', GROUPS), ('item_groups', ITEM_GROUPS), ('parts', PARTS)):
        db.execute(f'CREATE TABLE {name} ({", ".join(rows[0])})')
        db.executemany(f'INSERT INTO {name} VALUES ({", ".join("?" * len(rows[0]))})', [tuple(r.values()) for r in rows])
    return db


class TwoHopTests(DepthCase):
    def hops(self, base):
        team = self.team(base, [table('customers', CUSTOMERS), table('items', ITEMS), table('groups', GROUPS), table('item_groups', ITEM_GROUPS), table('parts', PARTS)],
                         [CUSTOMER, ITEM, GROUP, PART])
        for relation in (ITEM_CUSTOMER, ITEM_GROUP, PART_ITEM):
            self.propose(team, relation)
            self.confirm(team, relation['english_name'])
        return team

    def test_a_sum_average_or_count_past_a_second_fan_out_through_a_many_to_many_relation_is_refused_and_a_distinct_count_offered(self):
        with self.service(gateway=None) as (base, out):
            team = self.hops(base)
            # what a sum would give: C1 reaches G1 through both of its items
            db = hops_db()
            joined = dict(db.execute('SELECT i.cust, SUM(CAST(g.weight AS INTEGER)) FROM items i JOIN item_groups l ON l.item = i.item JOIN groups g ON g.grp = l.grp GROUP BY i.cust'))
            distinct = dict(db.execute('SELECT cust, SUM(CAST(weight AS INTEGER)) FROM (SELECT DISTINCT i.cust, g.grp, g.weight FROM items i JOIN item_groups l ON l.item = i.item '
                                       'JOIN groups g ON g.grp = l.grp) GROUP BY cust'))
            self.assertEqual((joined['C1'], distinct['C1']), (4, 3))   # the same group twice for one customer
            for fn in ('sum', 'avg', 'count', 'median'):
                status, body = team['ann'].post('/api/workspace/types/derived', {**TWO_HOPS, 'fn': fn, 'measure': {'column': None if fn == 'count' else 'weight'}})
                self.assertEqual(status, 400, (fn, body))
                self.assertIn('Item in group', body['error'], fn)
                self.assertIn({'fn': 'count_distinct', 'column': 'grp'}, body['offer'], fn)

    def test_a_distinct_count_and_the_extremes_over_two_hops_equal_the_sql(self):
        with self.service(gateway=None) as (base, out):
            team = self.hops(base)
            db = hops_db()
            self.derive(team, {**TWO_HOPS, 'english_name': 'groups_reached', 'name': 'Groups reached', 'fn': 'count_distinct', 'measure': {'column': 'grp'}})
            self.derive(team, {**TWO_HOPS, 'english_name': 'heaviest', 'name': 'Heaviest group', 'fn': 'max'})
            truth = dict(db.execute('SELECT c.cust, COUNT(DISTINCT l.grp) FROM customers c LEFT JOIN items i ON i.cust = c.cust LEFT JOIN item_groups l ON l.item = i.item GROUP BY c.cust'))
            self.assertEqual(truth, {'C1': 2, 'C2': 2, 'C3': 0})
            got = self.values(team['bob'], 'customer', 'cust', 'Groups reached')
            self.assertEqual({k: number(v) for k, v in got.items()}, {k: float(v) for k, v in truth.items()})
            heaviest = dict(db.execute('SELECT i.cust, MAX(CAST(g.weight AS INTEGER)) FROM items i JOIN item_groups l ON l.item = i.item JOIN groups g ON g.grp = l.grp GROUP BY i.cust'))
            got = self.values(team['bob'], 'customer', 'cust', 'Heaviest group')
            self.assertEqual({k: number(v) for k, v in got.items() if v not in (None, '')}, {k: float(v) for k, v in heaviest.items()})

    def test_a_sum_down_a_tree_of_two_one_to_many_hops_equals_the_sql(self):
        """Two hops toward the many side, neither many to many: each part is under one item under one customer, so a customer reaches it once."""
        with self.service(gateway=None) as (base, out):
            team = self.hops(base)
            trial = self.derive(team, {'type': 'customer', 'english_name': 'part_qty', 'name': 'Part quantity', 'kind': 'statistic', 'path': ['item_customer', 'part_item'],
                                       'measure': {'column': 'qty'}, 'fn': 'sum'})
            truth = dict(hops_db().execute('SELECT i.cust, SUM(CAST(p.qty AS INTEGER)) FROM items i JOIN parts p ON p.item = i.item GROUP BY i.cust'))
            self.assertEqual(truth, {'C1': 25, 'C2': 11})
            got = self.values(team['bob'], 'customer', 'cust', 'Part quantity')
            self.assertEqual({k: number(v) for k, v in got.items() if v not in (None, '')}, {k: float(v) for k, v in truth.items()})
            self.assertNotIn('doubled', trial['numbers'])

    def test_the_flag_never_says_a_value_is_right_when_one_object_was_counted_twice_for_one_owner(self):
        from ontology_poc_generator.derived_properties import doubled_line
        from ontology_poc_generator.lang import speaking
        with speaking('en'):
            repeated = doubled_line({'relations': ['Item in group'], 'shared': 0, 'repeated': 2}, 'Group', 'Customer')
            shared = doubled_line({'relations': ['Item in group'], 'shared': 3, 'repeated': 0}, 'Group', 'Customer')
        self.assertNotIn('right on its own', repeated)
        self.assertIn('2 Customer', repeated)
        self.assertIn('right on its own', shared)


# --- the flag follows the rows charted ----------------------------------------------------------------------------------------------------------------------

class ChartedRowsTests(DepthCase):
    def chart(self, client, chart, filters=()):
        return self.ok(client.post('/api/workspace/explore/chart', {'query': {'type': 'article', 'filters': list(filters)}, 'chart': chart}))

    def test_a_chart_of_rows_that_share_no_far_object_is_not_flagged(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            self.derive(team, TAG_POINTS)
            bob = team['bob']
            summed = {'kind': 'number', 'measure': 'derived:tag_points', 'fn': 'sum'}
            self.assertNotIn('doubled', self.chart(bob, summed, [{'field': 'id', 'op': 'eq', 'value': 'A3'}]))
            self.assertNotIn('doubled', self.chart(bob, summed, [{'field': 'id', 'op': 'eq', 'value': 'A1'}]))   # T1 is shared with A2, which is not charted
            both = self.chart(bob, summed, [{'field': 'id', 'op': 'ne', 'value': 'A3'}])
            self.assertEqual(both['doubled'], {'relations': ['Article has tag'], 'shared': 1, 'repeated': 0})

    def test_a_bar_chart_flags_only_the_bars_that_count_an_object_twice(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            self.derive(team, TAG_POINTS)
            self.derive(team, {'type': 'article', 'english_name': 'first_tag', 'name': 'First tag', 'kind': 'statistic', 'path': ['article_tag'], 'measure': {'column': 'tag'}, 'fn': 'min'})
            bob = team['bob']
            bars = self.chart(bob, {'kind': 'bar', 'group': 'derived:first_tag', 'measure': 'derived:tag_points', 'fn': 'sum'})
            by_key = {g['key']: g for g in bars['groups']}
            self.assertEqual(by_key['T1']['doubled'], {'relations': ['Article has tag'], 'shared': 1, 'repeated': 0})   # A1 and A2 both reach T1
            self.assertNotIn('doubled', by_key['T3'])
            self.assertIn('doubled', bars)
            apart = self.chart(bob, {'kind': 'bar', 'group': 'id', 'measure': 'derived:tag_points', 'fn': 'sum'})   # one article a bar: none counts an object twice
            self.assertNotIn('doubled', apart)
            self.assertFalse(any('doubled' in g for g in apart['groups']))
            spec = {'components': [{'id': 'bars', 'title': 'Points', 'query': {'type': 'article'}, 'chart': {'kind': 'bar', 'group': 'id', 'measure': 'derived:tag_points', 'fn': 'sum'}}]}
            preview = self.ok(bob.post('/api/workspace/dashboards/preview', {'spec': spec}))
            self.assertNotIn('doubled', preview['components'][0]['result'])


# --- links to a profile outside its access list -----------------------------------------------------------------------------------------------------------

class LinkAccessTests(DepthCase):
    def test_publishing_to_someone_outside_the_list_is_refused(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy', 'vera', roles={'vera': 'viewer'})
            admin = team['admin']
            ids = {n: self.user_id(admin, n) for n in ('bob', 'cy', 'vera')}
            made = self.ok(team['ann'].post('/api/workspace/profiles', {**PROFILE, 'access': {'people': [ids['bob'], ids['vera']], 'roles': []}}))
            self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))
            status, body = team['ann'].post('/api/workspace/profile-links', {'profile': 'desk', 'readers': [ids['vera'], ids['cy']], 'days': 7})
            self.assertEqual(status, 400, body)
            self.assertEqual(self.ok(team['ann'].get('/api/workspace/profile-links'))['links'], [])
            self.ok(team['ann'].post('/api/workspace/profile-links', {'profile': 'desk', 'readers': [ids['vera']], 'days': 7}))

    def test_a_link_to_a_profile_the_reader_is_not_on_reads_exactly_as_a_missing_profile(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base, 'cy', 'vera', roles={'vera': 'viewer'})
            admin = team['admin']
            ids = {n: self.user_id(admin, n) for n in ('bob', 'cy', 'vera')}
            for english in ('desk', 'gone_desk'):
                made = self.ok(team['ann'].post('/api/workspace/profiles', {**PROFILE, 'english_name': english, 'name': f'Name of {english}'}))
                self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))
            kept = self.ok(team['ann'].post('/api/workspace/profile-links', {'profile': 'desk', 'readers': [ids['cy'], ids['vera']], 'days': 7}))
            lost = self.ok(team['ann'].post('/api/workspace/profile-links', {'profile': 'gone_desk', 'readers': [ids['cy']], 'days': 7}))
            shown = self.ok(team['ann'].get('/api/workspace/profiles/desk'))
            got = self.ok(team['ann'].post('/api/workspace/profiles/update', {'id': 'desk', 'version': shown['version'], 'access': {'people': [ids['vera']], 'roles': []}}))
            self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': 'desk', 'version': got['version']}))
            conn = self.db(out)
            try:
                with conn:
                    conn.execute("DELETE FROM element_state WHERE element_id = 'agentprofile:gone_desk'")
            finally:
                conn.close()
            outside = team['cy'].post('/api/workspace/ask', {'question': 'How many articles?', 'link': kept['token']})
            missing = team['cy'].post('/api/workspace/ask', {'question': 'How many articles?', 'link': lost['token']})
            self.assertEqual(outside, missing)
            self.assertEqual(outside[0], 410)
            mine = {m['id']: m for m in self.ok(team['cy'].get('/api/workspace/profile-links'))['shared_with_me']}
            a, b = mine[kept['link']['id']], mine[lost['link']['id']]
            self.assertEqual(sorted(a), sorted(b))
            self.assertEqual((a['state'], b['state']), ('deleted', 'deleted'))
            self.assertNotIn('desk', json.dumps(a))
            self.assertNotIn('Name of desk', json.dumps(a))
            vera = self.ok(team['vera'].get('/api/workspace/profile-links'))['shared_with_me']
            self.assertEqual([(m['state'], m['profile']) for m in vera], [('active', 'desk')])


from tests.test_access import Client   # noqa: E402  (after the cases: the module reads it only inside a test)


if __name__ == '__main__':
    unittest.main()
