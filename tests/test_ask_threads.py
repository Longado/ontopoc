"""Shared question threads (C7): a thread is a sequence of asks and answers kept per workspace, which every member who may read the workspace sees listed.

The risk is the answer cache: a stored answer was worked out under its asker's access. Each turn is shown as the viewer is allowed to see it: to its asker (and to
an admin) as it was kept, re-checked against what the asker may see now; to anyone else worked out again from the turn's stored plan under the viewer's own row
rules, hidden columns and types, with no model call, and "not visible to you" when the plan reads anything kept from them. The stored numbers never reach
another person. A continuer's follow-up carries the thread's earlier turns under the continuer's access: another person's counts never, a plan only when the
continuer may see all it reads.

Walked through the real service with a model that writes the plan it is told to write. Expected numbers come from a hand-written SQL join over the planted
rows, never from the service."""
import json
import sqlite3
from unittest import mock

from ontology_poc_generator import mcp_server
from tests.test_access import Client
from tests.test_ask_in_steps import CHAIN, MOTOR, MOTOR_CUSTOMERS, MOTOR_CUSTOMERS_SQL, QUESTION, THEIR_TICKETS, TICKETS_SQL, PlanModel, StepsCase, planted_sql

FOLLOW = {'reasoning': '上一轮的客户', 'steps': [{'purpose': '电机类产品', 'query': MOTOR}, {'purpose': '买过的客户', 'query': MOTOR_CUSTOMERS}]}
AMOUNT = {'reasoning': '全部订单的金额', 'steps': [{'purpose': '金额合计', 'query': 'SELECT sum(o.金额) FROM (o:订单)'}]}
AMOUNT_QUESTION = '订单一共多少钱？'
UNREADABLE = {'reasoning': '读不出', 'steps': [{'purpose': '没有这个', 'query': 'SELECT count(x) FROM (x:没有这个类型)'}]}
ONLY_MOTOR = {'reasoning': '只读产品', 'steps': [{'purpose': '电机类产品', 'query': MOTOR}]}
NOT_VISIBLE = {'你看不到这个问题', 'Question not visible to you'}   # what a question kept from the reader reads as (either language)


class ThreadCase(StepsCase):
    def start(self, client, question=QUESTION, **more):
        return client.post('/api/workspace/ask', {'question': question, 'thread': 'new'}, **more)

    def follow(self, client, thread, question='那这些客户有多少个？', **more):
        return client.post('/api/workspace/ask', {'question': question, 'thread': thread}, **more)

    def thread(self, client, thread, **more):
        return client.get(f'/api/workspace/ask/threads/{thread}', **more)

    def rules(self, admin, cities):
        """A row rule on customer per viewer ({name: city}); the builders (and Carl, when there) read every row."""
        users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        rules = [{'column': '城市', 'value': city, 'user_ids': [users[name]]} for name, city in cities.items()]
        rules.append({'column': '', 'value': '', 'user_ids': [users[n] for n in ('ann', 'bob', 'carl') if n in users]})
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)

    def signed_in(self, base, name):
        person = Client(base)
        person.login(name, 'first password 1')
        from tests.test_access import GOOD
        person.post('/api/auth/password', {'current': 'first password 1', 'new': GOOD})
        return person

    def ticket_columns(self, admin):
        """The ticket type's columns, as its page lists them."""
        return [p['column'] for p in admin.get('/api/workspace/types/ticket')[1]['properties']]

    def truth(self, city=None):
        db = planted_sql(customer_city=city)
        return db.execute(TICKETS_SQL).fetchone()[0], len(db.execute(MOTOR_CUSTOMERS_SQL).fetchall())


class ThreadTests(ThreadCase):
    def test_two_people_with_different_row_rules_each_see_their_own_numbers_never_the_stored_ones(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann = team['admin'], team['ann']
            admin.post('/api/users', {'username': 'walt', 'display_name': 'Walt', 'role': 'viewer', 'password': 'first password 1'})
            walt = self.signed_in(base, 'walt')
            self.rules(admin, {'vera': '宁波', 'walt': '苏州'})
            whole, ningbo, suzhou = self.truth(), self.truth('宁波'), self.truth('苏州')
            self.assertEqual((whole, ningbo, suzhou), ((36, 24), (11, 4), (5, 4)))
            status, body = self.start(ann)
            self.assertEqual((status, body['status'], body['answer']['total'], body['writes']), (200, 'answered', 36, 'steps'), body)
            thread = body['thread']['id']
            self.assertEqual(body['thread'], {'id': thread, 'turn': 1})
            self.assertEqual(len(model.requests), 1)
            # the asker sees what was kept
            status, mine = self.thread(ann, thread)
            self.assertEqual(status, 200, mine)
            (turn,) = mine['turns']
            self.assertEqual((turn['shown'], turn['answer']['total'], turn['asked_by'], turn['question']), ('kept', 36, 'Ann', QUESTION))
            # each viewer: the plan worked out again on the rows their own rule lets them read; no model call; never the stored number
            for person, (tickets, customers) in ((team['vera'], ningbo), (walt, suzhou)):
                status, seen = self.thread(person, thread)
                self.assertEqual(status, 200, seen)
                (turn,) = seen['turns']
                self.assertEqual((turn['shown'], turn['status'], turn['answer']['total']), ('again', 'answered', tickets), turn)
                self.assertEqual([s['count'] for s in turn['trace']], [3, customers, tickets])
                self.assertIn('customer', [l['type'] for s in turn['trace'] for l in s.get('limited_by_rule') or []])
                self.assertNotIn(36, [n['value'] for n in turn['numbers']])
                self.assertNotIn('"total": 36', json.dumps(seen, ensure_ascii=False))
                self.assertNotIn('reasoning', turn)   # the model's reading was written under the asker's catalog: not shown to another person
                self.assertEqual(turn['question'], QUESTION)   # the question is the asker's own words, shared with the thread
            self.assertEqual(len(model.requests), 1)
            # an admin reads the stored answer, marked as the asker's
            status, seen = self.thread(admin, thread)
            (turn,) = seen['turns']
            self.assertEqual((turn['shown'], turn['answer']['total'], turn['kept_for']), ('kept', 36, 'Ann'))
            # the list: every member sees the thread, with its first question and who started it
            for person in (ann, team['vera'], admin):
                status, listed = person.get('/api/workspace/ask/threads')
                self.assertEqual(status, 200, listed)
                (line,) = listed['threads']
                self.assertEqual((line['id'], line['question'], line['started_by'], line['turns']), (thread, QUESTION, 'Ann', 1))
            self.assertEqual([l['may_delete'] for l in (ann.get('/api/workspace/ask/threads')[1]['threads'][0], team['vera'].get('/api/workspace/ask/threads')[1]['threads'][0],
                                                       admin.get('/api/workspace/ask/threads')[1]['threads'][0])], [True, False, True])
            # reading a thread writes nothing, inside one read
            from ontology_poc_generator import ask_threads
            from ontology_poc_generator.workspace_store import open_workspace
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                vera = dict(zip(('id', 'role'), conn.execute("SELECT id, role FROM user WHERE username = 'vera'").fetchone()))
                vera = {**vera, 'username': 'vera', 'display_name': 'Vera', 'provider': 'local'}
                before = conn.total_changes
                ask_threads.listing(conn, vera)
                ask_threads.read(conn, vera, thread)
                self.assertEqual(conn.total_changes, before)
                self.assertFalse(conn.in_transaction)
            finally:
                conn.close()

    def test_a_column_kept_from_the_viewer_shows_not_visible_to_you_and_nothing_of_the_stored_answer(self):
        model = PlanModel(AMOUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            status, body = self.start(ann, AMOUNT_QUESTION)
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            total = body['answer']['measure']['value']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            status, seen = self.thread(vera, body['thread']['id'])
            self.assertEqual(status, 200, seen)
            (turn,) = seen['turns']
            self.assertEqual((turn['shown'], turn['hidden']), ('hidden', True), turn)
            for key in ('answer', 'trace', 'numbers', 'query_text', 'definitions', 'reasoning'):
                self.assertNotIn(key, turn)
            text = json.dumps(seen, ensure_ascii=False)
            self.assertNotIn(str(total), text)
            self.assertNotIn('金额', text)   # not even the column's name
            self.assertIn(turn['question'], NOT_VISIBLE)   # the question about it is the turn's too: not shown, listed or carried
            self.assertNotIn(AMOUNT_QUESTION, text)
            (line,) = vera.get('/api/workspace/ask/threads')[1]['threads']
            self.assertIn(line['question'], NOT_VISIBLE)
            status, body = self.follow(vera, body['thread']['id'], '订单有多少？')
            self.assertEqual(status, 200, body)
            self.assertNotIn('earlier', model.requests[-1])   # no earlier turn: the key is left out, as for a first ask
            self.assertNotIn(AMOUNT_QUESTION, json.dumps(model.requests[-1], ensure_ascii=False))
            self.assertEqual(body.get('thread', {}).get('turn'), 2, body)
            # bob may see the column: worked out again for him, the same number on the same rows
            status, seen = self.thread(bob, body['thread']['id'])
            self.assertEqual((seen['turns'][0]['shown'], seen['turns'][0]['answer']['measure']['value'], seen['turns'][0]['question']), ('again', total, AMOUNT_QUESTION))

    def test_a_continuer_with_less_access_follows_on_under_their_own_access_and_is_never_told_the_askers_counts(self):
        model = PlanModel(CHAIN, FOLLOW, FOLLOW)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            self.rules(admin, {'vera': '宁波'})
            thread = self.start(ann)[1]['thread']['id']
            status, body = self.follow(vera, thread)
            self.assertEqual((status, body['status'], body['thread']), (200, 'answered', {'id': thread, 'turn': 2}), body)
            self.assertEqual(body['answer']['total'], 4)   # the motor customers her rule lets her read, not Ann's 24
            earlier = model.requests[1]['earlier']
            self.assertEqual(earlier, [{'asked': QUESTION, 'plan': [{'step': 1, 'query': MOTOR}, {'step': 2, 'query': MOTOR_CUSTOMERS}, {'step': 3, 'query': THEIR_TICKETS}]}])
            sent = json.dumps(model.requests[1], ensure_ascii=False)
            self.assertNotIn('36', sent)
            self.assertNotIn('24', sent)
            # Ann continues: her own turn with its counts (her access has not changed), Vera's with no count and no status
            status, body = self.follow(ann, thread, '再看一次')
            self.assertEqual((status, body['thread']['turn']), (200, 3), body)
            own, theirs = model.requests[2]['earlier']
            self.assertEqual([s['count'] for s in own['results']], [3, 24, 36])
            self.assertEqual(set(theirs), {'asked', 'plan'})
            # the thread shows each turn as its viewer may see it
            turns = self.thread(vera, thread)[1]['turns']
            self.assertEqual([(t['n'], t['asked_by'], t['shown']) for t in turns], [(1, 'Ann', 'again'), (2, 'Vera', 'kept'), (3, 'Ann', 'again')])
            self.assertEqual(turns[0]['answer']['total'], 11)
            self.assertEqual(turns[2]['answer']['total'], 4)

    def test_a_question_about_a_type_kept_from_the_reader_is_not_listed_shown_or_carried_into_their_follow_up(self):
        model = PlanModel(CHAIN, FOLLOW, FOLLOW)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            thread = self.start(ann)[1]['thread']['id']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            # the list (its line is the thread's title on the page)
            status, listed = vera.get('/api/workspace/ask/threads')
            self.assertEqual(status, 200, listed)
            (line,) = listed['threads']
            self.assertIn(line['question'], NOT_VISIBLE)
            self.assertNotIn('售后工单', json.dumps(listed, ensure_ascii=False))
            # the thread
            status, seen = self.thread(vera, thread)
            (turn,) = seen['turns']
            self.assertEqual((turn['shown'], turn['hidden']), ('hidden', True))
            self.assertIn(turn['question'], NOT_VISIBLE)
            self.assertIn(seen['question'], NOT_VISIBLE)
            self.assertNotIn('售后工单', json.dumps(seen, ensure_ascii=False))
            # her follow-up: the turn is not carried at all, not even as its question
            status, body = self.follow(vera, thread)
            self.assertEqual(status, 200, body)
            self.assertNotIn('earlier', model.requests[1])
            self.assertNotIn('售后工单', json.dumps(model.requests[1], ensure_ascii=False))
            # her own turn is hers; Ann and an admin read the first question
            self.assertEqual([t['question'] for t in self.thread(vera, thread)[1]['turns']][1], '那这些客户有多少个？')
            for person in (ann, admin):
                self.assertEqual(self.thread(person, thread)[1]['turns'][0]['question'], QUESTION)
                self.assertEqual(person.get('/api/workspace/ask/threads')[1]['threads'][0]['question'], QUESTION)
            # the asker herself, once the type is kept from her, as her token reads it over MCP: her words, not the answer
            everyone = [self.user_id(admin, n) for n in ('ann', 'bob', 'vera')]
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': everyone})[0], 200)
            token = vera.post('/api/auth/tokens', {'label': 'reader', 'scope': 'read'})[1]['token']
            script = Client(base)
            status, asked = self.start(script, headers={'Authorization': f'Bearer {token}'}, origin=None)
            self.assertEqual((status, asked['status']), (200, 'answered'), asked)
            mine = asked['thread']['id']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': everyone[:2]})[0], 200)
            service = mcp_server.LocalService(base, token=token)
            call = lambda name, arguments: json.loads(mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}, service)['result']['content'][0]['text'])
            listed, read = call('list_threads', {}), call('read_thread', {'id': mine})
            self.assertEqual([t['id'] for t in listed['threads']], [mine])
            self.assertEqual((listed['threads'][0]['question'], read['turns'][0]['question']), (QUESTION, QUESTION))   # her own words are always hers
            self.assertEqual(read['turns'][0]['shown'], 'kept')   # her own answer, re-checked as she may see it now

    def test_a_refused_turn_shows_its_question_only_to_its_asker_and_an_admin(self):
        model = PlanModel(UNREADABLE, UNREADABLE, CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            status, body = self.start(ann, '没有这个类型的东西有多少？')
            self.assertEqual(status, 200, body)
            self.assertNotEqual(body['status'], 'answered', body)
            thread = body['thread']['id']
            for person in (bob, vera):
                (turn,) = self.thread(person, thread)[1]['turns']
                self.assertIn(turn['question'], NOT_VISIBLE)
                self.assertIn(person.get('/api/workspace/ask/threads')[1]['threads'][0]['question'], NOT_VISIBLE)
                self.assertNotIn('没有这个类型的东西', json.dumps(self.thread(person, thread)[1], ensure_ascii=False))
            for person in (ann, admin):
                self.assertEqual(self.thread(person, thread)[1]['turns'][0]['question'], '没有这个类型的东西有多少？')
            status, body = self.follow(bob, thread)
            self.assertEqual(status, 200, body)
            self.assertNotIn('earlier', model.requests[-1])   # no earlier turn: the key is left out, as for a first ask

    def test_a_definition_changed_since_shows_stale_with_its_cause_and_continuing_works_out_on_the_current_definitions(self):
        model = PlanModel(CHAIN, FOLLOW)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            admin.post('/api/users', {'username': 'carl', 'display_name': 'Carl', 'role': 'builder', 'password': 'first password 1'})
            carl = self.signed_in(base, 'carl')
            thread = self.start(ann)[1]['thread']['id']
            changed = ann.post('/api/workspace/types/meanings', {'id': 'order', 'column': '状态码', 'values': [{'value': '1', 'label': '制造中'}]})
            self.assertEqual(changed[0], 200, changed)
            for person, shown in ((ann, 'kept'), (carl, 'again')):
                (turn,) = self.thread(person, thread)[1]['turns']
                self.assertEqual(turn['shown'], shown, turn)
                order = next(c for c in turn['changed'] if c['name'] == '订单')
                self.assertEqual((order['state'], order['cause']), ('needs_look', 'definition'), order)
                self.assertTrue(order['stale_word'])
            (turn,) = self.thread(carl, thread)[1]['turns']
            self.assertNotEqual((turn.get('answer') or {}).get('total'), 36)   # worked out again on what is confirmed now: refused, never the stored number
            self.assertEqual(turn['status'], 'refused')
            # confirmed again: continuing works out on the current version
            order = bob.get('/api/workspace/types/order')[1]
            meaning = next(p for p in order['properties'] if p['column'] == '状态码')['meanings']
            self.assertEqual(bob.post('/api/workspace/types/confirm', {'id': 'order', 'column': '状态码', 'version': meaning['version'], 'seen': meaning['seen']})[0], 200)
            order = bob.get('/api/workspace/types/order')[1]
            self.assertEqual(bob.post('/api/workspace/types/confirm', {'id': 'order', 'version': order['version'], 'seen': order['seen']})[0], 200)
            for name in ('order_customer', 'order_product', 'ticket_order'):   # what stood on the type went back with it
                detail = bob.get(f'/api/workspace/relations/{name}')[1]
                if detail['state'] != 'confirmed':
                    status, said = bob.post('/api/workspace/queue/confirm', {'element': f'relation:{name}', 'version': detail['version'], 'seen': detail['check']['signature']})
                    self.assertEqual(status, 200, said)
            status, body = self.follow(ann, thread)
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            used = next(d for d in body['definitions'] if d['id'] == 'objtype:order')
            self.assertEqual((used['version'], used['state']), (bob.get('/api/workspace/types/order')[1]['version'], 'confirmed'))
            (first, _) = self.thread(ann, thread)[1]['turns']
            stale = next(c for c in first['changed'] if c['name'] == '订单')
            self.assertEqual(stale['state'], 'confirmed')   # confirmed again since: still not the version it rested on

    def test_the_asker_or_an_admin_deletes_a_thread_its_answers_go_and_the_log_keeps_only_the_fact(self):
        model = PlanModel(CHAIN, FOLLOW, CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            first = self.start(ann)[1]
            thread = first['thread']['id']
            second = self.follow(vera, thread)[1]
            self.assertEqual(vera.post('/api/workspace/ask/threads/delete', {'id': thread})[0], 403)   # a continuer is not the asker
            status, body = ann.post('/api/workspace/ask/threads/delete', {'id': thread})
            self.assertEqual((status, body), (200, {'deleted': thread}))
            self.assertEqual(ann.get(f'/api/workspace/ask/threads/{thread}')[0], 404)
            self.assertEqual(ann.get('/api/workspace/ask/threads')[1]['threads'], [])
            self.assertEqual(ann.get(f'/api/workspace/ask/{first["id"]}')[0], 404)
            self.assertEqual(vera.get(f'/api/workspace/ask/{second["id"]}')[0], 404)
            self.assertNotIn(first['id'], [h['id'] for h in ann.get('/api/workspace/ask')[1]['history']])
            db = sqlite3.connect(out / 'workspace.sqlite')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM qa_question WHERE id IN (?, ?)', (first['id'], second['id'])).fetchone()[0], 0)
            lines = db.execute("SELECT who, change, before_json, after_json FROM log WHERE element_id = ?", (f'qa_thread:{thread}',)).fetchall()
            self.assertEqual(len(lines), 1)
            who, change, before, after = lines[0]
            self.assertEqual((who, change), ('Ann', 'qa_thread_deleted'))
            self.assertNotIn(QUESTION, json.dumps([before, after], ensure_ascii=False))
            self.assertNotIn('那这些客户', json.dumps([before, after], ensure_ascii=False))
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            db.close()
            for name in ('workspace.sqlite', 'workspace.sqlite-wal'):   # nothing of the deleted text lingers in the file's free pages
                if (out / name).exists():
                    self.assertNotIn(QUESTION.encode(), (out / name).read_bytes(), name)
            self.assertEqual(ann.post('/api/workspace/ask/threads/delete', {'id': thread})[0], 404)
            # an admin deletes another person's thread
            other = self.start(ann)[1]['thread']['id']
            self.assertEqual(admin.post('/api/workspace/ask/threads/delete', {'id': other}), (200, {'deleted': other}))

    def test_a_token_lists_and_reads_only_the_threads_it_created(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            tokens = [admin.post('/api/users/tokens', {'user_id': ids['bob'], 'label': label})[1]['token'] for label in ('agent', 'other')]
            read_only = bob.post('/api/auth/tokens', {'label': 'reader', 'scope': 'read'})[1]['token']
            bearer = lambda token: {'headers': {'Authorization': f'Bearer {token}'}, 'origin': None}
            script = Client(base)
            people = self.start(ann)[1]['thread']['id']
            by_bob = self.start(bob)[1]['thread']['id']
            status, body = self.start(script, **bearer(tokens[0]))
            self.assertEqual(status, 200, body)
            mine = body['thread']['id']
            status, listed = script.get('/api/workspace/ask/threads', **bearer(tokens[0]))
            self.assertEqual((status, [t['id'] for t in listed['threads']]), (200, [mine]))
            self.assertEqual(self.thread(script, mine, **bearer(tokens[0]))[0], 200)
            for other in (people, by_bob):   # another person's thread, and one its own person started at the page
                self.assertEqual(self.thread(script, other, **bearer(tokens[0]))[0], 404)
                self.assertEqual(self.follow(script, other, **bearer(tokens[0]))[0], 404)
            self.assertEqual(script.get('/api/workspace/ask/threads', **bearer(tokens[1]))[1]['threads'], [])   # another token of the same person
            self.assertEqual(self.thread(script, mine, **bearer(tokens[1]))[0], 404)
            self.assertEqual(script.get('/api/workspace/ask/threads', **bearer(read_only))[1]['threads'], [])
            self.assertEqual(script.post('/api/workspace/ask/threads/delete', {'id': mine}, **bearer(read_only))[0], 403)
            # at the page the thread is the workspace's: listed for every member
            self.assertEqual(sorted(t['id'] for t in ann.get('/api/workspace/ask/threads')[1]['threads']), sorted([people, by_bob, mine]))
            # the MCP tools: the same two reads, as the token
            service = mcp_server.LocalService(base, token=tokens[0])
            call = lambda name, arguments: mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}, service)
            listed = json.loads(call('list_threads', {})['result']['content'][0]['text'])
            self.assertEqual([t['id'] for t in listed['threads']], [mine])
            read = json.loads(call('read_thread', {'id': mine})['result']['content'][0]['text'])
            self.assertEqual(read['turns'][0]['answer']['total'], 36)
            self.assertTrue(call('read_thread', {'id': people})['result']['isError'])
            self.assertIn('list_threads', mcp_server.READ_TOOLS)
            self.assertIn('read_thread', mcp_server.READ_TOOLS)

    def test_a_thread_is_asked_in_steps_and_a_thread_that_is_not_there_is_refused_before_the_model(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/ask', {'question': QUESTION, 'thread': 'new', 'writes': 'json'})[0], 400)
            self.assertEqual(ann.post('/api/workspace/ask', {'question': QUESTION, 'thread': 'new', 'conversation': 'c1'})[0], 400)
            self.assertEqual(ann.post('/api/workspace/ask', {'question': QUESTION, 'thread': 'old'})[0], 400)
            self.assertEqual(self.follow(ann, 999)[0], 404)
            self.assertEqual(len(model.requests), 0)
            # an ask without a thread is kept as before: in nobody's thread
            status, body = ann.post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps'})
            self.assertEqual(status, 200, body)
            self.assertNotIn('thread', body)
            self.assertEqual(ann.get('/api/workspace/ask/threads')[1]['threads'], [])


class QuestionTextTests(ThreadCase):
    """Another member reads a question's words only when nothing in the workspace is kept from them at all (object types and columns; row rules hide no names),
    whatever the asker may see, and the turn's own record passes. Its asker and an admin always read them."""

    def seen_by(self, person, thread):
        listed = person.get('/api/workspace/ask/threads')[1]['threads']
        return next(t['question'] for t in listed if t['id'] == thread), self.thread(person, thread)[1]['turns'][0]['question']

    def test_the_review_repro_a_column_kept_from_the_reader_on_a_type_the_plan_never_read(self):
        question = '电机类产品有哪些？它们订单的金额是多少？'
        model = PlanModel(ONLY_MOTOR, FOLLOW)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            status, body = self.start(ann, question)
            self.assertEqual((status, [t['id'] for t in body['types']]), (200, ['product']), body)
            thread = body['thread']['id']
            for words in self.seen_by(vera, thread):
                self.assertIn(words, NOT_VISIBLE)
            self.assertEqual(self.follow(vera, thread)[0], 200)
            self.assertNotIn('earlier', model.requests[-1])
            self.assertNotIn(question, json.dumps(model.requests[-1], ensure_ascii=False))
            for person in (ann, admin):
                self.assertEqual(self.seen_by(person, thread), (question, question))

    def test_a_column_kept_on_a_type_neither_the_words_nor_the_plan_name_still_keeps_the_words(self):
        model = PlanModel(ONLY_MOTOR)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'ticket', 'column': list(self.ticket_columns(admin))[0], 'visible_to': [self.user_id(admin, 'ann')]})[0], 200)
            thread = self.start(ann, '电机类产品有哪些？')[1]['thread']['id']
            for words in self.seen_by(vera, thread):
                self.assertIn(words, NOT_VISIBLE)

    def test_a_reader_kept_only_from_rows_reads_the_words(self):
        model = PlanModel(CHAIN, FOLLOW)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            self.rules(admin, {'vera': '宁波'})
            thread = self.start(ann)[1]['thread']['id']
            self.assertEqual(self.seen_by(vera, thread), (QUESTION, QUESTION))
            self.assertEqual(self.follow(vera, thread)[0], 200)
            self.assertEqual([e['asked'] for e in model.requests[-1]['earlier']], [QUESTION])

    def test_a_reader_kept_from_a_type_does_not_read_words_about_something_else_but_reads_their_own(self):
        model = PlanModel(ONLY_MOTOR, ONLY_MOTOR)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            thread = self.start(ann, '电机类产品有哪些？')[1]['thread']['id']
            for words in self.seen_by(vera, thread):
                self.assertIn(words, NOT_VISIBLE)
            hers = self.start(vera, '电机类产品有几种？')[1]['thread']['id']
            self.assertEqual(self.seen_by(vera, hers), ('电机类产品有几种？', '电机类产品有几种？'))
            self.assertEqual(self.seen_by(ann, hers), ('电机类产品有几种？', '电机类产品有几种？'))   # nothing is kept from Ann that is not kept from Vera

    def test_the_second_review_repro_the_asker_losing_the_column_too_does_not_open_the_words(self):
        question = '电机类产品有哪些？它们订单的金额是多少？'
        model = PlanModel(ONLY_MOTOR, FOLLOW)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            admin.post('/api/users', {'username': 'carl', 'display_name': 'Carl', 'role': 'builder', 'password': 'first password 1'})
            carl = self.signed_in(base, 'carl')
            amount = lambda *names: admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, n) for n in names]})
            self.assertEqual(amount('ann', 'bob')[0], 200)
            thread = self.start(bob, question)[1]['thread']['id']
            self.assertEqual(amount('ann')[0], 200)   # Bob loses the column himself: Carl and Bob are now kept from the same things
            for words in self.seen_by(carl, thread):
                self.assertIn(words, NOT_VISIBLE)
            self.assertEqual(self.follow(carl, thread)[0], 200)
            self.assertNotIn('earlier', model.requests[-1])
            self.assertNotIn(question, json.dumps(model.requests[-1], ensure_ascii=False))
            for person in (bob, admin):   # his own words; an admin reads all
                self.assertEqual(self.seen_by(person, thread), (question, question))

    def test_a_reader_kept_from_any_column_reads_no_other_members_words_whatever_the_asker_may_see(self):
        model = PlanModel(ONLY_MOTOR)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            column = self.ticket_columns(admin)[0]
            ticket = lambda *names: admin.post('/api/workspace/column-access', {'type': 'ticket', 'column': column, 'visible_to': [self.user_id(admin, n) for n in names]})
            self.assertEqual(ticket('ann', 'bob')[0], 200)
            by_ann = self.start(ann, '电机类产品有哪些？')[1]['thread']['id']
            by_admin = self.start(admin, '电机类产品有几种？')[1]['thread']['id']
            for kept_from_ann in (False, True):   # the asker may see more than the reader, or then the same
                if kept_from_ann:
                    self.assertEqual(ticket('bob')[0], 200)
                for thread in (by_ann, by_admin):
                    for words in self.seen_by(vera, thread):
                        self.assertIn(words, NOT_VISIBLE, (kept_from_ann, thread))
            self.assertEqual(self.seen_by(ann, by_ann), ('电机类产品有哪些？', '电机类产品有哪些？'))
