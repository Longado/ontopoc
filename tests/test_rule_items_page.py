"""C1: the team app's rule item forms and change walk, held against the service.

tests/fixtures/dosing/page-c1.json has two parts. `page` is written by hand: the forms a person fills in on a document's Rule items tab, and the request
each must become. The page tests (landing-page/src/app/ruleItemModel.test.js and changeWalkModel.test.js) build those requests from those forms, and read
`service` to say what the page shows. `service` is what the service itself answered here: this test sends each request as the page would, through the real
routes, and fails when the service answers anything but what the file holds. So the page tests are held against the service, not against a copy of it.

- An item proposed from the page's form (R1.2, before the vocabulary and the state map are confirmed) is drafted, with its use check, put forward by Ann.
- The proposer and a token cannot confirm it (403 both); Bob signed in can. A reading picked is put forward in the picker's name.
- Each refusal the page shows at a field is the service's own sentence, in English and in Chinese.
- POST /api/workspace/change-walk with spec-v2.md: the walk the page counts.
- rule_items.FIELDS: the page's copy of each form's fields is compared with it.

Times are blanked. After a deliberate change of what the service answers, write the file again with ONTOPOC_WRITE_PAGE_FIXTURE=1 and look at the diff. No model
is called. The fixture is invented and proves mechanics only."""
import json
import os
import unittest

from ontology_poc_generator import rule_items
from tests.test_access import Client
from tests.test_change_walk import CONFIRMABLE, SPEC_V2, blank
from tests.test_rule_items import EN, FIXTURE, ITEMS_URL, SPEC_NAME, STATES, DosingCase, part
from tests.test_rule_levels import READINGS
from tests.test_token_no_confirm import bearer

PAGE = FIXTURE / 'page-c1.json'
ZH = {'Accept-Language': 'zh-CN'}


def timeless(body):
    """blank(), and the `at` of a confirmation too."""
    body = blank(body)
    if isinstance(body, dict):
        return {k: None if k == 'at' else timeless(v) for k, v in body.items()}
    if isinstance(body, list):
        return [timeless(v) for v in body]
    return body


class PageFixtureTests(DosingCase):
    def me(self, client, **more):
        return timeless(self.ok(client.get('/api/auth/me', **more))['user'])

    def answers(self, page: dict) -> dict:
        """What the service answers to what the page sends, in the order a team would send it."""
        self.start(basis=False)
        out = {'users': {'ann': self.me(self.ann), 'bob': self.me(self.bob)}}
        # proposed from the page's form, before the vocabulary and the state map are confirmed
        sent = page['propose']['payload']
        proposed = self.ok(self.ann.post(ITEMS_URL, sent, headers=EN))
        self.ids['R1.2'] = proposed['id']
        out['propose'] = {'answer': timeless(proposed)}
        out['refusals'] = []
        for r in page['refusals']:
            status, body = self.ann.post(ITEMS_URL, r['payload'], headers=EN if r['lang'] == 'en' else ZH)
            out['refusals'].append({'status': status, 'error': body.get('error')})
        noted = self.ok(self.ann.post(ITEMS_URL, page['no_form']['payload'], headers=EN))
        out['no_form'] = {'answer': timeless(noted)}
        # confirmed: not by its proposer, not with a token, by Bob signed in
        self.confirm_basis()
        ann_view, bob_view = (self.ok(c.get(f'{ITEMS_URL}/{proposed["id"]}', headers=EN)) for c in (self.ann, self.bob))
        token = self.ok(self.bob.post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'}))['token']
        agent = Client(self.base)   # no session: only the token
        out['users']['bob_token'] = self.me(agent, **bearer(token, english=True))
        payload = {'id': bob_view['id'], 'version': bob_view['version'], 'answered': []}
        by_ann = self.ann.post(f'{ITEMS_URL}/confirm', payload, headers=EN)
        by_token = agent.post(f'{ITEMS_URL}/confirm', payload, **bearer(token, english=True))
        done = self.ok(self.bob.post(f'{ITEMS_URL}/confirm', payload, headers=EN))
        out['confirm'] = {'ann_view': timeless(ann_view), 'bob_view': timeless(bob_view), 'payload': payload,
                          'proposer': {'status': by_ann[0], 'error': by_ann[1].get('error')}, 'token': {'status': by_token[0], 'error': by_token[1].get('error')},
                          'answer': timeless(done)}
        # two written readings (put forward through the API), one picked by Bob
        r13 = READINGS[0]
        written = self.ok(self.ann.post(ITEMS_URL, {'document': self.doc['id'], 'passage': self.passage(r13['quote']), 'quote': r13['quote'], 'suffix': 'b',
                                                    'vocabulary': 'term', 'states': STATES, 'readings': r13['readings']}, headers=EN))
        before = self.ok(self.bob.get(f'{ITEMS_URL}/{written["id"]}', headers=EN))
        choice = {'id': before['id'], 'version': before['version'], 'reading': page['choose']['reading']}
        after = self.ok(self.bob.post(f'{ITEMS_URL}/choose', choice, headers=EN))
        out['choose'] = {'before': timeless(before), 'payload': choice, 'after': timeless(after)}
        # the change walk of spec-v2.md, with every item the fixture can confirm confirmed
        self.propose_all()
        for clause in CONFIRMABLE:
            if self.read(self.ids[clause])['state'] != 'confirmed':
                self.confirm(clause)
        out['walk'] = timeless(self.ok(self.bob.post('/api/workspace/change-walk', part(SPEC_NAME, SPEC_V2), headers=EN)))
        # the catalogue's fields, so the page tests can tell when the page's copy of them drifts
        out['fields'] = {form: {'required': sorted(required), 'optional': sorted(optional)} for form, (required, optional) in rule_items.FIELDS.items()}
        self.assertEqual(self.model.calls, 0)
        return out

    def test_the_service_answers_what_the_page_fixture_holds(self):
        held = json.loads(PAGE.read_text(encoding='utf-8'))
        got = json.loads(json.dumps(self.answers(held['page'])))
        if os.environ.get('ONTOPOC_WRITE_PAGE_FIXTURE'):
            PAGE.write_text(json.dumps({**held, 'service': got}, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
        for key in got:
            with self.subTest(part=key):
                self.assertEqual(got[key], held['service'].get(key))

    def test_what_the_fixture_shows_is_what_c1_asks(self):
        s = json.loads(PAGE.read_text(encoding='utf-8'))['service']
        proposed = s['propose']['answer']
        self.assertEqual((proposed['state'], proposed['level']['level'], proposed['use_check']['status'], proposed['proposed_by']), ('checked', 'drafted', 'passed', 'Ann'))
        self.assertEqual((s['confirm']['ann_view']['may_confirm'], s['confirm']['bob_view']['may_confirm']), (False, True))
        self.assertEqual((s['confirm']['proposer']['status'], s['confirm']['token']['status']), (403, 403))
        self.assertEqual((s['confirm']['answer']['state'], s['confirm']['answer']['confirmed_by']), ('confirmed', 'Bob'))
        self.assertEqual((s['choose']['before']['chosen'], s['choose']['after']['chosen'], s['choose']['after']['proposed_by']), (None, 1, 'Bob'))
        self.assertEqual([r['status'] for r in s['refusals']], [400] * len(s['refusals']))
        self.assertEqual(s['no_form']['answer']['questions'][0]['kind'], 'no_form')
        self.assertTrue(s['walk']['preview'])
        self.assertGreater(s['walk']['counts']['touched'], 0)


if __name__ == '__main__':
    unittest.main()
