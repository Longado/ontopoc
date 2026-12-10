"""/api/v1 page tokens (card object-set-api-sdk §2.3): sealed, padded, pinned to what the set stands on. A token continues exactly where its page ended, or is
refused: 400 bad_page_token (changed, another person's, another set's: one body for all three), 409 set_moved (a new data version, a definition sent back, a
row rule or a hidden column changed). Sealing a page token takes its own subkey; a password sealed before stays readable."""
from __future__ import annotations

import base64
import hashlib
import hmac
import tempfile
import unittest
from pathlib import Path

from ontology_poc_generator import source_vault
from tests.api_v1_case import ApiCase
from tests.test_object_types import VALID, orders_upload

ORDERS = {'object_type': 'order'}


class CursorTests(ApiCase):
    def first(self, client, object_set=ORDERS, page_size=20):
        status, body = self.v1(client, 'POST', '/objects/load', {'object_set': object_set, 'page_size': page_size}, expect=200)
        return body['data']

    def next(self, client, token, object_set=ORDERS, page_size=20):
        return self.v1(client, 'POST', '/objects/load', {'object_set': object_set, 'page_size': page_size, 'page_token': token})

    def test_pages_neither_overlap_nor_skip_and_every_token_of_a_set_has_one_length(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            for who in ('bob', 'lena_token'):
                status, rows, total, bodies = self.load_all(team[who], ORDERS, page_size=7)
                self.assertEqual(status, 200)
                keys = [r[[c['column'] for c in bodies[0]['data']['columns']].index('订单号')] for r in rows]
                self.assertEqual((len(keys), len(set(keys))), (total, total))
                tokens = [b['data']['next_page_token'] for b in bodies[:-1]]
                self.assertEqual(len({len(t) for t in tokens}), 1, who)   # a token's length says nothing of the row number it holds
                raw = base64.b64decode(tokens[0])
                for word in (b'"rid"', b'"who"', b'"total"', b'"pins"', b'"set"'):
                    self.assertNotIn(word, raw)   # nothing readable without the key
                self.assertGreaterEqual(len(raw), 384)
                self.assertIsNone(bodies[-1]['data']['next_page_token'])

    def test_a_changed_token_another_persons_and_another_sets_are_refused_alike(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            token = self.first(team['bob'])['next_page_token']
            raw = bytearray(base64.b64decode(token))
            raw[40] ^= 1
            changed = base64.b64encode(bytes(raw)).decode()
            refusals = [self.next(team['bob'], changed), self.next(team['ann'], token), self.next(team['bob'], token, {'object_type': 'order', 'view': '有效订单'}),
                        self.next(team['bob'], 'not a token'), self.next(team['bob'], token, page_size=20, object_set={'object_type': 'customer'})]
            for status, body in refusals:
                self.assertEqual((status, body['error']['code']), (400, 'bad_page_token'), body)
            self.assertEqual(len({str(b) for _, b in refusals}), 1)   # one body for all of them
            self.assertEqual(self.next(team['bob'], token)[0], 200)   # the token itself still reads
            # a person's token is not a token of the person's script either
            lena_page = self.first(team['lena'], page_size=2)['next_page_token']
            self.assertEqual(self.next(team['lena_token'], lena_page)[1]['error']['code'], 'bad_page_token')

    def test_whatever_moves_under_a_set_refuses_its_next_page(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            viewed = {'object_type': 'order', 'view': '有效订单'}
            # a definition edited (and so waiting for its confirmation again)
            token = self.first(bob, viewed)['next_page_token']
            shown = bob.get('/api/workspace/types/order/views')[1]['views'][0]
            self.assertEqual(ann.post('/api/workspace/types/views/update', {**VALID, 'id': '有效订单', 'version': shown['version'], 'description': 'edited'})[0], 200)
            status, body = self.next(bob, token, viewed)
            self.assertEqual((status, body['error']['code']), (409, 'set_moved'), body)
            # a row rule changed: lena's set moved, bob's did not
            lena_token, bob_token = self.first(team['lena'], page_size=2)['next_page_token'], self.first(bob)['next_page_token']
            self.limit_lena(team, 'KH001')
            self.assertEqual(self.next(team['lena'], lena_token)[1]['error']['code'], 'set_moved')
            self.assertEqual(self.next(bob, bob_token)[0], 200)
            # a column kept from the reader
            token = self.first(ann)['next_page_token']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.ids(team)['bob']]})[0], 200)
            self.assertEqual(self.next(ann, token)[1]['error']['code'], 'set_moved')
            # a new version of the data
            token = self.first(bob)['next_page_token']
            self.assertEqual(bob.post('/api/workspace/datasets/upload', {'files': [orders_upload(lambda r, i: {**r, '数量': str(int(r['数量']) + 1) if i == 0 else r['数量']})]})[0], 200)
            status, body = self.next(bob, token)
            self.assertEqual((status, body['error']['code']), (409, 'set_moved'), body)
            self.assertIn('message', body['error'])


    def test_a_set_filtered_on_a_derived_property_is_pinned_to_every_dataset_the_property_reads(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            bob = team['bob']
            cancelled = {'object_type': 'customer', 'where': [{'property': 'derived:cancelled_orders', 'op': 'gt', 'value': '0'}]}
            status, body = self.v1(bob, 'POST', '/objects/load', {'object_set': cancelled, 'page_size': 1}, expect=200)
            self.assertEqual(sorted(body['datasets']), ['客户', '订单'])   # the customers' own, and the orders the count reads
            token = body['data']['next_page_token']
            self.assertIsNotNone(token)
            self.assertEqual(self.next(bob, token, cancelled, page_size=1)[0], 200)
            token = self.v1(bob, 'POST', '/objects/load', {'object_set': cancelled, 'page_size': 1}, expect=200)[1]['data']['next_page_token']
            self.assertEqual(bob.post('/api/workspace/datasets/upload', {'files': [orders_upload(lambda r, i: {**r, '状态码': '2'} if i < 30 else r)]})[0], 200)
            status, body = self.next(bob, token, cancelled, page_size=1)
            self.assertEqual((status, body.get('error', {}).get('code')), (409, 'set_moved'), body)
            aggregate = self.v1(bob, 'POST', '/objects/aggregate', {'object_set': cancelled, 'fn': 'count'}, expect=200)[1]
            self.assertEqual(sorted(aggregate['datasets']), ['客户', '订单'])


class SealingTests(unittest.TestCase):
    def test_a_password_sealed_before_page_tokens_still_unseals_and_a_page_token_needs_its_own_key(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            master = source_vault._master(d)
            # sealed as source_vault sealed before purposes: the subkeys straight from the master key
            encrypt, authenticate = hmac.new(master, b'encrypt', hashlib.sha256).digest(), hmac.new(master, b'authenticate', hashlib.sha256).digest()
            nonce, data = b'\x07' * 16, 'a database password'.encode()
            body = bytes(a ^ b for a, b in zip(data, source_vault._stream(encrypt, nonce, len(data))))
            tag = hmac.new(authenticate, b'\x01' + nonce + body, hashlib.sha256).digest()
            old = base64.b64encode(b'\x01' + nonce + body + tag).decode()
            self.assertEqual(source_vault.unseal(d, old), 'a database password')
            cursor = source_vault.seal(d, 'page', purpose=b'cursor')
            self.assertEqual(source_vault.unseal(d, cursor, purpose=b'cursor'), 'page')
            with self.assertRaises(source_vault.VaultError):
                source_vault.unseal(d, cursor)   # a page token is not a password
            with self.assertRaises(source_vault.VaultError):
                source_vault.unseal(d, old, purpose=b'cursor')
