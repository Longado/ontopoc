"""What a token may run over an object set (card actions-on-sets 2.6): a token of scope all may request a batch of an edit action, of at most MAX_TOKEN_BATCH
objects, inside its profile's scope; the batch is one of the token's waiting requests, kept in the log of agent requests like every other call. Refused, each
with its own code: a read token (token_scope), a delete batch (batch_kind), more objects than a token's cap (too_many), an undo of a batch (batch_undo). Never:
approving it, by the token or by its owner (D17)."""
import unittest
from unittest import mock

from ontology_poc_generator import action_batches
from tests.test_action_batch import BATCH, NORTH, BatchCase, one
from tests.test_agent_action_requests import bearer
from tests.test_row_rule_leaks_undo import DROP, EN, SET_AMOUNT


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(TokenBatchTests(name) for name in vars(TokenBatchTests) if name.startswith('test_'))


class TokenBatchTests(BatchCase):
    def tokens(self, team):
        return {scope: team['ann'].post('/api/auth/tokens', {'label': f'ann {scope}', 'scope': scope})[1]['token'] for scope in ('all', 'read')}

    def agent_batch(self, team, token, object_set=NORTH, action=SET_AMOUNT, path=BATCH):
        payload = {'action': action['name'], 'object_set': object_set, 'params': {'amount': '500'} if action is SET_AMOUNT else {}, 'reason': 'agent', 'mode': 'all'}
        return team['agent'].post(path, payload, **bearer(token))

    def lines(self, out):
        return self.rows(out, 'SELECT outcome, code, batch_id FROM agent_request ORDER BY id')

    def test_a_token_requests_an_edit_batch_that_waits_as_one_request_and_its_owner_cannot_approve_it(self):
        with self.service() as (base, out):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            tokens = self.tokens(team)
            status, made = self.agent_batch(team, tokens['all'])
            self.assertEqual((status, made['state'], made['count'], made.get('agent')), (200, 'pending', 3, True), made)
            self.assertEqual(self.lines(out), [('waiting', None, made['id'])])
            status, body = team['ann'].post(BATCH + '/decide', {'id': made['id'], 'decision': 'approve'}, **EN)
            self.assertEqual(status, 403, body)
            self.assertEqual(team['agent'].post(BATCH + '/decide', {'id': made['id'], 'decision': 'approve'}, **bearer(tokens['all']))[0], 403)
            # the batch is one of the token's waiting requests: with a limit of one, a single request waits no more
            self.assertEqual(team['admin'].post('/api/settings', {'agent_requests_waiting': 1})[0], 200)
            status, body = team['agent'].post('/api/workspace/agent-requests', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O3'}, 'params': {'amount': '1'}}, **bearer(tokens['all']))
            self.assertEqual((status, body.get('code')), (429, 'rate_limit'), body)
            status, body = self.agent_batch(team, tokens['all'], one('O5'))
            self.assertEqual((status, body.get('code')), (429, 'rate_limit'), body)
            status, decided = team['admin'].post(BATCH + '/decide', {'id': made['id'], 'decision': 'approve'}, **EN)
            self.assertEqual((status, decided['state']), (200, 'approved'), decided)

    def test_a_read_token_a_delete_batch_an_undo_and_more_than_a_tokens_cap_are_each_refused_with_their_code(self):
        with self.service() as (base, out), mock.patch.object(action_batches, 'MAX_TOKEN_BATCH', 2):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            tokens = self.tokens(team)
            said = {'read': self.agent_batch(team, tokens['read']), 'delete': self.agent_batch(team, tokens['all'], action=DROP),
                    'too many': self.agent_batch(team, tokens['all']), 'undo': team['agent'].post(BATCH + '/undo', {'id': 1}, **bearer(tokens['all']))}
            codes = {what: (status, body.get('code')) for what, (status, body) in said.items()}
            self.assertEqual(codes, {'read': (403, 'token_scope'), 'delete': (403, 'batch_kind'), 'too many': (413, 'too_many'), 'undo': (403, 'batch_undo')})
            self.assertEqual([(o, c) for o, c, _ in self.lines(out)], [('refused', 'token_scope'), ('refused', 'batch_kind'), ('refused', 'too_many'), ('refused', 'batch_undo')])
            self.assertEqual(self.rows(out, 'SELECT COUNT(*) FROM action_batch')[0][0], 0)


if __name__ == '__main__':
    unittest.main()
