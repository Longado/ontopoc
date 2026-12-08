"""A10, live skills: the skill pack an outside agent loads can be live instead of a snapshot.

The live pack (GET /api/workspace/agent/skill?mode=live) carries no definition text: only the ids, versions and data versions of the confirmed definitions it
rests on (pins.json), and a SKILL.md that says to check them before every answer (POST /api/workspace/agent/skill/live, MCP use_live_skill). The check gives
the definitions as they stand now only while every pin holds; when one went back for another look, changed version or changed data version, it refuses,
naming what changed and who can confirm it, and gives no definition. The check reads as the person the request signs in as: a pin they cannot see is counted,
never named. The snapshot pack is as it was, and says it is a snapshot.

The data is the invented planted world (orders, customers, products) of tests.test_explorer."""
import io
import json
import zipfile

from ontology_poc_generator import access, mcp_server
from tests.test_access import Client
from tests.test_agent_access import AgentCase
from tests.test_object_types import VALID, shifted_orders_csv
from tests.test_workspace_questions import AskModel, cancelled

LIVE = '/api/workspace/agent/skill/live'
LIVE_PACK = '/api/workspace/agent/skill?mode=live'
NARROWER = [{'column': '状态码', 'op': 'is_not', 'label': '已取消'}, {'column': '状态码', 'op': 'is_not', 'label': '生产中'}]


class LiveCase(AgentCase):
    def live_pack(self, client) -> dict:
        status, headers, body = self.download(client, LIVE_PACK)
        self.assertEqual((status, headers['Content-Type']), (200, 'application/zip'))
        self.assertIn("filename*=UTF-8''ontopoc-definitions-live.zip", headers['Content-Disposition'])
        z = zipfile.ZipFile(io.BytesIO(body))
        return {n: z.read(n).decode('utf-8') for n in z.namelist()}

    def pins(self, client) -> dict:
        return json.loads(self.live_pack(client)['ontopoc-definitions-live/pins.json'])

    def check(self, client, pins, **more):
        return client.post(LIVE, {'pins': pins}, **more)


class LivePackTests(LiveCase):
    def test_the_live_pack_records_ids_versions_and_data_versions_and_carries_no_definition_text(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            files = self.live_pack(team['bob'])
            self.assertEqual(sorted(files), ['ontopoc-definitions-live/SKILL.md', 'ontopoc-definitions-live/pins.json'])
            skill = files['ontopoc-definitions-live/SKILL.md']
            self.assertTrue(skill.startswith('---\nname: ontopoc-definitions-live\ndescription: '))
            self.assertIn('use_live_skill', skill)
            self.assertIn(LIVE, skill)
            self.assertNotIn('快照', skill.split('---', 2)[2].split('\n## ', 1)[0].replace('不是快照', ''))   # it says it is live, not a snapshot
            pins = json.loads(files['ontopoc-definitions-live/pins.json'])
            by_id = {p['id']: p for p in pins['definitions']}
            self.assertIn('objtype:order', by_id)
            self.assertIn('objview:有效订单', by_id)
            self.assertIn('derived:customer:cancelled_orders', by_id)
            order = by_id['objtype:order']
            self.assertEqual(set(order), {'id', 'kind', 'name', 'version', 'data_versions'})
            self.assertIsInstance(order['version'], int)
            self.assertEqual(order['data_versions'], {'订单': 1})
            everything = '\n'.join(files.values())
            self.assertNotIn('已交付', everything)   # no meaning, no view condition, no formula: nothing to answer from
            self.assertNotIn('生产中', everything)
            self.assertEqual(team['vera'].get(LIVE_PACK)[0], 403)   # downloading a pack is a builder's, as the snapshot is

    def test_the_check_gives_the_definitions_as_they_stand_while_every_pin_holds(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            pins = self.pins(team['bob'])
            status, body = self.check(team['bob'], pins)
            self.assertEqual((status, body['status']), (200, 'current'), body)
            self.assertEqual(body['checked'], len(pins['definitions']))
            order = next(t for t in body['definitions']['types'] if t['id'] == 'order')
            self.assertEqual(order['meanings']['状态码']['values'], {'0': '已交付', '1': '生产中', '2': '已取消'})
            self.assertEqual([v['id'] for v in body['definitions']['views']], ['有效订单'])
            self.assertGreaterEqual(len(body['definitions']['rules']), 5)

    def test_a_current_answer_carries_only_the_definitions_the_pack_pinned(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            pins = self.pins(team['bob'])
            self.assertIn('enum:order:状态码', [p['id'] for p in pins['definitions']])
            only = {**pins, 'definitions': [p for p in pins['definitions'] if p['id'] == 'objtype:order']}   # a pack that rests on the order type alone
            status, body = self.check(team['bob'], only)
            self.assertEqual((status, body['status'], body['checked']), (200, 'current', 1), body)
            found = body['definitions']
            self.assertEqual([t['id'] for t in found['types']], ['order'])
            self.assertEqual(found['types'][0]['meanings'], {})   # its code meanings were not pinned: not given
            self.assertEqual((found['relations'], found['views'], found['derived']), ([], [], []))
            self.assertNotIn('已交付', json.dumps(found, ensure_ascii=False))

    def test_a_definition_that_went_back_for_another_look_refuses_naming_it_and_who_can_confirm_it(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            ann, bob = team['ann'], team['bob']
            pins = self.pins(bob)
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)
            status, body = self.check(bob, pins)
            self.assertEqual((status, body['status']), (409, 'refused'), body)
            self.assertNotIn('definitions', body)   # never the stale copy, nor the current one
            changed = {c['id']: c for c in body['changed']}
            self.assertIn('objtype:order', changed)
            self.assertEqual(changed['objtype:order']['change'], 'state')
            self.assertEqual(changed['objtype:order']['state'], 'needs_look')
            self.assertIn('who_can_confirm', changed['objtype:order'])
            self.assertIn('订单', body['error'])
            self.assertIn('可以确认的人', body['error'])
            status, en = self.check(bob, pins, headers={'Accept-Language': 'en'})
            self.assertEqual(status, 409, en)
            self.assertIn('who can confirm', en['error'])

    def test_a_definition_confirmed_again_at_a_new_version_refuses_naming_both_versions(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            ann, bob = team['ann'], team['bob']
            pins = self.pins(bob)
            view = bob.get('/api/workspace/types/order/views')[1]['views'][0]
            self.assertEqual(ann.post('/api/workspace/types/views/update', {**VALID, 'id': '有效订单', 'version': view['version'], 'filters': NARROWER})[0], 200)
            view = bob.get('/api/workspace/types/order/views')[1]['views'][0]
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '有效订单', 'version': view['version'], 'seen': view['seen']})[0], 200)
            view = bob.get('/api/workspace/types/order/views')[1]['views'][0]   # a confirmation is a version too
            self.assertEqual(view['state'], 'confirmed')
            status, body = self.check(bob, pins)
            self.assertEqual(status, 409, body)
            changed = {c['id']: c for c in body['changed']}
            was = next(p['version'] for p in pins['definitions'] if p['id'] == 'objview:有效订单')
            self.assertEqual((changed['objview:有效订单']['change'], changed['objview:有效订单']['was'], changed['objview:有效订单']['now']), ('version', was, view['version']))
            self.assertIn(f'v{was}', body['error'])
            self.assertIn(f'v{view["version"]}', body['error'])

    def test_a_changed_data_version_refuses(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            pins = self.pins(team['bob'])
            for p in pins['definitions']:
                if p['id'] == 'objtype:order':
                    p['data_versions'] = {'订单': 7}   # what the pack would say had it been made on another version of the data
            status, body = self.check(team['bob'], pins)
            self.assertEqual(status, 409, body)
            changed = {c['id']: c for c in body['changed']}
            self.assertEqual((changed['objtype:order']['change'], changed['objtype:order']['was'], changed['objtype:order']['now']), ('data', {'订单': 7}, {'订单': 1}))
            self.assertIn('订单 v7', body['error'])

    def test_malformed_pins_are_refused_in_words(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            bob = team['bob']
            for pins in (None, [], {}, {'definitions': []}, {'definitions': 'x'}, {'definitions': [{'id': 'objtype:order'}]},
                         {'definitions': [{'id': 'objtype:order', 'version': '1', 'data_versions': {}}]},
                         {'definitions': [{'id': 1, 'version': 1, 'data_versions': {}}]},
                         {'definitions': [{'id': 'objtype:order', 'version': 1, 'data_versions': {'订单': 'one'}}]},
                         {'definitions': [{'id': f'objtype:t{i}', 'version': 1, 'data_versions': {}} for i in range(2001)]}):
                status, body = self.check(bob, pins)
                self.assertEqual(status, 400, (pins if not isinstance(pins, dict) or len(json.dumps(pins)) < 200 else 'many', body))
                self.assertTrue(body['error'])


class LiveScopeTests(LiveCase):
    def test_a_pin_the_reader_cannot_see_is_counted_never_named(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            admin, bob, vera = team['admin'], team['bob'], team['vera']
            pins = self.pins(bob)
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'product', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            status, body = self.check(vera, pins)
            self.assertEqual(status, 409, body)
            self.assertGreaterEqual(body['unseen'], 1)
            self.assertNotIn('product', json.dumps(body, ensure_ascii=False))
            self.assertNotIn('产品', json.dumps(body, ensure_ascii=False))
            # the same pins without what she cannot see hold for her
            mine = {**pins, 'definitions': [p for p in pins['definitions'] if 'product' not in p['id'] and '产品' not in p['name']]}
            status, body = self.check(vera, mine)
            self.assertEqual((status, body['status']), (200, 'current'), body)
            self.assertNotIn('product', [t['id'] for t in body['definitions']['types']])
            self.assertNotIn('order_product', [r['id'] for r in body['definitions']['relations']])

    def test_a_read_token_uses_a_live_skill_within_its_person_s_scope_over_the_api_and_mcp(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.assertIn(LIVE, access.READ_TOKEN_POSTS)
            pins = self.pins(bob)
            token = self.token_for(admin, 'vera')['token']   # scope read by default
            status, body = Client(base).post(LIVE, {'pins': pins}, headers={'Authorization': f'Bearer {token}'}, origin=None)
            self.assertEqual((status, body['status']), (200, 'current'), body)
            replies = self.mcp(base, token, [('use_live_skill', {'pins': pins})])
            self.assertIn('use_live_skill', [t['name'] for t in replies[2]['result']['tools']])
            self.assertEqual(self.payload(replies[10])['status'], 'current')
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)
            replies = self.mcp(base, token, [('use_live_skill', {'pins': pins}), ('use_live_skill', {})])
            refused = replies[10]['result']
            self.assertTrue(refused['isError'])
            self.assertNotIn('订单（objtype:order）', refused['content'][0]['text'])   # a viewer is told of nothing unconfirmed: counted, not named
            self.assertIn('看不到', refused['content'][0]['text'])
            builder = self.token_for(admin, 'bob', label='bob agent')['token']
            named = self.mcp(base, builder, [('use_live_skill', {'pins': pins})])[10]['result']
            self.assertTrue(named['isError'])
            self.assertIn('订单（objtype:order）', named['content'][0]['text'])
            self.assertIn('可以确认的人', named['content'][0]['text'])
            self.assertTrue(replies[11]['result']['isError'])
            self.assertIn('pins', replies[11]['result']['content'][0]['text'])
            self.assertIn('use_live_skill', mcp_server.READ_TOOLS)


class SnapshotStillTests(LiveCase):
    def test_the_snapshot_pack_is_as_before_and_says_it_is_a_snapshot(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            status, headers, body = self.download(team['bob'])
            self.assertIn("filename*=UTF-8''ontopoc-definitions.zip", headers['Content-Disposition'])
            z = zipfile.ZipFile(io.BytesIO(body))
            self.assertNotIn('ontopoc-definitions/pins.json', z.namelist())
            skill = z.read('ontopoc-definitions/SKILL.md').decode('utf-8')
            self.assertIn('这是导出那天的快照', skill)
            self.assertIn('?mode=live', skill)   # and where the live one is
            status, info = team['bob'].get('/api/workspace/agent')
            self.assertEqual((info['skill']['file'], info['skill']['live_file']), ('ontopoc-definitions.zip', 'ontopoc-definitions-live.zip'))
