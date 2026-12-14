"""A request refused before its body is read (too large, the wrong type, not signed in) still gets its answer: the service reads and discards the body, up to a
bound, after answering, so a script still sending reads the refusal instead of a broken pipe (G6 step 4)."""
import http.client
import json
import unittest
from urllib.parse import urlsplit

from ontology_poc_generator import ontology_server
from tests.test_access import Client, GateTestCase

CHUNK = 64 * 1024


def send(base, path, length, headers):
    """POST `length` bytes the way a script does: the whole body first, then the answer. (status, JSON body)."""
    where = urlsplit(base)
    conn = http.client.HTTPConnection(where.hostname, where.port, timeout=30)
    try:
        conn.putrequest('POST', path)
        for name, value in {'Content-Length': str(length), 'Origin': base, **headers}.items():
            conn.putheader(name, value)
        conn.endheaders()
        left = length
        while left:
            piece = min(CHUNK, left)
            conn.send(b'x' * piece)
            left -= piece
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


class DrainTests(GateTestCase):
    def signed_in(self, base):
        admin = Client(base)
        self.assertEqual(admin.login('root')[0], 200)
        return {'Cookie': f'{admin.cookie_name}={admin.cookie}'}

    def test_an_upload_over_the_limit_reads_a_413_in_each_language(self):
        with self.service() as (base, _):
            cookie = self.signed_in(base)
            for language, words in (('en', 'The file is too large'), ('zh-CN', '文件太大')):
                status, body = send(base, '/api/workspace/datasets/upload', ontology_server.MAX_BODY + 1,
                                    {**cookie, 'Content-Type': 'application/json', 'Accept-Language': language})
                self.assertEqual(status, 413, body)
                self.assertIn(words, body['error'])

    def test_a_body_of_the_wrong_type_and_a_stranger_s_body_read_their_refusal(self):
        with self.service() as (base, _):
            cookie = self.signed_in(base)
            status, body = send(base, '/api/workspace/datasets/upload', 4 * 1024 * 1024, {**cookie, 'Content-Type': 'text/plain', 'Accept-Language': 'en'})
            self.assertEqual(status, 415, body)
            status, body = send(base, '/api/workspace/datasets/upload', 4 * 1024 * 1024, {'Content-Type': 'application/json', 'Accept-Language': 'en'})
            self.assertEqual(status, 401, body)


if __name__ == '__main__':
    unittest.main()
