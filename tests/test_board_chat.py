"""A board made from the chat (board_chat): "make this a board" on a Q&A answer, refined over turns with the model's proposed changes (each shown, each
accepted by the person), then saved by the person as an ordinary board.

Walked through the real service on the planted tables with a fake model that replays recorded replies (no real model is called here). The first reply is the
Q&A answer's query; the others are the board changes proposed in the next turns."""
import json
import sqlite3

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from ontology_poc_generator import model_text
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_explorer import ORDERS, UseLayerCase

START = '/api/workspace/dashboards/chat/start'
PROPOSE = '/api/workspace/dashboards/chat/propose'
APPLY = '/api/workspace/dashboards/chat/apply'
QUESTION = '订单按状态各有多少？'
BY_STATUS_TEXT = 'SELECT o.状态码, count(o) FROM (o:订单) GROUP BY o.状态码'
MINE = 'KH026'


class ChatModel:
    """Replays its recorded replies in order (the last again once they run out) and keeps every request it was sent."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None, **limits):
        self.requests.append(json.loads(user_prompt))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return ModelCompletion('test', 'test-model', reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False))


ANSWER = {'reasoning': '按状态数订单', 'query': BY_STATUS_TEXT}
ADD_AMOUNT = {'op': 'add_tile', 'kind': 'number', 'query': 'SELECT sum(o.金额) FROM (o:订单)', 'caption': '全部订单的金额合计，不含任何折扣'}
ADD_COUNT = {'op': 'add_tile', 'kind': 'number', 'query': 'SELECT count(o) FROM (o:订单)', 'caption': '系统里所有订单的总数一共多少'}
AS_PIE = {'op': 'set_kind', 'tile': 'c1', 'kind': 'pie'}
RENAME = {'op': 'rename_tile', 'tile': 'c1', 'caption': '按状态汇总的订单数量分布图'}
RENAME_BOARD = {'op': 'rename_board', 'title': '本月订单情况总览看板'}
REMOVE = {'op': 'remove_tile', 'tile': 'c2'}
FILTER = {'op': 'filter', 'tile': 'c1', 'query': "SELECT o.状态码, count(o) FROM (o:订单) WHERE o.金额 > 50000 GROUP BY o.状态码"}


def changes(*ops):
    return {'changes': list(ops)}


class BoardChatTests(UseLayerCase):
    def asked(self, client):
        status, body = client.post('/api/workspace/ask', {'question': QUESTION, 'writes': 'query'})
        self.assertEqual((status, body['status']), (200, 'answered'), body)
        return body['id']

    def start(self, client, question_id, expect=200):
        status, body = client.post(START, {'question_id': question_id})
        self.assertEqual(status, expect, body)
        return body

    def propose(self, client, state, message, expect=200):
        status, body = client.post(PROPOSE, {'spec': state['spec'], 'title': state['title'], 'marked': state['marked'], 'message': message})
        self.assertEqual(status, expect, body)
        return body

    def accept(self, client, state, proposal, expect=200):
        status, body = client.post(APPLY, {'spec': state['spec'], 'title': state['title'], 'marked': state['marked'], 'change': proposal['change']})
        self.assertEqual(status, expect, body)
        return body

    def save(self, client, state, scope='private'):
        status, saved = client.post('/api/workspace/dashboards', {'name': state['title'], 'spec': state['spec'], 'scope': scope})
        self.assertEqual(status, 200, saved)
        return saved

    def count(self, out, table='dashboard'):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        except sqlite3.OperationalError:   # no board has ever been saved: the table is not there yet
            return 0
        finally:
            conn.close()

    def test_make_this_a_board_takes_the_answers_query_as_the_first_tile_with_its_sources_and_asks_the_model_nothing(self):
        model = ChatModel(ANSWER)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            question = self.asked(ann)
            state = self.start(ann, question)
            self.assertEqual(len(model.requests), 1)   # the Q&A's own call only
            self.assertEqual(state['title'], QUESTION)   # the person's own words
            (tile,) = state['tiles']
            self.assertEqual((tile['title'], tile['drawn_as'], tile['model_written']), (QUESTION, 'bar', False))
            self.assertEqual(tile['sources']['types'], ['订单'])
            self.assertIn('状态码', tile['sources']['properties'])
            self.assertIn('GROUP BY', tile['query_text'])
            self.assertEqual(state['marked'], [])
            self.assertEqual({c['title']: c['status'] for c in state['preview']['components']}, {QUESTION: 'ok'})
            self.assertEqual(self.count(out), 0)   # nothing is saved before the person saves

    def test_a_board_made_in_three_chat_turns_opens_on_the_boards_page_with_its_sources(self):
        model = ChatModel(ANSWER, changes(ADD_AMOUNT, ADD_COUNT), changes(AS_PIE, RENAME, RENAME_BOARD))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))   # turn 1: the question, made a board
            body = self.propose(ann, state, '再加全部订单的金额合计，不含任何折扣和订单总数')   # turn 2
            self.assertEqual([p['op'] for p in body['proposals']], ['add_tile', 'add_tile'])
            self.assertEqual(body['refused'], [])
            self.assertEqual(self.count(out), 0)
            self.assertEqual(len(state['tiles']), 1)   # shown, not applied
            for p in body['proposals']:   # the person accepts each one
                state = self.accept(ann, state, p)
            self.assertEqual([t['title'] for t in state['tiles']], [QUESTION, '全部订单的金额合计，不含任何折扣', '系统里所有订单的总数一共多少'])
            self.assertEqual([t['model_written'] for t in state['tiles']], [False, True, True])   # the model's captions keep the mark
            body = self.propose(ann, state, '第一块改成饼图，改个名字，看板也起个名')   # turn 3
            self.assertEqual([p['op'] for p in body['proposals']], ['set_kind', 'rename_tile', 'rename_board'])
            self.assertEqual(len(model.requests), 3)   # one call per turn
            for p in body['proposals']:
                state = self.accept(ann, state, p)
            self.assertEqual((state['title'], state['tiles'][0]['title'], state['tiles'][0]['drawn_as']), ('本月订单情况总览看板', '按状态汇总的订单数量分布图', 'pie'))
            self.assertTrue(state['tiles'][0]['model_written'])
            self.assertTrue(state['title_model_written'])
            self.assertEqual(self.count(out), 0)
            saved = self.save(ann, state, scope='everyone')   # the person saves: the ordinary board
            self.assertEqual(self.count(out), 1)
            opened = ann.get(f'/api/workspace/dashboards/{saved["id"]}')[1]
            self.assertEqual(opened['name'], '本月订单情况总览看板')
            self.assertNotIn('sources', opened)   # the board's own detail is as it was
            opened['sources'] = ann.get(f'/api/workspace/dashboards/{saved["id"]}/sources')[1]['sources']
            self.assertEqual(team['vera'].get(f'/api/workspace/dashboards/{saved["id"]}/sources')[1], {'sources': []})   # a reader is given the board worked out, not what it is made of
            self.assertEqual([s['title'] for s in opened['sources']], ['按状态汇总的订单数量分布图', '全部订单的金额合计，不含任何折扣', '系统里所有订单的总数一共多少'])
            self.assertEqual([s['types'] for s in opened['sources']], [['订单']] * 3)
            self.assertTrue(all(s['query_text'].startswith('SELECT') for s in opened['sources']))
            data = ann.post('/api/workspace/dashboards/data', {'id': saved['id']})[1]
            cards = {c['title']: c for c in data['components']}
            self.assertEqual({c['status'] for c in cards.values()}, {'ok'})
            self.assertEqual(cards['系统里所有订单的总数一共多少']['result']['value'], len(ORDERS))
            self.assertEqual(cards['全部订单的金额合计，不含任何折扣']['result']['value'], sum(float(r['金额']) for r in ORDERS))

    def test_a_person_editing_a_title_takes_off_the_model_mark_and_a_filter_and_a_removal_are_proposals_too(self):
        model = ChatModel(ANSWER, changes(ADD_COUNT, FILTER), changes(REMOVE))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))
            body = self.propose(ann, state, '加订单总数，状态只看大额的')
            self.assertEqual([p['op'] for p in body['proposals']], ['add_tile', 'filter'])
            for p in body['proposals']:
                state = self.accept(ann, state, p)
            self.assertIn('50000', state['tiles'][0]['query_text'])
            self.assertEqual([t['model_written'] for t in state['tiles']], [False, True])
            edit = {'op': 'rename_tile', 'tile': 'c2', 'caption': '全部订单'}   # the person's own edit: no from_model
            state = self.accept(ann, state, {'change': edit})
            self.assertEqual([t['model_written'] for t in state['tiles']], [False, False])
            self.assertEqual(state['marked'], [])
            body = self.propose(ann, state, '去掉第二块')
            state = self.accept(ann, state, body['proposals'][0])
            self.assertEqual([t['id'] for t in state['tiles']], ['c1'])

    def test_a_row_limited_person_makes_the_board_over_their_own_rows_only(self):
        model = ChatModel(ANSWER, changes(ADD_COUNT), ANSWER, changes(ADD_COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            rules = [{'column': '客户编号', 'value': MINE, 'user_ids': [ids['ann']]}, {'column': '', 'value': '', 'user_ids': [ids['bob']]}]   # Ann reads one customer's orders, Bob all
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
            mine = [r for r in ORDERS if r['客户编号'] == MINE]
            for person, rows in ((ann, mine), (bob, ORDERS)):
                state = self.start(person, self.asked(person))
                body = self.propose(person, state, '加订单总数')
                state = self.accept(person, state, body['proposals'][0])
                shown = {c['title']: c for c in state['preview']['components']}
                self.assertEqual(shown['系统里所有订单的总数一共多少']['result']['value'], len(rows))
                self.assertEqual(sum(g['value'] for g in shown[QUESTION]['result']['groups']), len(rows))
                saved = self.save(person, state)
                data = person.post('/api/workspace/dashboards/data', {'id': saved['id']})[1]
                self.assertEqual({c['title']: c['result']['value'] for c in data['components'] if c['title'] == '系统里所有订单的总数一共多少'}, {'系统里所有订单的总数一共多少': len(rows)})   # worked out again when opened

    def test_a_tile_over_a_column_the_person_cannot_read_is_refused_without_naming_it_in_the_chat_or_on_the_board(self):
        model = ChatModel(ANSWER, changes(ADD_AMOUNT, ADD_COUNT), ANSWER, changes({**ADD_AMOUNT, 'caption': '被限制的金额合计，只给能看的人'}))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['bob']]})[0], 200)   # Ann may not read 金额
            state = self.start(ann, self.asked(ann))
            body = self.propose(ann, state, '加金额合计和订单总数')
            self.assertEqual([p['op'] for p in body['proposals']], ['add_tile'])
            self.assertEqual(body['proposals'][0]['caption'], '系统里所有订单的总数一共多少')
            self.assertEqual(len(body['refused']), 1)
            self.assertNotIn('金额', json.dumps(body, ensure_ascii=False))   # not the column, not the model's caption for it
            self.assertNotIn('amount', json.dumps(body).lower())
            # the same change posted straight to Apply is refused the same way, and says nothing of the column
            status, refused = ann.post(APPLY, {'spec': state['spec'], 'title': state['title'], 'marked': [], 'change': {**ADD_AMOUNT, 'from_model': True}})
            self.assertEqual(status, 400, refused)
            self.assertNotIn('金额', json.dumps(refused, ensure_ascii=False))
            # Bob may read it: the same proposal stands for him
            state_bob = self.start(bob, self.asked(bob))
            self.assertEqual(self.propose(bob, state_bob, '加金额合计')['refused'], [])

    def test_a_viewer_and_a_token_cannot_make_a_board_from_the_chat(self):
        model = ChatModel(ANSWER, changes(ADD_COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann, vera = team['ann'], team['vera']
            state = self.start(ann, self.asked(ann))
            for path, body in ((START, {'question_id': 1}), (PROPOSE, {'spec': state['spec'], 'title': 'x', 'marked': [], 'message': 'x'}),
                               (APPLY, {'spec': state['spec'], 'title': 'x', 'marked': [], 'change': ADD_COUNT})):
                self.assertEqual(vera.post(path, body)[0], 403, path)
            self.assertEqual(len(model.requests), 1)
            self.assertEqual(self.count(out), 0)

    def test_another_persons_question_cannot_be_started_from_and_a_list_answer_says_why(self):
        model = ChatModel(ANSWER)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann, bob = team['ann'], team['bob']
            question = self.asked(ann)
            self.assertEqual(self.start(bob, question, expect=404)['error'], '没有这条问题')
            self.assertEqual(self.start(ann, 99999, expect=404)['error'], '没有这条问题')
            self.assertEqual(ann.post(START, {})[0], 400)

    def test_the_check_d1_lists_the_doors_that_carry_the_models_words(self):
        model = ChatModel(ANSWER, changes(ADD_COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))
            body = self.propose(ann, state, '加订单总数')
            self.accept(ann, state, body['proposals'][0])
            seen = {w for e, w, _ in model_text.SEEN_ALLOWED if e == 'http'}
            self.assertTrue({f'POST {PROPOSE}', f'POST {APPLY}'} <= seen, seen)   # start has none: its caption is the person's question

    # the review's findings (Antigravity, part 1)
    def test_a_board_with_a_text_tile_still_lists_its_sources_and_takes_chat_turns(self):
        text_tile = {'id': 't', 'title': '读一条查询', 'text': 'SELECT count(o) FROM (o:订单)', 'chart': {'kind': 'query'}}
        model = ChatModel(changes(ADD_COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            spec = {'components': [text_tile], 'filters': [], 'params': []}
            saved = self.save(ann, {'title': '文字块', 'spec': spec})
            status, got = ann.get(f'/api/workspace/dashboards/{saved["id"]}/sources')
            self.assertEqual(status, 200, got)
            self.assertEqual([s['id'] for s in got['sources']], ['t'])
            state = {'title': '文字块', 'spec': spec, 'marked': []}
            body = self.propose(ann, state, '加订单总数')
            self.assertEqual(len(body['proposals']), 1)
            after = self.accept(ann, state, body['proposals'][0])
            self.assertEqual([t['id'] for t in after['tiles']], ['t', 'c1'])
            # a stored component with no chart at all (an older record) does not crash the listing
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                stored = {'components': [{'id': 'o', 'title': '旧的', 'text': 'SELECT count(o) FROM (o:订单)'}], 'filters': [], 'params': []}
                conn.execute('UPDATE dashboard SET spec_json = ? WHERE id = ?', (json.dumps(stored, ensure_ascii=False), saved['id']))
                conn.commit()
            finally:
                conn.close()
            self.assertEqual(ann.get(f'/api/workspace/dashboards/{saved["id"]}/sources')[0], 200)

    def test_the_d1_allowances_cover_only_what_a_person_accepted(self):
        import re
        hits = lambda where, key: [a for a in model_text.ALLOWED if a[0] == 'http' and re.fullmatch(a[1], where) and re.fullmatch(a[2], key)]
        self.assertEqual(hits('POST /api/workspace/dashboards/preview', 'components[0].title'), [])   # an unsaved spec has nothing accepted
        self.assertEqual(hits('POST /api/workspace/dashboards/preview', 'headline.text'), [])
        self.assertEqual(hits(f'POST {START}', 'title'), [])   # start makes no model call
        self.assertEqual(hits(f'POST {START}', 'tiles[0].title'), [])
        self.assertEqual(hits(f'POST {APPLY}', 'spec.components[0].text'), [])   # board chat makes no text tile
        self.assertEqual(hits(f'POST {APPLY}', 'preview.components[0].result.text'), [])
        self.assertTrue(hits(f'POST {APPLY}', 'tiles[0].title'))
        self.assertTrue(hits('GET /api/workspace/dashboards/3/sources', 'sources[0].title'))

    def test_a_proposal_carries_the_query_code_compiled_never_the_models_own_text(self):
        alias = '模型随手写下的一段很长的别名说明文字'
        literal = '模型写在条件里的一个很长的订单号字面值'
        add = {'op': 'add_tile', 'kind': 'number', 'query': f'SELECT count(o) AS {alias} FROM (o:订单)', 'caption': '带别名的订单数，别名是模型写的'}
        narrow = {'op': 'filter', 'tile': 'c1', 'query': f"SELECT o.状态码, count(o) FROM (o:订单) WHERE o.订单号 = '{literal}' GROUP BY o.状态码"}
        model = ChatModel(ANSWER, changes(add, narrow))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))
            body = self.propose(ann, state, '加一个订单数，再把第一块只看一张订单')
            first, second = body['proposals']
            self.assertNotIn(alias, json.dumps(first, ensure_ascii=False))   # the alias is not code's: not in change.query, not in query_text
            self.assertNotIn(alias, first['change']['query'])
            self.assertTrue(first['change']['query'].startswith('SELECT count(o)'))
            self.assertFalse(first['query_model_written'])   # no literal of the model's in it
            self.assertTrue(second['query_model_written'])   # a value the model wrote is in the condition: marked, as its captions are
            after = self.accept(ann, state, first)   # Apply takes the canonical text and makes the same tile
            self.assertEqual(after['tiles'][-1]['query_text'], first['query_text'])
            after = self.accept(ann, after, second)
            self.assertIn(literal, after['tiles'][0]['query_text'])
            self.assertEqual(after['tiles'][0]['model_written'], False)

    # stage 3 review, part 3: one rule, the model's text is marked until the person accepts it; accepting a change and saving counts as accepting all of it
    def test_every_proposal_that_returns_a_query_says_whether_a_value_in_it_is_the_models(self):
        share = {'op': 'add_tile', 'kind': 'number', 'query': "SELECT share(o.状态码 = '已取消') FROM (o:订单)", 'caption': '已取消订单占比，一个会算出份额的数'}
        model = ChatModel(ANSWER, changes(AS_PIE), changes(AS_PIE, share))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))
            plain = self.propose(ann, state, '第一块改成饼图')   # the model's next reply is read below; here the first tile has no condition
            state = self.accept(ann, state, plain['proposals'][0])
            self.assertFalse(state['query_model_written'])
            body = self.propose(ann, state, '第一块改成饼图，再加已取消的占比')
            kind, added = body['proposals']
            self.assertEqual((kind['op'], kind['query_model_written']), ('set_kind', False))   # set_kind returns query_text too, and says so
            self.assertEqual((added['op'], added['query_model_written']), ('add_tile', True))   # share(ref = value) holds a value
            self.assertIn('query_text', kind)

    def test_a_filtered_tile_that_is_kept_and_saved_shows_its_values_on_the_saved_board_routes_only(self):
        literal = '模型写在条件里的第三个很长的订单号字面值'
        narrow = {'op': 'filter', 'tile': 'c1', 'query': f"SELECT o.状态码, count(o) FROM (o:订单) WHERE o.订单号 = '{literal}' GROUP BY o.状态码"}
        model = ChatModel(ANSWER, changes(narrow), changes(AS_PIE))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))
            body = self.propose(ann, state, '只看一张订单')
            self.assertTrue(body['proposals'][0]['query_model_written'])
            state = self.accept(ann, state, body['proposals'][0])
            self.assertTrue(state['query_model_written'])
            body = self.propose(ann, state, '改成饼图')   # set_kind over the filtered tile: marked too
            self.assertTrue(body['proposals'][0]['query_model_written'])
            saved = self.save(ann, state)
            self.assertEqual(ann.get(f'/api/workspace/dashboards/{saved["id"]}')[0], 200)
            self.assertEqual(ann.post('/api/workspace/dashboards/data', {'id': saved['id']})[0], 200)
            status, got = ann.get(f'/api/workspace/dashboards/{saved["id"]}/sources')
            self.assertEqual(status, 200, got)
            self.assertIn(literal, got['sources'][0]['query_text'])

    def test_the_saved_board_allowance_is_exactly_the_accepted_fields(self):
        import re
        hits = lambda where, key: [a for a in model_text.ALLOWED if a[0] == 'http' and re.fullmatch(a[1], where) and re.fullmatch(a[2], key)]
        self.assertTrue(hits('GET /api/workspace/dashboards/3/sources', 'sources[0].query_text'))
        self.assertTrue(hits('GET /api/workspace/dashboards/3', 'spec.components[0].query.filters[0].value'))
        self.assertTrue(hits('POST /api/workspace/dashboards/data', 'components[0].result.query.filters[0].value'))
        self.assertEqual(hits('GET /api/workspace/dashboards/3/sources', 'sources[0].types[0]'), [])
        self.assertTrue(hits('GET /api/workspace/dashboards/3', 'spec.components[0].text'))   # a share() or a code-column condition is a query card: its value is in its text
        self.assertTrue(hits('POST /api/workspace/dashboards/data', 'components[0].result.text'))
        self.assertTrue(hits('GET /api/workspace/dashboards/3', 'spec.components[0].query.filters[0].value[1]'))   # a list of values
        self.assertEqual(hits('GET /api/workspace/dashboards/3', 'spec.components[0].title.x'), [])
        self.assertEqual(hits('POST /api/workspace/dashboards/chat/apply', 'tiles[0].query_text'), [])   # only under the label, never as an allowance
        self.assertEqual(hits('POST /api/workspace/dashboards/preview', 'components[0].result.query.filters[0].value'), [])

    def test_a_refused_propose_gives_the_hourly_ask_back(self):
        model = ChatModel(ANSWER, changes(ADD_COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))
            used = lambda: self.count(out, 'ask_budget')
            before = used()
            status, _ = ann.post(PROPOSE, {'spec': state['spec'], 'title': state['title'], 'marked': [], 'message': ''})   # refused before any model call
            self.assertEqual(status, 400)
            self.assertEqual(used(), before)
            self.propose(ann, state, '加订单总数')
            self.assertEqual(used(), before + 1)   # a real turn is one ask

    # stage 3 review, part 3 (again): no route returns the model's own query string; every shape a value takes is covered by the label
    FORMS = {
        'not_in': "SELECT o.状态码, count(o) FROM (o:订单) WHERE o.订单号 NOT IN ('模型写的第一个很长的订单号字面值', '模型写的第二个很长的订单号字面值') GROUP BY o.状态码",
        'between': "SELECT o.状态码, count(o) FROM (o:订单) WHERE o.金额 BETWEEN 50000 AND 90000 GROUP BY o.状态码",
        'share': "SELECT share(o.订单号 = '模型写在份额里的很长的订单号字面值') FROM (o:订单)",
    }

    def test_every_shape_a_value_takes_goes_through_propose_apply_and_save(self):
        replies = [r for q in self.FORMS.values() for r in (ANSWER, changes({'op': 'add_tile', 'kind': 'number' if 'share' in q else 'bar', 'query': q, 'caption': '一个带条件的图块，条件是模型写的'}))]
        model = ChatModel(*replies)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            for name in self.FORMS:
                state = self.start(ann, self.asked(ann))
                body = self.propose(ann, state, f'加一块：{name}')
                self.assertEqual((name, len(body['proposals']), body['refused']), (name, 1, []), body)
                self.assertTrue(body['proposals'][0]['query_model_written'], name)
                state = self.accept(ann, state, body['proposals'][0])
                self.assertTrue(state['query_model_written'], name)
                saved = self.save(ann, state)
                self.assertEqual(ann.get(f'/api/workspace/dashboards/{saved["id"]}')[0], 200, name)
                self.assertEqual(ann.post('/api/workspace/dashboards/data', {'id': saved['id']})[0], 200, name)
                self.assertEqual(ann.get(f'/api/workspace/dashboards/{saved["id"]}/sources')[0], 200, name)

    def test_a_text_tile_goes_out_as_the_query_code_compiled_never_the_models_string(self):
        alias = '模型在文字块里写的一段很长的别名文字'
        raw = f"SELECT count(o) AS {alias} FROM (o:订单) WHERE o.状态码 = '已取消'"   # a condition on a code column: it can only be a query card
        add = {'op': 'add_tile', 'kind': 'number', 'query': raw, 'caption': '已取消的订单数，文字块的写法'}
        model = ChatModel(ANSWER, changes(add))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            state = self.start(ann, self.asked(ann))
            body = self.propose(ann, state, '加已取消的订单数')
            state = self.accept(ann, state, body['proposals'][0])
            self.assertNotIn(alias, json.dumps(body, ensure_ascii=False))
            self.assertNotIn(alias, json.dumps(state, ensure_ascii=False))
            # a text tile in the board a page sends, written with an alias, goes back as compiled text
            spec = {'components': [{'id': 't', 'title': '读一条查询', 'text': f'SELECT count(o) AS {alias} FROM (o:订单)', 'chart': {'kind': 'query'}}], 'filters': [], 'params': []}
            shown = self.accept(ann, {'spec': spec, 'title': '文字块', 'marked': []}, {'change': {'op': 'rename_board', 'title': '改过的名字'}})
            self.assertNotIn(alias, json.dumps(shown['tiles'], ensure_ascii=False))
