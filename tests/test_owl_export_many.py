"""C2 in the OWL and SHACL export: a confirmed many-to-many relation is an object property with no count on either side (an article with two tags and a tag on
two articles conform), its link dataset is said in an rdfs:comment, and a relation on several column pairs says its columns in text, as no OWL or SHACL Core
axiom says which columns a relation joins on. A single-key relation is written as before: functional for many to one, inverse-functional and sh:maxCount 1
on the "to" side for one to many, both for one to one, with no comment of its own. The objects checked are written in the test, never the data."""
from datetime import datetime, timezone
import unittest

from ontology_poc_generator import owl_export
from ontology_poc_generator.accounts import get_user
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_relations_many import IN_SLOT, ORDER, ORDERS, LINE, LINES, HAS_LINE, ManyCase, PARCEL, PARCELS, SLOT, SLOTS, table

try:
    import pyshacl
    from rdflib import Graph, Literal, RDF, RDFS, URIRef
    from rdflib.namespace import OWL
except ImportError:   # the `check` extra is not installed
    pyshacl = None

MADE = datetime(2026, 11, 22, 8, 0, 0, tzinfo=timezone.utc)
OP = 'urn:ontopoc:vocab:'


@unittest.skipIf(pyshacl is None, 'rdflib and pyshacl come with the check extra')
class ManyExportTests(ManyCase):
    def files(self, out, username='bob'):
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            (user_id,) = conn.execute('SELECT id FROM user WHERE username = ?', (username,)).fetchone()
            made = owl_export.files(conn, get_user(conn, user_id), now=MADE)
        finally:
            conn.close()
        onto, shapes = Graph(), Graph()
        onto.parse(data=made['ontology.ttl'], format='turtle')
        shapes.parse(data=made['shapes.ttl'], format='turtle')
        return made, onto, shapes

    def iri_of(self, g, definition_id):
        found = list(g.subjects(URIRef(OP + 'definitionId'), Literal(definition_id)))
        self.assertEqual(len(found), 1, definition_id)
        return found[0]

    def column(self, g, type_iri, column):
        found = [p for p in g.subjects(RDFS.domain, type_iri) if (p, URIRef(OP + 'column'), Literal(column)) in g]
        self.assertEqual(len(found), 1, column)
        return found[0]

    def objects(self, onto, kinds: dict, links: list[tuple[str, str]], relation: str):
        """{type id: {object name: {column: value}}} and the links between them, written with the names the ontology file gives."""
        g = Graph()
        nodes = {}
        for type_id, objects in kinds.items():
            cls = self.iri_of(onto, type_id)
            for name, cells in objects.items():
                nodes[name] = URIRef(f'urn:test:{name}')
                g.add((nodes[name], RDF.type, cls))
                for column, value in cells.items():
                    g.add((nodes[name], self.column(onto, cls, column), Literal(value)))
        prop = self.iri_of(onto, relation)
        for a, b in links:
            g.add((nodes[a], prop, nodes[b]))
        return g

    def test_an_object_with_two_links_on_a_many_to_many_relation_conforms_and_the_link_dataset_is_said(self):
        with self.service(gateway=None) as (base, out):
            team = self.tagged(base)
            self.confirm(team, 'article_tag')
            made, onto, shapes = self.files(out)
            relation = self.iri_of(onto, 'relation:article_tag')
            kinds = set(onto.objects(relation, RDF.type))
            self.assertIn(OWL.ObjectProperty, kinds)
            self.assertNotIn(OWL.FunctionalProperty, kinds)
            self.assertNotIn(OWL.InverseFunctionalProperty, kinds)
            data = self.objects(onto, {'objtype:article': {'A1': {'id': 'A1'}, 'A2': {'id': 'A2'}}, 'objtype:tag': {'T1': {'tag': 'T1'}, 'T2': {'tag': 'T2'}}},
                                [('A1', 'T1'), ('A1', 'T2'), ('A2', 'T1')], 'relation:article_tag')   # A1 has two tags, T1 is on two articles
            conforms, _, text = pyshacl.validate(data, shacl_graph=shapes, inference='none')
            self.assertTrue(conforms, text)
            wrong = self.objects(onto, {'objtype:article': {'A1': {'id': 'A1'}}, 'objtype:tag': {'T1': {'tag': 'T1'}}}, [('A1', 'A1')], 'relation:article_tag')
            self.assertFalse(pyshacl.validate(wrong, shacl_graph=shapes, inference='none')[0])   # the type check stays: an article is not a tag
            comments = ' '.join(str(c) for c in onto.objects(relation, RDFS.comment))
            self.assertIn('article_tags', comments)

    def test_a_relation_on_two_column_pairs_says_its_columns_in_text_and_keeps_its_cardinality(self):
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('slots', SLOTS), table('parcels', PARCELS)], [SLOT, PARCEL])
            self.propose(team, IN_SLOT)
            self.confirm(team, 'parcel_slot')
            made, onto, shapes = self.files(out)
            relation = self.iri_of(onto, 'relation:parcel_slot')
            self.assertIn(OWL.FunctionalProperty, set(onto.objects(relation, RDF.type)))
            comments = ' '.join(str(c) for c in onto.objects(relation, RDFS.comment))
            self.assertIn('site + slot', comments)
            two = self.objects(onto, {'objtype:parcel': {'P1': {'parcel': 'P1'}}, 'objtype:slot': {'N1': {'site': 'N', 'slot': '1'}, 'N2': {'site': 'N', 'slot': '2'}}},
                               [('P1', 'N1'), ('P1', 'N2')], 'relation:parcel_slot')
            self.assertFalse(pyshacl.validate(two, shacl_graph=shapes, inference='none')[0])   # many to one: a parcel in two slots

    def test_a_single_key_one_to_many_relation_is_written_as_before(self):
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('orders', ORDERS), table('lines', LINES)], [ORDER, LINE])
            self.propose(team, HAS_LINE)
            self.confirm(team, 'order_line')
            made, onto, shapes = self.files(out)
            relation = self.iri_of(onto, 'relation:order_line')
            self.assertEqual(set(onto.objects(relation, RDF.type)), {OWL.ObjectProperty, OWL.InverseFunctionalProperty})
            self.assertEqual(list(onto.objects(relation, RDFS.comment)), [])
            rel = f'<urn:ontopoc:relation/order_line>'
            self.assertIn(f'[ sh:path {rel} ; sh:class <urn:ontopoc:type/line> ]', made['shapes.ttl'])
            self.assertIn(f'[ sh:path [ sh:inversePath {rel} ] ; sh:maxCount 1 ]', made['shapes.ttl'])

    def test_a_single_key_one_to_one_relation_is_written_as_before(self):
        one = {**HAS_LINE, 'english_name': 'order_only_line', 'name': 'Order has its line', 'cardinality': 'one_to_one'}
        with self.service(gateway=None) as (base, out):
            team = self.team(base, [table('orders', ORDERS), table('lines', LINES)], [ORDER, LINE])
            self.propose(team, one)
            self.confirm(team, 'order_only_line')
            made, onto, shapes = self.files(out)
            relation = self.iri_of(onto, 'relation:order_only_line')
            self.assertEqual(set(onto.objects(relation, RDF.type)), {OWL.ObjectProperty, OWL.FunctionalProperty, OWL.InverseFunctionalProperty})
            self.assertEqual(list(onto.objects(relation, RDFS.comment)), [])
            rel = f'<urn:ontopoc:relation/order_only_line>'
            self.assertIn(f'[ sh:path {rel} ; sh:class <urn:ontopoc:type/line> ; sh:maxCount 1 ]', made['shapes.ttl'])
            self.assertIn(f'[ sh:path [ sh:inversePath {rel} ] ; sh:maxCount 1 ]', made['shapes.ttl'])


if __name__ == '__main__':
    unittest.main()
