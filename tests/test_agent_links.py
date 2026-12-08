"""A11, agent links: a person publishes a confirmed agent profile to named people, with an expiry and a link. Asking through the link is the reader's own ask
through the profile: their row rules, the columns kept from them and their type lists, the profile's scope cut to theirs, and every refusal as before. The
link is not a bearer credential: the reader must be signed in and named in it; anyone else is told what they would be told of a link that is not there (404).
A link's secret is shown once, kept only as its SHA-256, and never written to the log or a record.

Design choice on a profile edited after publishing: the link asks through the profile's current confirmed version; while an edit waits for confirmation the
link is refused (409), and once someone confirms the edit the link answers with the new version (each answer records the version it used).

Walked through the real service with a model that writes the plan it is told to write (tests.test_ask_in_steps.PlanModel); the data is the invented planted
workspace (orders, customers, products, tickets)."""
import hashlib
import json
import sqlite3

from tests.test_access import Client
from tests.test_agent_profiles import RELATIONS_ALL, TWO_STEPS, ProfileCase
from tests.test_ask_in_steps import CHAIN, QUESTION, PlanModel, TICKETS_SQL, planted_sql

LINKS = '/api/workspace/profile-links'
CUSTOMERS = {'reasoning': '数客户', 'steps': [{'purpose': '客户', 'query': 'SELECT count(c) FROM (c:客户)'}]}   # one step over what Vera may read
FULL_SCOPE = {'types': ['order', 'customer', 'product', 'ticket'], 'relations': RELATIONS_ALL, 'views': [], 'measures': []}


class LinkCase(ProfileCase):
    def publish(self, client, profile, readers, days=7, **more):
        return client.post(LINKS, {'profile': profile, 'readers': readers, 'days': days}, **more)

    def published(self, team, made, *names, days=7):
        """Published by Ann to the people named."""
        status, body = self.publish(team['ann'], made['id'], [self.user_id(team['admin'], n) for n in names], days)
        self.assertEqual(status, 200, body)
        self.assertEqual(set(body), {'link', 'token'})
        return body

    def ask_link(self, client, token, question=QUESTION, **more):
        extra = {k: more.pop(k) for k in ('test', 'writes', 'profile') if k in more}
        return client.post('/api/workspace/ask', {'question': question, 'link': token, **extra}, **more)

    def db(self, out):
        return sqlite3.connect(out / 'workspace.sqlite')

    def uses(self, out):
        conn = self.db(out)
        try:
            return conn.execute('SELECT link_id, user_id, profile_version, question_id FROM profile_link_use ORDER BY id').fetchall()
        finally:
            conn.close()

    def set_expiry(self, out, link_id, when):
        conn = self.db(out)
        try:
            conn.execute('UPDATE profile_link SET expires_at = ? WHERE id = ?', (when, link_id))
            conn.commit()
        finally:
            conn.close()


class ReaderTests(LinkCase):
    def test_two_readers_of_one_link_get_counts_over_their_own_rows(self):
        """Row rules keep Vera to the customers in 宁波 and Ann to those in 苏州; the admin reads every row but is not named. Through the same link each
        reader gets the count of the rows they may read, and the admin is refused as for a link that is not there."""
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            made = self.confirmed(team, scope=FULL_SCOPE)
            rule = {'type': 'customer', 'rules': [{'column': '城市', 'value': '宁波', 'user_ids': [self.user_id(admin, 'vera')]},
                                                  {'column': '城市', 'value': '苏州', 'user_ids': [self.user_id(admin, 'ann')]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            link = self.published(team, made, 'vera', 'ann')
            truth = {who: planted_sql(customer_city=city).execute(TICKETS_SQL).fetchone()[0] for who, city in (('vera', '宁波'), ('ann', '苏州'))}
            self.assertEqual(truth, {'vera': 11, 'ann': 5})
            for who, total in truth.items():
                status, body = self.ask_link(team[who], link['token'])
                self.assertEqual((status, body.get('status'), (body.get('answer') or {}).get('total')), (200, 'answered', total), (who, body))
                self.assertEqual(body['profile'], {'id': 'sales_desk', 'name': '销售助手', 'version': made['version'], 'state': 'confirmed', 'test': False})
                self.assertEqual(body['link'], {'id': link['link']['id']})
            status, body = self.ask_link(admin, link['token'])
            self.assertEqual(status, 404, body)
            self.assertEqual(len(model.requests), 2)

    def test_every_answer_through_a_link_is_recorded_with_the_reader_the_profile_version_and_the_link(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera', 'bob')
            asked = {}
            for who in ('vera', 'bob', 'vera'):
                status, body = self.ask_link(team[who], link['token'])
                self.assertEqual((status, body['status']), (200, 'answered'), body)
                asked.setdefault(who, []).append(body['id'])
            ids = {who: self.user_id(team['admin'], who) for who in ('vera', 'bob')}
            self.assertEqual(self.uses(out), [(link['link']['id'], ids['vera'], made['version'], asked['vera'][0]), (link['link']['id'], ids['bob'], made['version'], asked['bob'][0]),
                                              (link['link']['id'], ids['vera'], made['version'], asked['vera'][1])])
            kept = team['vera'].get(f'/api/workspace/ask/{asked["vera"][0]}')[1]   # the reader's own question, with the profile and the link it went through
            self.assertEqual((kept['profile']['version'], kept['link']), (made['version'], {'id': link['link']['id']}))
            self.assertEqual(team['bob'].get(f'/api/workspace/ask/{asked["vera"][0]}')[0], 404)   # nobody else's
            shown = next(l for l in team['ann'].get(LINKS)[1]['links'] if l['id'] == link['link']['id'])
            self.assertEqual(shown['uses'], 3)

    def test_the_reader_sees_the_links_shared_with_them_and_nobody_else_does(self):
        with self.service(gateway=PlanModel(TWO_STEPS)) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            status, mine = team['vera'].get(LINKS)
            self.assertEqual(status, 200, mine)
            self.assertNotIn('links', mine)   # a viewer manages no links
            [entry] = mine['shared_with_me']
            self.assertEqual((entry['id'], entry['profile'], entry['profile_name'], entry['published_by'], entry['state']),
                             (link['link']['id'], 'sales_desk', '销售助手', 'Ann', 'active'))
            self.assertNotIn('token', json.dumps(mine))
            self.assertEqual(team['bob'].get(LINKS)[1]['shared_with_me'], [])
            builder = team['ann'].get(LINKS)[1]
            [shown] = builder['links']
            self.assertEqual(([r['name'] for r in shown['readers']], shown['published_by'], shown['state'], shown['uses']), (['Vera'], 'Ann', 'active', 0))
            self.assertIn({'id': self.user_id(team['admin'], 'vera'), 'name': 'Vera'}, builder['people'])
            self.assertEqual(builder['limits'], {'days': 90, 'readers': 50})


class RefusalTests(LinkCase):
    def test_an_expired_link_is_refused_until_its_publisher_extends_it(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera', days=1)
            self.assertEqual(self.ask_link(team['vera'], link['token'])[0], 200)
            self.set_expiry(out, link['link']['id'], '2026-01-01T00:00:00+00:00')
            status, body = self.ask_link(team['vera'], link['token'])
            self.assertEqual(status, 410, body)
            self.assertIn('Ann', body['error'])   # who can extend it
            self.assertEqual(len(model.requests), 1)
            self.assertEqual(team['vera'].get(LINKS)[1]['shared_with_me'][0]['state'], 'expired')
            status, body = team['bob'].post(LINKS, {'link': link['link']['id'], 'days': 3})   # neither its publisher nor an admin
            self.assertEqual(status, 403, body)
            status, body = team['ann'].post(LINKS, {'link': link['link']['id'], 'days': 3})
            self.assertEqual((status, body['link']['state']), (200, 'active'), body)
            self.assertNotIn('token', body)   # extending makes no new secret
            self.assertEqual(self.ask_link(team['vera'], link['token'])[0], 200)

    def test_a_revoked_link_is_refused_at_once(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            self.assertEqual(self.ask_link(team['vera'], link['token'])[0], 200)
            status, body = team['bob'].post(LINKS + '/revoke', {'link': link['link']['id']})   # any builder may take a link away
            self.assertEqual((status, body['link']['state'], body['link']['revoked_by']), (200, 'revoked', 'Bob'), body)
            status, body = self.ask_link(team['vera'], link['token'])
            self.assertEqual(status, 410, body)
            self.assertEqual(len(model.requests), 1)
            self.assertEqual(team['bob'].post(LINKS + '/revoke', {'link': link['link']['id']})[0], 409)
            self.assertEqual(team['ann'].post(LINKS, {'link': link['link']['id'], 'days': 3})[0], 409)   # a revoked link stays revoked: publish a new one

    def test_a_link_revoked_while_the_model_writes_gives_no_answer(self):
        """Revoked between the check before the model and the answer being kept: the answer is not returned and not kept."""
        outer = self

        class RevokingModel(PlanModel):
            def complete_json(self, **kw):
                conn = outer.db(self.out)
                try:
                    conn.execute("UPDATE profile_link SET revoked_at = '2026-01-01T00:00:00+00:00', revoked_by = 'Bob'")
                    conn.commit()
                finally:
                    conn.close()
                return super().complete_json(**kw)

        model = RevokingModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            model.out = out
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            status, body = self.ask_link(team['vera'], link['token'])
            self.assertEqual(status, 410, body)
            self.assertEqual(len(model.requests), 1)
            self.assertEqual(team['vera'].get('/api/workspace/ask')[1]['history'], [])
            self.assertEqual(self.uses(out), [])

    def test_a_reader_not_named_is_told_what_they_would_be_told_of_a_link_that_is_not_there(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            link_id, secret = link['token'].split('.', 1)
            nothing = self.ask_link(team['bob'], f'999.{secret}')
            self.assertEqual(nothing[0], 404, nothing)
            self.assertEqual(self.ask_link(team['bob'], link['token']), nothing)   # a builder not named
            self.assertEqual(self.ask_link(team['vera'], f'{link_id}.{"A" * len(secret)}'), nothing)   # named, but not this secret
            self.assertEqual(self.ask_link(team['vera'], 'not a link'), nothing)
            for state in ('expired', 'revoked'):   # what happened to it is said only to those it names
                if state == 'expired':
                    self.set_expiry(out, int(link_id), '2026-01-01T00:00:00+00:00')
                else:
                    self.assertEqual(team['ann'].post(LINKS + '/revoke', {'link': int(link_id)})[0], 200)
                self.assertEqual(self.ask_link(team['bob'], link['token']), nothing, state)
            self.assertEqual(len(model.requests), 0)
            self.assertNotIn('sales_desk', json.dumps(nothing))


class LifeTests(LinkCase):
    def test_extending_never_takes_a_link_past_a_year_from_when_it_was_published(self):
        with self.service(gateway=PlanModel(TWO_STEPS)) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            conn = self.db(out)
            try:
                conn.execute("UPDATE profile_link SET published_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now', '-300 days') WHERE id = ?", (link['link']['id'],))
                conn.commit()
            finally:
                conn.close()
            status, body = team['ann'].post(LINKS, {'link': link['link']['id'], 'days': 90}, headers={'Accept-Language': 'en'})
            self.assertEqual(status, 400, body)
            self.assertIn('365 days', body['error'])   # the ceiling, said
            self.assertIn('publish a new link', body['error'])   # and the way on
            status, body = team['ann'].post(LINKS, {'link': link['link']['id'], 'days': 30})
            self.assertEqual(status, 200, body)


class GoneProfileTests(LinkCase):
    def test_a_link_to_a_profile_that_is_gone_is_refused_as_gone_and_listed_as_deleted(self):
        """No route deletes a profile today; should its row ever go, its links say so instead of waiting for a confirmation that cannot come."""
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            conn = self.db(out)
            try:
                conn.execute("DELETE FROM element_state WHERE element_id = 'agentprofile:sales_desk'")
                conn.commit()
            finally:
                conn.close()
            status, body = self.ask_link(team['vera'], link['token'], headers={'Accept-Language': 'en'})
            self.assertEqual(status, 410, body)
            self.assertIn('deleted', body['error'])
            self.assertEqual(len(model.requests), 0)
            self.assertEqual(team['vera'].get(LINKS)[1]['shared_with_me'][0]['state'], 'deleted')
            self.assertEqual(team['ann'].get(LINKS)[1]['links'][0]['state'], 'deleted')
            self.assertEqual(team['ann'].post(LINKS, {'link': link['link']['id'], 'days': 3})[0], 409)   # nothing left to extend


class TokenTests(LinkCase):
    def test_an_api_token_cannot_publish_extend_or_revoke_nor_ask_through_a_link(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            made = self.confirmed(team)
            agent = Client(base)
            full = self.bearer(admin, self.user_id(admin, 'ann'), scope='all')
            status, body = self.publish(agent, made['id'], [self.user_id(admin, 'vera')], **full)
            self.assertEqual((status, body.get('needs_person')), (403, True), body)
            link = self.published(team, made, 'vera')
            for path, payload in ((LINKS, {'link': link['link']['id'], 'days': 30}), (LINKS + '/revoke', {'link': link['link']['id']})):
                status, body = agent.post(path, payload, **full)
                self.assertEqual((status, body.get('needs_person')), (403, True), (path, body))
                self.assertIn('Agents', agent.post(path, payload, headers={**full['headers'], 'Accept-Language': 'en'}, origin=None)[1]['error'])
            for scope in ('read', 'all'):   # the reader's own token cannot open the link either: the reader asks at the page
                token = self.bearer(admin, self.user_id(admin, 'vera'), scope=scope)
                status, body = self.ask_link(agent, link['token'], **token)
                self.assertEqual(status, 403, (scope, body))
            self.assertEqual(len(model.requests), 0)
            self.assertEqual(team['ann'].get(LINKS)[1]['links'][0]['state'], 'active')   # nothing the token sent changed the link


class NeverWiderTests(LinkCase):
    def test_the_link_sends_the_model_exactly_what_the_readers_own_ask_through_the_profile_sends(self):
        """Vera may not see 产品 (a type list) nor 金额 (a column for Bob only). Through the link, the model is sent byte for byte what her own ask through the
        profile sends, the prompt too, and neither of them is in it."""
        model = PlanModel(CUSTOMERS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            made = self.confirmed(team)
            bob, ann = self.user_id(admin, 'bob'), self.user_id(admin, 'ann')
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [bob]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'product', 'visible_to': [bob, ann]})[0], 200)
            link = self.published(team, made, 'vera')
            direct = self.ask_through(team['vera'], made['id'])
            through = self.ask_link(team['vera'], link['token'])
            self.assertEqual((direct[0], through[0], direct[1]['status']), (200, 200, 'answered'), (direct, through))
            self.assertEqual(len(model.requests), 2)
            self.assertEqual(model.requests[0], model.requests[1])
            self.assertEqual(model.prompts[0], model.prompts[1])
            sent = json.dumps(model.requests[1], ensure_ascii=False)
            self.assertNotIn('金额', sent)
            self.assertEqual(sorted(t['key'] for t in model.requests[1]['ontology']['object_types']), ['customer', 'order'])   # no 产品
            self.assertEqual((through[1]['status'], through[1]['answer'], through[1]['profile']), (direct[1]['status'], direct[1]['answer'], direct[1]['profile']))

    def test_only_a_confirmed_profile_is_published_and_a_link_is_never_a_test_chat(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            vera = self.user_id(team['admin'], 'vera')
            waiting = self.propose(team['ann'])
            status, body = self.publish(team['ann'], waiting['id'], [vera])
            self.assertEqual(status, 409, body)
            self.assertEqual(self.publish(team['vera'], waiting['id'], [vera])[0], 403)   # a viewer publishes nothing
            self.assertEqual(self.publish(team['ann'], 'nothing_here', [vera])[0], 404)
            made = self.confirm(team['bob'], waiting)
            link = self.published(team, made, 'vera')
            for extra in ({'test': True}, {'profile': made['id']}):
                status, body = self.ask_link(team['vera'], link['token'], **extra)
                self.assertEqual(status, 400, (extra, body))
            self.assertEqual(len(model.requests), 0)

    def test_what_a_person_writes_to_publish_is_checked(self):
        with self.service(gateway=PlanModel(TWO_STEPS)) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            vera = self.user_id(team['admin'], 'vera')
            for days in (0, 91, '7', True, None, 1.5):
                self.assertEqual(self.publish(team['ann'], made['id'], [vera], days)[0], 400, days)
            for readers in ([], None, [vera, vera], [999], ['vera'], [True], list(range(1, 52))):
                self.assertEqual(self.publish(team['ann'], made['id'], readers)[0], 400, readers)
            self.assertEqual(team['ann'].post(LINKS, {'profile': made['id'], 'readers': [vera], 'days': 7, 'token': 'mine'})[0], 400)   # no field to choose the secret
            self.assertEqual(team['ann'].get(LINKS)[1]['links'], [])

    def test_the_models_words_go_out_through_no_link_route(self):
        """D-1: the model's long reading goes out only where it always did (the answer's reasoning); the link listings carry none of it."""
        said = '这是模型自己写的一段很长的理解，用来检查它会不会从分享链接这条新出口漏出去。'
        model = PlanModel({**TWO_STEPS, 'reasoning': said})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            status, body = self.ask_link(team['vera'], link['token'])
            self.assertEqual(status, 200, body)
            self.assertNotIn(said, json.dumps(body['link'], ensure_ascii=False))
            for who in ('vera', 'ann'):
                self.assertNotIn(said, json.dumps(team[who].get(LINKS)[1], ensure_ascii=False))


class EditedProfileTests(LinkCase):
    def test_the_link_uses_the_current_confirmed_version_and_refuses_while_an_edit_waits(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            self.assertEqual(self.ask_link(team['vera'], link['token'])[1]['profile']['version'], made['version'])
            status, edited = team['bob'].post('/api/workspace/profiles/update', {'id': made['id'], 'version': made['version'], 'instructions': 'Answer in one sentence.'})
            self.assertEqual((status, edited['state']), (200, 'checked'), edited)
            status, body = self.ask_link(team['vera'], link['token'])
            self.assertEqual(status, 409, body)
            self.assertEqual(len(model.requests), 1)
            self.assertEqual(team['vera'].get(LINKS)[1]['shared_with_me'][0]['state'], 'waiting')
            confirmed = self.confirm(team['ann'], edited)
            status, body = self.ask_link(team['vera'], link['token'])
            self.assertEqual((status, body['profile']['version']), (200, confirmed['version']), body)
            self.assertGreater(confirmed['version'], made['version'])
            self.assertIn('Answer in one sentence.', model.prompts[-1])
            self.assertEqual([u[2] for u in self.uses(out)], [made['version'], confirmed['version']])


class SecretTests(LinkCase):
    def test_the_secret_is_kept_only_as_its_hash_and_is_never_logged(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            link = self.published(team, made, 'vera')
            secret = link['token'].split('.', 1)[1]
            self.assertGreaterEqual(len(secret), 40)
            self.assertEqual(self.ask_link(team['vera'], link['token'])[0], 200)
            self.assertEqual(team['ann'].post(LINKS, {'link': link['link']['id'], 'days': 9})[0], 200)
            self.assertEqual(team['ann'].post(LINKS + '/revoke', {'link': link['link']['id']})[0], 200)
            conn = self.db(out)
            try:
                dump = '\n'.join(conn.iterdump())
                self.assertEqual(conn.execute('SELECT secret_sha256 FROM profile_link').fetchone()[0], hashlib.sha256(secret.encode()).hexdigest())
                changes = [c for (c,) in conn.execute("SELECT change FROM log WHERE element_id = 'agentprofile:sales_desk'")]
            finally:
                conn.close()
            self.assertNotIn(secret, dump)
            for change in ('link_published', 'link_extended', 'link_revoked'):
                self.assertIn(change, changes)
            for f in out.rglob('*'):
                if f.is_file() and f.suffix != '.sqlite':
                    self.assertNotIn(secret, f.read_text(encoding='utf-8', errors='replace'), f)
            second = self.published(team, made, 'vera')
            self.assertNotEqual(second['token'].split('.', 1)[1], secret)


if __name__ == '__main__':
    import unittest
    unittest.main()
