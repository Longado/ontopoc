"""Notice templates and delivery (stage 1, items 1.5 and 1.6). A notice may carry a subject and a body that insert the object's properties ({{column}}), the
recipient ({{recipient}}) and the operator ({{operator}}), and a link button to the object; it is rendered for each recipient under that person's own access
(a column kept from them is blank, and not named), escaped in HTML e-mail, and its placeholders are checked when it is saved. A person test-sends it to
themself; failed e-mail is tried 3 times with a wait between, each try in the log; a person who may edit the action sends it again from the log, a token never.
E-mail goes to the fake SMTP sink of tests/test_notify_more.py."""
import email
import email.policy
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import notice_email, notices
from tests.api_v1_case import TokenClient
from tests.test_notify_more import ACTION, ACTION_URL, THE_ORDER, NotifyCase, Sink, SECRET

KEY = {'订单号': THE_ORDER['订单号']}
TEMPLATE = {'subject': 'Order {{订单号}} changed', 'body': 'Hello {{recipient}}. Amount: [{{金额}}]. Days: {{交付天数}}. Approved by {{operator}}.',
            'link': {'label': 'Open the order'}}
NOTIFY = '/api/workspace/actions/notify'


class TemplateCase(NotifyCase):
    def template(self, client, template=TEMPLATE, recipients=None, channel='in_app', conditions=()):
        status, body = client.post(NOTIFY, {'action': ACTION['name'], 'recipients': recipients or [], 'channel': channel, 'conditions': list(conditions), 'template': template})
        return status, body

    def smtp(self, admin, sink):
        status, body = admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': sink.port, 'from_address': 'ontopoc@example.test', 'tls': 'none',
                                                             'username': 'mailer', 'password': SECRET}})
        self.assertEqual(status, 200, body)

    def address(self, admin, ids, **people):
        for name, address in people.items():
            self.assertEqual(admin.post('/api/users/update', {'id': ids[name], 'attrs': {'email': address}})[0], 200)

    def mails(self, sink):
        return [email.message_from_string(m['data'], policy=email.policy.default) for m in sink.messages]

    def mailed(self, team, out, sink, **people):
        """The action ready with a template that e-mails Vera and the admin; both have an address."""
        ann, admin = team['ann'], team['admin']
        self.ready(team)
        ids = self.ids(admin)
        self.address(admin, ids, vera='vera@example.test', root='root@example.test', **people)
        self.smtp(admin, sink)
        self.assertEqual(self.template(ann, recipients=[{'kind': 'people', 'user_ids': [ids['vera']]}], channel='email')[0], 200)
        return ids

    def deliveries(self, out):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute("SELECT id, user_id, channel, outcome, reason, tries, resend_of FROM notify_delivery WHERE channel = 'email' ORDER BY id").fetchall()
        finally:
            conn.close()


class SavingTests(TemplateCase):
    def test_a_template_is_saved_shown_and_kept_when_the_recipients_are_saved_again_and_unknown_placeholders_are_refused(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, vera = team['ann'], team['vera']
            self.ready(team)
            self.assertEqual(self.template(vera)[0], 403)
            status, body = self.template(ann)
            self.assertEqual(status, 200, body)
            self.assertEqual(body['template'], TEMPLATE)
            self.assertEqual(ann.get(ACTION_URL)[1]['notify']['template'], TEMPLATE)
            self.notify(ann, [])   # the older form of the page, which sends no template: the saved one stays
            self.assertEqual(ann.get(ACTION_URL)[1]['notify']['template'], TEMPLATE)
            for bad in ({**TEMPLATE, 'body': 'Hi {{nobody}}'}, {**TEMPLATE, 'subject': '{{金额'}, {**TEMPLATE, 'body': 'x }} y'}, {**TEMPLATE, 'subject': ''},
                        {**TEMPLATE, 'subject': 'S' * 201}, {**TEMPLATE, 'body': 'b' * 4001}, {**TEMPLATE, 'link': {'label': ''}}, {**TEMPLATE, 'link': {'label': 'L' * 41}},
                        {**TEMPLATE, 'body': '{{ }}'}, {**TEMPLATE, 'subject': 'S {{订单号', 'body': '}} x'}, {**TEMPLATE, 'extra': 1}, 'text'):
                status, body = self.template(ann, bad)
                self.assertEqual(status, 400, (bad, body))
            self.assertEqual(ann.get(ACTION_URL)[1]['notify']['template'], TEMPLATE)   # refused: nothing changed
            status, body = self.template(ann, {'subject': 'S', 'body': '', 'link': None})
            self.assertEqual((status, body['template']), (200, {'subject': 'S', 'body': '', 'link': None}))
            self.assertEqual(self.template(ann, None)[1]['template'], None)   # cleared
            logged = [e['text'] for e in ann.get(ACTION_URL)[1]['log'] if e['change'] == 'notify_changed']
            self.assertTrue(logged)
            self.assertFalse([t for t in logged if '金额' in t])   # the log goes to everyone who sees the action: it never names a column

    def test_a_builder_kept_from_a_column_a_template_inserts_neither_sees_nor_replaces_it(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(self.template(ann)[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            shown = bob.get(ACTION_URL)[1]['notify']['template']
            self.assertEqual(shown, {'hidden': True})
            self.assertNotIn('金额', str(bob.get(ACTION_URL)[1]['notify']))
            self.assertEqual(self.template(bob, {'subject': 'x', 'body': 'y'})[0], 403)
            self.assertEqual(ann.get(ACTION_URL)[1]['notify']['template'], TEMPLATE)


    def test_a_person_kept_from_a_column_gets_the_same_refusal_for_it_as_for_any_save_so_no_name_is_tested(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            answers = {name: bob.post(NOTIFY, {'action': ACTION['name'], 'recipients': [], 'template': {'subject': name, 'body': ''}}) for name in ('{{金额}}', '{{bogus}}', 'plain')}
            self.assertEqual({n: a[0] for n, a in answers.items()}, {'{{金额}}': 403, '{{bogus}}': 403, 'plain': 403})
            self.assertEqual(len({str(a[1]) for a in answers.values()}), 1)   # the same words: nothing tells a hidden name from an unknown one


class RenderingTests(TemplateCase):
    def test_each_person_is_told_what_they_may_read_and_a_column_kept_from_them_is_blank_and_not_named(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            people = [{'kind': 'people', 'user_ids': [ids['vera'], ids['root'], ids['bob']]}]
            self.assertEqual(self.template(ann, recipients=people)[0], 200)
            self.change(bob, ann)
            order = THE_ORDER['订单号']
            self.assertEqual(self.notices(vera)[0]['text'], f'Order {order} changed\nHello Vera. Amount: []. Days: 45. Approved by Ann.')
            root = self.notices(admin)[0]['text']
            self.assertEqual(root, f'Order {order} changed\nHello {self.name(admin, ids["root"])}. Amount: [{THE_ORDER["金额"]}]. Days: 45. Approved by Ann.')
            conn = sqlite3.connect(out / 'workspace.sqlite')
            for (text,) in conn.execute('SELECT text FROM notice WHERE user_id = ?', (ids['vera'],)):
                self.assertNotIn('金额', text)
            self.assertEqual(conn.execute("SELECT columns_json FROM notify_delivery WHERE user_id = ? AND channel = 'in_app'", (ids['vera'],)).fetchone()[0], '["订单号", "交付天数"]')

    def name(self, admin, user_id):
        return next(u['display_name'] for u in admin.get('/api/users')[1]['users'] if u['id'] == user_id)

    def test_a_row_rule_and_the_filter_still_decide_who_is_told_and_in_app_notices_keep_working_with_no_template(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            rule = [{'column': '客户编号', 'value': 'KH002', 'user_ids': [ids['vera']]}, {'user_ids': [ids['ann'], ids['bob'], ids['root']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rule})[0], 200)
            people = [{'kind': 'people', 'user_ids': [ids['vera'], ids['root']]}]
            self.assertEqual(self.template(ann, recipients=people, conditions=[{'column': '交付天数', 'op': 'ge', 'value': '100'}])[0], 200)
            self.change(bob, ann)   # the filter does not hold: nobody
            self.assertEqual((self.notices(vera), self.notices(admin)), ([], []))
            self.assertEqual(self.template(ann, recipients=people)[0], 200)
            self.change(bob, ann, days='46')
            self.assertEqual(self.notices(vera), [])   # a row kept from her
            self.assertIn('Days: 46', self.notices(admin)[0]['text'])
            self.assertEqual(self.template(ann, None, recipients=people)[0], 200)   # no template: the plain notice as before
            self.change(bob, ann, days='47')
            self.assertIn('47', self.notices(admin)[0]['text'])
            self.assertNotIn('Hello', self.notices(admin)[0]['text'])

    def test_the_preview_fills_the_text_for_a_chosen_object_under_the_readers_own_access(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            ask = {'action': ACTION['name'], 'key': KEY, 'template': TEMPLATE}
            status, shown = ann.post(NOTIFY + '/preview', ask)
            self.assertEqual(status, 200, shown)
            self.assertEqual(shown['subject'], f'Order {THE_ORDER["订单号"]} changed')
            self.assertIn(f'Amount: [{THE_ORDER["金额"]}]', shown['body'])
            self.assertEqual(shown['link'], {'label': 'Open the order', 'type': 'order', 'q': THE_ORDER['订单号']})
            self.assertEqual(bob.post(NOTIFY + '/preview', ask)[0], 400)   # a draft names only what its writer sees
            self.assertEqual(self.template(ann)[0], 200)
            status, shown = bob.post(NOTIFY + '/preview', {'action': ACTION['name'], 'key': KEY})
            self.assertEqual(status, 200)
            self.assertNotIn('blanked', shown)   # how many columns were kept from this person is itself something kept from them
            self.assertIn('Amount: []', shown['body'])
            self.assertNotIn('金额', str(shown))
            self.assertNotIn('blanked', ann.post(NOTIFY + '/preview', ask)[1])
            self.assertEqual(ann.post(NOTIFY + '/preview', {**ask, 'template': {**TEMPLATE, 'body': '{{nobody}}'}})[0], 400)
            self.assertEqual(ann.post(NOTIFY + '/preview', {**ask, 'key': {'订单号': 'none'}})[0], 404)
            self.assertEqual(team['vera'].post(NOTIFY + '/preview', ask)[0], 403)
            self.assertEqual(ann.post(NOTIFY + '/preview', {'action': ACTION['name'], 'key': KEY})[1]['subject'], shown['subject'])   # the saved template when none is sent

    def test_the_html_mail_is_escaped_and_the_plain_one_is_not(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.address(admin, ids, root='root@example.test')
            self.smtp(admin, sink)
            template = {'subject': 'A & B', 'body': '<script>alert(1)</script>\n"quoted" {{operator}}', 'link': {'label': '<Open>'}}
            self.assertEqual(self.template(ann, template, [{'kind': 'people', 'user_ids': [ids['root']]}], channel='email')[0], 200)
            self.change(bob, ann)
            self.drained(out)
            (mail,) = self.mails(sink)
            self.assertEqual(mail['Subject'], 'A & B')
            plain = mail.get_body(preferencelist=('plain',)).get_content()
            html = mail.get_body(preferencelist=('html',)).get_content()
            self.assertIn('<script>alert(1)</script>', plain)
            self.assertNotIn('<script>', html)
            self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
            self.assertIn('&lt;Open&gt;', html)
            self.assertIn('&quot;quoted&quot;', html)


class DeliveryTests(TemplateCase):
    def test_a_failed_mail_is_tried_three_times_with_a_wait_each_try_is_in_the_log_and_the_third_sends(self):
        with Sink(tempfail=2) as sink, self.service() as (base, out), mock.patch.object(notice_email, 'BACKOFF', (0, 0)):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.mailed(team, out, sink)
            self.change(bob, ann)
            self.drained(out)
            self.assertEqual(sink.rcpt_tries, 3)
            self.assertEqual(len(sink.messages), 1)
            (row,) = self.deliveries(out)
            self.assertEqual((row[3], row[4], row[5]), ('sent', None, 3))
            (shown,) = self.runs(ann)[0]['deliveries']
            self.assertEqual([(a['attempt'], a['outcome'], a['reason'], a['status']) for a in shown['tries']],
                             [(1, 'failed', 'rejected_recipient', 451), (2, 'failed', 'rejected_recipient', 451), (3, 'sent', None, None)])
            self.assertEqual(shown['outcome'], 'sent')
            self.assertNotIn(SECRET, str(self.runs(ann)))

    def test_a_mail_that_fails_every_time_stops_after_three_tries_and_a_refusal_for_good_is_not_tried_again(self):
        with Sink(tempfail=99) as sink, self.service() as (base, out), mock.patch.object(notice_email, 'BACKOFF', (0, 0)):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.mailed(team, out, sink)
            self.change(bob, ann)
            self.drained(out)
            self.assertEqual(sink.rcpt_tries, 3)
            (row,) = self.deliveries(out)
            self.assertEqual((row[3], row[4], row[5]), ('failed', 'rejected_recipient', 3))
            (shown,) = self.runs(ann)[0]['deliveries']
            self.assertEqual((shown['outcome'], len(shown['tries'])), ('failed', 3))
            self.assertEqual(self.runs(ann)[0]['counts']['email_failed'], 1)
        with Sink(refuse_rcpt=True) as sink, self.service() as (base, out), mock.patch.object(notice_email, 'BACKOFF', (0, 0)):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.mailed(team, out, sink)
            self.change(bob, ann)
            self.drained(out)
            self.assertEqual(sink.rcpt_tries, 1)   # 550: for good
            self.assertEqual(self.deliveries(out)[0][3:6], ('failed', 'rejected_recipient', 1))

    def test_the_wait_between_tries_is_kept_a_try_is_not_made_before_it(self):
        with Sink(tempfail=1) as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.mailed(team, out, sink)
            self.change(bob, ann)
            self.assertEqual(notice_email.BACKOFF, (60, 300))
            end = __import__('time').monotonic() + 5
            while sink.rcpt_tries < 1 and __import__('time').monotonic() < end:
                __import__('time').sleep(0.05)
            __import__('time').sleep(0.5)
            self.assertEqual(sink.rcpt_tries, 1)   # one try; the next waits a minute
            (row,) = self.deliveries(out)
            self.assertEqual((row[3], row[5]), ('queued', 1))

    def test_a_test_send_goes_to_the_person_themself_only(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            ids = self.mailed(team, out, sink, ann='ann@example.test')
            ask = {'action': ACTION['name'], 'key': KEY}
            self.assertEqual(vera.post(NOTIFY + '/test', ask)[0], 403)
            self.assertEqual(bob.post(NOTIFY + '/test', ask)[0], 409)   # no address of her own
            status, body = ann.post(NOTIFY + '/test', ask)
            self.assertEqual(status, 200, body)
            self.drained(out)
            (mail,) = self.mails(sink)
            self.assertEqual((mail['To'], sink.messages[0]['to']), ('ann@example.test', ['ann@example.test']))
            self.assertTrue(mail['Subject'].startswith('[Test] '))
            self.assertIn('Hello Ann.', mail.get_body(preferencelist=('plain',)).get_content())
            self.assertEqual(ann.post(NOTIFY + '/test', {**ask, 'key': {'订单号': 'none'}})[0], 404)
            run = self.runs(ann)[0]   # the sender's own test, shown to the sender only
            self.assertEqual((run['test'], run['deliveries'][0]['outcome']), (True, 'sent'))
            self.assertEqual(self.runs(bob), [])
            self.assertEqual(self.template(ann, None)[0], 200)
            self.assertEqual(ann.post(NOTIFY + '/test', ask)[0], 409)   # nothing to try: no template

    def test_a_test_send_with_no_mail_server_is_refused(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, admin = team['ann'], team['admin']
            self.ready(team)
            self.address(admin, self.ids(admin), ann='ann@example.test')
            self.assertEqual(self.template(ann)[0], 200)
            self.assertEqual(ann.post(NOTIFY + '/test', {'action': ACTION['name'], 'key': KEY})[0], 409)

    def test_a_resend_from_the_log_delivers_again_for_a_person_who_may_edit_the_action_and_never_for_a_token_or_a_viewer(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            ids = self.mailed(team, out, sink)
            self.change(bob, ann)
            self.drained(out)
            self.assertEqual(len(sink.messages), 1)
            (shown,) = self.runs(ann)[0]['deliveries']
            self.assertTrue(shown['can_resend'])
            self.assertEqual(vera.post(NOTIFY + '/resend', {'delivery': shown['id']})[0], 403)
            status, made = admin.post('/api/users/tokens', {'user_id': ids['ann'], 'label': 'ann script', 'scope': 'all'})
            self.assertEqual(status, 200, made)
            token = TokenClient(base, made['token'])
            self.assertEqual(token.post(NOTIFY + '/resend', {'delivery': shown['id']})[0], 403)   # only people resend
            self.assertEqual(ann.post(NOTIFY + '/resend', {'delivery': '99999.1'})[0], 404)
            self.assertEqual(sink.messages and len(sink.messages), 1)
            status, body = bob.post(NOTIFY + '/resend', {'delivery': shown['id']})
            self.assertEqual(status, 200, body)
            self.drained(out)
            self.assertEqual([m['to'] for m in sink.messages], [['vera@example.test']] * 2)
            rows = self.deliveries(out)
            self.assertEqual([(r[3], r[6]) for r in rows], [('sent', None), ('sent', rows[0][0])])
            first, second = self.mails(sink)
            self.assertEqual([first['Subject'], first.get_body(preferencelist=('plain',)).get_content(), first.get_body(preferencelist=('html',)).get_content()],
                             [second['Subject'], second.get_body(preferencelist=('plain',)).get_content(), second.get_body(preferencelist=('html',)).get_content()])   # the same text
            again = self.runs(ann)[0]['deliveries']
            self.assertEqual(sorted(d['resend_of'] for d in again if d['resend_of']), [shown['id']])
            self.assertEqual(sorted(d['id'] for d in again), [shown['id'], body['delivery']])   # a place in its run, not a number counting the whole workspace's e-mail
            self.assertEqual(ann.post(NOTIFY + '/resend', {'delivery': body['delivery']})[0], 200)   # a resend may itself be sent again

    def test_a_failed_mail_can_be_resent_and_a_resend_is_refused_once_the_person_may_no_longer_read_what_it_says(self):
        with Sink(tempfail=99) as sink, self.service() as (base, out), mock.patch.object(notice_email, 'BACKOFF', (0, 0)):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            ids = self.mailed(team, out, sink)
            self.assertEqual(self.template(ann, {'subject': 'Changed', 'body': 'Days: {{交付天数}}'}, [{'kind': 'people', 'user_ids': [ids['vera']]}], channel='email')[0], 200)
            self.change(bob, ann)
            self.drained(out)
            (shown,) = self.runs(ann)[0]['deliveries']
            self.assertEqual(shown['outcome'], 'failed')
            self.assertEqual(self.template(ann, {**TEMPLATE, 'body': 'Amount: {{金额}}'}, [{'kind': 'people', 'user_ids': [ids['vera']]}], channel='email')[0], 200)
            self.change(bob, ann, days='46')
            self.drained(out)
            second = self.runs(ann)[0]['deliveries'][0]
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            status, body = ann.post(NOTIFY + '/resend', {'delivery': second['id']})
            self.assertEqual(status, 409, body)   # Vera may not read 金额 now
            self.assertNotIn('金额', str(body))
            self.assertFalse([d for d in self.runs(ann)[0]['deliveries'] if d['id'] == second['id']][0]['can_resend'])
            self.assertEqual(ann.post(NOTIFY + '/resend', {'delivery': shown['id']})[0], 200)   # the first said nothing of it

    def test_an_in_app_delivery_and_a_test_send_are_not_resent(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            ids = self.mailed(team, out, sink, ann='ann@example.test')
            self.assertEqual(self.template(ann, recipients=[{'kind': 'people', 'user_ids': [ids['vera']]}], channel='both')[0], 200)
            self.change(bob, ann)
            self.drained(out)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            run = conn.execute("SELECT MIN(run_id) FROM notify_delivery WHERE channel = 'in_app'").fetchone()[0]
            self.assertEqual(ann.post(NOTIFY + '/resend', {'delivery': f'{run}.9'})[0], 404)   # an in-app notice is no e-mail of the run: nothing to send again
            for bad in (3, None, '1', 'x.y', '0.1', f'{run}.0'):
                self.assertEqual(ann.post(NOTIFY + '/resend', {'delivery': bad})[0], 404, bad)
            status, made = ann.post(NOTIFY + '/test', {'action': ACTION['name'], 'key': KEY})
            self.assertEqual(status, 200, made)
            self.drained(out)
            self.assertEqual(ann.post(NOTIFY + '/resend', {'delivery': made['delivery']})[0], 409)


class RevokedAndOldTests(TemplateCase):
    def test_an_in_app_notice_is_hidden_once_a_column_it_inserted_is_kept_from_the_person(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(self.template(ann, recipients=[{'kind': 'people', 'user_ids': [ids['bob']]}])[0], 200)
            self.change(ann, admin)   # approved by the admin: told to Bob, who may read 金额 now
            self.assertIn(THE_ORDER['金额'], self.notices(bob)[0]['text'])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            self.assertEqual(self.notices(bob), [])   # what it inserted of 金额 is kept from him now
            self.assertEqual(len(self.notices(admin)), 0)

    def test_a_resend_on_a_workspace_made_before_the_columns_works(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.mailed(team, out, sink)
            self.change(bob, ann)
            self.drained(out)
            (shown,) = self.runs(ann)[0]['deliveries']
            conn = sqlite3.connect(out / 'workspace.sqlite')
            for column in ('tries', 'next_at', 'resend_of', 'html', 'columns_json'):
                conn.execute(f'ALTER TABLE notify_delivery DROP COLUMN {column}')
            conn.execute('DROP TABLE notify_attempt')
            conn.commit()
            conn.close()
            status, body = ann.post(NOTIFY + '/resend', {'delivery': shown['id']})
            self.assertEqual(status, 200, body)

    def test_a_resend_is_not_found_for_a_private_test_a_hidden_condition_or_a_row_kept_from_the_person(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            ids = self.mailed(team, out, sink, ann='ann@example.test', bob='bob@example.test')
            status, made = ann.post(NOTIFY + '/test', {'action': ACTION['name'], 'key': KEY})
            self.assertEqual(status, 200, made)
            self.drained(out)
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': made['delivery']})[0], 404)   # as if it were not there
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': '99999.1'})[0], 404)
            self.change(bob, ann)
            self.drained(out)
            (own,) = [d for d in self.runs(ann)[0]['deliveries']]
            rule = [{'column': '客户编号', 'value': 'KH002', 'user_ids': [ids['bob']]}, {'user_ids': [ids['ann'], ids['root'], ids['vera']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rule})[0], 200)
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': own['id']})[0], 404)   # the object is a row kept from him
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': []})[0], 200)
            self.assertEqual(self.template(ann, TEMPLATE, [{'kind': 'people', 'user_ids': [ids['vera']]}], channel='email', conditions=[{'column': '金额', 'op': 'ge', 'value': '0'}])[0], 200)
            self.change(bob, ann, days='46')
            self.drained(out)
            second = self.runs(ann)[0]['deliveries'][0]['id']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': second})[0], 404)   # its condition reads a column kept from him

    def test_a_resend_that_cannot_be_seen_is_the_same_answer_as_one_that_does_not_exist(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            ids = self.mailed(team, out, sink)
            self.change(bob, ann)
            self.drained(out)
            (shown,) = self.runs(ann)[0]['deliveries']
            nothing = bob.post(NOTIFY + '/resend', {'delivery': '99999.1'})
            self.assertEqual(nothing[0], 404)
            # the action reads 交付天数: kept from Bob, the action is not his to see
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '交付天数', 'visible_to': [ids['ann'], ids['vera']]})[0], 200)
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': shown['id']}), nothing)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '交付天数', 'visible_to': [ids['ann'], ids['bob'], ids['vera']]})[0], 200)
            # the text inserts 金额, kept from Bob (and not in any condition): he is offered nothing and may resend nothing, though Vera may read it
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann'], ids['vera']]})[0], 200)
            self.assertEqual(self.runs(bob), [])   # the run's only e-mail says what he may not read: no run for him
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': shown['id']}), nothing)
            self.assertTrue(self.runs(ann)[0]['deliveries'][0]['can_resend'])

    def test_counts_and_handles_cover_only_the_deliveries_the_caller_may_see(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.address(admin, ids, ann='ann@example.test', vera='vera@example.test')
            self.smtp(admin, sink)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            self.assertEqual(self.template(ann, recipients=[{'kind': 'people', 'user_ids': [ids['ann'], ids['vera']]}], channel='email')[0], 200)
            self.change(bob, admin)
            self.drained(out)
            mine, his = self.runs(ann)[0], self.runs(bob)[0]
            self.assertEqual(mine['counts']['email_sent'], 2)
            self.assertEqual([d['user'] for d in mine['deliveries']], ['Ann', 'Vera'])
            self.assertEqual(his['counts']['email_sent'], 1)   # Ann's copy inserted 金额: not there for Bob
            self.assertEqual([(d['user'], d['id']) for d in his['deliveries']], [('Vera', f'{his["id"]}.1')])   # numbered over what he sees: no gap
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': f'{his["id"]}.2'})[0], 404)
            self.assertEqual(bob.post(NOTIFY + '/resend', {'delivery': f'{his["id"]}.1'})[0], 200)
            self.drained(out)
            self.assertEqual([m['to'] for m in sink.messages][-1], ['vera@example.test'])


class UnitTests(unittest.TestCase):
    def test_a_5xx_is_for_good_whatever_the_reason_and_a_4xx_or_none_may_pass(self):
        for reason in ('send_failed', 'connect_failed', 'tls_failed', 'timeout', 'error', 'rejected_recipient', 'rejected_message'):
            self.assertFalse(notice_email.retryable(reason, 554), reason)
            self.assertFalse(notice_email.retryable(reason, 500), reason)
        for reason in ('send_failed', 'connect_failed', 'tls_failed', 'timeout', 'error'):
            self.assertTrue(notice_email.retryable(reason, None), reason)
            self.assertTrue(notice_email.retryable(reason, 421), reason)

    def test_the_html_part_splits_paragraphs_on_any_line_ending(self):
        self.assertEqual(notice_email.html_of('S', 'a\r\n\r\nb\rc\r\nd'), notice_email.html_of('S', 'a\n\nb\nc\nd'))
        self.assertEqual(notice_email.html_of('S', 'a\r\n\r\nb').count('<p>'), 2)

    def test_a_delivery_a_stopped_service_was_sending_keeps_a_line_for_that_try(self):
        conn = sqlite3.connect(':memory:')
        conn.isolation_level = None
        notices.ensure_schema(conn)
        conn.execute("INSERT INTO notify_delivery(run_id, user_id, channel, outcome, address, subject, text, at, tries) VALUES (1, 1, 'email', 'sending', 'a@b.test', 's', 't', 'x', 2)")
        notice_email._interrupted(conn)
        self.assertEqual(conn.execute('SELECT outcome, reason FROM notify_delivery').fetchone(), ('failed', 'interrupted'))
        self.assertEqual(conn.execute('SELECT delivery_id, attempt, outcome, reason FROM notify_attempt').fetchall(), [(1, 2, 'failed', 'interrupted')])
        conn.close()


class HiddenRunTests(TemplateCase):
    def test_a_run_whose_every_delivery_is_unseen_is_not_there_and_other_peoples_tests_do_not_push_real_runs_out(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.address(admin, ids, ann='ann@example.test')
            self.smtp(admin, sink)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            self.assertEqual(self.template(ann, recipients=[{'kind': 'people', 'user_ids': [ids['ann']]}], channel='email')[0], 200)
            self.change(bob, admin)
            self.drained(out)
            self.assertEqual(len(self.runs(ann)), 1)
            self.assertEqual(self.runs(bob), [])   # all it sent says what Bob may not read: no run for him
            for _ in range(22):
                self.assertEqual(ann.post(NOTIFY + '/test', {'action': ACTION['name'], 'key': KEY})[0], 200)
            self.drained(out)
            self.assertEqual(len([r for r in self.runs(ann) if not r.get('test')]), 0)   # her own tests fill her list; that is hers
            self.assertEqual(self.runs(bob), [])
            self.assertEqual(self.template(ann, {'subject': 'Days {{交付天数}}', 'body': ''}, [{'kind': 'people', 'user_ids': [ids['ann']]}], channel='email')[0], 200)
            self.change(bob, admin, days='46')
            self.drained(out)
            self.assertEqual([r['record'] is not None for r in self.runs(bob)], [True])   # the real run is shown to him, not pushed out by her 22 tests

    def test_a_resend_needs_a_mail_server_and_none_is_offered_without(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.mailed(team, out, sink)
            self.change(bob, ann)
            self.drained(out)
            (shown,) = self.runs(ann)[0]['deliveries']
            self.assertTrue(shown['can_resend'])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.execute("DELETE FROM setting WHERE key = 'smtp'")
            conn.commit()
            conn.close()
            self.assertFalse(self.runs(ann)[0]['deliveries'][0]['can_resend'])
            self.assertEqual(ann.post(NOTIFY + '/resend', {'delivery': shown['id']})[0], 409)

    def test_the_limit_counts_what_the_caller_sees_not_what_is_hidden_from_them(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            ids = self.mailed(team, out, sink)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            self.change(bob, ann)
            self.drained(out)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            run, record, action = conn.execute('SELECT id, record_id, subject FROM notify_run').fetchone()
            conn.execute('UPDATE notify_delivery SET id = 1000 WHERE run_id = ?', (run,))   # Vera's copy, which says nothing of 金额, comes after
            conn.execute('UPDATE notify_attempt SET delivery_id = 1000')
            for n in range(2, 2 + notices.RUNS_SHOWN + 1):   # more than the limit of copies that insert 金额, before it
                conn.execute("INSERT INTO notify_delivery(id, run_id, user_id, channel, outcome, address, subject, text, columns_json, at) VALUES (?, ?, ?, 'email', 'sent', 'a@b.test', 's', 't', '[\"金额\"]', 'x')", (n, run, ids['ann']))
            for n in range(notices.RUNS_SHOWN + 1):   # and more runs than the limit, newer than the real one, whose every e-mail inserts it
                made = conn.execute("INSERT INTO notify_run(at, kind, subject, record_id, trigger, outcome) VALUES ('x', 'action', ?, ?, 'approved', 'sent')", (action, record)).lastrowid
                conn.execute("INSERT INTO notify_delivery(run_id, user_id, channel, outcome, address, subject, text, columns_json, at) VALUES (?, ?, 'email', 'sent', 'a@b.test', 's', 't', '[\"金额\"]', 'x')", (made, ids['ann']))
            conn.commit()
            conn.close()
            shown = self.runs(bob)
            self.assertEqual([r['id'] for r in shown], [run])   # the real run is not pushed out by hidden ones
            self.assertEqual(shown[0]['counts']['email_sent'], 1)
            self.assertEqual([(d['user'], d['id']) for d in shown[0]['deliveries']], [('Vera', f'{run}.1')])

    def test_a_test_send_is_not_listed_once_a_column_it_inserted_is_kept_from_its_owner(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, admin = team['ann'], team['admin']
            ids = self.mailed(team, out, sink, ann='ann@example.test')
            self.assertEqual(ann.post(NOTIFY + '/test', {'action': ACTION['name'], 'key': KEY})[0], 200)
            self.drained(out)
            self.assertEqual([r.get('test') for r in self.runs(ann)], [True])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['vera']]})[0], 200)
            self.assertEqual(self.runs(ann), [])
