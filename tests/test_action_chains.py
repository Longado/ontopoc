"""V2: an action that holds ordered steps (a chain), run as one write on one approval.

A chain is an action of kind 'chain' on one object type (the root). Its steps, in order: set properties of the root object; edit every object, or create one,
reached from it through a confirmed relation. The notice and the write-back the action has (notices, writeback) come after the steps, from the same approval.
Here:
- all or nothing: a step that fails at the approval (step 3 here) leaves the steps before it unwritten, and the request goes to needs another look;
- the objects a step reaches through the relation are the rows a plain SQL count over the joined column finds;
- the log has one line per step, with the objects' values before and after;
- one approval runs the whole chain; a token can neither submit nor approve one;
- the definition is put forward by one person and confirmed by another who did not change it, and editing its steps sends it back to waiting (D19);
- a row the submitter may not read is not there for their request (it plans as if the row did not exist); an approval that would reach a row the request did
  not show, or one the approver may not read, stops the whole chain, with a reason that says nothing about the hidden rows;
- two chains on one object: the whole chain holds one write lock (BEGIN IMMEDIATE), so the second finds the data moved and writes nothing;
- a column holding what a model wrote keeps its mark through a step's write, and a property a step copies from one is marked too (D36)."""
import json
import threading
import unittest
from unittest import mock
from urllib.parse import quote

from ontology_poc_generator import object_actions
from ontology_poc_generator.accounts import get_user
from ontology_poc_generator.workspace_store import _quote, current_dataset, dataset_records, model_written_columns, open_workspace
from tests.test_agent_action_requests import bearer
from tests.test_access import Client
from tests.test_derived_properties import COMMITS, ORDER, RELATIONS, TICKET, TICKETS, DerivedTestCase
from tests.test_object_relations import table_csv
from tests.test_object_types import COMMIT

TICKET_FULL = {**TICKET, 'properties': [{'column': '订单号'}, {'column': '问题类型'}, {'column': '处理状态'}, {'column': '负责工程师'}]}
CHAIN_RELATIONS = [r for r in RELATIONS if r['english_name'] in ('commit_order', 'ticket_order')]
ORDER_ID = 'DD20260047'   # two tickets (SH0002 closed, engineer 丁; SH0025 open, engineer 丙), commitments 1 to 3, 36 delivery days
QUIET_ORDER = 'DD20260155'   # two tickets, both closed, both engineer 丁; no commitment
CHAIN = {'name': '售后结案', 'type': 'order', 'kind': 'chain', 'description': '重新约定交付天数，关掉这张订单的工单，补一条交付承诺',
         'steps': [{'op': 'set', 'properties': ['交付天数']},
                   {'op': 'edit', 'relation': 'ticket_order', 'properties': ['处理状态']},
                   {'op': 'create', 'relation': 'commit_order', 'properties': ['承诺版本', '承诺数量']}]}
PARAMS = {'1:交付天数': '40', '2:处理状态': '已关闭', '3:承诺版本': '4', '3:承诺数量': '6'}
URL = '/api/workspace/actions/' + quote(CHAIN['name'])


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(ChainTests(name) for name in vars(ChainTests) if name.startswith('test_'))


class ChainTests(DerivedTestCase):
    def ready(self, base, chain=CHAIN):
        """Orders, commitments and tickets with the two relations to orders, all put forward by Ann and confirmed by Bob; the chain put forward by Ann and
        confirmed by Bob."""
        team = self.team(base)
        self.foundation(team, types=(ORDER, COMMIT, TICKET_FULL), relations=CHAIN_RELATIONS)
        status, body = team['ann'].post('/api/workspace/actions', chain)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/actions/' + quote(chain['name']))[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': chain['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)
        return team

    def run_chain(self, client, order=ORDER_ID, **params):
        return client.post('/api/workspace/actions/submit', {'action': CHAIN['name'], 'key': {'订单号': order}, 'params': {**PARAMS, **params}, 'reason': '客户确认结案'})

    def state(self, out):
        """{dataset: (version, rows)} for the three datasets the chain writes."""
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            found = {}
            for name in ('订单', '售后工单', '订单承诺'):
                dataset = current_dataset(conn, name)
                found[name] = (dataset['version'], dataset_records(conn, dataset))
            return found
        finally:
            conn.close()

    def step_lines(self, out, record):
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            lines = [json.loads(a) for (a,) in conn.execute("SELECT after_json FROM log WHERE element_id = ? AND change = 'action_step' ORDER BY rowid",
                                                            (object_actions.action_id(CHAIN['name']),))]
            return [line for line in lines if line['record'] == record]
        finally:
            conn.close()

    def user(self, out, username):
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            return get_user(conn, conn.execute('SELECT id FROM user WHERE username = ?', (username,)).fetchone()[0])
        finally:
            conn.close()

    # --- one approval writes every step, and the log has a line for each ------------------------------------------------------------------------------------

    def test_one_approval_runs_every_step_with_one_log_line_per_step_and_the_related_objects_are_the_sql_count(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            shown = ann.get(URL)[1]
            self.assertEqual(shown['kind'], 'chain')
            self.assertEqual([p['column'] for p in shown['parameters']], list(PARAMS))
            before = self.state(out)
            status, body = self.run_chain(ann)
            self.assertEqual((status, body['state']), (200, 'pending'), body)
            self.assertEqual(self.state(out), before)   # nothing written before the approval
            record = next(r for r in ann.get(URL)[1]['records'] if r['id'] == body['record'])
            self.assertEqual(record['kind'], 'chain')
            self.assertEqual([s['step'] for s in record['steps']], [1, 2, 3])
            # the objects step 2 reaches are the ones a plain SQL count over the joined column finds, on the version the submit read
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                table = conn.execute("SELECT table_name FROM dataset WHERE name = '售后工单' AND version = 1").fetchone()[0]
                counted = conn.execute(f'SELECT COUNT(*) FROM {_quote(table)} WHERE {_quote("订单号")} = ?', (ORDER_ID,)).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(counted, sum(1 for t in TICKETS if t['订单号'] == ORDER_ID))
            self.assertEqual((record['steps'][1]['count'], len(record['steps'][1]['objects'])), (counted, counted))
            self.assertEqual(sorted(o['key']['工单号'] for o in record['steps'][1]['objects']), ['SH0002', 'SH0025'])
            status, decided = bob.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
            self.assertEqual((status, decided['state']), (200, 'approved'), decided)
            after = self.state(out)
            self.assertEqual({name: version for name, (version, _) in after.items()}, {'订单': 2, '售后工单': 2, '订单承诺': 2})
            orders = {r['订单号']: r for r in after['订单'][1]}
            self.assertEqual(orders[ORDER_ID]['交付天数'], '40')
            self.assertEqual({r['工单号']: r['处理状态'] for r in after['售后工单'][1] if r['订单号'] == ORDER_ID}, {'SH0002': '已关闭', 'SH0025': '已关闭'})
            self.assertEqual(sum(1 for r in after['售后工单'][1] if r['处理状态'] != next(t['处理状态'] for t in TICKETS if t['工单号'] == r['工单号'])), 1)   # only SH0025 moved
            made = [r for r in after['订单承诺'][1] if r['订单号'] == ORDER_ID and r['承诺版本'] == '4']
            self.assertEqual([r['承诺数量'] for r in made], ['6'])
            self.assertEqual(len(after['订单承诺'][1]), len(COMMITS) + 1)
            # one line per step, in order, each with the values before and after
            lines = self.step_lines(out, body['record'])
            self.assertEqual([(line['step'], line['op']) for line in lines], [(1, 'set'), (2, 'edit'), (3, 'create')])
            self.assertEqual(lines[0]['objects'], [{'key': {'订单号': ORDER_ID}, 'before': {'交付天数': '36'}, 'after': {'交付天数': '40'}}])
            self.assertEqual(sorted((o['key']['工单号'], o['before']['处理状态'], o['after']['处理状态']) for o in lines[1]['objects']),
                             [('SH0002', '已关闭', '已关闭'), ('SH0025', '处理中', '已关闭')])
            self.assertEqual(lines[2]['objects'], [{'key': {'订单号': ORDER_ID, '承诺版本': '4'}, 'before': {}, 'after': {'承诺版本': '4', '承诺数量': '6'}}])
            log = ann.get(URL)[1]['log']
            self.assertEqual(sum(1 for e in log if e['change'] == 'action_step' and e['record'] == body['record']), 3)
            self.assertEqual(sum(1 for e in log if e['change'] == 'action_approved' and e['record'] == body['record']), 1)   # one approval for the chain

    # --- all or nothing ---------------------------------------------------------------------------------------------------------------------------------------

    def test_a_failure_in_step_3_leaves_steps_1_and_2_unwritten(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            record = self.run_chain(ann)[1]['record']
            # between the submit and the approval someone records the commitment step 3 would create: its key is taken
            taken = [*COMMITS, {'订单号': ORDER_ID, '承诺版本': '4', '承诺数量': '1', '承诺交付日期': '2026-07-01'}]
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('订单承诺.csv', taken, target='订单承诺', mode='overwrite')]})[0], 200)
            before = self.state(out)
            status, body = bob.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})
            self.assertEqual((status, body['state']), (200, 'needs_look'), body)
            self.assertIn('第 3 步', body['why'])
            self.assertEqual(self.state(out), before)   # steps 1 and 2 ran inside the write and were rolled back with it
            self.assertEqual(self.state(out)['订单'][0], 1)
            self.assertEqual(self.state(out)['售后工单'][0], 1)
            self.assertEqual(self.step_lines(out, record), [])

    def test_an_error_while_step_3_writes_rolls_back_the_whole_chain(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            record = self.run_chain(ann)[1]['record']
            before = self.state(out)
            real, calls = object_actions.apply_upload, []

            def third_fails(conn, plan, who, origin='upload'):
                calls.append(plan['name'])
                if len(calls) == 3:
                    raise ValueError('disk full')
                return real(conn, plan, who, origin=origin)
            with mock.patch.object(object_actions, 'apply_upload', third_fails):
                status, body = bob.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})
            self.assertEqual(calls, ['订单', '售后工单', '订单承诺'])
            self.assertEqual(status, 409, body)
            self.assertEqual(self.state(out), before)
            self.assertEqual(self.step_lines(out, record), [])
            shown = next(r for r in ann.get(URL)[1]['records'] if r['id'] == record)
            self.assertEqual(shown['state'], 'needs_look')
            self.assertIn('第 3 步', shown['why'])

    # --- who may run it -------------------------------------------------------------------------------------------------------------------------------------

    def test_a_token_cannot_submit_or_approve_a_chain(self):
        with self.service() as (base, out):
            team = self.ready(base)
            tokens = {name: team[name].post('/api/auth/tokens', {'label': f'{name} agent', 'scope': 'all'})[1]['token'] for name in ('ann', 'bob')}
            agent = Client(base)
            payload = {'action': CHAIN['name'], 'key': {'订单号': ORDER_ID}, 'params': PARAMS, 'reason': 'agent'}
            for path in ('/api/workspace/actions/submit', '/api/workspace/agent-requests'):
                status, body = agent.post(path, payload, **bearer(tokens['ann']))
                self.assertEqual((status, body.get('code')), (403, 'chain'), body)
            self.assertEqual([r for r in team['ann'].get(URL)[1]['records']], [])
            record = self.run_chain(team['ann'])[1]['record']
            self.assertEqual(agent.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **bearer(tokens['bob']))[0], 403)
            self.assertEqual(self.state(out)['订单'][0], 1)

    def test_a_row_the_runner_may_not_read_is_not_there_for_their_request_and_its_approval_writes_no_row_the_request_did_not_show(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            rule = {'type': 'ticket', 'rules': [{'column': '负责工程师', 'value': '售后工程师-丁', 'user_ids': [ids['ann']]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            status, body = self.run_chain(ann)   # SH0025 (engineer 丙) is kept from Ann: to her it is not there, so her request plans over the ticket she reads
            self.assertEqual(status, 200, body)
            said = json.dumps(next(r for r in ann.get(URL)[1]['records'] if r['id'] == body['record']), ensure_ascii=False)
            for hidden in ('SH0025', '售后工程师-丙', '处理中', '2 个'):
                self.assertNotIn(hidden, said)
            # the approval, by someone who reads every ticket, does not write a row the request did not show: the approver is told, and the request waits
            # for their rejection, which Ann reads as any other (O5); the words name no row, value or count
            status, decided = admin.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
            self.assertEqual((status, decided), (409, {'error': '第 2 步碰到提交人看不到的行，提交时没有列出它们：没有写入，这条提交仍在等待。请驳回它，提交人读到的只有你写的说明'}))
            self.assertEqual(next(r for r in ann.get(URL)[1]['records'] if r['id'] == body['record'])['state'], 'pending')
            self.assertEqual(self.state(out)['订单'][0], 1)
            status, body = self.run_chain(ann, order=QUIET_ORDER, **{'3:承诺版本': '1'})   # every ticket of this order is one she may read
            self.assertEqual(status, 200, body)
            # at the approval the approver is the runner: Bob kept from those tickets cannot run it, and nothing is written; another builder can
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'ticket', 'rules': [{'column': '负责工程师', 'value': '售后工程师-甲', 'user_ids': [ids['bob']]}]})[0], 200)
            refused = bob.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
            self.assertEqual(refused[0], 403, refused)
            self.assertNotIn('SH0008', refused[1]['error'])
            self.assertEqual(self.state(out)['订单'][0], 1)
            status, decided = admin.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
            self.assertEqual((status, decided['state']), (200, 'approved'), decided)

    def test_two_chains_on_one_object_approved_at_once_write_one_and_the_other_finds_the_data_moved(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann = team['ann']
            first = self.run_chain(ann)[1]['record']
            second = self.run_chain(ann, **{'1:交付天数': '41', '3:承诺版本': '5'})[1]['record']
            bob = self.user(out, 'bob')
            results, errors = {}, []
            start = threading.Barrier(2)

            def approve(record):
                conn = open_workspace(out / 'workspace.sqlite')
                try:
                    start.wait()
                    results[record] = object_actions.decide(conn, {'id': record, 'decision': 'approve'}, 'Bob', bob)['state']
                except Exception as exc:   # noqa: BLE001 - the test reports it
                    errors.append(exc)
                finally:
                    conn.close()
            threads = [threading.Thread(target=approve, args=(r,)) for r in (first, second)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            self.assertEqual(sorted(results.values()), ['approved', 'needs_look'])
            after = self.state(out)
            self.assertEqual({name: version for name, (version, _) in after.items()}, {'订单': 2, '售后工单': 2, '订单承诺': 2})
            winner = next(r for r, s in results.items() if s == 'approved')
            days, version = ('40', '4') if winner == first else ('41', '5')
            self.assertEqual(next(r for r in after['订单'][1] if r['订单号'] == ORDER_ID)['交付天数'], days)
            self.assertEqual([r['承诺版本'] for r in after['订单承诺'][1] if r['订单号'] == ORDER_ID and r['承诺版本'] in ('4', '5')], [version])
            self.assertEqual(len(self.step_lines(out, winner)), 3)
            self.assertEqual(self.step_lines(out, first if winner == second else second), [])

    # --- the definition -------------------------------------------------------------------------------------------------------------------------------------

    def test_a_chain_is_confirmed_by_someone_who_did_not_change_it_and_editing_its_steps_sends_it_back(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.foundation(team, types=(ORDER, COMMIT, TICKET_FULL), relations=CHAIN_RELATIONS)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/actions', CHAIN)[0], 200)
            shown = ann.get(URL)[1]
            self.assertEqual(ann.post('/api/workspace/actions/confirm', {'id': CHAIN['name'], 'version': shown['version']})[0], 403)   # her own proposal
            self.assertEqual(self.run_chain(ann)[0], 409)   # not confirmed: nothing to run
            self.assertEqual(bob.post('/api/workspace/actions/confirm', {'id': CHAIN['name'], 'version': shown['version']})[0], 200)
            shown = bob.get(URL)[1]
            edited = {**CHAIN, 'id': CHAIN['name'], 'version': shown['version'], 'steps': CHAIN['steps'][:2]}
            status, body = bob.post('/api/workspace/actions/update', edited)
            self.assertEqual((status, body['state']), (200, 'checked'), body)
            self.assertTrue(body['reset'])
            shown = bob.get(URL)[1]
            self.assertEqual(bob.post('/api/workspace/actions/confirm', {'id': CHAIN['name'], 'version': shown['version']})[0], 403)   # he changed it
            self.assertEqual(ann.post('/api/workspace/actions/confirm', {'id': CHAIN['name'], 'version': shown['version']})[0], 200)

    def test_a_chain_definition_is_refused_when_a_step_cannot_be_run_as_written(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.foundation(team, types=(ORDER, COMMIT, TICKET_FULL), relations=CHAIN_RELATIONS)
            ann = team['ann']
            for steps, said in (([], '步'),
                                ([{'op': 'move', 'properties': ['交付天数']}], 'op'),
                                ([{'op': 'edit', 'relation': 'order_customer', 'properties': ['客户名称']}], 'order_customer'),
                                ([{'op': 'edit', 'relation': 'ticket_order', 'properties': ['订单号']}], '订单号'),
                                ([{'op': 'set', 'properties': ['订单号']}], '订单号'),
                                ([{'op': 'edit', 'relation': 'ticket_order', 'properties': ['处理状态']}, {'op': 'edit', 'relation': 'ticket_order', 'properties': ['问题类型']}], '售后工单'),
                                ([{'op': 'create', 'relation': 'commit_order', 'properties': ['承诺数量']}], '承诺版本')):
                status, body = ann.post('/api/workspace/actions', {**CHAIN, 'steps': steps})
                self.assertEqual(status, 400, (steps, body))
                self.assertIn(said, body['error'], steps)

    def test_a_chain_waits_for_its_relations_to_be_confirmed(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.foundation(team, types=(ORDER, COMMIT, TICKET_FULL), relations=[])
            ann, bob = team['ann'], team['bob']
            for r in CHAIN_RELATIONS:
                self.assertEqual(ann.post('/api/workspace/relations', r)[0], 200)
            self.assertEqual(ann.post('/api/workspace/actions', CHAIN)[0], 200)
            shown = bob.get(URL)[1]
            self.assertEqual(sorted(w['id'] for w in shown['waiting_on']), ['relation:commit_order', 'relation:ticket_order'])
            self.assertEqual(bob.post('/api/workspace/actions/confirm', {'id': CHAIN['name'], 'version': shown['version']})[0], 409)

    # --- what is told outside the record: notices and the write-back -----------------------------------------------------------------------------------------

    def test_a_notice_of_a_chain_goes_only_to_people_who_may_read_every_object_its_steps_reach(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            status, body = ann.post('/api/workspace/actions/notify', {'action': CHAIN['name'], 'recipients': [{'kind': 'people', 'user_ids': [ids['vera'], ids['ann']]}]})
            self.assertEqual(status, 200, body)
            everything = {'user_ids': [ids['ann'], ids['bob']]}   # a type with row rules limits everyone they do not name: Ann and Bob read every row
            for rule in ({'type': 'ticket', 'rules': [{'column': '负责工程师', 'value': '售后工程师-丁', 'user_ids': [ids['vera']]}, everything]},   # SH0025 kept from Vera
                         {'type': 'commit', 'rules': [{'column': '承诺版本', 'value': '1', 'user_ids': [ids['vera']]}, everything]}):   # and commitment 4
                self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            submitted = self.run_chain(ann)
            self.assertEqual(submitted[0], 200, submitted)
            ann_record = submitted[1]["record"]
            self.assertEqual(bob.post('/api/workspace/actions/decide', {'id': ann_record, 'decision': 'approve'})[1]['state'], 'approved')
            told = ann.get('/api/workspace/notices')[1]['notices']
            self.assertEqual([n['record'] for n in told], [ann_record])
            self.assertIn('新建 订单承诺', told[0]['text'])
            status, body = vera.get('/api/workspace/notices')
            self.assertEqual(status, 200, body)
            self.assertEqual(body['notices'], [])   # no notice at all: one limited to what she reads would still say a chain ran on rows she cannot see
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM notice WHERE user_id = ?', (ids['vera'],)).fetchone()[0], 0)   # nothing kept for her, nothing to e-mail
                self.assertEqual([r for (r,) in conn.execute("SELECT reason FROM notify_delivery WHERE user_id = ?", (ids['vera'],))], ['no_access'])
            finally:
                conn.close()
            # a row rule added after the notice takes it from the list, as for any action
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'ticket', 'rules': [{'column': '负责工程师', 'value': '售后工程师-丁', 'user_ids': [ids['vera'], ids['ann']]},
                                                                                                 {'user_ids': [ids['bob']]}]})[0], 200)
            self.assertEqual(ann.get('/api/workspace/notices')[1]['notices'], [])

    def test_a_chain_write_back_carries_the_root_object_as_written_and_nothing_of_its_steps(self):
        from tests.test_writeback import ENV, Receiver, config
        with Receiver() as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            shown = ann.get(URL)[1]
            status, body = ann.post('/api/workspace/writeback', {'action': CHAIN['name'], 'version': shown['version'], 'writeback': config(hook.url)})
            self.assertEqual(status, 200, body)
            shown = bob.get(URL)[1]
            self.assertEqual(bob.post('/api/workspace/actions/confirm', {'id': CHAIN['name'], 'version': shown['version']})[0], 200)
            record = self.run_chain(ann)[1]['record']
            self.assertEqual(bob.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})[1]['state'], 'approved')
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                (sent,), = conn.execute('SELECT body FROM writeback_send WHERE record_id = ?', (record,)).fetchall()
            finally:
                conn.close()
            sent = json.loads(sent)
            self.assertEqual((sent['order'], sent['days'], sent['record']), (ORDER_ID, '40', str(record)))
            for step_value in ('SH0002', 'SH0025', '已关闭', '订单承诺'):
                self.assertNotIn(step_value, json.dumps(sent, ensure_ascii=False))

    # --- ordered steps read what the steps before them wrote -------------------------------------------------------------------------------------------------

    def test_a_later_step_copies_the_value_an_earlier_step_set(self):
        copy = {'name': '按新天数承诺', 'type': 'order', 'kind': 'chain', 'description': '改交付天数，再按新天数补一条承诺',
                'steps': [{'op': 'set', 'properties': ['交付天数']}, {'op': 'create', 'relation': 'commit_order', 'properties': ['承诺版本'], 'copy': {'承诺数量': '交付天数'}}]}
        with self.service() as (base, out):
            team = self.ready(base, chain=copy)
            ann, bob = team['ann'], team['bob']
            status, body = ann.post('/api/workspace/actions/submit', {'action': copy['name'], 'key': {'订单号': ORDER_ID}, 'params': {'1:交付天数': '40', '2:承诺版本': '4'}, 'reason': '新约定'})
            self.assertEqual(status, 200, body)
            record = next(r for r in ann.get('/api/workspace/actions/' + quote(copy['name']))[1]['records'] if r['id'] == body['record'])
            self.assertEqual(record['steps'][1]['objects'][0]['after'], {'承诺版本': '4', '承诺数量': '40'})
            self.assertEqual(bob.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})[1]['state'], 'approved')
            made = [r for r in self.state(out)['订单承诺'][1] if r['订单号'] == ORDER_ID and r['承诺版本'] == '4']
            self.assertEqual([r['承诺数量'] for r in made], ['40'])   # the value step 1 wrote, not the 36 it replaced

    # --- marks of model-written text (D36) ------------------------------------------------------------------------------------------------------------------

    def test_a_model_written_column_keeps_its_mark_and_a_step_copying_from_one_is_marked(self):
        copy = {'name': '抄产品', 'type': 'order', 'kind': 'chain', 'description': '工单的问题类型写成订单的产品',
                'steps': [{'op': 'edit', 'relation': 'ticket_order', 'properties': ['处理状态'], 'copy': {'问题类型': '产品编号'}}]}
        with self.service() as (base, out):
            team = self.ready(base, chain=copy)
            ann, bob = team['ann'], team['bob']
            conn = open_workspace(out / 'workspace.sqlite')
            try:   # as a pipeline's model step would have marked them
                for name, column in (('订单', '产品编号'), ('售后工单', '问题描述')):
                    conn.execute("INSERT INTO column_mark(dataset_id, column_name, mark) VALUES (?, ?, 'ai')", (current_dataset(conn, name)['id'], column))
            finally:
                conn.close()
            status, body = ann.post('/api/workspace/actions/submit', {'action': copy['name'], 'key': {'订单号': ORDER_ID}, 'params': {'1:处理状态': '已关闭'}, 'reason': '对齐'})
            self.assertEqual(status, 200, body)
            status, decided = bob.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
            self.assertEqual((status, decided['state']), (200, 'approved'), decided)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                tickets = current_dataset(conn, '售后工单')
                self.assertEqual(tickets['version'], 2)
                self.assertEqual(sorted(model_written_columns(conn, tickets['id'])), ['问题描述', '问题类型'])
                line = json.loads(conn.execute("SELECT after_json FROM log WHERE change = 'action_step'").fetchone()[0])
                self.assertEqual(line['model_written'], ['问题类型'])
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
