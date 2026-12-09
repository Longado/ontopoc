"""W4: Word documents keep their auto-numbering and tables, and their figures, tied to their clause; the case and rule drafters send the figures to a
model that reads images, through the provider layer; a case citing a figure names it; a citation is checked against the terms of the steps that cite it.

Built on an invented .docx made in code (tests/docx_fixture.py): no customer material. The fake models prove the mechanics only.

- Numbering: a paragraph Word numbers itself (numbering.xml: levels, their start, a restart) is read with its number, so "4.1" is a clause of its own; a
  document with no auto-numbering reads as it did (its clause ids do not move).
- Tables: each table row is one paragraph, its cells joined by " | ".
- Figures: PNG and JPEG are kept as document material with their own id (fig-1), at their place in the text ("[fig-1]"), so each belongs to the clause that
  holds it; EMF and WMF are not read and are counted; a figure over the size limit, or past the count limit, is counted too. A figure is read only by those
  who may read its document: every route that serves a document's figures answers a hidden one as one that is not there.
- Drafting: the figures of the clauses sent go to the model only when the configured model reads images (model_gateway); otherwise drafting works as before
  and says the figures were not read. A case citing a figure names it; a figure the document does not have, or one the model was not sent, is an error.
- Citation support (D26): a cited clause should name a term or a state of the steps that cite it (after NFKC, case folding, "_" and "-" read as spaces and
  spacing collapsed, the vocabulary's short description counting as a name), or hold a figure the case cites. Measured on the adjudicated case sets
  (eval-rehearsal, 2026-12-08), none of the flags this raises was adjudicated a citation error, so it stays a note."""
import base64
import json
import time
from pathlib import Path
import unittest
from unittest import mock
from urllib.parse import quote

from ontology_poc_generator import access, change_walk, document_answers, lang
from ontology_poc_generator.company_documents import DocumentFileError, load_document_file
from ontology_poc_generator.model_gateway import OpenAICompatibleGateway
from ontology_poc_generator.recognition import ModelCompletion
from tests import docx_fixture as fx
from tests.test_case_drafter import EN, Case, CaseModel, case, expect, step
from tests.test_case_check import RECORDS_TEXT
from tests.test_rule_items import STATES, DosingCase, part

DOCX = 'controller-word.docx'


def passages(paragraphs):
    return [{'id': f'p{n}', 'where': f'paragraph {n}', 'text': p} for n, p in enumerate(paragraphs, 1)]


def docx_part(data: bytes, name: str = DOCX, **more) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode(data).decode(), **more}


class HostileNumberingTests(unittest.TestCase):
    """A numbering.xml may say anything: what Word cannot show is read as a plain decimal number, with a counted note, and quickly (review of W4)."""

    def read(self, data: bytes) -> tuple[dict, float]:
        began = time.monotonic()
        bundle = load_document_file(DOCX, data, keep_figures=True)
        return bundle, time.monotonic() - began

    def test_a_start_past_words_range_is_shown_as_a_decimal_number_at_once(self):
        data = fx.numbered_docx(fx.level('0', '100000000000', 'upperRoman'), ''.join(fx.numbered(f'Clause text number {n}') for n in range(3)))
        bundle, took = self.read(data)
        self.assertLess(took, 1.0)
        self.assertEqual(bundle['paragraphs'], ['32767. Clause text number 0', '32768. Clause text number 1', '32769. Clause text number 2'])
        self.assertEqual(bundle['numbering_notes'], {'out_of_range': 3})

    def test_letters_far_from_their_start_do_not_grow_the_text(self):
        data = fx.numbered_docx(fx.level('0', '100000000', 'lowerLetter'), ''.join(fx.numbered(f'Clause text number {n}') for n in range(200)))
        bundle, took = self.read(data)
        self.assertLess(took, 1.0)
        self.assertLess(sum(map(len, bundle['paragraphs'])), 200 * 40)
        self.assertEqual(bundle['numbering_notes'], {'out_of_range': 200})

    def test_a_counter_that_passes_words_range_goes_on_in_decimal(self):
        data = fx.numbered_docx(fx.level('0', '32766', 'upperRoman'), ''.join(fx.numbered(f'Clause text number {n}') for n in range(3)))
        bundle, _ = self.read(data)
        self.assertEqual([p.split('.')[0] for p in bundle['paragraphs']], ['MMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMDCCLXVI', 'MMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMDCCLXVII', '32768'])
        self.assertEqual(bundle['numbering_notes'], {'out_of_range': 1})

    def test_a_start_that_is_not_a_number_counts_from_one_in_decimal(self):
        bundle, _ = self.read(fx.numbered_docx(fx.level('0', 'ten', 'lowerLetter'), fx.numbered('Clause text number one')))
        self.assertEqual(bundle['paragraphs'], ['1. Clause text number one'])
        self.assertEqual(bundle['numbering_notes'], {'out_of_range': 1})

    def test_a_level_that_is_not_a_number_is_read_as_level_0_with_a_note(self):
        bundle, _ = self.read(fx.numbered_docx(fx.level('abc', '1', 'decimal'), fx.numbered('Clause text number one', ilvl='abc')))
        self.assertEqual(bundle['paragraphs'], ['1. Clause text number one'])
        self.assertEqual(bundle['numbering_notes'], {'bad_level': 2})

    def test_a_long_level_text_gives_the_plain_number_at_once(self):
        data = fx.numbered_docx(fx.level('0', '1', 'decimal', '%1' * 50000), ''.join(fx.numbered(f'Clause text number {n}') for n in range(1000)))
        bundle, took = self.read(data)
        self.assertLess(took, 1.0)
        self.assertEqual(bundle['paragraphs'][:2], ['1 Clause text number 0', '2 Clause text number 1'])
        self.assertEqual(bundle['numbering_notes'], {'long_text': 1000})

    def test_a_level_text_with_more_than_nine_placeholders_gives_the_plain_number(self):
        bundle, _ = self.read(fx.numbered_docx(fx.level('0', '1', 'decimal', '%1.' * 10), fx.numbered('Clause text number one')))
        self.assertEqual(bundle['paragraphs'], ['1 Clause text number one'])
        self.assertEqual(bundle['numbering_notes'], {'long_text': 1})

    def test_numbers_that_add_too_much_text_refuse_the_file_at_once(self):
        data = fx.numbered_docx(fx.level('0', '32000', 'lowerLetter', '%1' * 9), ''.join(fx.numbered(f'Clause text number {n}') for n in range(1000)))
        began = time.monotonic()
        with lang.speaking('en'), self.assertRaises(DocumentFileError) as refused:
            load_document_file(DOCX, data, keep_figures=True)
        self.assertLess(time.monotonic() - began, 1.0)
        self.assertIn('numbers', str(refused.exception))

    def test_deeply_nested_elements_are_read_without_recursion(self):
        depth = 3000
        body = '<w:customXml>' * depth + '<w:p>' + fx.text_run('Deep clause text') + '</w:p>' + '</w:customXml>' * depth
        bundle, took = self.read(fx.numbered_docx(fx.level('0', '1', 'decimal'), body))
        self.assertLess(took, 1.0)
        self.assertEqual(bundle['paragraphs'], ['Deep clause text'])
        self.assertNotIn('numbering_notes', bundle)

    def test_the_document_page_says_what_was_shown_in_decimal(self):
        with lang.speaking('en'):
            self.assertEqual(document_answers.numbering_text({'out_of_range': 3, 'bad_level': 2}),
                             "3 paragraph numbers outside Word's range (0 to 32767) or not a number, shown as decimal; 2 list levels not 0 to 8, read as level 0")
        with lang.speaking('zh'):
            self.assertIn('十进制', document_answers.numbering_text({'out_of_range': 3}))
        with lang.speaking('en'):
            self.assertIn('shown as the plain number', document_answers.numbering_text({'long_text': 1}))


class ReadingTests(unittest.TestCase):
    def test_an_auto_numbered_clause_keeps_its_number(self):
        read = load_document_file(DOCX, fx.spec_docx())['paragraphs']
        self.assertIn('4. Start-up', read)
        self.assertIn('4.1 ' + fx.CLAUSE_41, read)
        self.assertIn('4.2 ' + fx.CLAUSE_42, read)
        self.assertIn('5.1 ' + fx.CLAUSE_51, read)   # the second level restarts under 5.
        self.assertIn('Modes 1, 5 and 6 are the stopped modes.', read)   # a bullet has no number
        labels = [c['label'] for c in change_walk.clauses(passages(read))]
        self.assertEqual(labels, [None, '4.', '4.1', '4.2', '4.3', '5.', '5.1'])

    def test_a_table_cell_survives_as_a_row(self):
        read = load_document_file(DOCX, fx.spec_docx())['paragraphs']
        for row in fx.TABLE:
            self.assertIn(' | '.join(row), read)
        self.assertNotIn('dose_mode', [p for p in read if p == 'dose_mode'])   # never a cell on its own

    def test_a_document_without_numbering_or_figures_reads_as_before(self):
        read = load_document_file('plain.docx', _without_numbering(fx.spec_docx(figures=False)))['paragraphs']
        self.assertIn(fx.CLAUSE_41, read)   # no number added where Word gives none
        self.assertNotIn('4.1 ' + fx.CLAUSE_41, read)

    def test_png_figures_are_kept_with_their_place_and_emf_is_counted(self):
        bundle = load_document_file(DOCX, fx.spec_docx(), keep_figures=True)
        self.assertIn('4.3 [fig-1]', bundle['paragraphs'])
        self.assertEqual([(f['id'], f['mime'], f['data']) for f in bundle['figures']], [('fig-1', 'image/png', fx.png())])
        self.assertEqual(bundle['figures_skipped'], {'emf_wmf': 1})
        self.assertNotIn('figures', load_document_file(DOCX, fx.spec_docx()))   # the early screen's bundle carries no image bytes

    def test_a_figure_over_the_size_limit_is_counted_not_read(self):
        with mock.patch('ontology_poc_generator.company_documents.MAX_FIGURE_BYTES', 10):
            bundle = load_document_file(DOCX, fx.spec_docx(), keep_figures=True)
        self.assertEqual(bundle['figures'], [])
        self.assertEqual(bundle['figures_skipped'], {'emf_wmf': 1, 'too_large': 1})
        self.assertIn('4.3', bundle['paragraphs'])


def _without_numbering(data: bytes) -> bytes:
    """The same file with every numPr taken out of document.xml: Word gives no number anywhere."""
    import io
    import re
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, 'w') as dst:
        for name in src.namelist():
            body = src.read(name)
            if name == 'word/document.xml':
                body = re.sub(rb'<w:numPr>.*?</w:numPr>', b'', body)
            dst.writestr(name, body)
    return out.getvalue()


class ImageModel(CaseModel):
    """A fake case drafter that reads images: every call's images are kept, as the provider layer was handed them."""
    reads_images = True

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.images = []

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        self.images.append(limits.pop('images', None))
        return super().complete_json(system_prompt=system_prompt, user_prompt=user_prompt, **limits)


FIGURE_CASE = case('The figure shows Priming going on to Dosing', ['4.3'], 'state_transition',
                   [step('pump_state', 'Priming', ['4.3', 'fig-1']), step('flow_rate', '8', ['4.3', 'fig-1'], **{'for': {'value': 3, 'unit': 's'}})],
                   [expect('pump_state', 'Dosing', 'clause', ['4.3', 'fig-1'])])


class WordCase(Case):
    def word(self, model_class=ImageModel, by_clause=None, builders_only=False, report=None, docx: bytes | None = None) -> dict:
        self.model_ = model_class(by_clause or {}, report)
        with mock.patch('tests.test_rule_items.NoModel', lambda: self.model_):
            DosingCase.start(self)   # the dosing workspace, its vocabulary and state map
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('executed-records.csv', RECORDS_TEXT)]}))
        doc = self.ok(self.ann.post('/api/workspace/documents/upload', docx_part(docx or fx.spec_docx(), builders_only=builders_only)))
        self.word_doc = self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']}))
        return self.word_doc

    def draft_word(self, clauses, status=200):
        body = {'document': self.word_doc['id'], 'records': 'executed-records', 'clauses': clauses, 'vocabulary': 'term', 'states': STATES}
        return self.ok(self.ann.post('/api/workspace/case-sets/draft', body, headers=EN), status)


class FigureRouteTests(WordCase):
    def test_the_document_page_carries_the_numbering_note(self):
        doc = self.word(docx=fx.numbered_docx(fx.level('0', '100000000000', 'upperRoman'), fx.numbered('Clause text number one')))
        page = self.ok(self.vera.get('/api/workspace/documents/' + quote(doc['id'], safe=''), headers=EN))
        self.assertEqual(page['numbering_notes'], {'out_of_range': 1})
        self.assertIn('shown as decimal', page['numbering_note'])
        self.assertEqual(page['passages'][0]['text'], '32767. Clause text number one')

    def test_figures_are_listed_with_their_clause_and_served(self):
        doc = self.word()
        page = self.ok(self.vera.get('/api/workspace/documents/' + quote(doc['id'], safe=''), headers=EN))
        self.assertEqual([(f['id'], f['clause'], f['mime']) for f in page['figures']], [('fig-1', '4.3', 'image/png')])
        self.assertEqual(page['figures_skipped'], {'emf_wmf': 1})
        self.assertIn('EMF', page['figures_note'])
        status, headers, body = self.raw_get(self.vera, f'/api/workspace/documents/{quote(doc["id"], safe="")}/figures/fig-1')
        self.assertEqual((status, headers.get('Content-Type'), body), (200, 'image/png', fx.png()))

    def test_a_hidden_document_hides_its_figures(self):
        doc = self.word(builders_only=True)
        missing = self.vera.get('/api/workspace/documents/document:0000000000000000/figures/fig-1')
        hidden = self.vera.get(f'/api/workspace/documents/{quote(doc["id"], safe="")}/figures/fig-1')
        self.assertEqual(hidden, missing)
        self.assertEqual(hidden[0], 404)
        self.assertEqual(self.raw_get(self.bob, f'/api/workspace/documents/{quote(doc["id"], safe="")}/figures/fig-1')[0], 200)   # a builder reads it
        self.assertEqual(self.bob.get(f'/api/workspace/documents/{quote(doc["id"], safe="")}/figures/fig-9')[0], 404)

    def test_the_figure_route_is_in_the_role_table_for_readers(self):
        self.assertEqual(access.required_role('GET', '/api/workspace/documents/document:x/figures/fig-1'), 'viewer')

    def raw_get(self, who, path):
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        request = Request(self.base + path, headers={'Cookie': f'{who.cookie_name}={who.cookie}', 'Accept-Language': 'en'})
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, dict(response.headers), response.read()
        except HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()


class FigureDraftTests(WordCase):
    def test_a_figure_only_clause_yields_a_case_that_cites_the_figure(self):
        report = {'covered': ['4.3'], 'uncovered': [], 'contradictions': [], 'decisions': [], 'not_automatable': [],
                  'figures_read': [{'figure': 'fig-1', 'shows': 'The drawing shows the pump going from Priming to Dosing once the flow holds.'}]}
        self.word(by_clause={'4.3': [FIGURE_CASE]}, report=report)
        made = self.draft_word(['4.3'])['set']
        kept = [c for c in made['cases'] if c['purpose'] == FIGURE_CASE['purpose']]
        self.assertEqual(len(kept), 1, made['refused'])
        self.assertEqual(kept[0]['figures'], [{'id': 'fig-1', 'clause': '4.3'}])
        self.assertEqual(kept[0]['errors'], [])
        self.assertEqual(made['coverage']['covered'], ['4.3'])
        self.assertTrue(made['figures']['read'])
        self.assertEqual(made['figures']['sent'], ['fig-1'])
        self.assertEqual(made['coverage']['figures_read'], [report['figures_read'][0]])
        sent = self.model_.requests[0]
        self.assertEqual(sent['figures'], [{'id': 'fig-1', 'clause': '4.3'}])
        self.assertIn('figures', self.model_.systems[0])
        self.assertEqual([(i['id'], i['mime'], i['data']) for i in self.model_.images[0]], [('fig-1', 'image/png', fx.png())])

    def test_without_an_image_model_drafting_works_and_says_figures_were_not_read(self):
        plain = case('Start edge in Standby enters Priming', ['4.1'], 'state_transition',
                      [step('pump_state', 'Standby', ['4.1']), {'term': 'start_cmd', 'from': '0', 'value': '1', 'sources': ['4.1']}],
                      [expect('pump_state', 'Priming', 'clause', ['4.1'])])
        self.word(model_class=CaseModel, by_clause={'4.1': [plain], '4.3': [FIGURE_CASE]})
        made = self.draft_word(['4.1', '4.3'])['set']
        self.assertFalse(made['figures']['read'])
        self.assertIn('fig-1', made['figures']['says'])
        self.assertIn('not read', made['figures']['says'])
        self.assertTrue(all('images' not in limits for limits in self.model_.limits))
        self.assertTrue(all('figures' not in r for r in self.model_.requests))
        self.assertEqual(next(c for c in made['cases'] if c['purpose'] == plain['purpose'])['errors'], [])
        cited = next(c for c in made['cases'] if c['purpose'] == FIGURE_CASE['purpose'])
        self.assertIn('not_sent', [e['kind'] for e in cited['errors']])
        self.assertTrue(any('fig-1' in e['says'] for e in cited['errors']))

    def test_a_figure_the_document_does_not_have_is_an_error(self):
        wrong = case('Cites a figure that is not there', ['4.3'], 'state_transition', [step('pump_state', 'Priming', ['4.3', 'fig-9'])],
                     [expect('pump_state', 'Dosing', 'clause', ['4.3', 'fig-1'])])
        self.word(by_clause={'4.3': [wrong]})
        made = self.draft_word(['4.3'])['set']
        errors = made['cases'][0]['errors']
        self.assertEqual([e['kind'] for e in errors], ['no_such_figure'])
        self.assertIn('fig-9', errors[0]['says'])


class CitationSupportTests(WordCase):
    def test_a_citation_whose_clause_lacks_the_steps_terms_is_flagged_as_a_note_by_D26(self):
        """4.1 names start_cmd and Standby, never dose_mode or pump_run_cmd. The D26 measurement found no adjudicated citation error among such flags, so
        it stays a note: the case is not failed for it."""
        wrong = case('Dose mode 5 stops the pump', ['4.1'], 'equivalence_class', [step('dose_mode', '5', ['4.1'])],
                     [expect('pump_run_cmd', '0', 'clause', ['4.1'])])
        self.word(by_clause={'4.1': [wrong]})
        drafted = self.draft_word(['4.1'])['set']['cases'][0]
        self.assertEqual(drafted['errors'], [])
        self.assertEqual([n['kind'] for n in drafted['notes']], ['not_mentioned'])
        self.assertIn("cited source 4.1 doesn't mention dose_mode, pump_run_cmd", drafted['notes'][0]['says'])

    def test_names_are_matched_after_normalising_and_by_the_short_description(self):
        """4.2 says "the flow rate" (flow_rate) and 5.1 "the pump run command" (pump_run_cmd, whose vocabulary description is "Pump run command")."""
        right = case('Mode 5 keeps the pump off while the flow holds', ['5.1'], 'equivalence_class',
                     [step('flow_rate', '8', ['4.2']), step('dose_mode', '5', ['5.1'])], [expect('pump_run_cmd', '0', 'clause', ['5.1'])])
        self.word(by_clause={'5.1': [right]})
        drafted = self.draft_word(['4.2', '5.1'])['set']
        kept = next(c for c in drafted['cases'] if c['purpose'] == right['purpose'])
        self.assertEqual(kept['notes'], [])

    def test_a_clause_holding_a_figure_the_case_cites_supports_it(self):
        uncited = case('Priming goes on to Dosing, figure not cited', ['4.3'], 'state_transition', [step('pump_state', 'Priming', ['4.3'])],
                       [expect('pump_state', 'Dosing', 'clause', ['4.3'])])
        self.word(by_clause={'4.3': [FIGURE_CASE, uncited]})
        made = self.draft_word(['4.3'])['set']
        self.assertEqual(next(c for c in made['cases'] if c['purpose'] == FIGURE_CASE['purpose'])['notes'], [])
        notes = next(c for c in made['cases'] if c['purpose'] == uncited['purpose'])['notes']
        self.assertEqual([n['kind'] for n in notes], ['not_checkable'])


FIGURE_WORDS = 'The exits from flushing are drawn below: '
RECORDED = (Path(__file__).parent / 'fixtures' / 'rule-drafter-figure-only-reply.txt').read_text(encoding='utf-8')   # the real model's reply, 2026-12-08


class RuleDrafterFigureTests(WordCase):
    def _items_model(self, content):
        class Items(ImageModel):
            def complete_json(self, *, system_prompt, user_prompt, **limits):
                self.images.append(limits.pop('images', None))
                self.requests.append(json.loads(user_prompt))
                self.systems.append(system_prompt)
                return ModelCompletion(provider='fake', model='fake-rule-drafter', content=content)
        return Items

    def test_the_rule_drafter_sends_the_clauses_figures(self):
        self.word(model_class=self._items_model(json.dumps({'items': []})), docx=fx.spec_docx(figure_words=FIGURE_WORDS))
        body = {'document': self.word_doc['id'], 'clauses': ['4.2', '4.3'], 'vocabulary': 'term', 'states': STATES}
        self.ok(self.ann.post('/api/workspace/rule-items/draft', body, headers=EN))
        self.assertEqual([i['id'] for i in self.model_.images[0]], ['fig-1'])
        self.assertEqual(self.model_.requests[0]['figures'], [{'id': 'fig-1', 'clause': '4.3'}])

    def test_a_clause_that_is_only_a_figure_is_refused_before_the_model_with_a_reason(self):
        # asked, the real model read the figure, quoted "4.3 [fig-1]" (too short to anchor an item) and said so in prose after its JSON: not the agreed JSON
        self.word(model_class=self._items_model(RECORDED))
        body = {'document': self.word_doc['id'], 'clauses': ['4.3'], 'vocabulary': 'term', 'states': STATES}
        refused = self.ok(self.ann.post('/api/workspace/rule-items/draft', body, headers=EN), 409)
        self.assertIn('4.3 holds only a figure, no words to quote', refused['error'])
        self.assertIn('draft its cases', refused['error'])
        self.assertEqual(self.model_.requests, [])   # never asked

    def test_with_other_clauses_the_figure_only_clause_is_listed_as_not_sent(self):
        self.word(model_class=self._items_model(json.dumps({'items': []})))
        body = {'document': self.word_doc['id'], 'clauses': ['4.2', '4.3'], 'vocabulary': 'term', 'states': STATES}
        out = self.ok(self.ann.post('/api/workspace/rule-items/draft', body, headers=EN))
        self.assertEqual([c['id'] for c in self.model_.requests[0]['clauses']], ['4.2'])
        self.assertNotIn('figures', self.model_.requests[0])
        self.assertEqual([f['clauses'] for f in out['failed']], [['4.3']])
        self.assertIn('not sent to the model', out['failed'][0]['reason'])

    def test_the_recorded_reply_is_not_the_agreed_json(self):
        # the parser stays strict: prose after a fenced JSON is refused whole, never mended
        self.word(model_class=self._items_model(RECORDED), docx=fx.spec_docx(figure_words=FIGURE_WORDS))
        body = {'document': self.word_doc['id'], 'clauses': ['4.3'], 'vocabulary': 'term', 'states': STATES}
        refused = self.ok(self.ann.post('/api/workspace/rule-items/draft', body, headers=EN), 502)
        self.assertIn('agreed JSON', refused['error'])


class TemplateFigureTests(unittest.TestCase):
    """A case citing a figure, written into a lab's template (case_template): the verified-clauses cell keeps the clause, and its provenance names the
    figure and its clause; the sources cell names it too."""

    CASE = {'id': 'AI-001', 'purpose': 'Flushing goes to Standby after 30 s of pump_run_cmd 0', 'clauses': ['4.3'], 'backed': ['4.3'], 'method': 'state_transition',
            'steps': ['pump_state=Flushing', 'pump_run_cmd=0'], 'expected': [{'cell': 'pump_state=Standby within 30 s', 'label': 'rule', 'by': ['4.3']}],
            'sources': ['4.3', 'fig-1'], 'errors': [], 'notes': [], 'to_be_confirmed': [], 'figures': [{'id': 'fig-1', 'clause': '4.3'}]}
    SET = {'defaults': {}, 'document': 'doc:spec', 'document_name': 'controller.docx', 'document_version': 1, 'records': None}

    def test_the_clauses_cell_keeps_the_clause_and_its_provenance_names_the_figure(self):
        from ontology_poc_generator import case_template
        with lang.speaking('en'):
            parts = case_template._parts(self.CASE, self.SET, False)
        self.assertEqual(parts['clauses'][:2], ('4.3', 'clause'))
        self.assertIn('cites figure fig-1 (in 4.3)', parts['clauses'][2])
        self.assertIn('fig-1', parts['sources'][0])
        with lang.speaking('zh'):
            self.assertIn('引用了图 fig-1（在 4.3）', case_template._parts(self.CASE, self.SET, False)['clauses'][2])

    def test_a_case_with_no_figure_exports_as_before(self):
        from ontology_poc_generator import case_template
        plain = {k: v for k, v in self.CASE.items() if k != 'figures'}
        with lang.speaking('en'):
            self.assertEqual(case_template._parts(plain, self.SET, False)['clauses'], ('4.3', 'clause', ''))


class GatewayTests(unittest.TestCase):
    def test_images_go_to_the_endpoint_as_image_parts(self):
        sent = []

        class Response:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return self.body

        def opener(request, timeout):
            sent.append(json.loads(request.data))
            return Response(json.dumps({'choices': [{'message': {'content': '{}'}, 'finish_reason': 'stop'}]}).encode())
        gateway = OpenAICompatibleGateway(api_base='https://openrouter.ai/api/v1', api_key='k', model='anthropic/claude-sonnet-5.5', opener=opener)
        self.assertTrue(gateway.reads_images)
        gateway.complete_json(system_prompt='s', user_prompt='{}', images=[{'id': 'fig-1', 'mime': 'image/png', 'data': fx.png()}])
        content = sent[0]['messages'][1]['content']
        self.assertEqual(content[0], {'type': 'text', 'text': '{}'})
        self.assertEqual(content[1], {'type': 'text', 'text': 'Figure fig-1:'})
        self.assertEqual(content[2]['image_url']['url'], 'data:image/png;base64,' + base64.b64encode(fx.png()).decode())
        gateway.complete_json(system_prompt='s', user_prompt='{}')
        self.assertEqual(sent[1]['messages'][1]['content'], '{}')   # no image: the request is as it always was

    def test_which_models_read_images(self):
        deepseek = OpenAICompatibleGateway(api_base='https://api.deepseek.com', api_key='k', model='deepseek-flash')
        self.assertFalse(deepseek.reads_images)
        told = OpenAICompatibleGateway(api_base='https://example.test/v1', api_key='k', model='m', reads_images=True)
        self.assertTrue(told.reads_images)


if __name__ == '__main__':
    unittest.main()
