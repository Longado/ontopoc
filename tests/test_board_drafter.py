"""The board drafter (agent board_drafter, A12): one sentence in, a board draft out. The model writes each component as an OntoPoc Query with a chart kind and a
caption; code parses and dry-runs every query against what this person may see, drops the ones that name what is not there (and lists them, with why), keeps
the ones over an unconfirmed definition grey with who can confirm, and saves nothing: the person presses Apply, which is the ordinary board save.

Walked through the real service on the planted tables, with a fake model (no real model is called here)."""
import json
import sqlite3
import unittest

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from ontology_poc_generator import model_text
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_access import Client
from tests.test_derived_properties import GROSS
from tests.test_explorer import LIVE, ORDERS, UseLayerCase
from tests.test_token_no_confirm import bearer

DRAFT = '/api/workspace/dashboards/draft'
SENTENCE = '我想看订单的总数、有效订单数和按状态的订单数'


def part(kind, query, caption, view=None):
    return {'kind': kind, 'query': query, 'caption': caption, **({'view': view} if view else {})}


COUNT = part('number', 'SELECT count(o) FROM (o:订单)', '订单数')
VALID_COUNT = part('number', 'SELECT count(o) FROM (o:订单)', '有效订单数', view='有效订单')
BY_STATUS = part('bar', 'SELECT o.状态码, count(o) FROM (o:订单) GROUP BY o.状态码', '按状态')
PROFIT = part('number', 'SELECT sum(o.利润) FROM (o:订单)', '利润')   # 订单 has no 利润


class Drafter:
    """A fake model: hands back its replies in turn (the last one again once they run out) and keeps every request it was sent."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None, **limits):
        self.requests.append(json.loads(user_prompt))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return ModelCompletion('test', 'test-model', reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False))


def board(*components, title='订单概览'):
    return {'title': title, 'components': list(components)}


class BoardDrafterTests(UseLayerCase):
    def draft(self, client, sentence=SENTENCE, expect=200):
        status, body = client.post(DRAFT, {'sentence': sentence})
        self.assertEqual(status, expect, body)
        return body

    def test_a_query_naming_a_missing_column_is_dropped_and_listed(self):
        model = Drafter(board(COUNT, VALID_COUNT, BY_STATUS, PROFIT, title='每月订单金额与状态总览看板'))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            body = self.draft(team['ann'])
            self.assertEqual([c['title'] for c in body['spec']['components']], ['订单数', '有效订单数', '按状态'])
            self.assertEqual([d['title'] for d in body['dropped']], ['利润'])
            self.assertIn('利润', body['dropped'][0]['reason'])
            self.assertEqual(body['dropped'][0]['said'], PROFIT['query'])
            shown = {c['title']: c for c in body['preview']['components']}
            self.assertEqual(shown['订单数']['result']['value'], len(ORDERS))
            self.assertEqual(shown['有效订单数']['result']['value'], len(LIVE))
            self.assertEqual(shown['按状态']['chart']['kind'], 'bar')
            # each component carries its caliber, as a board's does: the definitions, who confirmed them, on which data
            self.assertEqual([l['line'] for l in shown['有效订单数']['result']['standing']['lines']], ['状态码 不是 2（已取消）：算进 0 已交付、1 生产中，Bob 确认于 订单 v1'])
            self.assertIn('Bob 确认于 订单 v1', shown['按状态']['result']['standing']['lines'][0]['line'])
            self.assertEqual((body['calls'], body['max_calls'], body['prompt_version']), (2, 3, 'board_drafter.v1'))   # one revision asked for 利润; the same reply again is no progress
            self.assertEqual(model.requests[0]['asked'], SENTENCE)
            self.assertTrue(any(e == 'http' and w == f'POST {DRAFT}' for e, w, _ in model_text.SEEN_ALLOWED))   # check D-1 lists the door

    def test_an_unconfirmed_measure_draws_grey_with_who_can_confirm(self):
        model = Drafter(board(COUNT, part('number', 'SELECT sum(o.含税金额) FROM (o:订单)', '含税金额')))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            self.assertEqual(team['ann'].post('/api/workspace/types/derived', GROSS)[0], 200)   # put forward by Ann, not confirmed
            body = self.draft(team['ann'])
            kept = {c['title']: c for c in body['components']}
            self.assertEqual(body['dropped'], [])
            self.assertFalse(kept['订单数']['grey'])
            self.assertTrue(kept['含税金额']['grey'])
            self.assertIn('Bob', kept['含税金额']['waiting'])
            self.assertIn('Bob', kept['含税金额']['waiting_on'])
            grey = next(c for c in body['preview']['components'] if c['title'] == '含税金额')
            self.assertEqual(grey['status'], 'ok')
            self.assertFalse(grey['result']['standing']['confirmed'])
            self.assertIn('含税金额', body['preview']['headline']['grey'])

    def test_nothing_is_saved_before_apply(self):
        model = Drafter(board(COUNT, BY_STATUS))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            body = self.draft(ann)
            self.assertEqual(ann.get('/api/workspace/dashboards')[1]['dashboards'], [])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                self.assertEqual(conn.execute('SELECT count(*) FROM dashboard').fetchone()[0], 0)
            finally:
                conn.close()
            status, saved = ann.post('/api/workspace/dashboards', {'name': body['title'], 'spec': body['spec']})   # Apply: the ordinary save, by the person
            self.assertEqual(status, 200, saved)
            self.assertEqual([b['name'] for b in ann.get('/api/workspace/dashboards')[1]['dashboards']], ['订单概览'])

    def test_a_dont_send_columns_values_and_meanings_are_absent_from_the_request(self):
        model = Drafter(board(COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order', 'column': '状态码', 'hide_values': True})[0], 200)
            self.draft(ann)
            sent = json.dumps(model.requests[0], ensure_ascii=False)
            for word in ('已取消', '已交付', '生产中'):
                self.assertNotIn(word, sent)
            self.assertNotIn(ORDERS[0]['订单号'], sent)   # never a row
            self.assertIn('金额', sent)   # the catalogue is there

    def test_a_fourth_call_is_refused(self):
        from ontology_poc_generator.board_drafter import BoardDraftRefused, Calls
        calls = Calls()
        for _ in range(3):
            calls.spend()
        with self.assertRaises(BoardDraftRefused):
            calls.spend()
        broken = [part('number', f'SELECT sum(o.利润{i}) FROM (o:订单)', f'坏{i}') for i in range(3)]
        fixed = lambda i: {**COUNT, 'caption': f'好{i}', 'index': i + 1}
        model = Drafter(board(*broken), {'components': [fixed(0)]}, {'components': [fixed(1)]}, {'components': [fixed(2)]})
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            body = self.draft(team['ann'])
            self.assertEqual(len(model.requests), 3)   # each round fixed one; a fourth would fix the last, and is not made
            self.assertEqual(body['calls'], 3)
            self.assertEqual([c['title'] for c in body['spec']['components']], ['好0', '好1'])
            self.assertEqual([d['title'] for d in body['dropped']], ['坏2'])
            self.assertEqual([f['index'] for f in model.requests[1]['fix']], [1, 2, 3])

    def test_a_malformed_reply_is_refused_with_a_reason_and_never_crashes(self):
        model = Drafter('not json')
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            for reply in ('not json', '[1, 2]', '{"components": "x"}', '{"title": 7, "components": [{"kind": 5, "query": ["x"], "caption": null}]}',
                          '{"title": "\\ud800", "components": []}', '{"components": [{"kind": "number", "query": "SELECT count(o) FROM (o:订单)", "caption": "\\udfff"}]}',
                          json.dumps(board(*[COUNT] * 9))):
                model.replies = [reply]
                with self.subTest(reply=reply):
                    body = self.draft(team['ann'])
                    self.assertTrue(body['refused'] or body['dropped'], body)
                    for d in body['dropped']:
                        self.assertTrue(d['reason'])
            self.assertEqual(len(self.draft(team['ann'])['dropped']), 1)   # nine components: the ninth is dropped, the eight are kept
            self.assertEqual(team['ann'].post(DRAFT, {'sentence': '\ud800'})[0], 400)
            self.assertEqual(team['ann'].post(DRAFT, {'sentence': ''})[0], 400)
            self.assertEqual(team['ann'].post(DRAFT, {'sentence': ['x']})[0], 400)

    def test_a_token_cannot_draft_a_board(self):
        model = Drafter(board(COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            token = team['ann'].post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            status, body = Client(base).post(DRAFT, {'sentence': SENTENCE}, **bearer(token))
            self.assertEqual(status, 403, body)
            self.assertTrue(body['needs_person'])
            self.assertIn('看板', body['error'])
            self.assertEqual(team['vera'].post(DRAFT, {'sentence': SENTENCE})[0], 403)   # a viewer makes no board
            self.assertEqual(model.requests, [])

    def test_a_query_card_over_an_unconfirmed_definition_names_it_and_who_can_confirm_and_is_not_sent_back(self):
        model = Drafter(board(COUNT, part('number', "SELECT sum(o.含税金额) FROM (o:订单) WHERE o.状态码 = '已取消'", '取消单含税金额')))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            self.assertEqual(team['ann'].post('/api/workspace/types/derived', GROSS)[0], 200)   # put forward by Ann, not confirmed
            body = self.draft(team['ann'])
            self.assertEqual([d['title'] for d in body['dropped']], ['取消单含税金额'])
            reason = body['dropped'][0]['reason']
            self.assertIn('含税金额', reason)
            self.assertIn('Bob', reason)
            self.assertEqual(len(model.requests), 1)   # the model cannot confirm a definition: it is not asked to fix this one

    def test_each_draft_counts_once_against_the_persons_hourly_allowance(self):
        from ontology_poc_generator import ask_budget
        limit = ask_budget.PERSON_LIMIT
        ask_budget.PERSON_LIMIT = 1
        self.addCleanup(setattr, ask_budget, 'PERSON_LIMIT', limit)
        model = Drafter(board(COUNT, PROFIT))   # two calls in one draft: still one ask
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            self.draft(team['ann'])
            self.assertEqual(len(model.requests), 2)
            status, body = team['ann'].post(DRAFT, {'sentence': SENTENCE})
            self.assertEqual(status, 429, body)
            self.assertIn('提问太频繁', body['error'])
            self.assertEqual(len(model.requests), 2)

    def test_what_a_resend_echoes_is_cut_at_300_characters(self):
        long = {**PROFIT, 'caption': '长' * 500, 'query': 'SELECT sum(o.利润) FROM (o:订单) -- ' + 'x' * 600}
        model = Drafter(board(COUNT, long))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            self.draft(team['ann'])
            fix = model.requests[1]['fix'][0]
            self.assertTrue(fix['caption'].startswith('长' * 300))
            self.assertLess(len(fix['caption']), 330)
            self.assertLess(len(fix['query']), 330)

    def test_a_card_on_a_view_shows_the_view_it_runs_on(self):
        """The shown query is written from the spec the board saves and runs, never from the model's text: a card the model wrote as the total's text with a view
        beside it shows that view, so it never reads like the total's evidence."""
        big = part('number', 'SELECT count(o) FROM (o:订单) WHERE o.金额 > 50000', '金额超过五万的有效订单数', view='有效订单')
        model = Drafter(board(COUNT, VALID_COUNT, big))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            body = self.draft(team['ann'])
            shown = {c['title']: c['query_text'] for c in body['components']}
            self.assertEqual(shown['订单数'], 'SELECT count(o) AS 数量\nFROM (o:订单)')
            self.assertEqual(shown['有效订单数'], 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 有效订单')
            self.assertEqual(shown['金额超过五万的有效订单数'], 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 有效订单\n  AND o.金额 > 50000')
            saved = {c['title']: c for c in body['spec']['components']}
            self.assertEqual(saved['有效订单数']['query']['view'], '有效订单')   # the view the shown text names is the one the board runs
            numbers = {c['title']: c['result']['value'] for c in body['preview']['components']}
            self.assertEqual(numbers['有效订单数'], len(LIVE))
            self.assertEqual(numbers['金额超过五万的有效订单数'], sum(float(r['金额']) > 50000 for r in LIVE))

    def test_a_table_shows_every_statistic_it_computes(self):
        """A statistics table computes the count, sum, average, minimum, quartiles and maximum of its number: its shown query names each of them, not only the
        sum the model wrote."""
        table = part('table', 'SELECT o.状态码, sum(o.金额) AS 合计 FROM (o:订单) GROUP BY o.状态码', '各状态金额统计')
        model = Drafter(board(table))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            body = self.draft(team['ann'])
            text = body['components'][0]['query_text']
            result = body['preview']['components'][0]['result']
            self.assertEqual(len(result['columns']), 8)
            for column in result['columns']:
                self.assertIn(f'{column["fn"]}(o.金额) AS {column["name"]}', text.splitlines()[0])
            self.assertEqual(text, 'SELECT o.状态码, count(o) AS 数量, count(o.金额) AS 有值, sum(o.金额) AS 求和, avg(o.金额) AS 平均, min(o.金额) AS 最小, '
                                   'p25(o.金额) AS P25, median(o.金额) AS 中位数, p75(o.金额) AS P75, max(o.金额) AS 最大\nFROM (o:订单)\nGROUP BY o.状态码')

    def test_without_a_model_the_draft_says_so(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            self.assertEqual(team['ann'].post(DRAFT, {'sentence': SENTENCE})[0], 503)



class ScorerTests(unittest.TestCase):
    """scripts/score_board_drafter.py, run with a fake model that answers each request with its own labelled components: every expected component is taken by the
    workspace, and each is matched by its numbers. No real model is called."""

    def test_the_labelled_requests_score_in_full_when_the_model_writes_them(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from ontology_poc_generator import ontology_server
        from scripts import score_board_drafter
        cases = json.loads(score_board_drafter.FIXTURE.read_text(encoding='utf-8'))['requests']
        self.assertEqual(len(cases), 8)
        by_sentence = {c['sentence']: c['expected'] for c in cases}

        class Labelled:
            model = 'labelled'

            def complete_json(self, *, system_prompt, user_prompt, **limits):
                asked = json.loads(user_prompt)['asked']
                return ModelCompletion('test', 'labelled', json.dumps({'title': '看板', 'components': by_sentence[asked]}, ensure_ascii=False))

        with tempfile.TemporaryDirectory() as out, mock.patch.object(ontology_server, 'gateway_from_env', lambda: Labelled()), mock.patch('builtins.print'):
            self.assertEqual(score_board_drafter.main(['--out', out]), 0)
            report = json.loads((Path(out) / 'report.json').read_text(encoding='utf-8'))
            lines = (Path(out) / 'replies.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), 8)
        self.assertEqual([r['expected_dropped'] for r in report['requests']], [[]] * 8)   # the fixture is what the workspace takes
        totals = report['totals']
        self.assertEqual((totals['matched'], totals['expected'], totals['extra'], totals['missing'], totals['dropped']), (11, 11, 0, 0, 0))
        self.assertEqual(json.loads(lines[0])['replies'][0]['model'], 'labelled')


if __name__ == '__main__':
    unittest.main()
