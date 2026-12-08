"""A13, low-code pages: a page composed from parts that already exist (a board's card, an object view of a type with a key or a filter, a button that submits a
confirmed action), stored as a spec, worked out each time by the person who opens it.

What must hold, walked through the real service on the planted tables:
- each part keeps its caliber: one that stands on something not confirmed is grey (a builder) or waits and names who can confirm it (a viewer), as a board's card does;
- a button never writes: it submits a pending record through the action's own path, so the second person, the approver rule and the write after approval hold;
- every reader sees their own rows and columns; a type kept from them reads exactly like one that is not there;
- a token cannot make, change or delete a page, or press its button; it reads a page as its person, within its scope;
- a spec is checked when it is saved, and one edited by hand to be bad is skipped and listed, never a failing page."""
import json
import sqlite3
import unittest
from unittest import mock
from urllib.parse import quote

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from ontology_poc_generator import access, app_pages, dashboards, model_text
from tests.test_access import Client
from tests.test_ai_property import AI_PATH, SAID, SUMMARY, AiPropertyCase, RowModel
from tests.test_dashboards import CUSTOMERS, SPEC as BOARD_SPEC, BoardCase
from tests.test_explorer import BY_STATUS, LIVE, ORDERS
from tests.test_object_types import DATASET_URL, IN_PRODUCTION, STATUS_ACTION, shifted_orders_csv

PAGES = '/api/workspace/pages'
ACTION = STATUS_ACTION['name']
CANCELLED_VIEW = {'name': '取消的订单', 'type': 'order', 'filters': [{'column': '状态码', 'op': 'is', 'label': '已取消'}]}


def page_spec(board: int, **more) -> dict:
    """A board card, one order by its key, the orders in production by a filter, and a button that marks an order delivered (状态码 fixed to 0)."""
    return {'columns': 2, 'components': [
        {'id': 'valid', 'kind': 'board', 'board': board, 'component': 'valid', 'span': 1},
        {'id': 'one', 'kind': 'object', 'title': '这张订单', 'type': 'order', 'key': {'订单号': IN_PRODUCTION['订单号']}, 'span': 1},
        {'id': 'busy', 'kind': 'object', 'title': '生产中的订单', 'type': 'order', 'filters': [{'field': '状态码', 'op': 'eq', 'value': '1'}], 'span': 2},
        {'id': 'done', 'kind': 'action', 'title': '标记已交付', 'action': ACTION, 'fixed': {'状态码': '0'}, 'span': 1}], **more}


def bearer(token, english=False):
    return {'headers': {'Authorization': f'Bearer {token}', **({'Accept-Language': 'en'} if english else {})}, 'origin': None}


class PageCase(BoardCase):
    def confirmed_action(self, team, payload=STATUS_ACTION):
        self.assertEqual(team['ann'].post('/api/workspace/actions', payload)[0], 200)
        shown = team['bob'].get(f'/api/workspace/actions/{quote(payload["name"])}')[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': payload['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def setting(self, team):
        """The planted world, Ann's board published to everyone, the confirmed action, and Ann's page published to everyone."""
        self.world(team)
        board = self.make(team['ann'], scope='everyone')
        self.confirmed_action(team)
        return self.page(team['ann'], page_spec(board['id']), scope='everyone')

    def page(self, client, spec, name='订单工作台', expect=200, **more):
        status, body = client.post(PAGES, {'name': name, 'spec': spec, **more})
        self.assertEqual(status, expect, body)
        return body

    def read(self, client, page, expect=200, **more):
        status, body = client.get(f'{PAGES}/{page}', **more)
        self.assertEqual(status, expect, body)
        return body

    @staticmethod
    def part(body, ident):
        return next(c for c in body['components'] if c['id'] == ident)

    def press(self, client, page, values=None, component='done', reason='客户已签收', **more):
        return client.post(f'{PAGES}/submit', {'page': page, 'component': component, 'values': values if values is not None else {'订单号': IN_PRODUCTION['订单号']},
                                               'reason': reason}, **more)

    @staticmethod
    def hand_edit(out, page, text):
        """The page's stored spec replaced by hand, as someone with the file open could."""
        conn = sqlite3.connect(out / 'workspace.sqlite')
        conn.execute('UPDATE app_page SET spec_json = ? WHERE id = ?', (text, page))
        conn.commit()
        conn.close()

    @staticmethod
    def stored(out, page):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        spec = json.loads(conn.execute('SELECT spec_json FROM app_page WHERE id = ?', (page,)).fetchone()[0])
        conn.close()
        return spec

    def status_counts(self, client):
        return next(c for c in client.get(DATASET_URL)[1]['columns'] if c['name'] == '状态码')['values']


class ComposeTests(PageCase):
    def test_a_page_holds_a_board_card_an_object_by_key_objects_by_a_filter_and_a_button_each_worked_out_for_its_reader(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            made = self.setting(team)
            self.assertEqual((made['version'], made['spec']['columns'], [c['id'] for c in made['spec']['components']]), (1, 2, ['valid', 'one', 'busy', 'done']))
            for person in (bob, vera):
                body = self.read(person, made['id'])
                self.assertEqual((body['name'], body['columns'], body['skipped']), ('订单工作台', 2, []))
                self.assertEqual([(c['id'], c['kind'], c['span']) for c in body['components']], [('valid', 'board', 1), ('one', 'object', 1), ('busy', 'object', 2), ('done', 'action', 1)])
                card = self.part(body, 'valid')
                self.assertEqual((card['status'], card['title'], card['result']['value']), ('ok', '有效订单', len(LIVE)))   # the board card's own title and caliber
                self.assertTrue(card['result']['standing']['confirmed'])
                self.assertEqual(card['result']['standing']['lines'][0]['line'], '状态码 不是 2（已取消）：算进 0 已交付、1 生产中，Bob 确认于 订单 v1')
                one = self.part(body, 'one')
                self.assertEqual((one['status'], one['result']['total']), ('ok', 1))
                key = [c['column'] for c in one['result']['columns']].index('订单号')
                self.assertEqual(one['result']['rows'][0][key], IN_PRODUCTION['订单号'])
                busy = self.part(body, 'busy')
                self.assertEqual((busy['result']['total'], len(busy['result']['rows'])), (BY_STATUS['1'], 10))   # the first rows, as a board's table shows them
                if person is vera:
                    self.assertNotIn('spec', body)   # a reader gets the page worked out, not what it is made of
            # actions are for builders: a viewer is told the button is not hers, a builder gets the form with the fixed value shown, not asked
            self.assertEqual(self.part(self.read(vera, made['id']), 'done')['status'], 'unavailable')
            button = self.part(self.read(bob, made['id']), 'done')
            self.assertEqual(button['status'], 'ok')
            self.assertEqual(button['result']['action'], ACTION)
            self.assertTrue(button['result']['confirmed'])
            self.assertEqual([i['column'] for i in button['result']['inputs']], ['订单号'])
            self.assertEqual([(f['column'], f['value'], f['label']) for f in button['result']['fixed']], [('状态码', '0', '已交付')])
            # the owner reads the spec back to edit it; the list shows the page to everyone it is published to
            self.assertEqual(self.read(ann, made['id'])['spec'], made['spec'])
            for person in (ann, bob, vera):
                self.assertEqual([p['name'] for p in person.get(PAGES)[1]['pages']], ['订单工作台'])

    def test_a_private_page_is_its_owners_and_a_named_one_is_the_named_peoples(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            made = self.setting(team)
            draft = self.page(ann, made['spec'], name='草稿')
            self.assertEqual(draft['scope'], 'private')
            self.assertEqual(self.read(bob, draft['id'], expect=404)['error'], '没有这个页面')
            self.assertNotIn('草稿', [p['name'] for p in bob.get(PAGES)[1]['pages']])
            self.assertEqual(self.read(admin, draft['id'])['name'], '草稿')
            ids = self.ids(admin)
            named = self.page(ann, draft['spec'], name='给 Vera', scope='named', visible_to=[ids['vera']])
            self.assertEqual(self.read(vera, named['id'])['name'], '给 Vera')
            self.assertEqual(self.read(bob, named['id'], expect=404)['error'], '没有这个页面')
            self.assertEqual(Client(base).get(f'{PAGES}/{named["id"]}')[0], 401)
            # a viewer composes nothing; another builder changes nothing of Ann's
            self.assertEqual(vera.post(PAGES, {'name': 'x', 'spec': draft['spec']})[0], 403)
            self.assertEqual(bob.post(f'{PAGES}/update', {'id': made['id'], 'version': 1, 'name': 'x', 'spec': made['spec'], 'scope': 'everyone'})[0], 403)
            self.assertEqual(bob.post(f'{PAGES}/delete', {'id': made['id']})[0], 403)
            changed = ann.post(f'{PAGES}/update', {'id': made['id'], 'version': 1, 'name': '订单工作台 2', 'spec': made['spec'], 'scope': 'everyone'})[1]
            self.assertEqual((changed['name'], changed['version']), ('订单工作台 2', 2))
            self.assertEqual(ann.post(f'{PAGES}/update', {'id': made['id'], 'version': 1, 'name': 'x', 'spec': made['spec']})[0], 409)   # an old version
            self.assertEqual(ann.post(f'{PAGES}/delete', {'id': made['id']})[1], {'deleted': made['id']})
            self.assertEqual(self.read(bob, made['id'], expect=404)['error'], '没有这个页面')

    def test_the_parts_a_builder_composes_from_are_the_boards_they_open_and_the_confirmed_actions_they_may_see(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            self.setting(team)
            parts = bob.get(f'{PAGES}/parts')[1]
            board = parts['boards'][0]
            self.assertEqual([c['id'] for c in board['components']], [c['id'] for c in BOARD_SPEC['components']])
            action = next(a for a in parts['actions'] if a['name'] == ACTION)
            self.assertEqual([(i['column'], i['key']) for i in action['inputs']], [('订单号', True), ('状态码', False)])
            self.assertEqual(vera.get(f'{PAGES}/parts')[0], 403)   # the editor is a builder's
            self.assertEqual(ann.post('/api/workspace/actions', {**STATUS_ACTION, 'name': '还没确认的'})[0], 200)
            self.assertNotIn('还没确认的', [a['name'] for a in bob.get(f'{PAGES}/parts')[1]['actions']])


class ButtonTests(PageCase):
    def test_a_button_submits_a_pending_record_that_another_builder_approves_and_nothing_is_written_before(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            made = self.setting(team)
            before = self.status_counts(ann)
            status, body = self.press(bob, made['id'])
            self.assertEqual((status, body['state']), (200, 'pending'), body)
            record = body['record']
            self.assertEqual(self.status_counts(ann), before)   # nothing written until a second person approves
            detail = ann.get(f'/api/workspace/actions/{quote(ACTION)}')[1]
            mine = next(r for r in detail['records'] if r['id'] == record)
            self.assertEqual((mine['state'], mine['submitted_by'], mine['after'], mine['reason']), ('pending', 'Bob', {'状态码': '0'}, '客户已签收'))
            self.assertEqual(bob.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})[0], 403)   # not his own
            status, body = ann.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})
            self.assertEqual((status, body['state']), (200, 'approved'), body)
            after = self.status_counts(ann)
            self.assertEqual((after['0'], after['1']), (before['0'] + 1, before['1'] - 1))
            self.assertTrue(any(e['change'] == 'action_submitted' and 'Bob' in e['text'] for e in detail['log']))

    def test_a_button_takes_only_the_values_it_asks_for_and_a_viewer_cannot_press_it(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            made = self.setting(team)
            fixed = self.press(bob, made['id'], {'订单号': IN_PRODUCTION['订单号'], '状态码': '2'})
            self.assertEqual(fixed[0], 400, fixed)
            self.assertIn('状态码', fixed[1]['error'])
            self.assertEqual(self.press(bob, made['id'], {'订单号': IN_PRODUCTION['订单号'], '金额': '1'})[0], 400)
            self.assertEqual(self.press(bob, made['id'], {})[0], 400)   # the key is asked and not given
            self.assertEqual(self.press(bob, made['id'], component='busy')[0], 404)   # not a button
            self.assertEqual(self.press(bob, made['id'], component='nothing')[0], 404)
            self.assertEqual(self.press(vera, made['id'])[0], 403)
            delivered = next(r for r in ORDERS if r['状态码'] == '0')
            refused = self.press(bob, made['id'], {'订单号': delivered['订单号']})   # the action's own condition (状态码 是 生产中) still holds
            self.assertEqual(refused[0], 409, refused)
            self.assertEqual(self.status_counts(ann)['1'], BY_STATUS['1'])


    def test_a_button_fixed_on_one_object_is_closed_to_a_builder_whose_rows_leave_that_object_out(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.world(team)
            self.confirmed_action(team)
            self.assertNotEqual(IN_PRODUCTION['客户编号'], 'KH026')
            ids = self.ids(admin)
            rules = [{'column': '客户编号', 'value': 'KH026', 'user_ids': [ids['bob']]}, {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['vera']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
            made = self.page(ann, {'columns': 1, 'components': [
                {'id': 'busy', 'kind': 'object', 'title': '生产中的订单', 'type': 'order', 'filters': [{'field': '状态码', 'op': 'eq', 'value': '1'}], 'span': 1},
                {'id': 'this', 'kind': 'action', 'action': ACTION, 'fixed': {'订单号': IN_PRODUCTION['订单号'], '状态码': '0'}, 'span': 1}]}, scope='everyone')
            self.assertEqual(self.part(self.read(ann, made['id']), 'this')['status'], 'ok')
            closed = self.part(self.read(bob, made['id']), 'this')
            self.assertEqual(closed['status'], 'unavailable')
            self.assertNotIn('result', closed)
            self.assertNotIn(IN_PRODUCTION['订单号'], json.dumps(closed, ensure_ascii=False))
            self.assertEqual(self.press(bob, made['id'], {}, component='this')[0], 404)

    def test_a_card_from_a_board_the_reader_may_not_open_is_closed_on_a_page_they_may(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.world(team)
            board = self.make(ann)   # private: Ann's only
            self.assertEqual(bob.post('/api/workspace/dashboards/data', {'id': board['id'], 'bar': {}})[0], 404)
            made = self.page(ann, {'columns': 1, 'components': [{'id': 'valid', 'kind': 'board', 'board': board['id'], 'component': 'valid', 'span': 1},
                                                               {'id': 'busy', 'kind': 'object', 'title': '生产中的订单', 'type': 'order', 'span': 1}]}, scope='everyone')
            self.assertEqual(self.part(self.read(ann, made['id']), 'valid')['status'], 'ok')
            card = self.part(self.read(bob, made['id']), 'valid')
            self.assertEqual(card['status'], 'unavailable')
            self.assertNotIn('result', card)
            self.assertNotIn('last', card)


class CaliberTests(PageCase):
    def test_a_part_on_an_unconfirmed_view_is_grey_and_after_the_data_moves_a_viewer_is_told_who_confirms_it_again(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            made = self.setting(team)
            self.assertEqual(ann.post('/api/workspace/types/views', CANCELLED_VIEW)[0], 200)   # put forward, nobody confirmed it
            spec = {**made['spec'], 'components': [*made['spec']['components'], {'id': 'gone', 'kind': 'object', 'title': '取消的订单', 'type': 'order', 'view': CANCELLED_VIEW['name'], 'span': 1}]}
            made = ann.post(f'{PAGES}/update', {'id': made['id'], 'version': 1, 'name': made['name'], 'spec': spec, 'scope': 'everyone'})[1]
            grey = self.part(self.read(bob, made['id']), 'gone')
            self.assertEqual(grey['status'], 'ok')
            self.assertFalse(grey['result']['standing']['confirmed'])   # shown grey, with the reason, never as fact
            self.assertNotEqual(self.part(self.read(vera, made['id']), 'gone')['status'], 'ok')   # a viewer reads confirmed things only
            # the data under 订单 moves: a builder sees grey numbers, a viewer is told who confirms them again, the button names who confirms what it stands on
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)
            as_bob, as_vera = self.read(bob, made['id']), self.read(vera, made['id'])
            for ident in ('valid', 'one', 'busy'):
                self.assertFalse(self.part(as_bob, ident)['result']['standing']['confirmed'], ident)
                waiting = self.part(as_vera, ident)
                self.assertEqual(waiting['status'], 'waiting', ident)
                self.assertIn('Bob', waiting['message'])
                self.assertNotIn('result', waiting)
            button = self.part(as_bob, 'done')
            self.assertFalse(button['result']['confirmed'])
            self.assertFalse(button['result']['can_submit'])   # grey is never pressable, whoever may submit it
            self.assertIn('Bob', button['result']['confirmers'])
            self.assertIn('Bob', button['result']['grey'])
            refused = self.press(bob, made['id'], {'订单号': IN_PRODUCTION['订单号']})
            self.assertEqual(refused[0], 409, refused)


    def test_a_waiting_card_never_carries_a_last_number_once_a_column_of_its_type_is_kept_from_the_reader(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            made = self.setting(team)
            board = made['spec']['components'][0]['board']
            self.assertEqual(bob.post('/api/workspace/dashboards/data', {'id': board, 'bar': {}})[0], 200)   # Bob read it while it stood: a last number is kept for him
            bob_user = {'id': self.ids(admin)['bob'], 'role': 'builder', 'display_name': 'Bob'}
            part = {'id': 'valid', 'kind': 'board', 'board': board, 'component': 'valid', 'span': 1}
            waits = [{'id': 'valid', 'title': '有效订单', 'chart': {'kind': 'number'}, 'status': 'waiting', 'message': 'waits', 'waiting_on': ['Bob']}]
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                with mock.patch.object(dashboards, 'evaluate', return_value=waits):   # however a card comes to wait while a column is kept from its reader
                    self.assertIsNotNone(app_pages._board_card(conn, bob_user, part)['last'])
                    self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.ids(admin)['ann']]})[0], 200)
                    self.assertIsNone(app_pages._board_card(conn, bob_user, part)['last'])
            finally:
                conn.close()


class ReaderTests(PageCase):
    def test_every_reader_gets_their_own_rows_and_never_a_column_kept_from_them(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            made = self.setting(team)
            ids = self.ids(admin)
            rules = [{'column': '客户编号', 'value': 'KH026', 'user_ids': [ids['vera']]}, {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['bob']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
            mine = [r for r in ORDERS if r['客户编号'] == 'KH026']
            as_vera = self.read(vera, made['id'])
            self.assertEqual(self.part(as_vera, 'valid')['result']['value'], sum(r['状态码'] != '2' for r in mine))
            self.assertEqual(self.part(as_vera, 'busy')['result']['total'], sum(r['状态码'] == '1' for r in mine))
            self.assertTrue(self.part(as_vera, 'busy')['result']['rows_limited'])
            self.assertEqual(self.part(as_vera, 'one')['result']['total'], int(IN_PRODUCTION['客户编号'] == 'KH026'))
            self.assertEqual(self.part(self.read(bob, made['id']), 'busy')['result']['total'], BY_STATUS['1'])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            as_bob = self.read(bob, made['id'])
            amounts = {r['金额'] for r in ORDERS}
            for ident in ('one', 'busy'):
                part = self.part(as_bob, ident)
                self.assertNotIn('金额', [c['column'] for c in part['result']['columns']])
                self.assertFalse(amounts & {str(v) for row in part['result']['rows'] for v in row if v is not None} - {r['订单号'] for r in ORDERS} - set('012'))
            self.assertIn('金额', [c['column'] for c in self.part(self.read(ann, made['id']), 'busy')['result']['columns']])

    def test_a_type_kept_from_a_reader_reads_exactly_like_a_type_that_is_not_there(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.world(team)
            self.confirmed_action(team)
            made = self.page(ann, {'columns': 1, 'components': [{'id': 'c1', 'kind': 'object', 'title': '客户', 'type': 'customer', 'span': 1},
                                                               {'id': 'c0', 'kind': 'object', 'title': '订单', 'type': 'order', 'span': 1}]}, scope='everyone')   # c0 keeps the page Bob's
            conn = sqlite3.connect(out / 'workspace.sqlite')   # a second part, as the first, on a type nobody made
            spec = json.loads(conn.execute('SELECT spec_json FROM app_page WHERE id = ?', (made['id'],)).fetchone()[0])
            spec['components'].append({**spec['components'][0], 'id': 'c2', 'type': 'nobody_made_this'})
            conn.execute('UPDATE app_page SET spec_json = ? WHERE id = ?', (json.dumps(spec, ensure_ascii=False), made['id']))
            conn.commit()
            conn.close()
            self.assertEqual(self.part(self.read(bob, made['id']), 'c1')['status'], 'ok')
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': [self.ids(admin)['ann']]})[0], 200)
            for english in (False, True):
                more = {'headers': {'Accept-Language': 'en'}} if english else {}
                body = self.read(bob, made['id'], **more)
                hidden, missing = self.part(body, 'c1'), self.part(body, 'c2')
                self.assertEqual({k: v for k, v in hidden.items() if k != 'id'}, {k: v for k, v in missing.items() if k != 'id'})
                self.assertNotEqual(hidden['status'], 'ok')
                self.assertEqual(body['skipped'], [])
            self.assertEqual(self.part(self.read(ann, made['id']), 'c1')['status'], 'ok')


    def test_a_type_kept_from_a_reader_reads_like_a_missing_one_even_when_a_column_of_it_is_kept_from_them_too(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.world(team)
            self.confirmed_action(team)
            board = self.make(ann, scope='everyone')
            made = self.page(ann, {'columns': 1, 'components': [{'id': 'c1', 'kind': 'object', 'title': '客户', 'type': 'customer', 'span': 1},
                                                               {'id': 'c0', 'kind': 'object', 'title': '订单', 'type': 'order', 'span': 1},
                                                               {'id': 'card', 'kind': 'board', 'board': board['id'], 'component': CUSTOMERS['id'], 'span': 1}]}, scope='everyone')
            spec = self.stored(out, made['id'])
            spec['components'].append({**spec['components'][0], 'id': 'c2', 'type': 'nobody_made_this'})
            self.hand_edit(out, made['id'], json.dumps(spec, ensure_ascii=False))
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'customer', 'column': '客户等级', 'visible_to': [ids['ann']]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': [ids['ann']]})[0], 200)
            for english in (False, True):
                more = {'headers': {'Accept-Language': 'en'}} if english else {}
                body = self.read(bob, made['id'], **more)
                hidden, missing = self.part(body, 'c1'), self.part(body, 'c2')
                self.assertEqual({k: v for k, v in hidden.items() if k != 'id'}, {k: v for k, v in missing.items() if k != 'id'})
                card = self.part(body, 'card')
                status, data = bob.post('/api/workspace/dashboards/data', {'id': board['id'], 'bar': {}}, **more)
                self.assertEqual(status, 200, data)
                board_card = self.card(data, CUSTOMERS['id'])
                for got in (card, board_card):   # a board's card on the hidden type says what a card on a missing type says, on the page and on the board
                    self.assertEqual((got['status'], got['message']), ('unavailable', missing['message']))
            self.assertEqual(self.part(self.read(ann, made['id']), 'c1')['status'], 'ok')

    def test_a_page_whose_every_part_is_closed_to_a_reader_is_neither_listed_nor_there_for_them(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.world(team)
            only = self.page(ann, {'columns': 1, 'components': [{'id': 'c1', 'kind': 'object', 'title': '客户', 'type': 'customer', 'span': 1}]}, name='客户页', scope='everyone')
            both = self.page(ann, {'columns': 1, 'components': [{'id': 'c1', 'kind': 'object', 'title': '客户', 'type': 'customer', 'span': 1},
                                                               {'id': 'c0', 'kind': 'object', 'title': '订单', 'type': 'order', 'span': 1}]}, name='两样', scope='everyone')
            self.assertEqual(sorted(p['name'] for p in bob.get(PAGES)[1]['pages']), ['两样', '客户页'])
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': [self.ids(admin)['ann']]})[0], 200)
            self.assertEqual([p['name'] for p in bob.get(PAGES)[1]['pages']], ['两样'])
            self.assertEqual(bob.get(f'{PAGES}/{only["id"]}'), bob.get(f'{PAGES}/99999'))   # as a page that is not there
            self.read(bob, both['id'])
            for person in (ann, admin):   # its owner and an admin still find it, to mend it
                self.assertEqual(sorted(p['name'] for p in person.get(PAGES)[1]['pages']), ['两样', '客户页'])
                self.read(person, only['id'])


class TokenTests(PageCase):
    def test_a_token_cannot_make_change_or_delete_a_page_or_press_its_button(self):
        with self.service() as (base, out):
            team = self.team(base)
            bob, admin = team['bob'], team['admin']
            made = self.setting(team)
            full = bob.post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            admins = admin.post('/api/auth/tokens', {'label': 'admin agent'})[1]['token']
            agent = Client(base)
            calls = ((PAGES, {'name': 'x', 'spec': made['spec']}), (f'{PAGES}/update', {'id': made['id'], 'version': 1, 'name': 'x', 'spec': made['spec']}),
                     (f'{PAGES}/delete', {'id': made['id']}), (f'{PAGES}/submit', {'page': made['id'], 'component': 'done', 'values': {'订单号': IN_PRODUCTION['订单号']}}))
            for path, payload in calls:
                self.assertIn(path, access.SIGNED_IN_POSTS)
                for token in (full, admins):
                    for english, words in ((False, '页面由本人登录页面来'), (True, 'Pages are made, changed and deleted by a person signed in to the page')):
                        status, body = agent.post(path, payload, **bearer(token, english))
                        self.assertEqual((status, body.get('needs_person'), words in body.get('error', '')), (403, True, True), (path, body))
            self.assertEqual(self.read(bob, made['id'])['name'], '订单工作台')   # nothing changed
            self.assertEqual(self.status_counts(bob)['1'], BY_STATUS['1'])

    def test_a_token_reads_a_page_as_its_person_within_its_scope(self):
        with self.service() as (base, out):
            team = self.team(base)
            bob, vera = team['bob'], team['vera']
            made = self.setting(team)
            agent = Client(base)
            for person in (bob, vera):
                read = person.post('/api/auth/tokens', {'label': 'reader', 'scope': 'read'})[1]['token']
                full = person.post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
                session = self.read(person, made['id'])
                for token in (read, full):
                    status, body = agent.get(f'{PAGES}/{made["id"]}', **bearer(token))
                    self.assertEqual(status, 200, body)
                    self.assertEqual(body['components'], session['components'])
                    self.assertEqual(agent.get(PAGES, **bearer(token))[1]['pages'], person.get(PAGES)[1]['pages'])


class SpecTests(PageCase):
    def test_what_a_page_asks_for_is_checked_when_it_is_saved(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann = team['ann']
            made = self.setting(team)
            board = made['spec']['components'][0]['board']
            good = page_spec(board)['components']

            def refused(components, **more):
                body = self.page(ann, {'columns': 2, 'components': components, **more}, expect=400)
                return body['error']

            self.assertIn('至少', refused([]))
            self.assertIn('种类', refused([{**good[1], 'kind': 'chart3d'}]))
            self.assertIn('看板', refused([{**good[0], 'board': 99999}]))
            self.assertIn('组件', refused([{**good[0], 'component': 'nothing'}]))
            self.assertIn('没有这个对象类型', refused([{**good[1], 'type': 'nothing'}]))
            self.assertIn('主键', refused([{**good[1], 'key': {'客户编号': 'KH001'}}]))
            self.assertIn('没有“重量”', refused([{**good[2], 'filters': [{'field': '重量', 'op': 'eq', 'value': '1'}]}]))
            self.assertIn('没有这个行为', refused([{**good[3], 'action': '没有的行为'}]))
            self.assertIn('金额', refused([{**good[3], 'fixed': {'金额': '1'}}]))
            self.assertIn('重复', refused([good[1], {**good[2], 'id': 'one'}]))
            self.assertIn('宽', refused([{**good[1], 'span': 3}]))
            self.assertIn('列', refused(good, columns=5))
            self.assertIn('最多', refused([{**good[1], 'id': f'p{i}'} for i in range(13)]))
            self.assertEqual(ann.post('/api/workspace/actions', {**STATUS_ACTION, 'name': '还没确认的'})[0], 200)
            self.assertIn('确认', refused([{**good[3], 'action': '还没确认的'}]))

    def test_a_spec_edited_by_hand_to_be_bad_is_skipped_and_listed_and_the_page_still_opens(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            made = self.setting(team)
            broken = self.page(ann, made['spec'], name='坏的', scope='everyone')
            conn = sqlite3.connect(out / 'workspace.sqlite')
            spec = json.loads(conn.execute('SELECT spec_json FROM app_page WHERE id = ?', (made['id'],)).fetchone()[0])
            spec['components'] += [{'id': 'x', 'kind': 'chart3d'}, {'id': 'y', 'kind': 'object'}, {'id': 'z', 'kind': 'board', 'board': 'abc', 'component': 5},
                                   'not a part', {'id': 'w', 'kind': 'action', 'action': ACTION, 'fixed': 'nothing'}, {'id': 'valid', 'kind': 'object', 'type': 'order'}]
            spec['columns'] = 'many'
            conn.execute('UPDATE app_page SET spec_json = ? WHERE id = ?', (json.dumps(spec, ensure_ascii=False), made['id']))
            conn.execute('UPDATE app_page SET spec_json = ? WHERE id = ?', ('{not json', broken['id']))
            conn.commit()
            conn.close()
            for person in (ann, bob):
                body = self.read(person, made['id'])
                self.assertEqual([c['id'] for c in body['components']], ['valid', 'one', 'busy', 'done'])
                self.assertEqual(len(body['skipped']), 6, body['skipped'])
                self.assertTrue(all(s['reason'] for s in body['skipped']))
                self.assertEqual(body['columns'], 2)
            self.assertEqual(self.read(ann, broken['id'])['components'], [])   # its owner opens it to mend it
            self.assertEqual(len(self.read(ann, broken['id'])['skipped']), 1)
            self.assertEqual(sorted(p['name'] for p in ann.get(PAGES)[1]['pages']), ['坏的', '订单工作台'])
            self.assertEqual(self.read(bob, broken['id'], expect=404)['error'], bob.get(f'{PAGES}/99999')[1]['error'])   # nothing on it reads for a reader
            self.assertEqual([p['name'] for p in bob.get(PAGES)[1]['pages']], ['订单工作台'])
            self.assertEqual(self.press(bob, made['id'], component='w')[0], 404)   # a skipped button is no button
            self.assertEqual(self.press(bob, broken['id'])[0], 404)
            status, body = self.press(bob, made['id'])   # the good one still works
            self.assertEqual((status, body['state']), (200, 'pending'), body)


    def test_a_hostile_stored_spec_is_skipped_and_listed_never_a_failing_page_or_list(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            made = self.setting(team)
            board = made['spec']['components'][0]['board']
            deep = self.page(ann, made['spec'], name='很深', scope='everyone')
            self.hand_edit(out, deep['id'], '{"columns": 1, "components": [' + '[' * 200000 + ']' * 200000 + ']}')
            spec = self.stored(out, made['id'])
            spec['components'].append({'id': 'big', 'kind': 'board', 'board': 2 ** 63, 'component': 'valid', 'span': 1})
            self.hand_edit(out, made['id'], json.dumps(spec, ensure_ascii=False))
            for person in (ann, bob):
                status, listed = person.get(PAGES)
                self.assertEqual(status, 200, listed)
                body = self.read(person, made['id'])
                self.assertEqual([c['id'] for c in body['components']], ['valid', 'one', 'busy', 'done'])
                self.assertEqual([s['id'] for s in body['skipped']], ['big'])
            self.assertIn('很深', [p['name'] for p in ann.get(PAGES)[1]['pages']])
            opened = self.read(ann, deep['id'])
            self.assertEqual((opened['components'], len(opened['skipped'])), ([], 1))
            self.assertEqual(self.read(bob, deep['id'], expect=404)['error'], bob.get(f'{PAGES}/99999')[1]['error'])
            self.assertIn('看板', self.page(ann, {'columns': 1, 'components': [{'id': 'big', 'kind': 'board', 'board': 2 ** 63, 'component': 'valid'}]}, expect=400)['error'])
            self.assertEqual(self.page(ann, {'columns': 1, 'components': [{'id': 'ok', 'kind': 'board', 'board': board, 'component': 'valid'}]})['spec']['components'][0]['board'], board)
            for huge in (2 ** 63, 2 ** 70):
                self.assertEqual(ann.get(f'{PAGES}/{huge}')[0], 404)
                self.assertEqual(self.press(bob, huge)[0], 404)
                self.assertEqual(ann.post(f'{PAGES}/delete', {'id': huge})[0], 404)


class RouteTableTests(unittest.TestCase):
    def test_reading_is_a_viewers_composing_and_pressing_a_builders_and_a_token_does_neither_of_the_writes(self):
        for method, path, role in (('GET', PAGES, 'viewer'), ('GET', f'{PAGES}/3', 'viewer'), ('GET', f'{PAGES}/parts', 'builder'), ('POST', PAGES, 'builder'),
                                   ('POST', f'{PAGES}/update', 'builder'), ('POST', f'{PAGES}/delete', 'builder'), ('POST', f'{PAGES}/submit', 'builder')):
            self.assertEqual(access.route_role(method, path), role, (method, path))
        for path in (PAGES, f'{PAGES}/update', f'{PAGES}/delete', f'{PAGES}/submit'):
            self.assertFalse(access.token_allows('POST', path), path)
            self.assertFalse(access.read_token_allows('POST', path), path)
        self.assertTrue(access.token_allows('GET', f'{PAGES}/3'))
        self.assertTrue(access.read_token_allows('GET', f'{PAGES}/3'))   # reading follows the token's scope: GET is open to a read token as to any


class PageModelTextTests(AiPropertyCase):
    """Check D-1: a short text the model wrote for each row goes out on a page only in an object view's cells, whose column says AI-generated."""

    def test_a_short_text_the_model_wrote_goes_out_on_a_page_labelled(self):
        with self.service(gateway=RowModel(answer=lambda text: SAID)) as (base, _):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.create(ann, SUMMARY)
            status, body = ann.post(f'{AI_PATH}/recompute', {'type': 'ticket', 'english_name': 'issue_summary'})
            self.assertEqual(status, 200, body)
            status, made = ann.post(PAGES, {'name': '工单', 'scope': 'everyone', 'spec': {'columns': 1, 'components': [
                {'id': 't', 'kind': 'object', 'title': '工单', 'type': 'ticket', 'span': 1}]}})
            self.assertEqual(status, 200, made)
            status, body = bob.get(f'{PAGES}/{made["id"]}')
            self.assertEqual(status, 200, body)
            table = body['components'][0]['result']
            column = next(c for c in table['columns'] if c['column'] == 'derived:issue_summary')
            self.assertTrue(column['ai_generated'])
            self.assertIn(SAID, json.dumps(table['rows'], ensure_ascii=False))
            self.assertIn(('http', f'GET {PAGES}/{made["id"]}'), {(e, w) for e, w, _ in model_text.SEEN_ALLOWED})


if __name__ == '__main__':
    unittest.main()
