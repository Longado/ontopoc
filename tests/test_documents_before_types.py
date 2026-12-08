"""Q&A on a workspace with a confirmed document and no confirmed object type (the first-hour walk, 2026-12-08: a new engineer uploads a specification and
asks; the service said there was no object type in scope and so nothing to answer from, though the document could answer).

D21 holds: an answer rests only on what code can prove. A question the confirmed document answers is answered from it, every quote checked by code word for
word in its passage, as any document answer is (document_answers); no data question is answered without a type. What cannot be answered says precisely what
is missing and where it is made: the document that waits (and who can confirm it), or the object type and the document pages, without calling the model."""
import base64
import json

from ontology_poc_generator.recognition import ModelCompletion
from tests.test_two_person import SigningTestCase

SPEC = '''# Vent controller

V2.1 When rain_sensor changes from 0 to 1, the controller shall set vent_cmd to 0.

V3.1 A minute above 35 °C raises the heat alarm.
'''
QUESTION = 'What does the vent do when rain_sensor changes from 0 to 1?'
QUOTE = 'When rain_sensor changes from 0 to 1, the controller shall set vent_cmd to 0.'
EN = {'Accept-Language': 'en'}


class Reader:
    """Answers from the passage that holds `quote` (as written, or `said` instead), with no query; counts its calls."""
    model = 'test-model'

    def __init__(self, quote=QUOTE, said=None):
        self.quote, self.said, self.requests = quote, said, []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        request = json.loads(user_prompt)
        self.requests.append(request)
        found = [p for p in request.get('documents') or [] if self.quote in p['text']]
        item = {'question': request['asked'], 'reasoning': 'the specification says it', 'query': None, 'missing': 'ontology'}
        if found:
            item['document_answer'] = {'quotes': [{'passage': found[0]['id'], 'quote': self.said or self.quote}]}
        return ModelCompletion('test', 'test-model', json.dumps({'questions': [item]}, ensure_ascii=False))


class DocumentsBeforeTypes(SigningTestCase):
    def begin(self, model, confirm=True, text=SPEC):
        ctx = self.service(gateway=model)
        base, self.out = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        team = self.people(base, 'ann', 'bob', 'vera', roles={'vera': 'viewer'})
        self.ann, self.bob, self.vera = team['ann'], team['bob'], team['vera']
        if text is not None:
            status, doc = self.ann.post('/api/workspace/documents/upload', {'filename': 'vent-spec.md', 'content_base64': base64.b64encode(text.encode()).decode()})
            self.assertEqual(status, 200, doc)
            if confirm:
                status, doc = self.bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']})
                self.assertEqual(status, 200, doc)
            self.doc = doc
        self.assertEqual(self.ann.get('/api/workspace/types')[1].get('types'), [])   # no object type at all
        return model

    def ask(self, who, question=QUESTION):
        status, body = who.post('/api/workspace/ask', {'question': question}, headers=EN)
        self.assertEqual(status, 200, body)
        return body

    def test_a_confirmed_document_answers_with_quotes_code_checked_and_no_object_type(self):
        model = self.begin(Reader())
        for who in (self.ann, self.vera):   # a builder, and a viewer who may read the confirmed document
            body = self.ask(who)
            self.assertEqual(body['status'], 'from_documents', body)
            quotes = body['documents']['quotes']
            self.assertEqual([(q['quote'], q['document']) for q in quotes], [(QUOTE, 'vent-spec.md')])
            self.assertEqual((body['types'], body['datasets']), ([], {}))
        self.assertEqual(len(model.requests), 2)
        self.assertTrue(model.requests[0]['documents'])

    def test_a_quote_that_is_not_word_for_word_is_refused_as_any_document_answer_is(self):
        self.begin(Reader(said='When rain_sensor rises, the controller closes the vent at once.'))
        body = self.ask(self.ann)
        self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'document_check'), body)
        self.assertNotIn('closes the vent at once', json.dumps(body))

    def test_a_document_that_waits_is_named_with_who_can_confirm_it_and_the_model_is_not_asked(self):
        model = self.begin(Reader(), confirm=False)
        body = self.ask(self.ann)
        self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'document_unconfirmed'), body)
        self.assertEqual([(d['name'], d['who_can_confirm']) for d in body['refusal']['documents']], [('vent-spec.md', ['Bob', '管理员'])])
        self.assertEqual(model.requests, [])

    def test_nothing_to_answer_from_names_what_is_missing_and_links_where_it_is_made(self):
        model = self.begin(Reader(), text=None)
        body = self.ask(self.ann)
        self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'not_in_scope'), body)
        self.assertEqual([n['href'] for n in body['refusal']['next']], ['#/types', '#/documents'])
        self.assertTrue(all(n['text'] for n in body['refusal']['next']))
        self.assertIn('object type', body['reason'])
        self.assertIn('document', body['reason'])
        self.assertEqual(model.requests, [])

    def test_a_confirmed_document_that_holds_nothing_on_the_question_is_said_so_without_the_model(self):
        model = self.begin(Reader())
        body = self.ask(self.ann, 'Which supplier ships the gaskets?')
        self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'not_in_scope'), body)
        self.assertIn('documents say nothing', body['reason'])
        self.assertEqual([n['href'] for n in body['refusal']['next']], ['#/types', '#/documents'])
        self.assertEqual(model.requests, [])

    def test_a_viewer_with_nothing_to_read_is_not_sent_to_pages_they_cannot_change(self):
        self.begin(Reader(), text=None)
        body = self.ask(self.vera)
        self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'not_in_scope'), body)
        self.assertNotIn('next', body['refusal'])
