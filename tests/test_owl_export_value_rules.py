"""The confirmed value rules of a type in shapes.ttl: each rule the reader may see is one SHACL Core property shape (a number bound, "not empty", the order of two
dates), a rule marked report only is a warning, and a rule Core SHACL cannot say exactly (a conditional rule, the order of two months) is left out and counted
on the type's shape. pyshacl runs the shapes over objects written here from a table of edge cells, and what it reports is compared, row by row and rule by rule,
with what value_rules itself counts on the same table.

How a cell is written as a value here (the file's header says the same): the cell as it is, without the blanks around it, with the datatype the ontology file
gives its column; an empty cell is no value. The literals are made with normalize=False, since rdflib otherwise rewrites what it can read (１２ becomes 12)."""
import base64
import csv
import hashlib
import io
import json
import logging
import re
import sqlite3
import unittest

from ontology_poc_generator import owl_export, value_rules
from tests.test_owl_export import MADE, OP, ROOT, SchemaCase, graph, pyshacl
from tests.test_workspace_questions import AskModel, cancelled

if pyshacl is not None:
    from rdflib import Graph, Literal, Namespace, RDF, URIRef, XSD
    from rdflib.collection import Collection
    SH = Namespace('http://www.w3.org/ns/shacl#')

COLUMNS = ['发货单号', '数量', '金额', '状态', '备注', '下单日期', '发货日期', '账期', '结算月', '仓库']
RULES = [
    {'column': '备注', 'check': 'not_empty'},
    {'column': '数量', 'check': 'gt', 'value': 0},
    {'column': '数量', 'check': 'le', 'value': 100, 'report_only': True},
    {'column': '金额', 'check': 'ge', 'value': 0.1},
    {'column': '金额', 'check': 'lt', 'value': 1000.5},
    {'column': '金额', 'check': 'between', 'low': 0.0000001, 'high': 999, 'report_only': True},
    {'column': '状态', 'check': 'in_codes'},
    {'column': '发货日期', 'check': 'not_before', 'other': '下单日期'},
    {'column': '结算月', 'check': 'not_before', 'other': '账期'},
    {'column': '备注', 'check': 'when', 'when': [{'column': '状态', 'equals': 'A'}], 'one_of': ['ok', 'fine']},
    {'column': '仓库', 'check': 'when', 'when': [{'column': '状态', 'equals': 'B'}], 'equals': 'east', 'report_only': True},
]
WRITTEN = [0, 1, 2, 3, 4, 5, 7]   # the rules that become a shape of their own; 6 is the code list's sh:in, 8 to 10 are left out
SHIPMENT = {'english_name': 'shipment', 'name': '发货单', 'dataset': '发货单', 'key': ['发货单号'],
            'properties': [{'column': c, **({'enum': True} if c == '状态' else {})} for c in COLUMNS if c != '发货单号'],
            'enums': {'状态': [{'value': 'A', 'label': '已发'}, {'value': 'B', 'label': '待发'}]}, 'rules': RULES}
PLAIN_NUMBER = '^-?[0-9]+(\\.[0-9]+)?$'


def shipment_upload() -> dict:
    """12 rows on which every rule holds."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS)
    writer.writeheader()
    for i in range(12):
        writer.writerow({'发货单号': f'S{i:03d}', '数量': str(i + 1), '金额': f'{i + 1}.5', '状态': 'AB'[i % 2], '备注': 'ok', '下单日期': f'2026-01-{i + 1:02d}',
                         '发货日期': f'2026-01-{i + 3:02d}', '账期': '2026-01', '结算月': '2026-02', '仓库': 'east'})
    return {'filename': '发货单.csv', 'content_base64': base64.b64encode(out.getvalue().encode('utf-8')).decode()}


NUMBERS = [None, '', ' ', '　', '0', '1', '-5', '007', '100', '101', ' 7 ', 'abc', '1e3', '12.', '.5', '+5', '１２', '--1', '1,000']
DECIMALS = [*NUMBERS, '0.1', '0.10000000000000000001', '0.09999999999999999999', '1000.5', '1000.49999999999999999999', '999', '999.0000001', '0.0000001', '0.00000009',
            '3.5', '-0.0', '1' + '0' * 40]
DAYS = [None, '', ' ', '2026-01-05', ' 2026-01-05 ', '2026-01-04', '2026-01-06', '2026-01-05 10:00', '2026-01-05T09:00:00', '2024-02-29']
CODES = [None, '', 'A', 'B', 'C', ' A', 'a']
NOTES = [None, '', '  ', '​', 'ok', ' x ']


def edge_rows() -> list[dict]:
    """Rows that hold and rows that break each written rule: every number cell, every pair of days, every code."""
    rows = []
    for i in range(max(len(DECIMALS), len(DAYS) ** 2)):
        rows.append({'发货单号': f'E{i:03d}', '数量': NUMBERS[i % len(NUMBERS)], '金额': DECIMALS[i % len(DECIMALS)], '状态': CODES[i % len(CODES)], '备注': NOTES[i % len(NOTES)],
                     '下单日期': DAYS[i % len(DAYS)], '发货日期': DAYS[(i // len(DAYS)) % len(DAYS)], '账期': '2026-01', '结算月': '2026-02', '仓库': 'east'})
    return rows


def value_of(cell, kind: str, code: bool = False):
    """The cell as a value of its column, or None for an empty cell."""
    trimmed = (cell or '').strip(value_rules.BLANKS)
    if not trimmed:
        return None
    if code:
        return Literal(cell)   # a code is compared as stored
    if kind in ('integer', 'decimal'):
        return Literal(trimmed, datatype=XSD.integer if kind == 'integer' else XSD.decimal, normalize=False)
    if kind in ('date', 'datetime'):
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', trimmed):
            trimmed += 'T00:00:00'
        elif re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}', trimmed):
            trimmed += ':00'
        return Literal(trimmed.replace(' ', 'T'), datatype=XSD.dateTime, normalize=False)
    return Literal(trimmed)


class RuleCase(SchemaCase):
    def setUp(self):
        super().setUp()
        noisy = logging.getLogger('rdflib.term')   # rdflib logs each literal it cannot read (abc as a number): those cells are here on purpose
        level = noisy.level
        noisy.setLevel(logging.CRITICAL)
        self.addCleanup(noisy.setLevel, level)

    def shipments(self, team, payload=SHIPMENT):
        """The planted world, and a confirmed type 发货单 with its rules: Ann writes it, Bob confirms its meanings and then the type."""
        self.world(team)
        ann, bob = team['ann'], team['bob']
        status, body = ann.post('/api/workspace/datasets/upload', {'files': [shipment_upload()]})
        self.assertEqual(status, 200, body)
        status, body = ann.post('/api/workspace/types', payload)
        self.assertEqual(status, 200, body)
        self.confirm_type(bob, 'shipment', ('状态',))

    def stored(self, out) -> dict:
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return json.loads(conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:shipment'").fetchone()[0])
        finally:
            conn.close()

    def rule_shapes(self, shapes, onto) -> dict:
        """{sentence: property shape} of the shipment shape's property shapes that carry a rule's sentence."""
        node = URIRef('urn:ontopoc:shape/type/shipment')
        self.assertIn((node, SH.targetClass, self.iri_of(onto, 'objtype:shipment')), shapes)
        return {str(shapes.value(p, SH.message)): p for p in shapes.objects(node, SH.property) if shapes.value(p, SH.message) is not None}

    def sentences(self, content) -> list[str]:
        names = {p['column']: p['name'] for p in content['properties']}
        return [value_rules.says(r, names) for r in content['rules']]


class WhatARuleBecomesTests(RuleCase):
    def test_each_kind_of_rule_is_one_property_shape_with_its_sentence_and_report_only_is_a_warning(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.shipments(team)
            made = self.files(out, 'bob')
            onto, shapes = graph(made['ontology.ttl']), graph(made['shapes.ttl'])
            content = self.stored(out)
            self.assertEqual(len(content['rules']), len(RULES))
            said = self.sentences(content)
            found = self.rule_shapes(shapes, onto)
            self.assertEqual(sorted(found), sorted(said[i] for i in WRITTEN))   # one shape per written rule, and none for the others
            shipment = self.iri_of(onto, 'objtype:shipment')
            col = lambda c: self.column(onto, shipment, c)
            facts = lambda i: {(str(p).split('#')[1], o) for p, o in shapes.predicate_objects(found[said[i]]) if p != SH.message}
            pattern = ('pattern', Literal(PLAIN_NUMBER))
            self.assertEqual(facts(0), {('path', col('备注')), ('minCount', Literal(1))})
            self.assertEqual(facts(1), {('path', col('数量')), ('minExclusive', Literal(0)), pattern})
            self.assertEqual(facts(2), {('path', col('数量')), ('maxInclusive', Literal(100)), pattern, ('severity', SH.Warning)})
            self.assertEqual(facts(3), {('path', col('金额')), ('minInclusive', Literal('0.1', datatype=XSD.decimal)), pattern})
            self.assertEqual(facts(4), {('path', col('金额')), ('maxExclusive', Literal('1000.5', datatype=XSD.decimal)), pattern})
            self.assertEqual(facts(5), {('path', col('金额')), ('minInclusive', Literal('0.0000001', datatype=XSD.decimal)), ('maxInclusive', Literal('999', datatype=XSD.decimal)), pattern,
                                        ('severity', SH.Warning)})
            self.assertEqual(facts(7), {('path', col('下单日期')), ('lessThanOrEquals', col('发货日期'))})   # the earlier column is never after the later one
            self.assertIn('"0.0000001"^^xsd:decimal', made['shapes.ttl'])   # a small bound is written out in full: 1e-07 is no xsd:decimal
            self.assertNotIn('e-07"^^', made['shapes.ttl'])
            # the code rule is the code list's own sh:in, written once
            lists = [p for p in shapes.subjects(SH['in'], None)]
            ours = [p for p in lists if shapes.value(p, SH.path) == col('状态')]
            self.assertEqual(len(ours), 1)
            self.assertEqual([str(v) for v in Collection(shapes, shapes.value(ours[0], SH['in']))], ['A', 'B'])
            # what is left out is counted on the type's shape, with why, in both languages; no value of a conditional rule is anywhere in the file
            notes = {c.language: str(c) for c in shapes.objects(URIRef('urn:ontopoc:shape/type/shipment'), URIRef('http://www.w3.org/2000/01/rdf-schema#comment'))}
            self.assertEqual(notes, {'en': owl_export.left_out_note({'when': 2, 'months': 1})[0], 'zh': owl_export.left_out_note({'when': 2, 'months': 1})[1]})
            self.assertIn('2 conditional', notes['en'])
            self.assertIn('1 on the order of two month columns', notes['en'])
            for text in made.values():
                self.assertNotIn('fine', text)
                self.assertNotIn('east', text)
            self.assertFalse([t for t in shapes if str(t[1]).startswith('http://www.w3.org/ns/shacl#') and str(t[1]).split('#')[1] in ('rule', 'sparql', 'condition', 'expression')])
            for note in owl_export.RULES_NOTE:
                self.assertIn(note, made['shapes.ttl'])
            self.assertEqual(self.files(out, 'bob'), made)   # the same bytes when made again
            self.assertEqual(self.files(out, 'vera'), made)   # a viewer may read the same rules

    def test_the_pages_say_what_the_file_says_about_rules(self):
        self.assertIn(owl_export.RULES_NOTE[0], (ROOT / 'docs/STANDARDS.en.md').read_text(encoding='utf-8'))
        self.assertIn(owl_export.RULES_NOTE[1], (ROOT / 'docs/STANDARDS.md').read_text(encoding='utf-8'))

    def test_a_workspace_without_rules_gets_the_shapes_it_got_before(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)
            made = self.files(out, 'bob')
            for word in ('sh:message', 'sh:severity', 'sh:pattern', 'sh:lessThan', 'rdfs:comment', *owl_export.RULES_NOTE):
                self.assertNotIn(word, made['shapes.ttl'])
            self.assertEqual(hashlib.sha256(made['shapes.ttl'].encode('utf-8')).hexdigest()[:16], '2a5f711b904e8b1c')   # what main (a222558c) wrote for this world at MADE


class WhatPyshaclReportsTests(RuleCase):
    def reported(self, shapes, data) -> tuple[dict, dict]:
        """({sentence: keys of the objects reported under it}, {sentence: severities}) for the rule shapes, and under 'codes' what the code list reports."""
        _, report, _ = pyshacl.validate(data, shacl_graph=shapes, inference='none')
        keys, severities = {}, {}
        for result in report.subjects(RDF.type, SH.ValidationResult):
            component = str(report.value(result, SH.sourceConstraintComponent)).split('#')[1]
            under = [str(m) for m in report.objects(result, SH.resultMessage)] if component != 'InConstraintComponent' else ['codes']
            for sentence in under:
                keys.setdefault(sentence, set()).add(str(report.value(result, SH.focusNode)).rsplit('/', 1)[1])
                severities.setdefault(sentence, set()).add(str(report.value(result, SH.resultSeverity)).split('#')[1])
        return keys, severities

    def test_pyshacl_reports_for_each_rule_the_rows_value_rules_counts_and_report_only_rows_as_warnings(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.shipments(team)
            made = self.files(out, 'bob')
            onto, shapes = graph(made['ontology.ttl']), graph(made['shapes.ttl'])
            content = self.stored(out)
            kinds = {p['column']: p['type'] for p in content['properties']}
            self.assertEqual([kinds[c] for c in ('数量', '金额', '下单日期', '发货日期', '账期')], ['integer', 'decimal', 'date', 'date', 'month'])
            rows = edge_rows()
            # value_rules' own verdicts on these rows
            conn = sqlite3.connect(':memory:')
            conn.execute(f'CREATE TABLE t ({", ".join(chr(34) + c + chr(34) + " TEXT" for c in COLUMNS)})')
            conn.executemany(f'INSERT INTO t VALUES ({", ".join("?" * len(COLUMNS))})', [[r[c] for c in COLUMNS] for r in rows])
            verdicts = value_rules.run(conn, 't', content['rules'], kinds, {'状态': ['A', 'B']}, ['发货单号'], examples=len(rows))
            conn.close()
            broken = [{k[0] for k in v['examples']} for v in verdicts['rules']]
            # the same rows as objects
            shipment = self.iri_of(onto, 'objtype:shipment')
            data = Graph()
            for r in rows:
                node = URIRef(f'urn:test:shipment/{r["发货单号"]}')
                data.add((node, RDF.type, shipment))
                for c in COLUMNS:
                    value = value_of(r[c], kinds.get(c, 'text'), code=c == '状态')
                    if value is not None:
                        data.add((node, self.column(onto, shipment, c), value))
            keys, severities = self.reported(shapes, data)
            said = self.sentences(content)
            for i in WRITTEN:
                self.assertTrue(broken[i] and len(broken[i]) < len(rows), said[i])   # some rows break it and some hold it
                self.assertEqual(keys.get(said[i], set()), broken[i], said[i])
                self.assertEqual(severities[said[i]], {'Warning' if content['rules'][i].get('report_only') else 'Violation'}, said[i])
            self.assertEqual(keys['codes'], broken[6])
            self.assertEqual(set(keys), {said[i] for i in WRITTEN} | {'codes'})   # nothing else is reported: the key is filled and not repeated

    def test_a_date_that_is_not_real_is_never_passed_quietly(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.shipments(team)
            made = self.files(out, 'bob')
            onto, shapes = graph(made['ontology.ttl']), graph(made['shapes.ttl'])
            shipment = self.iri_of(onto, 'objtype:shipment')
            data = Graph()
            node = URIRef('urn:test:shipment/X1')
            data += [(node, RDF.type, shipment), (node, self.column(onto, shipment, '发货单号'), Literal('X1')), (node, self.column(onto, shipment, '备注'), Literal('ok')),
                     (node, self.column(onto, shipment, '下单日期'), Literal('2026-01-05T00:00:00', datatype=XSD.dateTime)),
                     (node, self.column(onto, shipment, '发货日期'), Literal('2026-02-30T00:00:00', datatype=XSD.dateTime, normalize=False))]
            try:   # SHACL says values that cannot be compared are reported; pyshacl 0.40.2 stops with an error instead. Either way the object does not pass.
                keys, _ = self.reported(shapes, data)
            except Exception:
                return
            self.assertEqual(keys.get(self.sentences(self.stored(out))[7]), {'X1'})


class WhoReadsWhichRuleTests(RuleCase):
    def test_a_rule_on_a_column_kept_from_a_person_is_absent_and_not_counted_as_if_the_type_never_had_it(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.shipments(team)
            admin = team['admin']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            for column in ('仓库', '金额'):
                self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'shipment', 'column': column, 'visible_to': [ids['ann']]})[0], 200)
            ann_file, made = self.files(out, 'ann'), self.files(out, 'bob')
            note = lambda text: {str(c) for c in graph(text).objects(URIRef('urn:ontopoc:shape/type/shipment'), URIRef('http://www.w3.org/2000/01/rdf-schema#comment'))}
            self.assertEqual(note(ann_file['shapes.ttl']), set(owl_export.left_out_note({'when': 2, 'months': 1})))
            self.assertEqual(note(made['shapes.ttl']), set(owl_export.left_out_note({'when': 1, 'months': 1})))   # the conditional rule on 仓库 is not Bob's to count
            self.assertNotIn('1000.5', made['shapes.ttl'])   # nor are the bounds on 金额 his to read
            self.assertIn('1000.5', ann_file['shapes.ttl'])

            def drop(conn):
                (content,) = conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:shipment'").fetchone()
                c = json.loads(content)
                c['properties'] = [p for p in c['properties'] if p['column'] not in ('仓库', '金额')]
                c['rules'] = [r for r in c['rules'] if not value_rules.columns_of(r) & {'仓库', '金额'}]
                conn.execute("UPDATE element_state SET content_json = ? WHERE element_id = 'objtype:shipment'", (json.dumps(c, ensure_ascii=False),))
                conn.execute("DELETE FROM column_access")
            self.assertEqual(made, self.files(out, 'bob', self.without(out, set(), drop)))

    def test_a_type_with_rules_that_waits_is_absent_with_its_rules(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.shipments(team)
            ann = team['ann']
            before = self.files(out, 'bob')
            self.assertIn('sh:minExclusive', before['shapes.ttl'])
            page = ann.get('/api/workspace/types/shipment')[1]
            status, body = ann.post('/api/workspace/types/update', {**SHIPMENT, 'id': 'shipment', 'version': page['version'], 'rules': [*RULES, {'column': '数量', 'check': 'lt', 'value': 5000}]})
            self.assertEqual(status, 200, body)
            after = self.files(out, 'bob')   # the type was changed and waits for a second person: neither the new rule nor the old ones are in the file
            for word in ('shipment', 'sh:minExclusive', '5000', 'sh:message', *owl_export.RULES_NOTE):
                self.assertNotIn(word, after['shapes.ttl'])


if __name__ == '__main__':
    unittest.main()
