"""Stage 4.3: report templates. A template is an outline of sections: each has a heading and either a question (asked through the normal Q&A) or a query
(the board's own query path, no model), and a question section may carry dimensions (group by, a period, filters). A person fills a template in; each
section is answered under that person's own access (row rules, hidden columns, confirmed definitions), and the report lists, per section, the types, the
properties and the query it read. What a model wrote in a section stays marked. Only a person at the page makes, changes or deletes a template, and each
change is a line of the log; a template made private is a draft nobody else reads.

Walked through the real service with the recorded-plan fake model; the data is the invented planted workspace."""
import json
import sqlite3
from datetime import timedelta
from unittest import mock

from ontology_poc_generator import ask_budget
from tests.test_ask_schedules import BASE, URL as SCHEDULES, ScheduleCase
from tests.test_ask_in_steps import CHAIN, QUESTION, PlanModel
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION

URL = '/api/workspace/report-templates'
CUSTOMERS = 'SELECT count(c) FROM (c:客户)'
ORDERS = 'SELECT count(o) FROM (o:订单)'
AMOUNT_TEXT = 'SELECT sum(o.金额) FROM (o:订单)'


def template(**more):
    return {'name': 'Desk report', 'scope': 'everyone',
            'sections': [{'heading': 'Customers', 'query': CUSTOMERS}, {'heading': 'Orders', 'query': ORDERS}], **more}


class ReportCase(ScheduleCase):
    def team(self, base):
        """The planted team with Walt (a viewer); row rules on customer: Vera 宁波, Walt 苏州, the builders every row."""
        team = self.planted_team(base)
        admin = team['admin']
        admin.post('/api/users', {'username': 'walt', 'display_name': 'Walt', 'role': 'viewer', 'password': 'first password 1'})
        walt = self.signed_in_as(base, 'walt')
        users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        rules = [{'column': '城市', 'value': '宁波', 'user_ids': [users['vera']]}, {'column': '城市', 'value': '苏州', 'user_ids': [users['walt']]},
                 {'column': '', 'value': '', 'user_ids': [users['ann'], users['bob']]}]
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)
        return {**team, 'walt': walt}, users

    def make(self, client, **more):
        status, body = client.post(URL, template(**more))
        self.assertEqual(status, 200, body)
        return body

    def run_report(self, client, made, expect=200, **more):
        status, body = client.post(f'{URL}/run', {'id': made['id'], **more})
        self.assertEqual(status, expect, body)
        return body


class FillTests(ReportCase):
    def test_each_section_is_answered_under_the_readers_own_rows_and_lists_what_it_read(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann, vera, walt = team['ann'], team['vera'], team['walt']
            made = self.make(ann)
            mine, hers, his = (self.run_report(c, made) for c in (ann, vera, walt))
            totals = [[f['value'] for s in r['sections'] for f in s['facts'] if f['kind'] == 'total'] for r in (mine, hers, his)]
            self.assertEqual(len({t[0] for t in totals}), 3, totals)   # three people, three customer counts: nobody gets the whole-data one
            self.assertEqual(totals[0][1], totals[1][1])   # orders carry no row rule
            first = hers['sections'][0]
            self.assertEqual((first['id'], first['heading'], first['kind'], first['status']), ('s1', 'Customers', 'query', 'answered'))
            self.assertEqual(first['sources']['types'], ['客户'])
            self.assertEqual(first['sources']['query_text'], 'SELECT count(c) AS 数量\nFROM (c:客户)')   # as code writes it
            self.assertEqual(hers['template'], {'id': made['id'], 'name': 'Desk report', 'version': made['version']})

    def test_a_column_kept_from_the_reader_closes_the_section_and_names_nothing(self):
        with self.service(gateway=PlanModel(AMOUNT)) as (base, out):
            team, users = self.team(base)
            ann, vera = team['ann'], team['vera']
            made = self.make(ann, sections=[{'heading': 'Money', 'query': AMOUNT_TEXT}, {'heading': 'Customers', 'query': CUSTOMERS}])
            self.assertEqual(team['admin'].post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            mine, hers = self.run_report(ann, made), self.run_report(vera, made)
            self.assertEqual([s['status'] for s in mine['sections']], ['answered', 'answered'])
            self.assertIn('金额', mine['sections'][0]['sources']['properties'])
            self.assertEqual([s['status'] for s in hers['sections']], ['closed', 'answered'])
            self.assertEqual(hers['sections'][0]['sources'], {'types': [], 'properties': [], 'query_text': None})
            self.assertNotIn('金额', json.dumps([hers, vera.get(f'{URL}/{made["id"]}')[1]], ensure_ascii=False))   # not in her report, nor in what she may read of the template

    def test_a_question_section_is_asked_through_the_qa_under_the_readers_rows_and_its_prose_stays_marked(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann, vera = team['ann'], team['vera']
            made = self.make(ann, sections=[{'heading': 'Tickets', 'question': QUESTION, 'dimensions': {'group_by': None, 'period': None, 'filters': []}}, {'heading': 'Customers', 'query': CUSTOMERS}])
            mine, hers = self.run_report(ann, made), self.run_report(vera, made)
            self.assertEqual(len(model.requests), 2)   # one ask per question section and run
            self.assertEqual((mine['sections'][0]['kind'], mine['sections'][0]['status']), ('question', 'answered'))
            total = lambda r: next(f['value'] for f in r['sections'][0]['facts'] if f['kind'] == 'total')
            self.assertEqual((total(mine), total(hers)), (36, 11))   # the hand-counted whole and Vera's 宁波 rows
            prose = mine['sections'][0]['prose']
            self.assertEqual((prose['text'], prose['from_model']), (CHAIN['reasoning'], True))   # the model's words, marked
            self.assertTrue(mine['sections'][0]['sources']['query_model_written'])
            self.assertIn('售后工单', mine['sections'][0]['sources']['types'])
            self.assertNotIn('prose', mine['sections'][1])   # a query section holds no model text
            history = ann.get('/api/workspace/ask')[1]['history']
            self.assertEqual(history, [])   # a section's question is not kept as the person's own

    def test_dimensions_go_into_the_question_the_model_is_asked(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            dims = {'group_by': '城市', 'period': {'field': '下单日期', 'from': '2026-01-01', 'to': '2026-03-31'}, 'filters': [{'field': '客户等级', 'value': 'A'}]}
            made = self.make(team['ann'], sections=[{'heading': 'By city', 'question': QUESTION, 'dimensions': dims}])
            self.run_report(team['ann'], made)
            asked = model.requests[0]['question'] if 'question' in model.requests[0] else json.dumps(model.requests[0], ensure_ascii=False)
            for word in (QUESTION, '城市', '2026-01-01', '2026-03-31', '客户等级'):
                self.assertIn(word, asked)

    def spend(self, out, who, count):
        import time
        conn = sqlite3.connect(out / 'workspace.sqlite')
        conn.execute('CREATE TABLE IF NOT EXISTS ask_budget (who TEXT NOT NULL, at REAL NOT NULL)')
        conn.executemany('INSERT INTO ask_budget VALUES (?, ?)', [(who, time.time()) for _ in range(count)])
        conn.commit()
        conn.close()

    def used(self, out, who):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute('SELECT COUNT(*) FROM ask_budget WHERE who = ?', (who,)).fetchone()[0]
        finally:
            conn.close()

    def test_a_run_past_the_hourly_allowance_is_a_429_with_when_to_come_back_and_asks_nothing(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            made = self.make(ann, sections=[{'heading': 'Tickets', 'question': QUESTION}, {'heading': 'Customers', 'query': CUSTOMERS}])
            who = f'user:{users["ann"]}'
            self.spend(out, who, ask_budget.PERSON_LIMIT)
            status, body = ann.post(f'{URL}/run', {'id': made['id']})
            self.assertEqual(status, 429, body)
            self.assertTrue(int(ann.last_headers['Retry-After']) > 0)
            self.assertEqual(len(model.requests), 0)
            self.assertEqual(self.used(out, who), ask_budget.PERSON_LIMIT)

    def test_a_run_that_does_not_fit_the_allowance_asks_nothing_and_charges_nothing(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            made = self.make(ann, sections=[{'heading': 'A', 'question': QUESTION}, {'heading': 'B', 'question': '订单有多少？'}])
            who = f'user:{users["ann"]}'
            self.spend(out, who, ask_budget.PERSON_LIMIT - 1)   # room for one, the template needs two
            self.assertEqual(ann.post(f'{URL}/run', {'id': made['id']})[0], 429)
            self.assertEqual((len(model.requests), self.used(out, who)), (0, ask_budget.PERSON_LIMIT - 1))   # the one taken was given back
            self.assertEqual(ann.post(f'{URL}/run', {'id': made['id']})[0], 429)


class WhoTests(ReportCase):
    def test_a_private_template_is_a_draft_only_its_owner_and_admins_read(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            made = self.make(ann, scope='private')
            self.assertEqual(vera.get(f'{URL}/{made["id"]}')[0], 404)
            self.assertEqual(vera.get(URL)[1]['templates'], [])
            self.run_report(vera, made, 404)
            self.assertEqual(admin.get(f'{URL}/{made["id"]}')[0], 200)
            status, body = ann.post(f'{URL}/update', {**template(scope='everyone'), 'id': made['id'], 'version': made['version']})
            self.assertEqual(status, 200, body)
            self.assertEqual([t['name'] for t in vera.get(URL)[1]['templates']], ['Desk report'])
            seen = vera.get(f'{URL}/{made["id"]}')[1]
            self.assertEqual([s['heading'] for s in seen['sections']], ['Customers', 'Orders'])
            self.assertNotIn(CUSTOMERS, json.dumps(seen, ensure_ascii=False))   # a reader is given the headings and the report, not the queries

    def test_a_viewer_makes_none_and_a_builder_changes_only_their_own(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.assertEqual(vera.post(URL, template())[0], 403)
            made = self.make(ann)
            self.assertEqual(bob.post(f'{URL}/update', {**template(name='Bob renamed'), 'id': made['id'], 'version': made['version']})[0], 403)
            self.assertEqual(bob.post(f'{URL}/delete', {'id': made['id']})[0], 403)
            self.assertEqual(admin.post(f'{URL}/delete', {'id': made['id']})[0], 200)

    def test_a_token_reads_and_never_makes_changes_deletes_or_fills_one_in(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            made = self.make(ann)
            token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            agent = ann.__class__(base)
            headers = {'headers': {'Authorization': f'Bearer {token}', 'Accept-Language': 'en'}, 'origin': None}
            for route, payload in ((URL, template()), (f'{URL}/update', {**template(), 'id': made['id'], 'version': made['version']}), (f'{URL}/delete', {'id': made['id']}), (f'{URL}/run', {'id': made['id']})):
                self.assertEqual(agent.post(route, payload, **headers)[0], 403, route)
            self.assertEqual(agent.get(URL, **headers)[0], 200)
            self.assertEqual(agent.get(f'{URL}/{made["id"]}', **headers)[0], 200)   # the token reads one too

    def test_every_change_is_a_line_of_the_log_under_the_person_who_made_it(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            made = self.make(ann)
            status, changed = ann.post(f'{URL}/update', {**template(name='Renamed'), 'id': made['id'], 'version': made['version']})
            self.assertEqual(status, 200, changed)
            self.assertEqual(ann.post(f'{URL}/delete', {'id': made['id']})[0], 200)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            lines = conn.execute('SELECT change, who, user_id FROM log WHERE element_id = ? ORDER BY rowid', (f'report_template:{made["id"]}',)).fetchall()
            conn.close()
            self.assertEqual(lines, [('report_template_created', 'Ann', users['ann']), ('report_template_changed', 'Ann', users['ann']), ('report_template_deleted', 'Ann', users['ann'])])

    def test_a_change_on_an_out_of_date_version_is_refused_and_logs_nothing(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            made = self.make(ann)
            self.assertEqual(ann.post(f'{URL}/update', {**template(name='One'), 'id': made['id'], 'version': made['version']})[0], 200)
            self.assertEqual(ann.post(f'{URL}/update', {**template(name='Two'), 'id': made['id'], 'version': made['version']})[0], 409)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE element_id = ? AND change = 'report_template_changed'", (f'report_template:{made["id"]}',)).fetchone()[0], 1)
            conn.close()


class ShapeTests(ReportCase):
    def test_a_section_is_a_question_or_a_query_and_the_outline_is_bounded(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            bad = [
                {'sections': []},
                {'sections': [{'heading': 'None'}]},
                {'sections': [{'heading': 'Both', 'question': QUESTION, 'query': CUSTOMERS}]},
                {'sections': [{'heading': '', 'query': CUSTOMERS}]},
                {'sections': [{'heading': 'x', 'query': CUSTOMERS, 'dimensions': {'group_by': '城市'}}]},   # a query holds its own dimensions
                {'sections': [{'heading': f'S{i}', 'query': CUSTOMERS} for i in range(11)]},
                {'sections': [{'heading': 'Gone', 'query': 'SELECT count(x) FROM (x:没有这个类型)'}]},   # a query the author cannot work out is refused here
                {'sections': [{'heading': 'Dim', 'question': QUESTION, 'dimensions': {'period': {'field': 'd', 'from': '2026-13-01', 'to': '2026-01-01'}}}]},
                {'sections': [{'heading': 'Dim', 'question': QUESTION, 'dimensions': {'filters': [{'field': 'a', 'value': 'b'}] * 5}}]},
                {'name': ''},
            ]
            for payload in bad:
                status, body = ann.post(URL, template(**payload))
                self.assertEqual(status, 400, (payload, body))
            self.assertEqual(ann.get(URL)[1]['templates'], [])

    def test_a_scheduled_question_cannot_target_a_template_yet(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            made = self.make(team['ann'])
            status, body = team['ann'].post(SCHEDULES, {'kind': 'template', 'target': made['id'], 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC', 'channel': 'in_app'})
            self.assertEqual(status, 400, body)


class ReviewTests(ReportCase):
    def test_a_reader_is_not_given_the_authors_question_or_dimensions_and_a_section_naming_what_is_kept_from_them_asks_no_model(self):
        model = PlanModel(AMOUNT)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            made = self.make(ann, sections=[{'heading': 'Money', 'question': AMOUNT_QUESTION, 'dimensions': {'group_by': '金额'}},
                                           {'heading': 'Orders', 'question': '订单有多少？'}, {'heading': 'Tickets', 'question': '售后工单有多少？'}])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            hers = self.run_report(vera, made)
            self.assertEqual([s['status'] for s in hers['sections']], ['closed', 'no_answer', 'closed'])   # the plan sums a column she may not read: no answer
            asked = json.dumps(model.requests, ensure_ascii=False)   # only the section that names nothing kept from her went to the model
            self.assertIn('订单有多少', asked)
            self.assertNotIn('售后工单有多少', asked)
            self.assertNotIn(AMOUNT_QUESTION, asked)
            shown = json.dumps(hers, ensure_ascii=False)
            for word in ('金额', '售后工单', 'group_by', 'dimensions'):
                self.assertNotIn(word, shown)
            self.assertTrue(all('question' not in s for s in hers['sections']))
            mine = self.run_report(ann, made)   # the author sees their own question and still gets every answer
            self.assertEqual(mine['sections'][0]['question'], AMOUNT_QUESTION)

    def test_the_length_check_holds_in_either_language(self):
        from ontology_poc_generator import report_templates as rt
        from ontology_poc_generator.workspace_questions import MAX_QUESTION
        dims = {'group_by': 'g' * 20, 'period': {'field': 'f' * 20, 'from': '2026-01-01', 'to': '2026-03-31'}, 'filters': [{'field': 'a' * 20, 'value': 'b' * 20}] * 3}
        for length in range(MAX_QUESTION, 1, -1):
            zh, en = rt._forms({'question': 'q' * length, 'dimensions': dims})
            if len(zh) <= MAX_QUESTION < len(en):
                break
        else:
            self.fail('no length separates the two languages')
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            for lang in ('zh', 'en'):
                headers = {'headers': {'Accept-Language': lang}}
                status, body = ann.post(URL, template(sections=[{'heading': 'Long', 'question': 'q' * length, 'dimensions': dims}]), **headers)
                self.assertEqual(status, 400, (lang, body))

    def test_an_id_beyond_the_database_range_is_a_404(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            self.make(ann)
            for route, payload in ((f'{URL}/run', {}), (f'{URL}/update', {'version': 1}), (f'{URL}/delete', {})):
                self.assertEqual(ann.post(route, {'id': 10 ** 20, **payload})[0], 404, route)
            self.assertEqual(ann.get(f'{URL}/{10 ** 8}')[0], 404)


class KeptNamesTests(ReportCase):
    def test_a_name_other_than_the_column_key_closes_the_section_too(self):
        """The display name and the other names of a column kept from the reader, and the name of a relation whose type is kept from them."""
        from tests import test_ask_in_steps as steps
        order = {**steps.ORDER, 'properties': [{'column': '订单号'}, {'column': '金额', 'name': '支付额', 'other_names': ['成交额']}, {'column': '状态码', 'enum': True}]}
        model = PlanModel(CHAIN)
        with mock.patch.object(steps, 'ORDER', order), self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            made = self.make(ann, sections=[{'heading': 'A', 'question': '支付额是多少？'}, {'heading': 'B', 'question': '成交额是多少？'},
                                           {'heading': 'C', 'question': '工单属于订单的有多少？'}, {'heading': 'D', 'question': '订单有多少？'}])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            hers = self.run_report(vera, made)
            self.assertEqual([s['status'] for s in hers['sections']][:3], ['closed', 'closed', 'closed'])
            asked = ' '.join(r['asked'] for r in model.requests)   # the model's own plan names a relation; what matters is what it was asked
            for word in ('支付额', '成交额', '工单属于订单'):
                self.assertNotIn(word, asked)
            self.assertNotEqual(self.run_report(ann, made)['sections'][0]['status'], 'closed')   # the author reads the column, so it is not closed for them

    def test_a_definition_with_no_content_is_read_as_empty(self):
        from ontology_poc_generator import report_templates as rt
        from ontology_poc_generator.workspace_store import open_workspace
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as out:
            conn = open_workspace(Path(out) / 'workspace.sqlite')
            conn.execute('BEGIN IMMEDIATE')
            conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES ('objtype:ghost', 'checked', 1, NULL)")
            conn.execute('COMMIT')
            try:
                self.assertEqual(rt._kept_names(conn, {'id': 1, 'role': 'viewer'}), [])
            finally:
                conn.close()


class KeptNamesRoundThreeTests(ReportCase):
    def test_a_relation_view_or_derived_row_with_no_content_is_skipped_and_names_nothing(self):
        from ontology_poc_generator import report_templates as rt
        from ontology_poc_generator.workspace_store import open_workspace
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as out:
            conn = open_workspace(Path(out) / 'workspace.sqlite')
            conn.execute('BEGIN IMMEDIATE')
            for element_id in ('relation:ghost', 'objview:ghost', 'derived:order:ghost', 'measure:ghost'):
                conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES (?, 'checked', 1, NULL)", (element_id,))
            conn.execute('COMMIT')
            try:
                self.assertEqual(rt._kept_names(conn, {'id': 1, 'role': 'viewer'}), [])
            finally:
                conn.close()

    def test_the_reverse_name_of_a_relation_kept_from_the_reader_closes_a_section(self):
        from tests import test_ask_in_steps as steps
        relations = [{**r, 'reverse_name': '被工单指向'} if r['english_name'] == 'ticket_order' else r for r in steps.RELATIONS]
        model = PlanModel(CHAIN)
        with mock.patch.object(steps, 'RELATIONS', relations), self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            made = self.make(ann, sections=[{'heading': 'A', 'question': '被工单指向的订单有多少？'}, {'heading': 'B', 'question': '订单有多少？'}])
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            hers = self.run_report(vera, made)
            self.assertEqual(hers['sections'][0]['status'], 'closed')
            self.assertNotIn('被工单指向', ' '.join(r['asked'] for r in model.requests))

    def test_a_hidden_name_that_a_visible_definition_also_has_does_not_close_a_section(self):
        """Careful, not clever: a name the reader can read somewhere is not held against a section (the model is told only what they may read, so it cannot reach the
        hidden one by that name). Here the order's 金额 is kept from Vera and the product has a visible property called 金额."""
        from tests import test_ask_in_steps as steps
        product = {**steps.PRODUCT, 'properties': [{'column': '产品名称'}, {'column': '品类'}, {'column': '单价', 'name': '金额'}]}
        model = PlanModel(CHAIN)
        with mock.patch.object(steps, 'PRODUCT', product), self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            made = self.make(ann, sections=[{'heading': 'A', 'question': '产品的金额是多少？'}, {'heading': 'B', 'question': '订单的金额是多少？'}])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            hers = self.run_report(vera, made)
            self.assertNotEqual(hers['sections'][0]['status'], 'closed')
            self.assertNotEqual(hers['sections'][1]['status'], 'closed')   # the name is one she may read, so it is not held against the section
            self.assertEqual(hers['sections'][1]['status'], 'answered')   # asked, and answered under her own rows by the recorded plan
            self.assertNotIn('金额', hers['sections'][1]['prose']['text'])
            for request in model.requests:   # what the model was sent holds no column of the order that is kept from her
                order = next(t for t in request['ontology']['object_types'] if t['key'] == 'order')
                self.assertNotIn('金额', [a['path'] for a in order['attributes']])


class StageFourReviewTests(ReportCase):
    def test_a_column_of_a_type_kept_from_the_reader_closes_a_section_that_does_not_name_the_type(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            made = self.make(ann, sections=[{'heading': 'A', 'question': '问题类型有几种？'}, {'heading': 'B', 'question': '订单号有多少？'}])
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            hers = self.run_report(vera, made)
            self.assertEqual(hers['sections'][0]['status'], 'closed')   # 问题类型 is a column of the ticket type, kept from her
            self.assertNotEqual(hers['sections'][1]['status'], 'closed')   # 订单号 is also a column of the order type she reads
            self.assertNotIn('问题类型', ' '.join(r['asked'] for r in model.requests))

    def test_a_plural_names_a_kept_definition_for_the_check_and_retrieval_is_unchanged(self):
        from ontology_poc_generator import convention_sections as cs
        from ontology_poc_generator import report_templates as rt
        section = {'question': 'How many contracts closed this quarter?'}
        self.assertTrue(rt._names_kept(section, ['contract']))
        self.assertTrue(rt._names_kept({'question': 'Which boxes are late?'}, ['box']))
        self.assertTrue(rt._names_kept({'question': 'grouped', 'dimensions': {'group_by': 'contracts'}}, ['contract']))
        self.assertFalse(rt._names_kept({'question': 'a contractor was paid'}, ['contract']))
        self.assertFalse(cs._mentions('how many contracts closed', 'contract'))   # retrieval keeps its exact word match

    def test_a_body_that_is_not_an_object_is_a_400_on_every_template_route(self):
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        import json as _json
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team, users = self.team(base)
            ann = team['ann']
            for route in ('', '/update', '/delete', '/run'):
                request = Request(base + URL + route, data=_json.dumps([]).encode(), method='POST',
                                  headers={'Content-Type': 'application/json', 'Origin': base, 'Cookie': f'{ann.cookie_name}={ann.cookie}'})
                try:
                    with urlopen(request, timeout=30) as response:
                        status = response.status
                except HTTPError as exc:
                    status = exc.code
                self.assertEqual(status, 400, route)


class NameFormsTests(ReportCase):
    def test_a_plural_in_ies_and_a_hyphen_or_a_run_of_spaces_name_a_kept_definition_and_retrieval_stays_exact(self):
        from ontology_poc_generator import convention_sections as cs
        from ontology_poc_generator import report_templates as rt
        for text, name in (('Average salaries by team', 'salary'), ('which companies grew', 'company'), ('the unit-price of parts', 'unit_price'), ('the unit  price of parts', 'unit_price'),
                           ('the unit_price column', 'unit price'), ('Unit-Prices', 'unit_price')):
            self.assertTrue(rt._names_kept({'question': text}, [name]), (text, name))
        self.assertFalse(rt._names_kept({'question': 'a salaried person'}, ['salary']))
        self.assertTrue(rt._names_kept({'question': 'the toys'}, ['toy']))   # a vowel before y: -s only
        self.assertFalse(rt._names_kept({'question': 'the toies'}, ['toy']))
        self.assertFalse(cs._mentions('average salaries', 'salary'))
        self.assertFalse(cs._mentions('the unit-price', 'unit_price'))


class RoundFourTests(ReportCase):
    def test_a_draft_definition_with_a_hidden_columns_name_does_not_lift_it_out_of_the_kept_set(self):
        """A draft (not confirmed) derived property called 金额 is not something the question path can use, so it does not make the kept column 金额 askable."""
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            made = self.make(ann, sections=[{'heading': 'A', 'question': '订单的金额是多少？'}])   # Ann's template, run by Bob: not his words
            draft = {'type': 'customer', 'english_name': 'amt', 'name': '金额', 'kind': 'statistic', 'path': ['order_customer'], 'measure': {'column': None}, 'fn': 'count'}
            status, body = ann.post('/api/workspace/types/derived', draft)
            self.assertEqual(status, 200, body)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['ann']]})[0], 200)
            seen = bob.get('/api/workspace/types/customer/derived')[1]['derived']
            self.assertTrue(any(d['name'] == '金额' for d in seen), seen)   # Bob, a builder, does see the draft
            self.assertEqual(self.run_report(bob, made)['sections'][0]['status'], 'closed')
            self.assertEqual(len(model.requests), 0)

    def test_a_name_kept_in_the_plural_is_found_in_the_singular_and_chinese_names_fold_the_same_way(self):
        from ontology_poc_generator import convention_sections as cs
        from ontology_poc_generator import report_templates as rt
        for text, name in (('average salary by team', 'salaries'), ('each company', 'companies'), ('every box', 'boxes'), ('a contract', 'contracts'), ('薪资 等级 是多少', '薪资-等级'),
                           ('薪资-等级是多少', '薪资 等级'), ('薪资_等级', '薪资  等级')):
            self.assertTrue(rt._names_kept({'question': text}, [name]), (text, name))
        self.assertFalse(rt._names_kept({'question': 'a salaried person'}, ['salaries']))
        self.assertFalse(cs._mentions('薪资 等级', '薪资-等级'))   # retrieval keeps the name as it was written


class OracleTests(ReportCase):
    def world(self, hide):
        """Bob (a builder) writes a private template of his own, one section naming a column that may be kept from him and one naming nothing at all, and runs it."""
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users = self.team(base)
            bob, admin = team['bob'], team['admin']
            made = self.make(bob, scope='private', sections=[{'heading': 'A', 'question': '订单的金额是多少？'}, {'heading': 'B', 'question': '订单的zzz是多少？'}])
            if hide:
                self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['ann']]})[0], 200)
            report = self.run_report(bob, made)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            used = conn.execute('SELECT COUNT(*) FROM ask_budget WHERE who = ?', (f'user:{users["bob"]}',)).fetchone()[0]
            conn.close()
            return [s['status'] for s in report['sections']], used, len(model.requests)

    def test_a_template_the_reader_wrote_is_no_oracle_for_what_is_kept_from_them(self):
        hidden, open_ = self.world(True), self.world(False)
        self.assertEqual(hidden[1:], open_[1:])   # the same asks spent and the same model calls, whether or not the column is kept from him
        self.assertEqual(hidden[1:], (2, 2))
        self.assertNotIn('closed', hidden[0])   # the hidden name and the unknown one are asked alike
