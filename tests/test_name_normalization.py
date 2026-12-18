"""Name normalization: the rule table of the card (docs of the build) as tests. Every example is written as code points, so what a test says cannot be changed by
an editor's own normalization.

The table, row by row (R1 to R10), and the security review's required changes (S1 to S6):
  R1  canonical equivalents are one name: NFC at write, compared by key()
  R2  case-only twins are twins (a person-chosen name refuses the second)
  R3  compatibility forms (full-width, ligatures, circled digits) are stored as given and compare equal
  R4  a word that mixes Latin with Cyrillic, Armenian, Cherokee, Coptic or Lisu letters is refused in a name a person chooses, kept in a column header
  R5  look-alikes: an all-Cyrillic word that reads as an existing Latin name is a twin of it
  R6  runs of spaces of any width are one space; a header is kept as the file wrote it
  R7  unassigned and private-use characters are refused, apart from emoji and three Han ranges
  R8  format and invisible characters: unchanged (tests/test_name_characters.py)
  R9  machine ids: unchanged
  R10 names already stored are never rewritten, renamed or locked out: an update that keeps a field's value passes, field by field
  S1  a suffix cannot move a held column: exact names are reserved in an update, and a new version that loses or renames a held column is refused
  S2  skeleton: Eta is h, Rho is p, no letter of the map is rewritten, the reserved names are in the set
  S3  the narrowed Han range
  S4  a value that is unchanged in its own field is skipped, never a whole row
  S5  the skeleton map and the decision on l, 1 and 0
  S6  display names, role names and token labels go through the name filter
The key gives the same result on Unicode 14 (Python 3.11) and Unicode 17 (Python 3.15): tests/name_key_unicode14.json holds a digest made on 3.11."""
import base64
import hashlib
import json
import sqlite3
import unicodedata
import unittest
from pathlib import Path

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from ontology_poc_generator import company_sources, name_text
from unittest import mock

from tests.test_app_pages import PageCase
from tests.test_dashboards import BoardCase
from tests.test_sources import COLUMNS, FakeDb, SourceCase
from tests.test_two_person import SigningTestCase
from tests.test_which_ones import Sample

CAFE, CAFE_NFD = 'Caf\u00e9', 'Cafe\u0301'
EN = {'headers': {'Accept-Language': 'en'}}
ZH = {'headers': {'Accept-Language': 'zh'}}
GOLDEN = Path(__file__).resolve().parent / 'name_key_unicode14.json'
ORDERS_CSV = 'id,amount\n1,5\n2,6\n'


def part(filename: str, text: str, **more) -> dict:
    return {'filename': filename, 'content_base64': base64.b64encode(text.encode('utf-8')).decode(), **more}


def type_payload(english: str, name: str, dataset: str = 'orders', columns=('id', 'amount'), **more) -> dict:
    return {'english_name': english, 'name': name, 'dataset': dataset, 'key': [columns[0]], 'properties': [{'column': c} for c in columns], **more}


class Rows:
    """Direct edits of a workspace file, to put a name in it as it was stored before the rule (the service is idle while a test does it)."""

    @staticmethod
    def edit(out, fn):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            fn(conn)
            conn.commit()
        finally:
            conn.close()

    @classmethod
    def type_name(cls, out, english: str, name: str) -> None:
        def go(conn):
            content = json.loads(conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (f'objtype:{english}',)).fetchone()[0])
            content['name'] = name
            conn.execute('UPDATE element_state SET content_json = ? WHERE element_id = ?', (json.dumps(content, ensure_ascii=False, sort_keys=True), f'objtype:{english}'))
        cls.edit(out, go)

    @classmethod
    def property_names(cls, out, english: str, names: dict) -> None:
        def go(conn):
            content = json.loads(conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (f'objtype:{english}',)).fetchone()[0])
            for p in content['properties']:
                p['name'] = names.get(p['column'], p['name'])
            conn.execute('UPDATE element_state SET content_json = ? WHERE element_id = ?', (json.dumps(content, ensure_ascii=False, sort_keys=True), f'objtype:{english}'))
        cls.edit(out, go)

    @classmethod
    def dataset_name(cls, out, was: str, now: str) -> None:
        def go(conn):
            conn.execute('UPDATE dataset SET name = ? WHERE name = ?', (now, was))
            conn.execute('UPDATE current_dataset SET name = ? WHERE name = ?', (now, was))
        cls.edit(out, go)

    @staticmethod
    def columns(out, dataset: str) -> list[str]:
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return [r[0] for r in conn.execute('SELECT c.name FROM "column" c WHERE c.dataset_id = (SELECT dataset_id FROM current_dataset WHERE name = ?) ORDER BY c.position', (dataset,))]
        finally:
            conn.close()

    @staticmethod
    def datasets(out) -> list[str]:
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return sorted(r[0] for r in conn.execute('SELECT name FROM current_dataset'))
        finally:
            conn.close()


# --- the functions themselves (R1 to R7, S2, S3, S5) --------------------------------------------------------------------------------------------------

class StoredFormTests(unittest.TestCase):
    def test_r1_a_name_is_stored_in_nfc(self):
        for given, stored in (('Cafe\u0301', 'Caf\u00e9'), ('\u1112\u1161\u11ab', '\ud55c'), ('\u212b', '\u00c5'), ('\u212a', 'K'), ('\ufa10', '\u585a'),
                              ('q\u0307\u0323', 'q\u0323\u0307')):
            with self.subTest(given=ascii(given)):
                self.assertEqual(name_text.stored_form(given), stored)

    def test_r3_a_compatibility_form_is_stored_as_given(self):
        for given in ('\u8ba2\u5355\uff08\u65b0\uff09', '\uff21\uff22\uff23', '\ufb01le', 'm\u00b2', '\u2460', '\uff76\uff85'):
            with self.subTest(given=ascii(given)):
                self.assertEqual(name_text.stored_form(given), given)

    def test_r6_every_run_of_spaces_is_one_space(self):
        for given, stored in (('Big  lab', 'Big lab'), ('Big\u3000lab', 'Big lab'), ('a\u00a0b', 'a b'), ('  a \t b  ', 'a b')):
            with self.subTest(given=ascii(given)):
                self.assertEqual(name_text.stored_form(given), stored)


class KeyTests(unittest.TestCase):
    def test_r1_to_r3_and_r6_names_that_are_twins_have_one_key_and_other_names_do_not(self):
        twins = (('Caf\u00e9', 'Cafe\u0301'), ('\u1112\u1161\u11ab', '\ud55c'), ('\u212b', '\u00c5'), ('ORDERS', 'Orders'), ('Stra\u00dfe', 'STRASSE'), ('\u0130', 'i\u0307'),
                 ('\uff21BC', 'ABC'), ('\ufb01le', 'file'), ('\u2460', '1'), ('\uff08', '('), ('Big\u3000lab', 'Big lab'), ('Big  lab', 'Big lab'))
        for a, b in twins:
            with self.subTest(a=ascii(a), b=ascii(b)):
                self.assertEqual(name_text.key(a), name_text.key(b))
        for a, b in (('cafe', 'caf\u00e9'), ('Orders', 'Orders 2'), ('Order1', 'Orderi'), ('\u8ba2\u5355', '\u8ba2\u5355 2')):
            with self.subTest(a=ascii(a), b=ascii(b)):
                self.assertNotEqual(name_text.key(a), name_text.key(b))

    def test_the_key_is_idempotent_on_every_scalar_value_and_the_26_single_pass_exceptions_agree(self):
        bad = [c for c in range(0x110000) if not 0xD800 <= c <= 0xDFFF and name_text.key(name_text.key(chr(c))) != name_text.key(chr(c))]
        self.assertEqual(bad, [])
        self.assertEqual(name_text.key('\u0390'), name_text.key('\u1fd3'))
        self.assertEqual(name_text.key('\u01f0'), name_text.key('\u01f0'.upper()))

    def test_the_key_of_every_character_unicode_14_assigns_is_the_same_on_this_python(self):
        """The golden digest was made with Python 3.11 (Unicode 14.0.0) over every code point it assigns; this run (any Python) must give the same digest."""
        golden = json.loads(GOLDEN.read_text())
        digest = hashlib.sha256()
        for first, last in golden['assigned']:
            for c in range(first, last + 1):
                digest.update(f'{c:X}={name_text.key(chr(c))}\n'.encode('utf-8'))
        self.assertEqual(digest.hexdigest(), golden['sha256'], f'Unicode {unicodedata.unidata_version} against the golden of {golden["unicode"]}')


class MixedScriptTests(unittest.TestCase):
    def test_r4_a_word_that_mixes_latin_with_a_look_alike_script_is_refused_naming_the_letter(self):
        for bad, code in (('P\u0430yment', 'U+0430'), ('\u0410bc', 'U+0410'), ('\u041ard', 'U+041A'), ('Or\u0434ers', 'U+0434'), ('a\u0561', 'U+0561'),
                          ('a\u13a0', 'U+13A0'), ('a\u2c81', 'U+2C81'), ('a\ua4ee', 'U+A4EE'), ('Big lab P\u0430yment', 'U+0430')):
            with self.subTest(bad=ascii(bad)):
                self.assertEqual(name_text.mixed_script_refusal(bad), code)
                self.assertEqual(name_text.refused_in_name(bad), code)

    def test_r4_a_name_is_judged_word_by_word(self):
        for good in ('Orders \u8ba2\u5355', '\u0417\u0430\u043a\u0430\u0437 Orders', '\u03bcm', '\u0394t', '\u041f\u0440\u043e\u0434\u0443\u043a\u0442', 'Order1', 'ab\u3042',
                     'ab\u30a2', 'ab\ud55c', 'a-\u0430', 'caf\u00e9'):
            with self.subTest(good=ascii(good)):
                self.assertIsNone(name_text.mixed_script_refusal(good))
                self.assertIsNone(name_text.refused_in_name(good))

    def test_r4_a_header_keeps_the_file_s_words(self):
        self.assertIsNone(name_text.header_refusal('P\u0430yment'))
        self.assertEqual(name_text.header_refusal('a\ue000b'), 'U+E000')


class UnassignedTests(unittest.TestCase):
    def test_r7_unassigned_and_private_use_are_refused_except_emoji_and_the_three_han_ranges(self):
        for bad in ('\ue000', '\u0378', '\ufdd0', '\U000f0000'):
            with self.subTest(bad=ascii(bad)):
                self.assertEqual(name_text.refused_in_name(f'a{bad}b'), f'U+{ord(bad):04X}')
        for good in ('\U0001fae8', '\u9fff', '\u3400', '\u4dbf', '\u2f7ff', '\U0002f000', 'a\U0001fc00b'):
            with self.subTest(good=ascii(good)):
                self.assertIsNone(name_text.refused_in_name(good))

    def test_s3_the_han_exemption_is_only_the_three_blocks_without_decompositions(self):
        for bad in ('\ufa6e', '\u2e9a', '\u2fd6', '\U0002fa20'):   # unassigned in the compatibility ideographs, the radicals and the supplement
            with self.subTest(bad=ascii(bad)):
                self.assertEqual(name_text.refused_in_name(bad), f'U+{ord(bad):04X}')
        self.assertIsNone(name_text.refused_in_name('\ufa10'))   # assigned: a compatibility ideograph is a name, stored as its unified form


class SkeletonTests(unittest.TestCase):
    def test_r5_an_all_cyrillic_word_that_reads_as_a_latin_one_has_its_skeleton(self):
        self.assertEqual(name_text.skeleton('\u0430\u0441\u0435'), name_text.skeleton('ace'))
        self.assertEqual(name_text.skeleton('\u0455ystem'), name_text.skeleton('system'))
        self.assertNotEqual(name_text.skeleton('\u0430\u0431'), name_text.skeleton('ab'))   # be is not a Latin letter: a word alone, with no Latin twin
        self.assertEqual(name_text.skeleton('\u8ba2\u5355'), name_text.key('\u8ba2\u5355'))

    def test_s2_eta_is_h_and_rho_is_p(self):
        self.assertEqual(name_text.skeleton('\u0397'), 'h')
        self.assertEqual(name_text.skeleton('\u03b7'), 'h')
        self.assertEqual(name_text.skeleton('\u03a1'), 'p')
        self.assertEqual(name_text.skeleton('\u03c1'), 'p')
        self.assertNotEqual(name_text.skeleton('\u0397'), name_text.skeleton('n'))
        self.assertEqual(name_text.skeleton('\u0397\u039f'), name_text.skeleton('HO'))

    def test_s5_the_map_never_rewrites_a_target_letter(self):
        table = name_text.SKELETON
        self.assertTrue(table)
        for source, target in table.items():
            with self.subTest(source=ascii(source)):
                self.assertFalse(source.isascii())
                self.assertRegex(target, r'[a-z]')
                self.assertEqual(len(target), 1)
        for letter in 'abcdefghijklmnopqrstuvwxyz0123456789':
            self.assertEqual(name_text.skeleton(letter), letter)
        self.assertNotEqual(name_text.skeleton('Pay'), name_text.skeleton('Pau'))
        self.assertEqual(name_text.skeleton('\u0443'), 'y')
        self.assertEqual(name_text.skeleton('\ua4e1'), 'l')   # Lisu L is an l, not an i

    def test_s5_one_stroke_letters_stay_apart_and_the_test_says_so(self):
        for a, b in (('Invoice', 'lnvoice'), ('Order1', 'Orderi'), ('Order1', 'Orderl'), ('r0', 'ro'), ('1', 'l')):
            with self.subTest(a=a, b=b):
                self.assertNotEqual(name_text.skeleton(a), name_text.skeleton(b))

    def test_a_name_is_a_twin_of_the_first_other_name_that_reads_the_same(self):
        self.assertEqual(name_text.twin('\u0430\u0441\u0435', ['x', 'ace', 'y']), 'ace')
        self.assertEqual(name_text.twin('Cafe\u0301', [CAFE]), CAFE)
        self.assertIsNone(name_text.twin('cafe', [CAFE]))
        self.assertEqual(name_text.twin('\u0455ystem', [*('x',), 'system', 'host']), 'system')


class ResolveTests(unittest.TestCase):
    def test_r10_a_name_is_found_exact_first_then_in_nfc_then_by_its_one_key(self):
        self.assertEqual(name_text.resolve_name('Caf\u00e9', [CAFE_NFD, 'x']), CAFE_NFD)
        self.assertEqual(name_text.resolve_name(CAFE_NFD, [CAFE, CAFE_NFD]), CAFE_NFD)   # exact before anything
        self.assertEqual(name_text.resolve_name('\uff21BC', ['x', 'ABC']), 'ABC')
        self.assertIsNone(name_text.resolve_name('nothing', ['x']))
        self.assertIsNone(name_text.resolve_name('\u0430\u0441\u0435', ['ace']))   # a look-alike is a clash for a new name, not a way to find an old one

    def test_r10_two_stored_names_with_one_key_are_never_picked_between(self):
        with self.assertRaises(name_text.AmbiguousName) as caught:
            name_text.resolve_name('Caf\u00c9', [CAFE, CAFE_NFD])
        self.assertEqual(sorted(caught.exception.names), sorted([CAFE, CAFE_NFD]))


class KeepingTests(unittest.TestCase):
    def test_s4_a_value_passes_only_in_the_field_that_held_it_and_rows_4_and_7_are_kept_the_same_way(self):
        bad_script, bad_char = 'P\u0430yment', 'x\ue000'
        old = {'name': bad_script, 'description': bad_char, 'properties': [{'column': 'c', 'name': bad_char}]}
        with name_text.keeping(old):
            self.assertIsNone(name_text.refused_in_name(bad_script, 'name'))
            self.assertEqual(name_text.refused_in_name(bad_script, 'property:c'), 'U+0430')
            self.assertIsNone(name_text.refused_in_name(bad_char, 'property:c'))
            self.assertEqual(name_text.refused_in_name(bad_char, 'name'), 'U+E000')
            self.assertEqual(name_text.refused_in_name(bad_char, None), 'U+E000')


# --- a person's names, through the service (R1 to R7, R10) ---------------------------------------------------------------------------------------------------

class Service(SigningTestCase):
    def world(self, base, who=('ann',)):
        team = self.people(base, *who, roles={'vera': 'viewer'})
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [part('orders.csv', ORDERS_CSV)]})[0], 200)
        return team

    def types(self, ann) -> list[str]:
        return sorted(t['name'] for t in ann.get('/api/workspace/types')[1]['types'])


class TypeNameTests(Service):
    PAIRS = (('Orders', 'ORDERS'), (CAFE, CAFE_NFD), ('ABC', '\uff21BC'), ('Stra\u00dfe', 'STRASSE'), ('Big lab', 'Big\u3000lab'), ('\u2460x', '1x'), ('\ufb01le', 'file'),
             ('\u0430\u0441\u0435', 'ace'))

    def test_r1_to_r3_r5_r6_the_second_of_two_names_that_read_alike_is_refused_and_not_made(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            for i, (first, second) in enumerate(self.PAIRS):
                with self.subTest(first=ascii(first), second=ascii(second)):
                    self.assertEqual(ann.post('/api/workspace/types', type_payload(f'first{i}', first))[0], 200, first)
                    status, body = ann.post('/api/workspace/types', type_payload(f'second{i}', second), **EN)
                    self.assertEqual(status, 409, body)
                    self.assertNotIn(f'second{i}', [t['id'] for t in ann.get('/api/workspace/types')[1]['types']])

    def test_r1_a_name_is_stored_in_nfc_with_one_space_and_a_compatibility_form_as_given(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            for i, (given, stored) in enumerate(((CAFE_NFD + '  x', CAFE + ' x'), ('\uff21\uff22\uff23', '\uff21\uff22\uff23'), ('Big\u3000lab', 'Big lab'))):
                with self.subTest(given=ascii(given)):
                    self.assertEqual(ann.post('/api/workspace/types', type_payload(f'n{i}', given))[0], 200)
                    self.assertEqual(ann.get(f'/api/workspace/types/n{i}')[1]['name'], stored)

    def test_r9_a_machine_id_is_still_ascii(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/types', type_payload('\uff2frders', 'Wide id'))[0], 400)
            self.assertEqual(ann.post('/api/workspace/types', type_payload('Orders_2', 'Narrow id'))[0], 200)

    def test_r4_a_word_of_two_scripts_is_refused_naming_the_letter_and_the_field_in_both_languages(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            status, body = ann.post('/api/workspace/types', type_payload('t1', 'P\u0430yment'), **EN)
            self.assertEqual(status, 400, body)
            self.assertIn('U+0430', body['error'])
            self.assertIn('name', body['error'].lower())
            status, body = ann.post('/api/workspace/types', type_payload('t1', 'P\u0430yment'), **ZH)
            self.assertEqual((status, 'U+0430' in body['error'], '名称' in body['error']), (400, True, True), body)
            status, body = ann.post('/api/workspace/types', {**type_payload('t1', 'Payment'), 'properties': [{'column': 'id', 'name': 'Or\u0434er'}, {'column': 'amount'}]}, **EN)
            self.assertEqual((status, 'U+0434' in body['error']), (400, True), body)
            for i, good in enumerate(('Orders \u8ba2\u5355', '\u0417\u0430\u043a\u0430\u0437 Orders', '\u03bcm', '\u0394t', '\u041f\u0440\u043e\u0434\u0443\u043a\u0442')):
                self.assertEqual(ann.post('/api/workspace/types', type_payload(f'ok{i}', good))[0], 200, ascii(good))

    def test_r7_an_unassigned_or_private_use_character_is_refused_and_an_emoji_is_not(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            for i, bad in enumerate(('a\ue000', 'a\u0378')):
                status, body = ann.post('/api/workspace/types', type_payload(f't{i}', bad), **EN)
                self.assertEqual(status, 400, body)
                self.assertIn(f'U+{ord(bad[1]):04X}', body['error'])
            self.assertEqual(ann.post('/api/workspace/types', type_payload('emoji', 'Idea \U0001fae8'))[0], 200)

    def test_r2_two_properties_of_one_type_that_read_alike_are_refused(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            for i, (a, b) in enumerate(((CAFE, CAFE_NFD), ('ABC', '\uff21BC'), ('Total', 'TOTAL'))):
                payload = {**type_payload(f'p{i}', f'Type {i}'), 'properties': [{'column': 'id', 'name': a}, {'column': 'amount', 'name': b}]}
                status, body = ann.post('/api/workspace/types', payload, **EN)
                self.assertNotEqual(status, 200, ascii((a, b)))
                self.assertIn(status, (400, 409))

    def test_r10_a_name_stored_before_the_rule_is_never_locked_out_and_never_rewritten(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/types', type_payload('cafe', 'Cafe'))[0], 200)
            Rows.type_name(out, 'cafe', CAFE_NFD)
            shown = ann.get('/api/workspace/types/cafe')[1]
            self.assertEqual(shown['name'], CAFE_NFD)
            status, body = ann.post('/api/workspace/types/update', {**type_payload('cafe', CAFE_NFD, description='now with a description'), 'id': 'cafe', 'version': shown['version']})
            self.assertEqual(status, 200, body)
            self.assertEqual(ann.get('/api/workspace/types/cafe')[1]['name'], CAFE_NFD)   # not rewritten: the bytes are the stored ones
            self.assertEqual(ann.post('/api/workspace/types', type_payload('new_one', CAFE), **EN)[0], 409)   # a new row clashing with it
            self.assertIn(CAFE_NFD, self.types(ann))
            shown = ann.get('/api/workspace/types/cafe')[1]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('cafe', CAFE + ' 2'), 'id': 'cafe', 'version': shown['version']})   # out of the twin: allowed
            self.assertEqual(status, 200, body)
            self.assertEqual(ann.get('/api/workspace/types/cafe')[1]['name'], CAFE + ' 2')

    def test_r10_a_stored_name_alone_by_its_key_may_be_respelled_in_nfc(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/types', type_payload('cafe', 'Cafe'))[0], 200)
            Rows.type_name(out, 'cafe', CAFE_NFD)
            shown = ann.get('/api/workspace/types/cafe')[1]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('cafe', CAFE), 'id': 'cafe', 'version': shown['version']})
            self.assertEqual(status, 200, body)
            self.assertEqual(ann.get('/api/workspace/types/cafe')[1]['name'], CAFE)

    def test_s4_a_kept_name_skips_only_its_own_field_not_the_row(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/types', type_payload('one', CAFE))[0], 200)
            self.assertEqual(ann.post('/api/workspace/types', type_payload('two', 'Cafe two'))[0], 200)
            Rows.type_name(out, 'two', CAFE_NFD)   # two stored rows with one key
            shown = ann.get('/api/workspace/types/two')[1]
            same = {**type_payload('two', CAFE_NFD, description='more'), 'id': 'two', 'version': shown['version']}
            self.assertEqual(ann.post('/api/workspace/types/update', same)[0], 200)   # the name is its own, unchanged: the legacy twin is not hit
            shown = ann.get('/api/workspace/types/two')[1]
            changed = {**same, 'version': shown['version'], 'properties': [{'column': 'id', 'name': 'P\u0430yment'}, {'column': 'amount'}]}
            status, body = ann.post('/api/workspace/types/update', changed, **EN)
            self.assertEqual((status, 'U+0430' in body['error']), (400, True), body)   # a changed property name of the same row is checked in full
            shown = ann.get('/api/workspace/types/one')[1]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('one', CAFE_NFD), 'id': 'one', 'version': shown['version']}, **EN)
            self.assertEqual(status, 200, body)   # respelled in NFD it is the name it already has once stored: no value changes, so nothing is asked
            self.assertEqual(ann.get('/api/workspace/types/one')[1]['name'], CAFE)
            shown = ann.get('/api/workspace/types/two')[1]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('two', CAFE), 'id': 'two', 'version': shown['version']}, **EN)
            self.assertEqual(status, 409, body)   # the legacy twin respelled in NFC would be a new stored value on the key of the other row: checked in full
            Rows.type_name(out, 'two', 'Cafe two')
            shown = ann.get('/api/workspace/types/two')[1]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('two', CAFE), 'id': 'two', 'version': shown['version']}, **EN)
            self.assertEqual(status, 409, body)   # a changed name that clashes is refused

    def test_r10_a_stored_property_pair_that_reads_alike_passes_unchanged_and_a_renamed_one_does_not(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/types', type_payload('pair', 'Pair'))[0], 200)
            Rows.property_names(out, 'pair', {'id': CAFE, 'amount': CAFE_NFD})
            shown = ann.get('/api/workspace/types/pair')[1]
            props = [{'column': 'id', 'name': CAFE}, {'column': 'amount', 'name': CAFE_NFD}]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('pair', 'Pair', description='d'), 'properties': props, 'id': 'pair', 'version': shown['version']})
            self.assertEqual(status, 200, body)
            shown = ann.get('/api/workspace/types/pair')[1]
            props = [{'column': 'id', 'name': CAFE}, {'column': 'amount', 'name': 'Total'}]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('pair', 'Pair'), 'properties': props, 'id': 'pair', 'version': shown['version']})
            self.assertEqual(status, 200, body)

    def test_r10_a_stored_name_with_a_word_of_two_scripts_passes_in_its_own_field_only(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/types', type_payload('mix', 'Mix'))[0], 200)
            Rows.type_name(out, 'mix', 'P\u0430yment')
            shown = ann.get('/api/workspace/types/mix')[1]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('mix', 'P\u0430yment', description='d'), 'id': 'mix', 'version': shown['version']})
            self.assertEqual(status, 200, body)
            shown = ann.get('/api/workspace/types/mix')[1]
            props = [{'column': 'id', 'name': 'P\u0430yment'}, {'column': 'amount'}]   # the same text in another field is new there
            status, body = ann.post('/api/workspace/types/update', {**type_payload('mix', 'P\u0430yment'), 'properties': props, 'id': 'mix', 'version': shown['version']}, **EN)
            self.assertEqual((status, 'U+0430' in body['error']), (400, True), body)

    def test_the_log_chain_still_verifies_after_a_write_that_normalises_and_the_new_line_holds_the_nfc_text(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            ann, admin = team['ann'], team['admin']
            conn = sqlite3.connect(out / 'workspace.sqlite')
            before = conn.execute('SELECT rowid, hash, who, element_id, change, before_json, after_json FROM log ORDER BY rowid').fetchall()
            self.assertEqual(ann.post('/api/workspace/types', type_payload('cafe', CAFE_NFD))[0], 200)
            after = conn.execute('SELECT rowid, hash, who, element_id, change, before_json, after_json FROM log ORDER BY rowid').fetchall()
            conn.close()
            self.assertEqual(after[:len(before)], before)   # every line before is byte-identical
            line = next(r for r in after[len(before):] if r[3] == 'objtype:cafe')
            self.assertIn(CAFE, json.loads(line[6])['content_json'])
            self.assertNotIn(CAFE_NFD, line[6])
            status, verified = admin.get('/api/workspace/audit/verify')
            self.assertEqual((status, verified['breaks']), (200, 0), verified)


class OtherDefinitionTests(Sample):
    """The other kinds that compare names today (a view, a relation, a derived property, a group): the second of two names that read alike is refused."""

    def made(self, base):
        return self.setup(base, view=False, formula=False)

    def test_r1_r2_r3_a_view_a_relation_a_derived_property_and_a_group_refuse_a_twin(self):
        VIEW = {'type': 'order', 'filters': [{'column': '紧急程度', 'op': 'is', 'label': '加急'}]}
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)['ann']
            self.assertEqual(ann.post('/api/workspace/types/views', {**VIEW, 'name': CAFE})[0], 200)
            status, body = ann.post('/api/workspace/types/views', {**VIEW, 'name': CAFE_NFD}, **EN)
            self.assertEqual(status, 409, body)
            self.assertEqual(ann.post('/api/workspace/types/views', {**VIEW, 'name': '\uff21BC'})[0], 200)
            self.assertEqual(ann.post('/api/workspace/types/views', {**VIEW, 'name': 'ABC'}, **EN)[0], 409)
            status, body = ann.post('/api/workspace/types/views', {**VIEW, 'name': 'CAF\u00c9'}, **EN)   # the same name in capitals: a case twin of a view
            self.assertEqual(status, 409, body)
            relation = {'english_name': 'link_a', 'name': CAFE, 'from': 'measure', 'to': 'order', 'cardinality': 'many_to_one', 'from_column': '订单号', 'to_column': '订单号'}
            self.assertEqual(ann.post('/api/workspace/relations', relation)[0], 200)
            status, body = ann.post('/api/workspace/relations', {**relation, 'english_name': 'link_b', 'name': CAFE_NFD}, **EN)
            self.assertEqual(status, 409, body)
            status, body = ann.post('/api/workspace/relations', {**relation, 'english_name': 'link_c', 'name': 'Other', 'reverse_name': CAFE_NFD}, **EN)
            self.assertEqual(status, 409, body)
            derived = {'type': 'order', 'english_name': 'gross_a', 'name': CAFE, 'kind': 'function', 'expression': 'if(金额 > 50000, 1, 0)'}
            self.assertEqual(ann.post('/api/workspace/types/derived', derived)[0], 200)
            status, body = ann.post('/api/workspace/types/derived', {**derived, 'english_name': 'gross_b', 'name': CAFE_NFD}, **EN)
            self.assertEqual(status, 409, body)
            group = {'name': CAFE, 'types': ['order']}
            self.assertEqual(ann.post('/api/workspace/type-groups', group)[0], 200)
            status, body = ann.post('/api/workspace/type-groups', {'name': CAFE.upper(), 'types': ['measure']}, **EN)
            self.assertEqual(status, 409, body)
            status, body = ann.post('/api/workspace/type-groups', {'name': CAFE_NFD, 'types': ['measure']}, **EN)
            self.assertEqual(status, 409, body)

    def test_r2_a_watch_refuses_a_twin_of_a_watch_name(self):
        with self.service(gateway=None) as (base, out):
            ann = self.made(base)['ann']
            watch = {'name': CAFE, 'type': 'order', 'measure': '金额', 'fn': 'sum', 'when': {'op': 'gt', 'value': 0}, 'channel': 'in_app', 'recipients': []}
            self.assertEqual(ann.post('/api/workspace/watches', watch)[0], 200)
            status, body = ann.post('/api/workspace/watches', {**watch, 'name': CAFE_NFD}, **EN)
            self.assertEqual(status, 409, body)


class DatasetNameTests(Service):
    def test_r1_r2_a_second_dataset_whose_name_reads_alike_is_never_made(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part(f'{CAFE}.csv', ORDERS_CSV)]})[0], 200)
            for name in (CAFE_NFD, CAFE.upper(), 'Orders'):
                with self.subTest(name=ascii(name)):
                    status, body = ann.post('/api/workspace/datasets/upload', {'files': [part('x.csv', ORDERS_CSV, name=name)]}, **EN)
                    self.assertEqual(status, 409, body)
                    status, body = ann.post('/api/workspace/datasets/upload', {'files': [part(f'{name}.csv', ORDERS_CSV)]}, **EN)
                    self.assertEqual(status, 409, body)
            self.assertEqual(Rows.datasets(out), [CAFE, 'orders'])

    def test_r1_a_new_dataset_is_stored_under_the_nfc_name_and_a_mac_file_name_finds_the_one_there(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part(f'{CAFE_NFD}.csv', ORDERS_CSV)]})[0], 200)
            self.assertEqual(Rows.datasets(out), [CAFE, 'orders'])
            update = part(f'{CAFE_NFD}.csv', 'id,amount\n1,5\n', target=CAFE_NFD, mode='overwrite')
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [update]})
            self.assertEqual(status, 200, body)
            self.assertEqual((body['results'][0]['name'], body['results'][0]['version']), (CAFE, 2))
            self.assertEqual(Rows.datasets(out), [CAFE, 'orders'])

    def test_r10_a_name_stored_before_the_rule_is_found_by_its_key_and_two_of_one_key_are_asked_which(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            for name in ('one', 'two'):
                self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part(f'{name}.csv', ORDERS_CSV)]})[0], 200)
            Rows.dataset_name(out, 'one', CAFE_NFD)
            update = part('x.csv', 'id,amount\n1,5\n', target=CAFE, mode='overwrite')
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [update]})
            self.assertEqual(status, 200, body)
            self.assertEqual(body['results'][0]['name'], CAFE_NFD)   # the stored spelling is kept
            Rows.dataset_name(out, 'two', CAFE)
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [part('x.csv', 'id,amount\n1,5\n', target='Caf\u00c9', mode='overwrite')]}, **EN)
            self.assertEqual(status, 409, body)
            self.assertIn(CAFE, body['error'])
            self.assertIn(CAFE_NFD, body['error'])
            self.assertEqual(Rows.datasets(out), sorted([CAFE, CAFE_NFD, 'orders']))


class HeaderTests(Service):
    def columns_of(self, ann, out, text: str, name: str = 'h', **more) -> tuple[int, list[str]]:
        status, body = ann.post('/api/workspace/datasets/upload', {'files': [part(f'{name}.csv', text, **more)]}, **EN)
        return status, Rows.columns(out, name) if status == 200 else body

    def test_r1_r2_r3_r6_a_column_that_reads_like_an_earlier_one_gets_the_suffix_and_is_stored_in_nfc(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            for i, (header, expected) in enumerate(((f'id,{CAFE},{CAFE_NFD}', ['id', CAFE, CAFE + '_2']), ('id,ABC,\uff21BC', ['id', 'ABC', '\uff21BC_2']),
                                                  ('id,Big  lab,Big lab', ['id', 'Big  lab', 'Big lab_2']), (f'id,{CAFE_NFD}', ['id', CAFE]), ('id,P\u0430yment', ['id', 'P\u0430yment']))):
                with self.subTest(header=ascii(header)):
                    width = len(header.split(','))
                    status, columns = self.columns_of(ann, out, header + '\n' + ','.join(['1', *['a'] * (width - 1)]) + '\n', f'h{i}')
                    self.assertEqual((status, columns), (200, expected))

    def test_r7_a_header_with_an_unassigned_or_private_use_character_is_refused(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [part('h.csv', 'id,a\ue000b\n1,2\n')]}, **EN)
            self.assertEqual(status, 400, body)
            self.assertIn('U+E000', body['error'])

    def test_a_second_upload_of_the_same_file_changes_no_column_name_of_the_dataset(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            text = f'id,{CAFE},{CAFE_NFD},ABC,\uff21BC\n1,a,b,c,d\n'
            self.assertEqual(self.columns_of(ann, out, text, 'h')[1], ['id', CAFE, CAFE + '_2', 'ABC', '\uff21BC_2'])
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [part('h.csv', text, target='h', mode='overwrite')]})
            self.assertEqual(status, 200, body)
            self.assertEqual(Rows.columns(out, 'h'), ['id', CAFE, CAFE + '_2', 'ABC', '\uff21BC_2'])

    def test_s1_headers_a_dataset_holds_keep_their_exact_names_in_an_update_whatever_comes_first(self):
        self.assertEqual(company_sources._headers(['id', 'salary', 'Salary']), ['id', 'salary', 'Salary_2'])   # a new dataset: the first spelling
        with name_text.keeping(column=['Salary']):
            self.assertEqual(company_sources._headers(['id', 'salary', 'Salary']), ['id', 'salary_2', 'Salary'])
            self.assertEqual(company_sources._headers(['id', '\uff33alary', 'Salary']), ['id', '\uff33alary_2', 'Salary'])


class PullTests(SourceCase):
    def test_r1_a_pulled_column_that_reads_like_an_earlier_one_gets_the_suffix_and_no_value_is_lost(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.db = FakeDb({'t': (['id', CAFE, CAFE_NFD, 'ABC', '\uff21BC'], [('1', 'a', 'b', 'c', 'd')])})
            run = self.ask(team['ann'], 'post', '/api/workspace/sources/pull', {'source': '订单库', 'table': 't', 'name': 'pulled'})[1]['run']
            self.assertEqual(run['status'], 'success', run)
            self.assertEqual(Rows.columns(out, 'pulled'), ['id', CAFE, CAFE + '_2', 'ABC', '\uff21BC_2'])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            table = conn.execute('SELECT table_name FROM dataset WHERE name = ?', ('pulled',)).fetchone()[0]
            row = conn.execute(f'SELECT * FROM "{table}"').fetchone()
            conn.close()
            self.assertEqual(sorted(row), ['1', 'a', 'b', 'c', 'd'])


# --- section 11 item 1: a suffix cannot move a held column ----------------------------------------------------------------------------------------------------

class HeldColumnTests(Service):
    SECRET = 'id,Salary,name\n1,9001,x\n2,9002,y\n'

    def world_with_a_hidden_column(self, base, out):
        team = self.people(base, 'ann', 'vera', roles={'vera': 'viewer'})
        ann, admin, vera = team['ann'], team['admin'], team['vera']
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part('pay.csv', self.SECRET)]})[0], 200)
        self.assertEqual(ann.post('/api/workspace/types', type_payload('pay', 'Pay', 'pay', ('id', 'Salary', 'name')))[0], 200)
        ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        status, body = admin.post('/api/workspace/column-access', {'type': 'pay', 'column': 'Salary', 'visible_to': [ids['ann']]})
        self.assertEqual(status, 200, body)
        return team

    def seen_by(self, vera) -> tuple:
        status, page = vera.get('/api/workspace/datasets/pay')
        objects = vera.get('/api/workspace/types/pay/objects')
        return status, '9001' in json.dumps(page) + json.dumps(objects), '9002' in json.dumps(page) + json.dumps(objects)

    def test_s1_a_decoy_twin_placed_first_leaves_the_limited_reader_with_no_value_before_and_after(self):
        """The end-to-end question of the review: can a limited reader read the hidden values after a new version with a decoy twin? The review's probe found no leak on
        the base (the dataset page stays 404 for her and the objects tab shows no hidden column); this test records that, and must keep passing."""
        with self.service(gateway=None) as (base, out):
            team = self.world_with_a_hidden_column(base, out)
            ann, vera = team['ann'], team['vera']
            before = self.seen_by(vera)
            self.assertEqual(before[1:], (False, False))
            decoy = part('pay.csv', 'id,salary,Salary,name\n1,x1,9001,x\n2,x2,9002,y\n', target='pay', mode='overwrite')
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [decoy]})[0], 200)
            self.assertEqual(self.seen_by(vera), before)

    def test_s1_the_column_that_keeps_the_held_name_is_the_one_spelled_exactly_as_before(self):
        with self.service(gateway=None) as (base, out):
            team = self.world_with_a_hidden_column(base, out)
            decoy = part('pay.csv', 'id,salary,Salary,name\n1,x1,9001,x\n2,x2,9002,y\n', target='pay', mode='overwrite')
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [decoy]})[0], 200)
            self.assertEqual(Rows.columns(out, 'pay'), ['id', 'salary_2', 'Salary', 'name'])

    def test_s1_the_same_holds_for_a_full_width_twin_and_for_an_update_by_key(self):
        with self.service(gateway=None) as (base, out):
            team = self.world_with_a_hidden_column(base, out)
            ann = team['ann']
            decoy = part('pay.csv', 'id,\uff33alary,Salary,name\n1,x1,9001,x\n2,x2,9002,y\n', target='pay', mode='update_by_key', key_columns=['id'])
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [decoy]})
            self.assertEqual(status, 200, body)
            columns = Rows.columns(out, 'pay')
            self.assertIn('Salary', columns)
            self.assertNotIn('\uff33alary', columns)

    def test_s1_a_new_version_in_which_a_held_column_is_lost_or_renamed_is_refused_naming_the_column(self):
        with self.service(gateway=None) as (base, out):
            team = self.world_with_a_hidden_column(base, out)
            ann = team['ann']
            for text in ('id,name\n1,x\n', 'id,Wage,name\n1,9001,x\n', 'id,salary,name\n1,9001,x\n'):
                with self.subTest(file=text.splitlines()[0]):
                    status, body = ann.post('/api/workspace/datasets/upload', {'files': [part('pay.csv', text, target='pay', mode='overwrite')]}, **EN)
                    self.assertEqual(status, 400, body)
                    self.assertIn('Salary', body['error'])
                    self.assertEqual(Rows.columns(out, 'pay'), ['id', 'Salary', 'name'])   # nothing was written
            ok = part('pay.csv', 'id,Salary,name,extra\n1,9001,x,e\n', target='pay', mode='overwrite')   # a column added is no loss
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [ok]})[0], 200)


# --- section 11 item 6: display names, role names and token labels --------------------------------------------------------------------------------------------

class AccountNameTests(Service):
    def test_s6_a_display_name_a_role_name_and_a_token_label_hold_nothing_the_name_filter_refuses(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            admin, ann = team['admin'], team['ann']
            for i, (bad, code) in enumerate((('a\u3164b', 'U+3164'), ('a\u2800b', 'U+2800'), ('a\u034fb', 'U+034F'))):
                with self.subTest(bad=ascii(bad)):
                    status, body = admin.post('/api/users', {'username': f'u{i}', 'display_name': bad, 'role': 'builder', 'password': 'first password 1'}, **EN)
                    self.assertEqual((status, code in body['error']), (400, True), body)
                    status, body = admin.post('/api/users/roles', {'name': bad, 'base': 'viewer', 'caps': []}, **EN)
                    self.assertEqual((status, code in body['error']), (400, True), body)
                    status, body = ann.post('/api/auth/tokens', {'label': bad}, **EN)
                    self.assertEqual((status, code in body['error']), (400, True), body)
            status, body = admin.post('/api/users', {'username': 'ok', 'display_name': 'Ok Person', 'role': 'builder', 'password': 'first password 1'})
            self.assertEqual(status, 200, body)

    def test_s2_a_display_name_that_reads_as_a_reserved_name_is_refused(self):
        with self.service(gateway=None) as (base, out):
            admin = self.world(base)['admin']
            for i, (name, statuses) in enumerate((('\u0455ystem', (400, 409)), ('\u04bb\u043e\u0455\u0442', (409,)), ('SYSTEM', (409,)))):   # the first is refused as a word of two scripts, the second is host in four Cyrillic letters
                status, body = admin.post('/api/users', {'username': f'r{i}', 'display_name': name, 'role': 'builder', 'password': 'first password 1'}, **EN)
                self.assertIn(status, statuses, (name, body))
            status, body = admin.post('/api/users/roles', {'name': 'Reader', 'base': 'viewer', 'caps': []})
            self.assertEqual(status, 200, body)
            status, body = admin.post('/api/users/roles', {'name': 'READER', 'base': 'viewer', 'caps': []}, **EN)
            self.assertEqual(status, 409, body)


class LegacyAccountNameTests(Service):
    def test_s4_s6_a_display_name_and_a_role_name_stored_before_the_filter_pass_unchanged_and_not_in_another_field(self):
        with self.service(gateway=None) as (base, out):
            admin = self.world(base)['admin']
            self.assertEqual(admin.post('/api/users', {'username': 'old', 'display_name': 'Old Person', 'role': 'builder', 'password': 'first password 1'})[0], 200)
            role = admin.post('/api/users/roles', {'name': 'Plain role', 'base': 'viewer', 'caps': []})[1]['role']
            Rows.edit(out, lambda c: (c.execute('UPDATE user SET display_name = ? WHERE username = ?', ('Old\u3164Person', 'old')), c.execute('UPDATE role_def SET name = ? WHERE id = ?', ('Plain\u3164role', role['id']))))
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            same = admin.post('/api/users/update', {'id': ids['old'], 'display_name': 'Old\u3164Person'}, **EN)
            self.assertEqual(same[0], 200, same)
            status, body = admin.post('/api/users/update', {'id': ids['old'], 'display_name': 'New\u3164Person'}, **EN)
            self.assertEqual((status, 'U+3164' in body['error']), (400, True), body)
            status, body = admin.post('/api/users/roles/update', {'id': role['id'], 'version': role['version'], 'name': 'Plain\u3164role', 'caps': ['view']}, **EN)
            self.assertNotEqual(status, 500, body)
            self.assertNotIn('U+3164', json.dumps(body))   # its own name, as it was written: not asked again (a caps problem, if any, is another matter)
            status, body = admin.post('/api/users/roles/update', {'id': role['id'], 'version': role['version'], 'name': 'Other\u3164role'}, **EN)
            self.assertEqual((status, 'U+3164' in body['error']), (400, True), body)


# --- the read-only count of names that already clash (section 6, item 4) ---------------------------------------------------------------------------------------

class OtherNameSitesTests(BoardCase):
    def test_r1_r6_a_board_name_and_a_template_name_are_kept_nfc_with_one_space_and_a_second_of_one_name_is_still_made(self):
        """Boards, templates and scheduled questions have no unique name today (two may be made with one name: the tests of the boards do), so no rule of the table says
        what a twin is for them; they take the stored form only. The report names the gap."""
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            first = self.make(ann, name=CAFE_NFD + '  x')
            self.assertEqual(first['name'], CAFE + ' x')
            self.assertEqual(self.make(ann, name=CAFE + ' x')['name'], CAFE + ' x')
            status, body = ann.post('/api/workspace/report-templates', {'name': 'Big\u3000lab', 'sections': [{'heading': 'Orders', 'query': 'SELECT count(o) FROM (o:订单)'}]})
            self.assertEqual(status, 200, body)
            self.assertEqual(body['name'], 'Big lab')


class SourceNameTests(SourceCase):
    def test_r1_r2_a_second_source_whose_name_reads_like_one_that_exists_is_refused(self):
        with self.service() as (base, out):
            team = self.team(base)   # the first source is named in Chinese
            admin = team['admin']
            base_fields = {'kind': self.KIND, 'host': 'localhost', 'port': 15432, 'database': 'shop', 'username': 'reader', 'password': 'pw'}
            self.assertEqual(admin.post('/api/workspace/sources', {**base_fields, 'name': CAFE})[0], 200)
            for name in (CAFE_NFD, CAFE.upper(), CAFE + ' '):
                status, body = admin.post('/api/workspace/sources', {**base_fields, 'name': name}, headers={'Accept-Language': 'en'})
                self.assertEqual(status, 400, (ascii(name), body))
                self.assertIn('already', body['error'])
            self.assertEqual(admin.post('/api/workspace/sources', {**base_fields, 'name': CAFE_NFD + ' 2'})[0], 200)


class CollisionTests(Service):
    def test_a_workspace_lists_the_groups_of_stored_names_that_share_a_key_per_kind_with_the_count_of_rows(self):
        from ontology_poc_generator.name_collisions import name_collisions
        from ontology_poc_generator.workspace_store import open_workspace
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            for english, name in (('one', 'One'), ('two', 'Two'), ('three', 'Three')):
                self.assertEqual(ann.post('/api/workspace/types', type_payload(english, name))[0], 200)
            Rows.type_name(out, 'one', CAFE)
            Rows.type_name(out, 'two', CAFE_NFD)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                found = name_collisions(conn)
            finally:
                conn.close()
            self.assertEqual(found['type'], {'rows': 3, 'groups': [sorted([CAFE, CAFE_NFD])]})
            self.assertEqual(found['dataset'], {'rows': 1, 'groups': []})


# --- the fix-up round: the target resolved first, held twins, unchanged names, hidden matches, pages, NFD clients, the wording of a 409 -----------------------------

class TargetResolvedTests(HeldColumnTests):
    """F1: the held set and the keeping of an upload are built from the dataset the target means, not from the target as typed."""

    def test_f1_a_target_typed_in_another_case_reserves_the_held_names_as_the_exact_one_does(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world_with_a_hidden_column(base, out)['ann']
            decoy = part('pay.csv', 'id,salary,Salary,name\n1,x1,9001,x\n2,x2,9002,y\n', target='PAY', mode='overwrite')
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [decoy]}, **EN)
            self.assertEqual(status, 200, body)
            self.assertEqual(Rows.columns(out, 'pay'), ['id', 'salary_2', 'Salary', 'name'])

    def test_f1_an_update_by_key_under_a_target_typed_otherwise_updates_the_held_column(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world_with_a_hidden_column(base, out)['ann']
            decoy = part('pay.csv', 'id,salary,Salary\n1,x1,9101\n2,x2,9102\n', target='PAY', mode='update_by_key', key_columns=['id'])
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [decoy]}, **EN)
            self.assertEqual(status, 200, body)
            columns = Rows.columns(out, 'pay')
            self.assertIn('Salary', columns)
            self.assertNotIn('Salary_2', columns)
            self.assertNotIn('Salary_2_2', columns)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            table = conn.execute('SELECT table_name FROM dataset WHERE id = (SELECT dataset_id FROM current_dataset WHERE name = ?)', ('pay',)).fetchone()[0]
            values = sorted(r[0] for r in conn.execute(f'SELECT "Salary" FROM "{table}"'))
            conn.close()
            self.assertEqual(values, ['9101', '9102'])

    def test_f1_a_header_the_dataset_holds_from_before_the_filter_passes_under_a_target_typed_otherwise(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world_with_a_hidden_column(base, out)['ann']
            Rows.edit(out, lambda c: c.execute('UPDATE "column" SET name = ? WHERE name = ? AND dataset_id IN (SELECT id FROM dataset WHERE name = ?)', ('na\u200bme', 'name', 'pay')))
            again = part('pay.csv', 'id,Salary,na\u200bme\n1,9001,x\n', target='PAY', mode='overwrite')
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [again]}, **EN)
            self.assertEqual(status, 200, body)


class HeldTwinsTests(HeldColumnTests):
    """F2: held names are kept by their exact spelling; the key is for new names only."""

    def test_f2_two_held_columns_that_read_alike_can_both_be_overwritten_in_either_order(self):
        with self.service(gateway=None) as (base, out):
            team = self.world_with_a_hidden_column(base, out)
            ann, admin = team['ann'], team['admin']
            added = part('pay.csv', 'id,\uff33alary\n1,w1\n2,w2\n', target='pay', mode='update_by_key', key_columns=['id'])
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [added]})[0], 200)
            self.assertIn('\uff33alary', Rows.columns(out, 'pay'))
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            shown = ann.get('/api/workspace/types/pay')[1]
            props = [{'column': 'id'}, {'column': 'Salary'}, {'column': 'name'}, {'column': '\uff33alary', 'name': 'Wage'}]
            status, body = ann.post('/api/workspace/types/update', {**type_payload('pay', 'Pay', 'pay', ('id', 'Salary', 'name')), 'properties': props, 'id': 'pay', 'version': shown['version']})
            self.assertEqual(status, 200, body)
            status, body = admin.post('/api/workspace/column-access', {'type': 'pay', 'column': '\uff33alary', 'visible_to': [ids['ann']]})
            self.assertEqual(status, 200, body)
            for header in ('id,Salary,\uff33alary,name', 'id,\uff33alary,Salary,name'):
                with self.subTest(header=ascii(header)):
                    file = part('pay.csv', header + '\n1,9001,w1,x\n', target='pay', mode='overwrite')
                    status, body = ann.post('/api/workspace/datasets/upload', {'files': [file]}, **EN)
                    self.assertEqual(status, 200, body)
                    self.assertEqual(sorted(Rows.columns(out, 'pay')), sorted(header.split(',')))

    def test_f2_headers_keep_every_held_name_exactly_and_new_names_are_suffixed_clear_of_them(self):
        with name_text.keeping(column=['Salary', '\uff33alary', 'salary_2']):
            self.assertEqual(company_sources._headers(['id', '\uff33alary', 'Salary']), ['id', '\uff33alary', 'Salary'])
            self.assertEqual(company_sources._headers(['id', 'SALARY', 'Salary']), ['id', 'SALARY_2', 'Salary'])
            self.assertEqual(company_sources._headers(['id', 'Salary', 'salary']), ['id', 'Salary', 'salary_2'])   # the suffix an earlier upload made is the held column it made


class UnchangedTwinTests(Service):
    """F3: a value that is unchanged in its field is not twin-checked, on every kind."""

    def test_f3_a_role_name_stored_before_the_rule_beside_its_twin_is_unchanged_on_an_edit(self):
        with self.service(gateway=None) as (base, out):
            admin = self.world(base)['admin']
            first = admin.post('/api/users/roles', {'name': 'Ops team', 'base': 'viewer', 'caps': []})[1]['role']
            second = admin.post('/api/users/roles', {'name': 'Other team', 'base': 'viewer', 'caps': []})[1]['role']
            Rows.edit(out, lambda c: c.execute('UPDATE role_def SET name = ? WHERE id = ?', ('\uff2fps team', second['id'])))
            caps = admin.get('/api/users/roles')[1]['caps']['viewer'][:1]
            for role in (first, second):
                shown = next(r for r in admin.get('/api/users/roles')[1]['roles'] if r['id'] == role['id'])
                status, body = admin.post('/api/users/roles/update', {'id': role['id'], 'version': shown['version'], 'name': shown['name'], 'caps': caps}, **EN)
                self.assertEqual(status, 200, body)

    def test_f3_a_display_name_stored_before_the_rule_beside_its_twin_is_unchanged_on_an_edit(self):
        with self.service(gateway=None) as (base, out):
            admin = self.world(base)['admin']
            for username, shown in (('one', 'Ops person'), ('two', 'Other person')):
                self.assertEqual(admin.post('/api/users', {'username': username, 'display_name': shown, 'role': 'builder', 'password': 'first password 1'})[0], 200)
            Rows.edit(out, lambda c: c.execute('UPDATE user SET display_name = ? WHERE username = ?', ('\uff2fps person', 'two')))
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            for username, shown in (('one', 'Ops person'), ('two', '\uff2fps person')):
                status, body = admin.post('/api/users/update', {'id': ids[username], 'display_name': shown}, **EN)
                self.assertEqual(status, 200, body)


class UnchangedTwinKindsTests(Sample):
    def test_f3_a_group_view_and_relation_stored_beside_their_twin_are_unchanged_on_an_edit(self):
        VIEW = {'type': 'order', 'filters': [{'column': '紧急程度', 'op': 'is', 'label': '加急'}]}
        with self.service(gateway=None) as (base, out):
            team = self.setup(base, view=False, formula=False)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/type-groups', {'name': 'Ops group', 'types': ['order']})[0], 200)
            self.assertEqual(ann.post('/api/workspace/type-groups', {'name': 'Other group', 'types': ['measure']})[0], 200)
            Rows.edit(out, lambda c: c.execute('UPDATE type_group SET name = ? WHERE name = ?', ('\uff2fps group', 'Other group')))
            groups = {g['name']: g['id'] for g in ann.get('/api/workspace/type-groups')[1]['groups']}
            for name in ('Ops group', '\uff2fps group'):
                status, body = ann.post('/api/workspace/type-groups', {'group': groups[name], 'new_name': name}, **EN)
                self.assertEqual(status, 200, body)
            self.assertEqual(ann.post('/api/workspace/types/views', {**VIEW, 'name': 'Ops view'})[0], 200)
            self.assertEqual(ann.post('/api/workspace/types/views', {**VIEW, 'name': 'Other view'})[0], 200)
            Rows.edit(out, lambda c: c.execute("UPDATE element_state SET element_id = 'objview:\uff2fps view', content_json = replace(content_json, 'Other view', '\uff2fps view') WHERE element_id = 'objview:Other view'"))
            for name in ('Ops view', '\uff2fps view'):
                shown = next(v for v in ann.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == name)
                status, body = ann.post('/api/workspace/types/views/update', {**VIEW, 'name': name, 'id': name, 'version': shown['version'], 'description': 'edited'}, **EN)
                self.assertEqual(status, 200, body)


class HiddenMatchTests(unittest.TestCase):
    """F4: a match the asker may not see is neither listed nor counted."""

    def conn(self, names):
        import tempfile
        from ontology_poc_generator.workspace_store import open_workspace
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(folder, ignore_errors=True))
        conn = open_workspace(Path(folder) / 'w.sqlite')
        self.addCleanup(conn.close)
        for i, name in enumerate(names, 1):
            conn.execute('INSERT INTO current_dataset(name, dataset_id) VALUES (?, ?)', (name, i))
        return conn

    def ask(self, names, hidden, typed, target=True):
        from ontology_poc_generator import workspace_datasets
        from ontology_poc_generator import lang
        conn = self.conn(names)
        token = lang.use('en')
        try:
            with mock.patch.object(workspace_datasets, 'dataset_hidden', lambda c, n, u: n in hidden):
                try:
                    return workspace_datasets._stored_name(conn, name_text.stored_form(typed), typed, target, 'f.csv', {'id': 1, 'role': 'builder'})
                except ValueError as exc:
                    return exc
        finally:
            lang._LANG.reset(token)

    def test_f4_a_multi_match_names_and_counts_only_what_the_asker_sees_and_otherwise_says_nothing_of_datasets(self):
        both = [CAFE, CAFE_NFD]
        for hidden in ({CAFE, CAFE_NFD}, {CAFE}, {CAFE_NFD}):
            with self.subTest(hidden=ascii(sorted(hidden))):
                said = self.ask(both, hidden, 'Caf\u00c9')
                self.assertIsInstance(said, ValueError)
                text = str(said)
                for name in both:
                    self.assertNotIn(name, text)
                self.assertNotIn('()', text)
                self.assertNotIn('(', text)
                self.assertNotRegex(text, r'\b[2-9]\b')
        three = [CAFE, CAFE_NFD, 'CAF\u00c9']
        said = self.ask(three, {'CAF\u00c9'}, 'caf\u00c9')
        self.assertIn(CAFE, str(said))
        self.assertNotIn('CAF\u00c9', str(said))
        self.assertNotIn('3', str(said))

    def test_f4_a_hidden_twin_gets_what_a_hidden_exact_name_gets_and_no_more(self):
        from ontology_poc_generator import workspace_datasets
        said = self.ask([CAFE], {CAFE}, CAFE_NFD, target=False)
        self.assertNotIsInstance(said, workspace_datasets.NameConflict)   # a plain 400, as the hidden exact name gets in _part_jobs
        self.assertEqual(str(said), f'f.csv: there is no dataset named "{name_text.stored_form(CAFE_NFD)}" to write to, and it cannot be created with this name')
        self.assertNotIn(CAFE_NFD, str(said))


class PageNameTests(PageCase):
    SPEC = {'columns': 1, 'components': [{'id': 'busy', 'kind': 'object', 'title': 'Orders', 'type': 'order', 'filters': [{'field': '状态码', 'op': 'eq', 'value': '1'}], 'span': 1}]}

    def test_f5_a_page_name_goes_through_the_name_filter_and_is_stored_nfc_with_one_space(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            ann, vera = team['ann'], team['vera']
            for bad, code in (('Ops\u202eHidden\u2066', 'U+202E'), ('a\u3164b', 'U+3164'), ('Pay\u2028x', 'U+2028'), ('P\u0430yment', 'U+0430')):
                status, body = ann.post('/api/workspace/pages', {'name': bad, 'spec': self.SPEC, 'scope': 'everyone'}, **EN)
                self.assertEqual((status, code in body['error']), (400, True), (ascii(bad), body))
            made = self.page(ann, self.SPEC, name=CAFE_NFD + '  x', scope='everyone')
            self.assertEqual(made['name'], CAFE + ' x')
            self.assertEqual(self.page(ann, self.SPEC, name=CAFE + ' x', scope='everyone')['name'], CAFE + ' x')   # no twin check for pages
            self.assertNotIn('\u202e', json.dumps(vera.get('/api/workspace/pages')[1], ensure_ascii=True).lower())

    def test_f5_a_page_name_stored_before_the_filter_is_unchanged_on_an_edit_and_not_on_a_rename(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            made = self.page(ann, self.SPEC, name='Plain', scope='everyone')
            Rows.edit(out, lambda c: c.execute('UPDATE app_page SET name = ? WHERE id = ?', ('a\u3164b', made['id'])))
            shown = ann.get(f'/api/workspace/pages/{made["id"]}')[1]
            status, body = ann.post('/api/workspace/pages/update', {'id': made['id'], 'version': shown['version'], 'name': 'a\u3164b', 'spec': {**self.SPEC, 'columns': 2}, 'scope': 'everyone'}, **EN)
            self.assertEqual(status, 200, body)
            shown = ann.get(f'/api/workspace/pages/{made["id"]}')[1]
            status, body = ann.post('/api/workspace/pages/update', {'id': made['id'], 'version': shown['version'], 'name': 'c\u3164d', 'spec': self.SPEC, 'scope': 'everyone'}, **EN)
            self.assertEqual(status, 400, body)


class NfdClientTests(Service):
    """L1: an API client that sends decomposed column names finds the column an NFC-stored dataset holds."""

    def test_l1_key_columns_of_an_update_by_key_and_the_columns_of_a_type_are_found_by_key(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part('k.csv', f'{CAFE},v\n1,a\n2,b\n')]})[0], 200)
            self.assertEqual(Rows.columns(out, 'k'), [CAFE, 'v'])
            update = part('k.csv', f'{CAFE_NFD},v\n1,z\n', target='k', mode='update_by_key', key_columns=[CAFE_NFD])
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [update]}, **EN)
            self.assertEqual(status, 200, body)
            self.assertEqual(Rows.columns(out, 'k'), [CAFE, 'v'])
            made = {'english_name': 'kt', 'name': 'K type', 'dataset': 'k', 'key': [CAFE_NFD], 'properties': [{'column': CAFE_NFD}, {'column': 'v'}]}
            status, body = ann.post('/api/workspace/types', made, **EN)
            self.assertEqual(status, 200, body)
            self.assertEqual(ann.get('/api/workspace/types/kt')[1]['key'], [CAFE])
            self.assertEqual([p['column'] for p in ann.get('/api/workspace/types/kt')[1]['properties']], [CAFE, 'v'])

    def test_l1_two_stored_columns_with_one_key_are_a_409_and_never_picked(self):
        from ontology_poc_generator import object_types
        with self.assertRaises(object_types.TypeRefused) as caught:
            object_types._stored_column('Caf\u00c9', {CAFE: {}, CAFE_NFD: {}})
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(object_types._stored_column(CAFE_NFD, {CAFE: {}}), CAFE)
        self.assertEqual(object_types._stored_column('nothing', {CAFE: {}}), 'nothing')


class DifferenceWordingTests(Service):
    def test_l2_the_409_says_how_the_two_names_differ_and_keeps_the_mode_hint(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part(f'{CAFE}.csv', ORDERS_CSV)]})[0], 200)
            for typed, how in ((CAFE_NFD, 'character form'), (CAFE.upper(), 'case'), ('Caf\uff45\u0301', 'width')):
                status, body = ann.post('/api/workspace/datasets/upload', {'files': [part('x.csv', ORDERS_CSV, name=typed)]}, **EN)
                self.assertEqual(status, 409, (ascii(typed), body))
                self.assertIn(how, body['error'])
                self.assertIn('update by key or overwrite', body['error'])
            self.assertEqual(name_text.difference('Big lab', 'Big  lab'), 'spacing')
            self.assertEqual(name_text.difference('\u0430\u0441\u0435', 'ace'), 'look-alike letters')


class LastLowsTests(Service):
    def test_a_suffix_never_lands_on_a_held_column_whose_base_is_not_held_and_a_re_upload_stays_stable(self):
        with name_text.keeping(column=['salary_2']):
            self.assertEqual(company_sources._headers(['id', 'Salary', 'salary']), ['id', 'Salary', 'salary_3'])
        with name_text.keeping(column=['Salary', 'salary_2']):   # the column an earlier upload of this very file made
            self.assertEqual(company_sources._headers(['id', 'Salary', 'salary']), ['id', 'Salary', 'salary_2'])
        with name_text.keeping(column=[CAFE, CAFE + '_2']):
            self.assertEqual(company_sources._headers(['id', CAFE, CAFE_NFD]), ['id', CAFE, CAFE + '_2'])

    def test_an_update_by_key_does_not_write_a_new_twin_into_a_held_column_that_is_not_in_the_file(self):
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part('w.csv', 'id,salary_2\n1,keep\n2,keep\n')]})[0], 200)
            file = part('w.csv', 'id,Salary,salary\n1,a,b\n2,c,d\n', target='w', mode='update_by_key', key_columns=['id'])
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [file]})[0], 200)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            table = conn.execute('SELECT table_name FROM dataset WHERE id = (SELECT dataset_id FROM current_dataset WHERE name = ?)', ('w',)).fetchone()[0]
            kept = sorted(r[0] for r in conn.execute(f'SELECT "salary_2" FROM "{table}"'))
            conn.close()
            self.assertEqual(kept, ['keep', 'keep'])

    def test_an_ambiguous_key_column_names_no_stored_column(self):
        from ontology_poc_generator import workspace_store
        with self.assertRaises(name_text.AmbiguousName) as caught:
            workspace_store._stored_key('Caf\u00c9', {}, [CAFE, CAFE_NFD])
        for name in (CAFE, CAFE_NFD):
            self.assertNotIn(name, str(caught.exception))
        with self.service(gateway=None) as (base, out):
            ann = self.world(base)['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [part('t.csv', 'id,Cafe,v\n1,a,b\n')]})[0], 200)
            Rows.edit(out, lambda c: c.execute('UPDATE "column" SET name = ? WHERE name = ? AND dataset_id IN (SELECT id FROM dataset WHERE name = ?)', (CAFE, 'Cafe', 't')))
            Rows.edit(out, lambda c: c.execute('UPDATE "column" SET name = ? WHERE name = ? AND dataset_id IN (SELECT id FROM dataset WHERE name = ?)', (CAFE_NFD, 'v', 't')))
            file = part('t.csv', 'id,w\n1,z\n', target='t', mode='update_by_key', key_columns=['Caf\u00c9'])
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [file]}, **EN)
            self.assertEqual(status, 409, body)
            self.assertNotIn(CAFE, body['error'])
            self.assertNotIn(CAFE_NFD, body['error'])


class QuoteTests(unittest.TestCase):
    def test_a_full_width_quote_is_never_written_outside_tr_in_the_modules_this_card_made(self):
        import ast
        import re
        src = Path(__file__).resolve().parent.parent / 'src' / 'ontology_poc_generator'
        mark = re.compile('[“”‘’（）]')
        for name in ('name_text', 'name_collisions'):   # the other files are held by test_server_english_workspace_guard
            tree = ast.parse((src / f'{name}.py').read_text(encoding='utf-8'))
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and mark.search(node.value):
                    up, inside = node, False
                    while up in parents:
                        up = parents[up]
                        if isinstance(up, ast.Call) and getattr(up.func, 'id', '') == 'tr' and node in list(ast.walk(up)):
                            inside = True
                            break
                    if not inside and not (isinstance(parents.get(node), ast.Expr)):   # a docstring is not shown
                        self.fail(f'{name}.py line {node.lineno}: {node.value[:40]!r}')


if __name__ == '__main__':
    unittest.main()
