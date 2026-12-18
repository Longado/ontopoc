"""Which characters a name or a description may hold. A name (what people pick among) refuses control characters, the bidi embeddings, overrides and isolates
(U+202A-U+202E, U+2066-U+2069) and the invisible spacers that make two names look alike (U+200B, U+2060, U+FEFF, U+00AD, U+180E and the Hangul and Halfwidth
fillers); it lets through what scripts and emoji need (ZWNJ, ZWJ, LRM and RLM, variation selectors, tag sequences, U+0600, U+061C). A description refuses only
control characters and the bidi class. The refusal names the character as U+XXXX and the field."""
import unittest

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from tests.test_downloads import NAMED, ORDERS, Downloads, part

PERSIAN = '\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645'                                   # می‌خواهم: a ZWNJ inside the word
HINDI = '\u0915\u094d\u200d\u0937 \u0915\u094d\u200c\u0937'                                      # a ZWJ and a ZWNJ after a virama
FAMILY = 'Family \U0001f468\u200d\U0001f469\u200d\U0001f467'                                       # an emoji ZWJ sequence
FLAG = 'Scotland \U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f'          # a flag tag sequence
IVS = '\u8466\U000e0100 City'                                                                      # a Japanese name with an ideographic variation selector
SCRIPT_CF = 'H\u0600\u061c l\u200e r\u200f k\u17b4b'   # script-specific Cf, LRM, RLM
ACCEPTED = (PERSIAN, HINDI, FAMILY, FLAG, IVS, SCRIPT_CF)
REFUSED = (('x\u202ey', 'U+202E'), ('a\u200bb', 'U+200B'), ('\u2066x\u2069', 'U+2066'), ('a\u2060b', 'U+2060'), ('a\ufeffb', 'U+FEFF'), ('a\u00adb', 'U+00AD'),
           ('a\u180eb', 'U+180E'), ('a\u3164b', 'U+3164'), ('a\uffa0b', 'U+FFA0'), ('a\u1160b', 'U+1160'), ('a\x01b', 'U+0001'))


class NameCharacterTests(Downloads):
    def made(self, base):
        return self.setup(base, view=False)['ann']

    def test_a_type_name_takes_the_characters_scripts_and_emoji_need(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)
            for i, good in enumerate(ACCEPTED):
                with self.subTest(name=good.encode('unicode_escape')):
                    status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': f'order{i + 10}', 'name': good})
                    self.assertEqual(status, 200, body)

    def test_a_property_name_and_a_dataset_name_take_them_too(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)
            props = [{**NAMED['properties'][0], 'name': PERSIAN}, *NAMED['properties'][1:]]
            self.assertEqual(ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order20', 'name': 'Orders 20', 'properties': props})[0], 200)
            upload = {'files': [{**part('more.csv', ORDERS[:3]), 'name': HINDI}]}
            self.assertEqual(ann.post('/api/workspace/datasets/upload', upload)[0], 200)

    def test_a_name_that_can_be_spoofed_is_refused_naming_the_character_and_the_field(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)
            for bad, code in REFUSED:
                with self.subTest(name=bad.encode('unicode_escape')):
                    status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order30', 'name': bad}, headers={'Accept-Language': 'en'})
                    self.assertEqual(status, 400, body)
                    self.assertIn(code, body['error'])
                    self.assertIn('name', body['error'].lower())
                    status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order30', 'name': bad}, headers={'Accept-Language': 'zh'})
                    self.assertEqual((status, code in body['error'], '名称' in body['error']), (400, True, True), body)

    def test_a_description_refuses_only_control_and_bidi_characters(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)
            status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order40', 'name': 'Orders 40', 'description': 'x\u202ey'}, headers={'Accept-Language': 'en'})
            self.assertEqual(status, 400, body)
            self.assertIn('U+202E', body['error'])
            self.assertIn('description', body['error'].lower())
            status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order40', 'name': 'Orders 40', 'description': 'a\x01b'})
            self.assertEqual(status, 400, body)
            for i, good in enumerate((PERSIAN, HINDI, FAMILY, 'a\u200bb\u2060c\ufeff')):   # prose may hold what a name may not, but the bidi class
                with self.subTest(description=good.encode('unicode_escape')):
                    status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': f'order4{i + 1}', 'name': f'Orders 4{i + 1}', 'description': good})
                    self.assertEqual(status, 200, body)

    def test_a_board_name_and_a_component_title_go_through_the_name_check(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)
            spec = lambda title: {'components': [{'id': 'c1', 'title': title, 'query': {'type': 'order'}, 'chart': {'kind': 'number', 'fn': 'count'}}], 'filters': []}
            for bad, code in REFUSED[:3]:
                with self.subTest(board=bad.encode('unicode_escape')):
                    status, body = ann.post('/api/workspace/dashboards', {'name': bad, 'spec': spec('Orders')}, headers={'Accept-Language': 'en'})
                    self.assertEqual(status, 400, body)
                    self.assertIn(code, body['error'])
                    status, body = ann.post('/api/workspace/dashboards', {'name': 'Board', 'spec': spec(bad)}, headers={'Accept-Language': 'en'})
                    self.assertEqual(status, 400, body)
                    self.assertIn(code, body['error'])
            self.assertEqual(ann.post('/api/workspace/dashboards', {'name': PERSIAN, 'spec': spec(FAMILY)})[0], 200)

    def test_a_type_group_name_takes_a_joiner_and_refuses_the_spoofing_characters(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)
            self.assertEqual(ann.post('/api/workspace/type-groups', {'name': PERSIAN, 'types': ['order']})[0], 200)
            for bad, code in REFUSED[:3]:
                status, body = ann.post('/api/workspace/type-groups', {'name': bad, 'types': ['order']}, headers={'Accept-Language': 'en'})
                self.assertEqual(status, 400, body)

    def test_a_csv_column_header_goes_through_the_name_check(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)
            for i, (bad, code) in enumerate(REFUSED[:3]):
                with self.subTest(header=bad.encode('unicode_escape')):
                    rows = [{bad: row['订单号'], '金额': row['金额']} for row in ORDERS[:3]]
                    status, body = ann.post('/api/workspace/datasets/upload', {'files': [{**part('hdr.csv', rows), 'name': f'hdr{i}'}]}, headers={'Accept-Language': 'en'})
                    self.assertEqual(status, 400, body)
                    self.assertIn(code, body['error'])
            rows = [{PERSIAN: row['订单号'], '金额': row['金额']} for row in ORDERS[:3]]
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [{**part('ok.csv', rows), 'name': 'okheaders'}]})[0], 200)


class OtherNameEntryTests(unittest.TestCase):
    """The other places a person types a name: a published function's name, a case template's name and a data source's name refuse what a type's name refuses."""

    def test_a_function_name_and_a_template_name_refuse_a_bidi_override_and_a_description_too(self):
        from ontology_poc_generator import case_template, published_functions
        for bad in ('x\u202ey', 'a\u200bb', '\u2066x\u2069'):
            with self.subTest(name=bad.encode('unicode_escape')):
                with self.assertRaises(published_functions.FunctionRefused):
                    published_functions._line(bad, 80, '名称', 'The name')
                if bad != 'a\u200bb':   # prose refuses the bidi class only
                    with self.assertRaises(published_functions.FunctionRefused):
                        published_functions._line(bad, 80, '说明', 'The description', required=False, prose=True)
                with self.assertRaises(case_template.TemplateRefused):
                    case_template._line(bad, 80)
        self.assertEqual(published_functions._line(PERSIAN, 80, '名称', 'The name'), PERSIAN)
        self.assertEqual(published_functions._line('a\u200bb', 80, '说明', 'The description', required=False, prose=True), 'a\u200bb')
        self.assertEqual(case_template._line(HINDI, 80), HINDI)

    def test_a_source_name_refuses_a_bidi_override(self):
        from ontology_poc_generator import workspace_sources
        for bad in ('x\u202ey', 'a\u200bb'):
            with self.assertRaises(ValueError) as caught:
                workspace_sources.create_source(None, {'name': bad, 'kind': 'rest'}, None)
            self.assertIn('U+', str(caught.exception))


class JoinerContextTests(unittest.TestCase):
    """A ZWNJ or ZWJ in a name stands only after a character of a script that uses it (or an emoji); after ASCII or Latin text, or at the start, it only makes two
    names look alike. A variation selector after ASCII stands only after a keycap base (0-9, #, *)."""

    def test_a_joiner_after_latin_text_or_at_the_start_is_refused(self):
        from ontology_poc_generator.name_text import refused_in_name
        for bad, code in (('Caf\u200d\u00e9', 'U+200D'), ('a\u200cb', 'U+200C'), ('\u200dab', 'U+200D'), ('\u00e9\u200cx', 'U+200C'), ('e\u0301\u200dx', 'U+200D'),
                          ('a\ufe0f', 'U+FE0F'), ('a\U000e0100', 'U+E0100'), ('1 \u200d', 'U+200D')):
            with self.subTest(name=bad.encode('unicode_escape')):
                self.assertEqual(refused_in_name(bad), code)

    def test_a_joiner_after_a_script_that_uses_it_or_an_emoji_is_kept(self):
        from ontology_poc_generator.name_text import refused_in_name
        for good in (PERSIAN, HINDI, FAMILY, FLAG, IVS, '1\ufe0f\u20e3', '#\ufe0f\u20e3', '*\ufe0f\u20e3', '\u2764\ufe0f\u200d\U0001f525', '\U0001f469\U0001f3fd\u200d\U0001f4bb',
                     '\u1780\u17d2\u200d\u1799', '\u0d9a\u0dca\u200d\u0dbb'):
            with self.subTest(name=good.encode('unicode_escape')):
                self.assertIsNone(refused_in_name(good))



if __name__ == '__main__':
    unittest.main()
