"""Value types and shared properties (card G7, P2 and P3): their own confirmed definitions, used by the columns of object types, walked through the real service.

A value type (valuetype:<English name>) is a base type with a unit from a closed list (value_types.UNITS) and single-column rules; a shared property
(sharedprop:<English name>) names a value type and may only narrow its rules. A type's property uses one by column (`value_type` or `shared`), reads it
(element_dep) and counts its rules with its own in the one pass of value_rules, each tagged with where it came from. A value edit sends back every confirmed
type that uses it; a wording edit sends back only the shared definition, and a question that reads a using column refuses until it is confirmed again.
Units are compared, never converted. Each count here is compared with a plain SQL query over the same stored rows."""
import base64
import csv
import io
import json
import sqlite3
import unittest

from ontology_poc_generator import access, lang, value_types
from ontology_poc_generator.accounts import get_user
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_owl_export import graph, pyshacl
from tests.test_two_person import SigningTestCase
from tests.test_value_rules import current_table

EN = {'Accept-Language': 'en'}
SHARED = '/api/workspace/shared'
VOLTAGE = {'kind': 'value_type', 'english_name': 'Voltage', 'name': 'Voltage', 'base': 'decimal', 'unit': 'V', 'rules': [{'check': 'between', 'low': 0, 'high': 1000}]}
MILLIS = {'kind': 'value_type', 'english_name': 'Millis', 'name': 'Duration in ms', 'base': 'integer', 'unit': 'ms'}
SECONDS = {'kind': 'value_type', 'english_name': 'Seconds', 'name': 'Duration in s', 'base': 'integer', 'unit': '秒'}
CELL_VOLTAGE = {'kind': 'shared_property', 'english_name': 'CellVoltage', 'name': 'Cell voltage', 'description': 'The voltage across one cell', 'value_type': 'Voltage',
                'rules': [{'check': 'le', 'value': 900}]}
CELL = {'english_name': 'cell', 'name': 'Cell', 'dataset': 'cells', 'key': ['cell_id'],
        'properties': [{'column': 'voltage_v', 'shared': 'CellVoltage'}, {'column': 'duration_ms', 'value_type': 'Millis'}, {'column': 'wait_s', 'value_type': 'Seconds'}, {'column': 'note'}]}
PACK = {'english_name': 'pack', 'name': 'Pack', 'dataset': 'packs', 'key': ['pack_id'], 'properties': [{'column': 'voltage_v', 'value_type': 'Voltage'}, {'column': 'label'}]}
LOT = {'english_name': 'lot', 'name': 'Lot', 'dataset': 'lots', 'key': ['lot_id'], 'properties': [{'column': 'size'}]}


def csv_part(name: str, columns: list[str], rows: list[dict], mode: str | None = None) -> dict:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return {'filename': f'{name}.csv', 'content_base64': base64.b64encode(out.getvalue().encode('utf-8')).decode(), **({'target': name, 'mode': mode} if mode else {})}


def cells(bad: bool = False, mode=None) -> dict:
    volts = ['3.70', '4.20', '0.00', '12.5', '950.0', '1000.0', '-1.0', '7.25']
    rows = [{'cell_id': f'C{i:03d}', 'voltage_v': '1200.0' if bad and i in (5, 11) else volts[i % len(volts)] if bad else '3.70' if i % 2 else '4.20',
             'duration_ms': str(100 + i), 'wait_s': str(i % 4), 'note': 'ok'} for i in range(20)]
    return csv_part('cells', ['cell_id', 'voltage_v', 'duration_ms', 'wait_s', 'note'], rows, mode)


def packs(bad: bool = False, mode=None) -> dict:
    rows = [{'pack_id': f'P{i:03d}', 'voltage_v': '1200.0' if bad and i == 3 else f'{40 + i}.5', 'label': f'pack {i}'} for i in range(10)]
    return csv_part('packs', ['pack_id', 'voltage_v', 'label'], rows, mode)


def lots() -> dict:
    return csv_part('lots', ['lot_id', 'size'], [{'lot_id': f'L{i}', 'size': str(i)} for i in range(5)])


def plain_broken(out, dataset: str, column: str, low=None, high=None) -> int:
    """Rows whose filled cell is not a plain number within [low, high]: the meaning of a bound rule, said once more apart from the service."""
    conn = sqlite3.connect(out / 'workspace.sqlite')
    try:
        values = [v for (v,) in conn.execute(f'SELECT "{column}" FROM "{current_table(out, dataset)}"')]
    finally:
        conn.close()
    count = 0
    for v in values:
        if v is None or not v.strip():
            continue
        try:
            n = float(v)
        except ValueError:
            count += 1
            continue
        count += (low is not None and n < low) or (high is not None and n > high)
    return count


class UnitTableTests(unittest.TestCase):
    def test_a_unit_is_one_row_of_a_closed_table_read_through_any_of_its_spellings(self):
        self.assertEqual(value_types.unit_symbol('ms'), 'ms')
        self.assertEqual(value_types.unit_symbol('毫秒'), 'ms')
        self.assertEqual(value_types.unit_symbol('MilliSEC'), 'ms')
        self.assertEqual(value_types.unit_symbol('秒'), 's')
        self.assertEqual(value_types.unit_symbol('%'), '%')
        self.assertIsNone(value_types.unit_symbol('furlong'))
        self.assertGreaterEqual(len(value_types.UNITS), 35)
        for row in value_types.UNITS:
            self.assertEqual(set(row), {'symbol', 'qudt', 'quantity', 'zh', 'en'})
        self.assertEqual(len({r['symbol'] for r in value_types.UNITS}), len(value_types.UNITS))

    def test_no_conversion_factor_is_in_the_table(self):
        for row in value_types.UNITS:
            self.assertFalse(any(isinstance(v, (int, float)) for v in row.values()), row)

    def test_a_formula_adding_two_units_is_refused_naming_both_and_one_multiplying_them_is_not(self):
        units = {'duration_ms': 'ms', 'wait_s': 's', 'size': None}
        self.assertIsNone(value_types.formula_unit_problem('duration_ms * wait_s', units))
        self.assertIsNone(value_types.formula_unit_problem('duration_ms + 5', units))
        self.assertIsNone(value_types.formula_unit_problem('round(duration_ms, 1) - duration_ms', units))
        for formula in ('duration_ms + wait_s', 'duration_ms - wait_s', 'if(duration_ms > wait_s, 1, 0)', 'if(size > 1, duration_ms, wait_s)', 'duration_ms + size'):
            problem = value_types.formula_unit_problem(formula, units)
            self.assertIsNotNone(problem, formula)
            self.assertIn('ms', problem)
        token = lang.use('en')
        try:
            self.assertIn('"s"', value_types.formula_unit_problem('duration_ms + wait_s', units))
        finally:
            lang._LANG.reset(token)

    def test_the_routes_are_in_the_role_table_and_no_token_writes_or_confirms(self):
        for path in ('/api/workspace/shared', '/api/workspace/shared/valuetype:Voltage'):
            self.assertEqual(access.route_role('GET', path), 'viewer')
        for path in ('/api/workspace/shared', '/api/workspace/shared/update', '/api/workspace/shared/confirm', '/api/workspace/shared/delete', '/api/workspace/shared/reach'):
            self.assertEqual(access.route_role('POST', path), 'builder')
        for path in ('/api/workspace/shared', '/api/workspace/shared/update', '/api/workspace/shared/confirm', '/api/workspace/shared/delete'):
            self.assertFalse(access.token_allows('POST', path), path)
        self.assertIn('/api/workspace/shared/confirm', access.PERSON_ONLY_POSTS)


class SharedCase(SigningTestCase):
    def team(self, base, *more, roles=None, bad=False):
        team = self.people(base, 'ann', 'bob', *more, roles=roles)
        status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [cells(bad), packs(bad), lots()]})
        self.assertEqual(status, 200, body)
        return team

    def define(self, client, payload, expect=200, headers=None):
        status, body = client.post(SHARED, payload, headers=headers)
        self.assertEqual(status, expect, body)
        return body

    def shared(self, client, element_id, expect=200):
        status, body = client.get(f'{SHARED}/{element_id}')
        self.assertEqual(status, expect, body)
        return body

    def confirm_shared(self, client, element_id, expect=200):
        shown = self.shared(client, element_id) if expect == 200 else self.shared(self.bob, element_id)
        status, body = client.post(f'{SHARED}/confirm', {'id': element_id, 'version': shown['version']})
        self.assertEqual(status, expect, body)
        return body

    def page(self, client, name):
        status, body = client.get(f'/api/workspace/types/{name}')
        self.assertEqual(status, 200, body)
        return body

    def confirm_type(self, client, name, expect=200):
        shown = self.page(client, name)
        status, body = client.post('/api/workspace/types/confirm', {'id': name, 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, expect, body)
        return body

    def settled(self, team, with_types=True):
        """Voltage, Millis, Seconds and CellVoltage put forward by ann and confirmed by bob; then cell, pack and lot the same way."""
        ann, self.bob = team['ann'], team['bob']
        for payload in (VOLTAGE, MILLIS, SECONDS, CELL_VOLTAGE):
            made = self.define(ann, payload)
            self.confirm_shared(self.bob, made['id'])
        if with_types:
            for payload in (CELL, PACK, LOT):
                self.assertEqual(ann.post('/api/workspace/types', payload)[0], 200, payload['english_name'])
                self.confirm_type(self.bob, payload['english_name'])

    def state(self, out, element_id):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute('SELECT state, cause, via FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
        finally:
            conn.close()


class SharedDefinitionTests(SharedCase):
    def test_a_value_type_is_its_own_definition_put_forward_by_one_builder_and_confirmed_by_another(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, self.bob = team['ann'], team['bob']
            refused = self.define(ann, {**VOLTAGE, 'unit': 'Volts?'}, 400, EN)
            self.assertIn('"V"', refused['error'])   # the nearest symbols are named
            self.define(ann, {**VOLTAGE, 'rules': [{'check': 'when', 'when': [], 'equals': 'x'}]}, 400)
            self.define(ann, {**VOLTAGE, 'base': 'currency'}, 400)
            self.define(ann, {**VOLTAGE, 'pattern': '[0-9]+'}, 400)   # not a field a value type takes here
            made = self.define(ann, VOLTAGE)
            self.assertEqual((made['id'], made['state']), ('valuetype:Voltage', 'checked'))
            self.assertEqual(made['unit'], {'symbol': 'V', 'qudt': 'V', 'quantity': 'Voltage', 'name': '伏特'})
            self.define(ann, VOLTAGE, 409)   # one per English name
            self.confirm_shared(ann, made['id'], 403)   # its own proposer
            self.confirm_shared(self.bob, made['id'])
            self.assertEqual(self.shared(ann, made['id'])['state'], 'confirmed')
            self.define(ann, {**CELL_VOLTAGE, 'rules': [{'check': 'le', 'value': 2000}]}, 400)   # outside the value type's bound: shared rules only narrow
            self.define(ann, {**CELL_VOLTAGE, 'rules': [{'check': 'ge', 'value': -5}]}, 400)
            self.define(ann, {**CELL_VOLTAGE, 'value_type': 'Nothing'}, 400)
            prop = self.define(ann, CELL_VOLTAGE)
            self.assertEqual(prop['id'], 'sharedprop:CellVoltage')
            listing = team['bob'].get(SHARED)[1]
            self.assertEqual([d['id'] for d in listing['definitions']], ['sharedprop:CellVoltage', 'valuetype:Voltage'])
            self.assertIn('ms', [u['symbol'] for u in listing['units']])

    def test_each_using_type_counts_the_value_type_bound_by_name_as_sql_does_and_is_held_back(self):
        with self.service() as (base, out):
            team = self.team(base, bad=True)
            self.settled(team, with_types=False)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/types', {**PACK, 'properties': [{'column': 'voltage_v', 'value_type': 'Voltage', 'type': 'text'}]})[0], 400)   # not its base
            self.assertEqual(ann.post('/api/workspace/types', {**PACK, 'properties': [{'column': 'voltage_v', 'value_type': 'Nothing'}]})[0], 400)
            self.assertEqual(ann.post('/api/workspace/types', {**PACK, 'properties': [{'column': 'voltage_v', 'value_type': 'Voltage', 'shared': 'CellVoltage'}]})[0], 400)
            for payload in (CELL, PACK):
                status, body = ann.post('/api/workspace/types', payload)
                self.assertEqual(status, 200, body)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            stored = conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:pack'").fetchone()[0]
            deps = {d for (d,) in conn.execute("SELECT depends_on FROM element_dep WHERE element_id = 'objtype:cell'")}
            conn.close()
            self.assertNotIn('"rules"', stored)   # the inherited rules are counted, never stored on the type
            self.assertTrue({'sharedprop:CellVoltage', 'valuetype:Millis', 'valuetype:Seconds'} <= deps)
            pack_rules = self.page(ann, 'pack')['rules']
            self.assertEqual([(r['check'], r['from']) for r in pack_rules], [('between', 'valuetype:Voltage')])
            self.assertEqual(pack_rules[0]['broken'], plain_broken(out, 'packs', 'voltage_v', 0, 1000))
            self.assertEqual(pack_rules[0]['broken'], 1)
            cell_rules = {(r['check'], r['from']): r['broken'] for r in self.page(ann, 'cell')['rules']}
            self.assertEqual(cell_rules, {('between', 'valuetype:Voltage'): plain_broken(out, 'cells', 'voltage_v', 0, 1000),
                                          ('le', 'sharedprop:CellVoltage'): plain_broken(out, 'cells', 'voltage_v', None, 900)})
            for name in ('cell', 'pack'):
                status, body = self.bob.post('/api/workspace/types/confirm', {'id': name, 'version': self.page(self.bob, name)['version'], 'seen': self.page(self.bob, name)['seen']}, headers=EN)
                self.assertEqual(status, 409, body)
                self.assertIn('Voltage', body['error'])

    def test_a_type_waits_for_the_definitions_it_uses(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, self.bob = team['ann'], team['bob']
            self.define(ann, VOLTAGE)
            self.assertEqual(ann.post('/api/workspace/types', PACK)[0], 200)
            page = self.page(self.bob, 'pack')
            self.assertFalse(page['can_confirm'])
            self.assertEqual(page['shared_blocking'], ['valuetype:Voltage'])
            status, body = self.bob.post('/api/workspace/types/confirm', {'id': 'pack', 'version': page['version'], 'seen': page['seen']}, headers=EN)
            self.assertEqual(status, 409, body)
            self.assertIn('Voltage', body['error'])
            self.confirm_shared(self.bob, 'valuetype:Voltage')
            self.confirm_type(self.bob, 'pack')

    def test_a_value_edit_sends_back_exactly_the_confirmed_users_in_one_telling_and_the_preview_counted_them(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.settled(team)
            ann = team['ann']
            shown = self.shared(ann, 'valuetype:Voltage')
            edit = {'id': 'valuetype:Voltage', 'version': shown['version'], 'rules': [{'check': 'between', 'low': 0, 'high': 45}]}
            status, reach = ann.post(f'{SHARED}/reach', edit)
            self.assertEqual(status, 200, reach)
            self.assertEqual(reach['edit'], 'value')
            self.assertEqual(sorted((u['type'], u['column']) for u in reach['used_by']), [('cell', 'voltage_v'), ('pack', 'voltage_v')])
            self.assertEqual(reach['would_go_back'], 2)
            counts = {c['type']: c['rules'] for c in reach['counts']}
            self.assertEqual([r['broken'] for r in counts['pack'] if r['from'] == 'valuetype:Voltage'], [plain_broken(out, 'packs', 'voltage_v', 0, 45)])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            before = conn.execute('SELECT COUNT(*) FROM notice').fetchone()[0]
            conn.close()
            status, body = ann.post(f'{SHARED}/update', edit)
            self.assertEqual(status, 200, body)
            self.assertEqual(body['edit'], 'value')
            self.assertEqual(self.state(out, 'valuetype:Voltage')[0], 'checked')
            self.assertEqual(self.state(out, 'objtype:pack'), ('needs_look', 'definition', 'parent'))
            self.assertEqual(self.state(out, 'sharedprop:CellVoltage'), ('needs_look', 'definition', 'parent'))
            self.assertEqual(self.state(out, 'objtype:cell'), ('needs_look', 'definition', 'ancestor'))
            self.assertEqual(self.state(out, 'objtype:lot')[0], 'confirmed')
            moved = [e for e in ('objtype:cell', 'objtype:pack') if self.state(out, e)[0] == 'needs_look']
            self.assertEqual(len(moved), reach['would_go_back'])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            told = conn.execute('SELECT user_id, COUNT(*) FROM notice WHERE id > ? GROUP BY user_id', (before,)).fetchall()
            reason = conn.execute("SELECT reason FROM element_state WHERE element_id = 'objtype:pack'").fetchone()[0]
            conn.close()
            self.assertTrue(told)
            self.assertTrue(all(n == 1 for _, n in told), told)   # one notice per person for the whole edit
            self.assertIn('Voltage', reason)

    def test_a_wording_edit_moves_no_type_and_a_question_reading_a_using_column_refuses_until_it_is_confirmed_again(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.settled(team)
            ann = team['ann']
            shown = self.shared(ann, 'valuetype:Voltage')
            status, reach = ann.post(f'{SHARED}/reach', {'id': 'valuetype:Voltage', 'version': shown['version'], 'description': 'Measured at rest'})
            self.assertEqual((status, reach['edit'], reach['would_go_back']), (200, 'wording', 0))
            status, body = ann.post(f'{SHARED}/update', {'id': 'valuetype:Voltage', 'version': shown['version'], 'description': 'Measured at rest'})
            self.assertEqual((status, body['edit']), (200, 'wording'), body)
            self.assertEqual(self.state(out, 'valuetype:Voltage')[0], 'checked')
            for element in ('objtype:cell', 'objtype:pack', 'sharedprop:CellVoltage'):
                self.assertEqual(self.state(out, element)[0], 'confirmed', element)
            status, answer = self.bob.post('/api/workspace/query', {'text': 'SELECT sum(p.voltage_v) FROM (p:pack)'}, headers=EN)
            self.assertEqual(status, 200, answer)
            self.assertEqual(answer['status'], 'refused', answer)
            self.assertIn('Voltage', answer['reason'])
            self.assertIn('Bob', answer['reason'])   # who can confirm it
            self.assertNotIn('answer', answer)
            status, answer = self.bob.post('/api/workspace/query', {'text': 'SELECT sum(c.voltage_v) FROM (c:cell)'}, headers=EN)   # through CellVoltage
            self.assertEqual(answer['status'], 'refused', answer)
            status, answer = self.bob.post('/api/workspace/query', {'text': 'SELECT count(p) FROM (p:pack)'}, headers=EN)   # reads no using column
            self.assertEqual(answer['status'], 'answered', answer)
            self.confirm_shared(self.bob, 'valuetype:Voltage')
            status, answer = self.bob.post('/api/workspace/query', {'text': 'SELECT sum(p.voltage_v) FROM (p:pack)'}, headers=EN)
            self.assertEqual(answer['status'], 'answered', answer)

    def test_who_may_confirm_and_preview_is_unlimited_and_sees_every_using_type_and_nothing_hidden_is_named(self):
        with self.service() as (base, out):
            team = self.team(base, 'lena', 'carl', 'vera', roles={'vera': 'viewer'})
            self.settled(team)
            admin, ann, lena, carl, vera = team['admin'], team['ann'], team['lena'], team['carl'], team['vera']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'cell', 'rules': [{'column': 'note', 'value': 'ok', 'user_ids': [ids['lena']]},
                                                                                       {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['bob'], ids['carl']]}]})[0], 200)   # every row for all but lena
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'pack', 'visible_to': [ids['ann'], ids['bob'], ids['lena']]})[0], 200)
            shown = self.shared(ann, 'valuetype:Voltage')
            status, body = ann.post(f'{SHARED}/update', {'id': 'valuetype:Voltage', 'version': shown['version'], 'description': 'Measured at rest'})
            self.assertEqual(status, 200, body)
            version = self.shared(ann, 'valuetype:Voltage')['version']
            confirm, reach = ('confirm', {'id': 'valuetype:Voltage', 'version': version}), ('reach', {'id': 'valuetype:Voltage', 'version': version, 'unit': 'mV'})
            for person, path, payload in ((lena, *confirm), (carl, *confirm)):   # the confirmation asks for every using type; lena is limited on cell
                status, body = person.post(f'{SHARED}/{path}', payload, headers=EN)
                self.assertEqual(status, 403, body)
                self.assertNotIn('pack', body['error'].lower())
                self.assertNotIn('cell', body['error'].lower())
            status, body = lena.post(f'{SHARED}/reach', reach[1])   # her preview counts no type a row rule limits her on
            self.assertEqual(status, 200, body)
            self.assertEqual([c['type'] for c in body['counts']], ['pack'])
            # What carl reads depends only on the types he may see (every_route_twice): his preview names and counts cell alone, the same as if pack did not use it
            status, body = carl.post(f'{SHARED}/reach', reach[1])
            self.assertEqual(status, 200, body)
            self.assertEqual(([u['type'] for u in body['used_by']], body['would_go_back'], [c['type'] for c in body['counts']]), (['cell'], 1, ['cell']))
            self.assertNotIn('pack', str(body).lower())
            seen = self.shared(carl, 'valuetype:Voltage')   # carl may see cell, not pack
            self.assertEqual([(u['type'], u['via']) for u in seen['used_by']], [('cell', 'sharedprop:CellVoltage')])   # pack uses it directly: not for carl
            self.assertNotIn('pack', str(seen).lower())
            self.assertEqual([c['type'] for c in seen['counts']], ['cell'])   # counted on what he may see
            self.assertEqual([u['type'] for u in self.shared(carl, 'sharedprop:CellVoltage')['used_by']], ['cell'])
            self.assertNotIn('counts', self.shared(lena, 'sharedprop:CellVoltage'))   # lena reads it, without counts over rows kept from her
            self.shared(vera, 'valuetype:Voltage', 404)   # waits: a viewer reads only confirmed ones
            self.assertEqual([d['id'] for d in vera.get(SHARED)[1]['definitions']], ['sharedprop:CellVoltage', 'valuetype:Millis', 'valuetype:Seconds'])
            self.assertEqual(vera.get(f'{SHARED}/valuetype:Nothing')[1], vera.get(f'{SHARED}/valuetype:Voltage')[1])   # the same words as a missing one
            self.confirm_shared(team['bob'], 'valuetype:Voltage')

    def test_a_definition_in_use_cannot_be_deleted_and_the_refusal_counts_what_the_deleter_cannot_see(self):
        with self.service() as (base, out):
            team = self.team(base, 'carl')
            self.settled(team)
            admin, ann, carl = team['admin'], team['ann'], team['carl']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'pack', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            version = self.shared(carl, 'valuetype:Voltage')['version']
            status, body = carl.post(f'{SHARED}/delete', {'id': 'valuetype:Voltage', 'version': version}, headers=EN)
            self.assertEqual(status, 409, body)
            self.assertIn('CellVoltage', body['error'])
            self.assertNotIn('pack', body['error'].lower())
            self.assertIn('1 other', body['error'])
            made = self.define(ann, {**MILLIS, 'english_name': 'Spare', 'name': 'Spare'})
            status, body = ann.post(f'{SHARED}/delete', {'id': made['id'], 'version': made['version']})
            self.assertEqual(status, 200, body)
            self.shared(ann, made['id'], 404)

    def test_a_derived_formula_adding_ms_to_s_is_refused_naming_both(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.settled(team)
            ann = team['ann']
            status, body = ann.post('/api/workspace/types/derived', {'type': 'cell', 'english_name': 'total', 'name': 'Total', 'kind': 'function', 'expression': 'duration_ms + wait_s'}, headers=EN)
            self.assertEqual(status, 400, body)
            self.assertIn('"ms"', body['error'])
            self.assertIn('"s"', body['error'])
            status, body = ann.post('/api/workspace/types/derived', {'type': 'cell', 'english_name': 'product', 'name': 'Product', 'kind': 'function', 'expression': 'duration_ms * wait_s'})
            self.assertEqual(status, 200, body)

    def test_a_type_that_adopts_nothing_is_stored_and_shown_as_before(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/types', LOT)[0], 200)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            stored = conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:lot'").fetchone()[0]
            conn.close()
            self.assertNotIn('value_type', stored)
            self.assertNotIn('shared', stored)
            page = self.page(ann, 'lot')
            self.assertNotIn('shared_blocking', page)
            self.assertTrue(all('unit' not in p and 'value_type' not in p for p in page['properties']))

    def test_adding_or_removing_a_use_sends_a_confirmed_type_back(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.settled(team)
            ann = team['ann']
            page = self.page(ann, 'pack')
            self.assertEqual(next(p for p in page['properties'] if p['column'] == 'voltage_v')['unit'], 'V')
            status, body = ann.post('/api/workspace/types/update', {**PACK, 'id': 'pack', 'version': page['version'], 'properties': [{'column': 'voltage_v', 'type': 'decimal'}, {'column': 'label'}]}, headers=EN)
            self.assertEqual(status, 200, body)
            self.assertIn("a property's shared definition", body['reset'])
            self.assertEqual(self.state(out, 'objtype:pack')[0], 'checked')



class ReviewFindingTests(SharedCase):
    """The review of 9d075e63: its repros, one test each."""

    def derive(self, maker, confirmer, type_name, english_name, expression, expect=200):
        """A function derived property put forward by `maker` and confirmed by `confirmer` (expect: the confirmation's status)."""
        status, body = maker.post('/api/workspace/types/derived', {'type': type_name, 'english_name': english_name, 'name': english_name, 'kind': 'function', 'expression': expression})
        self.assertEqual(status, 200, body)
        return self.confirm_derived(confirmer, type_name, english_name, expect)

    def confirm_derived(self, client, type_name, english_name, expect=200):
        line = next(d for d in client.get(f'/api/workspace/types/{type_name}/derived')[1]['derived'] if d['id'] == english_name)
        status, body = client.post('/api/workspace/types/derived/confirm', {'type': type_name, 'english_name': english_name, 'version': line['version'], 'seen': line['seen']}, headers=EN)
        self.assertEqual(status, expect, body)
        return body

    def test_a_question_through_a_derived_property_refuses_while_the_definition_under_its_input_waits(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.settled(team)
            ann = team['ann']
            self.derive(ann, self.bob, 'pack', 'Double', 'voltage_v * 2')
            shown = self.shared(ann, 'valuetype:Voltage')
            self.assertEqual(ann.post(f'{SHARED}/update', {'id': 'valuetype:Voltage', 'version': shown['version'], 'description': 'Measured at rest'})[0], 200)
            for text in ('SELECT sum(p.voltage_v) FROM (p:pack)', 'SELECT sum(p.Double) FROM (p:pack)'):
                status, answer = self.bob.post('/api/workspace/query', {'text': text}, headers=EN)
                self.assertEqual((status, answer['status']), (200, 'refused'), (text, answer))
                self.assertIn('Voltage', answer['reason'])
                self.assertNotIn('answer', answer)
            self.confirm_shared(self.bob, 'valuetype:Voltage')
            status, answer = self.bob.post('/api/workspace/query', {'text': 'SELECT sum(p.Double) FROM (p:pack)'}, headers=EN)
            self.assertEqual(answer['status'], 'answered', answer)

    def test_a_formula_confirmed_before_its_columns_had_units_is_checked_again_when_they_get_them(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.settled(team, with_types=False)
            ann = team['ann']
            plain = {**CELL, 'properties': [{'column': c} for c in ('voltage_v', 'duration_ms', 'wait_s', 'note')]}
            self.assertEqual(ann.post('/api/workspace/types', plain)[0], 200)
            self.confirm_type(self.bob, 'cell')
            self.derive(ann, self.bob, 'cell', 'total', 'duration_ms + wait_s')   # no unit on either side yet
            page = self.page(ann, 'cell')
            status, body = ann.post('/api/workspace/types/update', {**CELL, 'id': 'cell', 'version': page['version']})   # adopts Millis and Seconds
            self.assertEqual(status, 200, body)
            self.confirm_type(self.bob, 'cell')
            self.assertEqual(self.state(out, 'derived:cell:total')[0], 'needs_look')
            refused = self.confirm_derived(self.bob, 'cell', 'total', 409)
            self.assertIn('"ms"', refused['error'])
            self.assertIn('"s"', refused['error'])

    def test_a_unit_changed_under_a_confirmed_formula_sends_it_back_and_its_confirmation_is_refused(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, self.bob = team['ann'], team['bob']
            for payload in (MILLIS, {**MILLIS, 'english_name': 'Waits', 'name': 'Wait in ms'}):
                made = self.define(ann, payload)
                self.confirm_shared(self.bob, made['id'])
            self.assertEqual(ann.post('/api/workspace/types', {**CELL, 'properties': [{'column': 'voltage_v'}, {'column': 'duration_ms', 'value_type': 'Millis'},
                                                                                      {'column': 'wait_s', 'value_type': 'Waits'}, {'column': 'note'}]})[0], 200)
            self.confirm_type(self.bob, 'cell')
            self.derive(ann, self.bob, 'cell', 'total', 'duration_ms + wait_s')   # ms and ms
            shown = self.shared(ann, 'valuetype:Waits')
            status, body = ann.post(f'{SHARED}/update', {'id': 'valuetype:Waits', 'version': shown['version'], 'unit': 's'})
            self.assertEqual((status, body['edit']), (200, 'value'), body)
            self.assertEqual(self.state(out, 'derived:cell:total')[0], 'needs_look')
            self.confirm_shared(self.bob, 'valuetype:Waits')
            self.confirm_type(self.bob, 'cell')
            refused = self.confirm_derived(self.bob, 'cell', 'total', 409)
            self.assertIn('"ms"', refused['error'])
            self.assertIn('"s"', refused['error'])

    def test_a_type_names_no_waiting_definition_of_a_column_kept_from_the_reader(self):
        with self.service() as (base, out):
            team = self.team(base, 'carl')
            admin, ann, carl, self.bob = team['admin'], team['ann'], team['carl'], team['bob']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.define(ann, {'kind': 'value_type', 'english_name': 'SecretMarginPct', 'name': 'Margin', 'base': 'integer', 'unit': '%'})   # waits
            self.assertEqual(ann.post('/api/workspace/types', {**LOT, 'properties': [{'column': 'size', 'value_type': 'SecretMarginPct'}]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'lot', 'column': 'size', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            self.assertEqual(self.page(self.bob, 'lot')['shared_blocking'], ['valuetype:SecretMarginPct'])
            page = self.page(carl, 'lot')
            self.assertNotIn('SecretMarginPct', str(page))
            self.assertNotIn('shared_blocking', page)   # as for a type that uses none

    def test_a_builder_who_cannot_confirm_reads_one_neutral_reason_whatever_keeps_him_out(self):
        with self.service() as (base, out):
            team = self.team(base, 'lena', 'carl')
            self.settled(team)
            admin, ann, lena, carl = team['admin'], team['ann'], team['lena'], team['carl']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'cell', 'rules': [{'column': 'note', 'value': 'ok', 'user_ids': [ids['lena']]},
                                                                                       {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['bob'], ids['carl']]}]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'pack', 'visible_to': [ids['ann'], ids['bob'], ids['lena']]})[0], 200)
            shown = self.shared(ann, 'valuetype:Voltage')
            self.assertEqual(ann.post(f'{SHARED}/update', {'id': 'valuetype:Voltage', 'version': shown['version'], 'description': 'Measured at rest'})[0], 200)
            said = []
            for person in (carl, lena):   # carl: a using type is kept from him; lena: a row rule limits her on one he may see
                status, view = person.get(f'{SHARED}/valuetype:Voltage', headers=EN)
                self.assertEqual(status, 200, view)
                self.assertFalse(view['can_confirm'])
                status, refused = person.post(f'{SHARED}/confirm', {'id': 'valuetype:Voltage', 'version': view['version']}, headers=EN)
                self.assertEqual(status, 403, refused)
                said.append((view['cannot_confirm'], refused['error']))
            self.assertEqual(said[0], said[1])
            self.assertEqual(said[0], ('Needs someone who can open every type that uses it.',) * 2)
            self.assertTrue(self.shared(self.bob, 'valuetype:Voltage')['can_confirm'])
            self.assertNotIn('cannot_confirm', self.shared(self.bob, 'valuetype:Voltage'))

    def carl_reads(self, cause: str) -> dict:
        """What carl reads of the waiting Voltage when he cannot confirm it because pack is kept from him ('hidden'), because a row rule limits him on pack
        ('row rule'), or because pack's voltage column is kept from him ('column'): {view, confirm, reach} as JSON text, plus the view itself."""
        with self.service() as (base, out):
            team = self.team(base, 'carl')
            self.settled(team)
            admin, ann, carl = team['admin'], team['ann'], team['carl']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            if cause == 'hidden':
                made = admin.post('/api/workspace/permissions', {'type': 'pack', 'visible_to': [ids['ann'], ids['bob']]})
            elif cause == 'row rule':
                made = admin.post('/api/workspace/row-rules', {'type': 'pack', 'rules': [{'column': 'label', 'value': 'pack 1', 'user_ids': [ids['carl']]},
                                                                                        {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['bob']]}]})
            else:
                made = admin.post('/api/workspace/column-access', {'type': 'pack', 'column': 'voltage_v', 'visible_to': [ids['ann'], ids['bob']]})
            self.assertEqual(made[0], 200, made)
            shown = self.shared(ann, 'valuetype:Voltage')
            self.assertEqual(ann.post(f'{SHARED}/update', {'id': 'valuetype:Voltage', 'version': shown['version'], 'description': 'Measured at rest'})[0], 200)
            status, view = carl.get(f'{SHARED}/valuetype:Voltage', headers=EN)
            self.assertEqual(status, 200, view)
            confirm = carl.post(f'{SHARED}/confirm', {'id': 'valuetype:Voltage', 'version': view['version']}, headers=EN)
            reach = carl.post(f'{SHARED}/reach', {'id': 'valuetype:Voltage', 'unit': 'mV'}, headers=EN)
            return {'view': view, 'confirm': confirm, 'reach': reach}

    def test_a_builder_blocked_by_a_hidden_type_reads_what_one_blocked_by_a_row_rule_reads_byte_for_byte(self):
        text = lambda value: json.dumps(value, ensure_ascii=False, sort_keys=True)
        hidden, ruled, column = self.carl_reads('hidden'), self.carl_reads('row rule'), self.carl_reads('column')
        self.assertFalse(hidden['view']['can_confirm'])
        self.assertEqual(hidden['view']['cannot_confirm'], 'Needs someone who can open every type that uses it.')
        self.assertNotIn('who_can_confirm', hidden['view'])   # only beside a button that works
        self.assertNotIn('held', hidden['view'])
        self.assertEqual([c['type'] for c in hidden['view']['counts']], ['cell'])   # counted type by type: cell is his in full, whatever pack is
        # the row rule: pack is a type carl may open, so its use is listed (as it would be had he no limit); with that one line left out, the same bytes
        without_pack = lambda view: {**view, 'used_by': [u for u in view['used_by'] if u['type'] != 'pack']}
        self.assertEqual(text(without_pack(ruled['view'])), text(hidden['view']))
        self.assertEqual(text(ruled['confirm']), text(hidden['confirm']))
        # the column kept from him: nothing of pack's use is his to read, so everything is the same bytes, the preview too
        self.assertEqual(text(column), text(hidden))

@unittest.skipIf(pyshacl is None, 'rdflib and pyshacl come with the check extra')
class SharedExportTests(SharedCase):
    def files(self, out, username):
        from ontology_poc_generator import owl_export
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            (user_id,) = conn.execute('SELECT id FROM user WHERE username = ?', (username,)).fetchone()
            return owl_export.files(conn, get_user(conn, user_id))
        finally:
            conn.close()

    def test_the_download_says_value_types_and_shared_properties_in_standard_terms(self):
        from rdflib import Literal, Namespace, RDF, RDFS, URIRef, XSD
        from rdflib.collection import Collection
        from rdflib.namespace import OWL
        with self.service() as (base, out):
            team = self.team(base)
            self.settled(team)
            written = self.files(out, 'bob')
            onto, shapes = graph(written['ontology.ttl']), graph(written['shapes.ttl'])
            root = 'urn:ontopoc:'
            voltage, prop = URIRef(root + 'valuetype/Voltage'), URIRef(root + 'property/CellVoltage')
            self.assertIn((voltage, RDF.type, RDFS.Datatype), onto)
            restriction = onto.value(voltage, OWL.equivalentClass)
            self.assertEqual(onto.value(restriction, OWL.onDatatype), XSD.decimal)
            facets = [dict(onto.predicate_objects(f)) for f in Collection(onto, onto.value(restriction, OWL.withRestrictions))]
            self.assertEqual(sorted((str(k), float(v)) for f in facets for k, v in f.items()), [(str(XSD.maxInclusive), 1000.0), (str(XSD.minInclusive), 0.0)])
            self.assertIn((voltage, URIRef('http://qudt.org/schema/qudt/hasUnit'), URIRef('http://qudt.org/vocab/unit/V')), onto)
            self.assertIn((prop, RDF.type, OWL.DatatypeProperty), onto)
            self.assertIn((prop, RDFS.range, voltage), onto)
            self.assertNotIn((prop, RDF.type, OWL.FunctionalProperty), onto)
            self.assertEqual(list(onto.objects(prop, RDFS.domain)), [])   # several domains would mean their intersection
            cell_columns = [s for s in onto.subjects(RDFS.subPropertyOf, prop)]
            self.assertEqual(len(cell_columns), 1)
            self.assertTrue(str(cell_columns[0]).startswith(root + 'type/cell/column/'))
            self.assertEqual(len(list(onto.subjects(URIRef('urn:ontopoc:vocab:valueType'), voltage))), 1)   # pack's column, by its value type alone
            SH = Namespace('http://www.w3.org/ns/shacl#')
            bounds = {(str(s), float(o)) for s, o in shapes.subject_objects(SH.maxInclusive)}
            paths = {shapes.value(s, SH.path) for s in shapes.subjects(SH.maxInclusive, None)}
            self.assertEqual(sorted(b for _, b in bounds), [900.0, 1000.0, 1000.0])   # cell's two inherited bounds, pack's one
            self.assertIn(cell_columns[0], paths)
            self.assertNotIn(prop, paths)   # no shape on the shared property: SHACL does not follow subPropertyOf on a path

    def test_a_workspace_that_adopts_nothing_exports_no_shared_term(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, self.bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types', LOT)[0], 200)
            self.confirm_type(self.bob, 'lot')
            written = self.files(out, 'bob')
            for text in written.values():
                self.assertNotIn('qudt', text)
                self.assertNotIn('valuetype', text)
                self.assertNotIn('op:valueType', text)


if __name__ == '__main__':
    unittest.main()
