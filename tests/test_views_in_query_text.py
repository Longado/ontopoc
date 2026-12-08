"""The query an answer shows names the view its rows were chosen by: `o IN VIEW 视图名`, written by the same code (ontopoc_query.to_text) wherever a query is
shown (a board's component, a Q&A answer, each step of a plan, a needed question's answer). Copied back into the query box it runs: OntoPoc Query reads
`o IN VIEW 视图名` as the confirmed view, and gives the same answer.

Measured 2026-12-08 (eval-rehearsal/drafters-2026-12-08 RESULT §3): a card on the view 有效订单 showed the total's text; the same held for every answer on a
view, whose query_text left the view out, so run again it gave another number."""
import itertools

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from tests.test_ask_in_steps import PlanModel, StepsCase
from tests.test_board_drafter import Drafter, board, part
from tests.test_explorer import LIVE, UseLayerCase
from tests.test_needed_questions import ByQuestion, NeededCase
from tests.test_object_types import VALID
from tests.test_which_ones import URGENT_HIGH, VIEW_USED, Sample, Scripted, item, keys
from tests.test_workspace_questions import ALL_ORDERS, CANCELLED, ORDERS

HIGH = 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 高风险加急订单'


class QaAnswers(Sample):
    def test_an_answer_on_a_view_shows_the_view_and_its_text_runs_to_the_same_answer(self):
        model = Scripted('not json')
        with self.service(gateway=model) as (base, out):
            ann = self.setup(base)['ann']
            counted = self.ask(ann, model, '高风险加急订单有多少？', item({'start': 'order', 'where': []}, VIEW_USED))
            self.assertEqual((counted['status'], counted['answer']['total']), ('answered', len(URGENT_HIGH)), counted)
            self.assertEqual(counted['query_text'], HIGH)
            written = self.ask(ann, model, '高风险加急订单有多少？', {'text': 'SELECT count(o) FROM (o:订单)', 'views': ['高风险加急订单']}, writes='query')
            self.assertEqual((written['answer']['total'], written['query_text']), (len(URGENT_HIGH), HIGH))
            inline = self.ask(ann, model, '高风险加急订单有多少？', {'text': 'SELECT count(o) FROM (o:订单) WHERE o IN VIEW 高风险加急订单'}, writes='query')   # written in the text, not in "views"
            self.assertEqual((inline['answer']['total'], inline['query_text']), (len(URGENT_HIGH), HIGH))
            listed = self.ask(ann, model, '哪些加急订单是高风险的？', item({'start': 'order', 'where': [], 'list': {}}, VIEW_USED))
            self.assertEqual(listed['query_text'], 'SELECT LIST o\nFROM (o:订单)\nWHERE o IN VIEW 高风险加急订单')
            for body in (counted, written, listed):   # copied back into the query box: the same answer, on the same view
                status, again = self.query(ann, body['query_text'])
                self.assertEqual((status, again['answer']['total']), (200, len(URGENT_HIGH)), again)
                self.assertEqual(again['text'], body['query_text'])
                self.assertEqual([d['name'] for d in again['definitions'] if d['kind'] == 'view'], ['高风险加急订单'])
            self.assertEqual(keys(self.query(ann, listed['query_text'])[1]), URGENT_HIGH)
            # beside a condition of the query's own, the view comes first
            status, both = self.query(ann, 'SELECT count(o) FROM (o:订单) WHERE o IN VIEW 高风险加急订单 AND o.金额 > 60000')
            self.assertEqual((status, both['text']), (200, f'{HIGH}\n  AND o.金额 > 60000'), both)

    def test_a_view_a_person_may_not_use_or_that_does_not_fit_is_refused_in_words(self):
        model = Scripted('not json')
        with self.service(gateway=model) as (base, out):
            ann = self.setup(base)['ann']
            for text, said in (('SELECT count(o) FROM (o:订单) WHERE o IN VIEW 没有这个视图', '没有这个视图'),
                               ('SELECT count(m) FROM (m:处置措施) WHERE m IN VIEW 高风险加急订单', '高风险加急订单'),
                               ('SELECT GRAPH FROM (o:订单) WHERE o IN VIEW 高风险加急订单', 'GRAPH')):
                with self.subTest(text=text):
                    status, body = self.query(ann, text)
                    self.assertEqual(status, 400, body)
                    self.assertIn(said, body['error'])


class Steps(StepsCase):
    def test_each_step_on_a_view_shows_the_view(self):
        plan = {'reasoning': '数有效订单', 'steps': [{'purpose': '有效订单', 'query': 'SELECT count(o) FROM (o:订单)', 'views': ['有效订单']}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
            shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == '有效订单')
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '有效订单', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            status, body = self.ask(ann, '有效订单有多少？')
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', len(ORDERS) - CANCELLED), body)
            text = 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 有效订单'
            self.assertEqual((body['trace'][0]['query_text'], body['query_text'], body['numbers'][0]['query_text']), (text, text, text))
            model.replies = [{'reasoning': '数有效订单', 'steps': [{'purpose': '有效订单', 'query': 'SELECT count(o) FROM (o:订单) WHERE o IN VIEW 有效订单'}]}]   # written in the step's text
            status, inline = self.ask(ann, '有效订单一共几张？')
            self.assertEqual((status, inline['answer']['total'], inline['query_text']), (200, len(ORDERS) - CANCELLED, text), inline)


class Needed(NeededCase):
    def test_a_needed_questions_answer_on_a_view_shows_the_view(self):
        question = '有效订单有多少？'
        model = ByQuestion({question: [{'reasoning': 'test', 'query': ALL_ORDERS, 'definitions_used': [{'id': '有效订单', 'direction': 'include', 'basis': '有效订单'}]}]})
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == '有效订单')
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '有效订单', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            self.write(ann, question)
            answer = self.results(self.run_list(bob, 1))[question]['answer']
            self.assertEqual(answer['number'], len(ORDERS) - CANCELLED)
            self.assertEqual(answer['query_text'], 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 有效订单')


PATH = '(o:订单)-[:订单属于客户]->(c:客户)'
ENGLISH = {'headers': {'Accept-Language': 'en'}}


class ViewPlacement(UseLayerCase):
    """Review of 3b4b712b: a view on a node other than the one counted or measured was taken, the walk to it dropped, and writing the text back raised: the
    query box gave no answer at all. Such a view is refused in words, as a condition on another object is."""

    def test_a_view_on_another_node_than_the_start_is_refused_in_words(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            for who in ('ann', 'vera'):
                for text in (f"SELECT count(c) FROM {PATH} WHERE o IN VIEW 有效订单 AND c.城市 = '苏州'", f'SELECT sum(c.客户编号) FROM {PATH} WHERE o IN VIEW 有效订单'):
                    with self.subTest(who=who, text=text):
                        status, body = team[who].post('/api/workspace/query', {'text': text})
                        self.assertEqual(status, 400, body)
                        self.assertIn('有效订单', body['error'])
                        self.assertIn('跨对象', body['error'])
                        status, body = team[who].post('/api/workspace/query', {'text': text}, **ENGLISH)
                        self.assertEqual(status, 400, body)
                        self.assertIn('across objects', body['error'])

    def test_every_placement_of_a_view_answers_or_is_refused_never_a_crash(self):
        """Fuzz: each number, view placement, condition and group over the same two nodes. An answer's text, run again, gives the same answer."""
        numbers = ('count(o)', 'count(c)', 'sum(o.金额)', 'avg(o.金额)', 'sum(c.客户编号)')
        views = ('o IN VIEW 有效订单', 'c IN VIEW 有效订单', 'x IN VIEW 有效订单', 'o IN VIEW 没有这个视图')
        conditions = ('', " AND o.金额 > 1000", " AND c.城市 = '苏州'")
        groups = ('', ' GROUP BY c.城市', ' GROUP BY o.状态码')
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            answered = 0
            for number, view, condition, group in itertools.product(numbers, views, conditions, groups):
                selected = f'{group[len(" GROUP BY "):]}, {number}' if group else number
                text = f'SELECT {selected} FROM {PATH} WHERE {view}{condition}{group}'
                with self.subTest(text=text):
                    status, body = ann.post('/api/workspace/query', {'text': text})
                    self.assertIn(status, (200, 400), body)
                    if status == 400:
                        self.assertTrue(body['error'])
                        continue
                    answered += 1
                    self.assertIn('IN VIEW 有效订单', body['text'])
                    again_status, again = ann.post('/api/workspace/query', {'text': body['text']})
                    self.assertEqual((again_status, again.get('answer'), again.get('text')), (200, body.get('answer'), body['text']), again)
            self.assertGreater(answered, 5)


class BoardText(UseLayerCase):
    def test_a_bar_past_the_group_cap_shows_the_limit_it_is_drawn_with(self):
        model = Drafter(board(part('bar', 'SELECT o.订单号, count(o) FROM (o:订单) GROUP BY o.订单号', '每张订单')))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            status, body = team['ann'].post('/api/workspace/dashboards/draft', {'sentence': '每张订单'})
            self.assertEqual(status, 200, body)
            self.assertGreater(body['preview']['components'][0]['result']['groups_hidden'], 0)   # 160 orders, 30 drawn
            self.assertEqual(body['components'][0]['query_text'], 'SELECT o.订单号, count(o) AS 数量\nFROM (o:订单)\nGROUP BY o.订单号\nORDER BY 数量 DESC\nLIMIT 30')

    def test_a_view_the_model_writes_in_its_query_is_the_view_the_board_runs(self):
        """Recheck of 0b026afc: a card whose query says `o IN VIEW 有效订单` was saved with no view, so it counted all 160 orders, not the 144 valid ones."""
        written = part('number', 'SELECT count(o) FROM (o:订单) WHERE o IN VIEW 有效订单', '有效订单数')
        both = part('number', 'SELECT count(o) FROM (o:订单) WHERE o IN VIEW 有效订单', '有效订单数（两处都写）', view='有效订单')
        card = part('number', "SELECT share(o.状态码 = '已交付') FROM (o:订单) WHERE o IN VIEW 有效订单", '有效订单里已交付的占比')
        model = Drafter(board(written, both, card))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            body = self.draft(team['ann'])
            self.assertEqual(body['dropped'], [])
            self.assertEqual(len(LIVE), 144)
            numbers = {c['title']: c['result'] for c in body['preview']['components']}
            self.assertEqual((numbers['有效订单数']['value'], numbers['有效订单数（两处都写）']['value']), (144, 144))
            saved = {c['title']: c for c in body['spec']['components']}
            self.assertEqual(saved['有效订单数']['query']['view'], '有效订单')
            self.assertIn('o IN VIEW 有效订单', saved['有效订单里已交付的占比']['text'])   # a query card runs its text, the view in it
            answer = numbers['有效订单里已交付的占比']['answer']
            self.assertEqual((answer['total'], answer['matched']), (len(LIVE), sum(r['状态码'] == '0' for r in LIVE)))   # worked out on the view's rows
            shown = {c['title']: c['query_text'] for c in body['components']}
            self.assertEqual(shown['有效订单数'], 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 有效订单')

    def test_two_views_on_one_component_are_refused_with_the_reason(self):
        other = {'name': '已取消订单', 'type': 'order', 'filters': [{'column': '状态码', 'op': 'is', 'label': '已取消'}]}
        two = part('number', 'SELECT count(o) FROM (o:订单) WHERE o IN VIEW 已取消订单', '两个视图', view='有效订单')
        model = Drafter(board(two))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types/views', other)[0], 200)
            shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == '已取消订单')
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '已取消订单', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            body = self.draft(ann)
            self.assertIsNone(body['spec'])
            self.assertEqual([d['title'] for d in body['dropped']], ['两个视图'])
            self.assertIn('一个视图', body['dropped'][0]['reason'])

    def draft(self, client):
        status, body = client.post('/api/workspace/dashboards/draft', {'sentence': '有效订单'})
        self.assertEqual(status, 200, body)
        return body


if __name__ == '__main__':
    import unittest
    unittest.main()
