"""Rule items (B1, P0.3 of Definition A): requirement rules written in a closed catalogue of condition forms, each citing one clause of a confirmed document.

Walked on an invented dosing-pump controller (tests/fixtures/dosing): its specification, its vocabulary (a type over vocabulary.csv: each term with its kind,
its value list or range, its unit) and its state map (the code meanings of pump_state). The fixture proves mechanics only: it is synthetic, and says nothing
about whether the catalogue fits anyone's real requirements.

- The catalogue is closed: a condition or a result in a form it does not hold is not invented, the item becomes a question.
- A term must be in the vocabulary (refused with up to 3 near matches otherwise); a threshold written into a term's name is refused (write it as fields).
- A value set is one condition, not an any-group. Groups are all/any. A start state and typed links (verifies / uses to reach a state) are checked.
- An item is stored as a tracked definition (reqrule:<clause anchor>-<suffix>): two-person confirmation, the changed-since rule, and when its document is sent
  back or replaced, a confirmed item goes to needs another look, and so does what reads it.
- No model is called anywhere here."""
import base64
import csv
import io
import json
import re
import unittest
from pathlib import Path
from urllib.parse import quote as url_quote

from ontology_poc_generator import rule_items
from ontology_poc_generator.lang import speaking
from tests.test_two_person import SigningTestCase

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'dosing'
SPEC_NAME = 'dosing-spec.md'
SPEC = (FIXTURE / 'spec-v1.md').read_text(encoding='utf-8')
ITEMS = json.loads((FIXTURE / 'rule-items-v1.json').read_text(encoding='utf-8'))['items']
STATE_MAP = json.loads((FIXTURE / 'state-map.json').read_text(encoding='utf-8'))
VOCABULARY_ROWS = list(csv.DictReader(io.StringIO((FIXTURE / 'vocabulary.csv').read_text(encoding='utf-8'))))
STATES = {'type': 'pump_state_map', 'column': 'pump_state'}
CJK = re.compile('[㐀-鿿]')
EN = {'Accept-Language': 'en'}
ITEMS_URL = '/api/workspace/rule-items'


def part(name: str, text: str, **more) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode(text.encode('utf-8')).decode(), **more}


def entry(clause: str) -> dict:
    return next(i for i in ITEMS if i['clause'] == clause)


def filled(value, ids: dict):
    """The fixture's "@R4.1" placeholders replaced by the ids the items on those clauses were given."""
    if isinstance(value, str) and value.startswith('@'):
        return ids[value[1:]]
    if isinstance(value, list):
        return [filled(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: filled(v, ids) for k, v in value.items()}
    return value


def canonical(e: dict, ids: dict) -> dict:
    """What an item of the fixture is stored as: then always {ordered, results}, absent fields as None or [] (the fixture writes canonical values otherwise)."""
    then = e.get('then')
    return {'kind': e['kind'], 'start': e.get('start'), 'when': filled(e.get('when'), ids),
            'then': None if then is None else filled(then if isinstance(then, dict) else {'ordered': False, 'results': then}, ids),
            'links': filled(e.get('links', []), ids)}


class NoModel:
    """A model gateway that counts calls: nothing about rule items may reach it."""

    def __init__(self):
        self.calls = 0

    def complete_json(self, **_):
        self.calls += 1
        raise AssertionError('a rule item called the model')


VOCABULARY = rule_items.read_vocabulary(VOCABULARY_ROWS)
STATE_NAMES = rule_items.read_states(STATE_MAP, VOCABULARY)   # the vocabulary says which terms hold state codes, so says() can name them


def check(proposal: dict, targets=frozenset(), self_id=None) -> dict:
    return rule_items.validate(proposal, VOCABULARY, STATE_NAMES, targets=targets, self_id=self_id)


def refused(test, proposal: dict, *words, targets=frozenset()):
    with test.assertRaises(rule_items.RuleItemRefused) as caught:
        check(proposal, targets)
    for w in words:
        test.assertIn(w, str(caught.exception))
    return str(caught.exception)


def plain(when, then=None, kind='state', **more) -> dict:
    return {'kind': kind, 'when': when, 'then': then or [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}], **more}


# --- the catalogue and the validator, without a service ------------------------------------------------------------------------------------------------

class CatalogueTests(unittest.TestCase):
    def test_the_catalogue_is_closed_and_names_every_form(self):
        self.assertEqual(rule_items.CATALOGUE, ('value', 'value_set', 'edge', 'duration', 'scope', 'threshold', 'relation', 'derived', 'not', 'refers_to', 'timer',
                                                'released', 'set', 'reach', 'set_when', 'first_cause', 'forbidden', 'hold_until', 'ordered'))
        self.assertEqual(len(rule_items.CATALOGUE), 19)
        self.assertEqual(rule_items.LINK_KINDS, ('verifies', 'uses'))

    def test_a_reference_released_is_the_moment_another_item_stops_holding(self):
        """"When the conditions above no longer hold": the moment the item referred to, having held, stops holding. A moment, like an edge: it makes an
        event rule, and it is never negated nor lasts."""
        target = 'reqrule:0123456789ab-a'
        released = {'form': 'released', 'item': target, 'said': 'the conditions above'}
        item = check(plain({'all': [released]}, kind='event'), targets={target})
        self.assertEqual(item['when'], {'all': [released]})
        self.assertEqual(rule_items.forms_used(item), ['released', 'set'])
        self.assertEqual(rule_items.targets_of(item), [target])
        with speaking('en'):
            self.assertIn('the conditions above stop holding', rule_items.says(item))
        with speaking('zh'):
            self.assertIn('the conditions above 不再成立', rule_items.says(item))
        refused(self, plain({'all': [released]}), 'event', targets={target})   # a moment: a state rule cannot hold on it
        refused(self, plain({'all': [{'form': 'value', 'term': 'start_cmd', 'equals': '1'}, {'form': 'not', 'of': released}]}), targets={target})
        refused(self, plain({'all': [{'form': 'duration', 'of': released, 'at_least': {'value': 2, 'unit': 's'}}]}), targets={target})
        refused(self, plain({'all': [{'form': 'released', 'item': 'reqrule:0123456789ab-b'}]}, kind='event'), targets={target})   # no such item

    def test_a_value_set_is_one_condition(self):
        item = check(plain({'all': [{'form': 'value_set', 'term': 'dose_mode', 'one_of': ['1', '5', '6']}]}))
        self.assertEqual(item['when'], {'all': [{'form': 'value_set', 'term': 'dose_mode', 'one_of': ['1', '5', '6']}]})   # one condition, not an any-group of three
        self.assertEqual(rule_items.forms_used(item), ['set', 'value_set'])
        with speaking('en'):
            self.assertIn('dose_mode is one of 1, 5, 6', rule_items.says(item))
        refused(self, plain({'all': [{'form': 'value_set', 'term': 'dose_mode', 'one_of': ['1']}]}), 'value')   # one value is a value, not a set
        refused(self, plain({'all': [{'form': 'value_set', 'term': 'dose_mode', 'one_of': ['1', '9']}]}), '9')   # 9 is not in the term's list
        refused(self, plain({'all': [{'form': 'value_set', 'term': 'dose_mode', 'one_of': [1, 5]}]}))   # values are written as the vocabulary lists them: text

    def test_a_threshold_inside_a_term_name_is_refused(self):
        with speaking('en'):
            for name in ('tank level below 15 %', 'flow_below_5', 'line_pressure>8', 'level_gt_80', 'tank_level<10', '压力超过8bar', 'tank_level_15%', 'level＜15', 'level_15pct', 'lo_limit_20'):   # the last three: fullwidth, a unit word, a limit word
                said = refused(self, plain({'all': [{'form': 'value', 'term': name, 'equals': '1'}]}), name)
                self.assertIn('threshold', said)
            said = refused(self, plain({'all': [{'form': 'threshold', 'term': 'tank level below 15 %', 'op': 'lt', 'value': 15}]}))
            self.assertIn('as fields', said)   # it says how to write it instead
        item = check(plain({'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 15, 'unit': '%'}]}))
        self.assertEqual(item['when']['all'][0], {'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 15, 'unit': '%'})
        refused(self, plain({'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 150, 'unit': '%'}]}), '150')   # outside the term's range
        refused(self, plain({'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 15, 'unit': 'bar'}]}), 'bar')   # not the term's unit
        refused(self, plain({'all': [{'form': 'threshold', 'term': 'dose_mode', 'op': 'gt', 'value': 2}]}), 'dose_mode')   # a term with a value list has no range

    def test_an_unknown_term_is_refused_with_near_matches(self):
        with speaking('en'):
            said = refused(self, plain({'all': [{'form': 'value', 'term': 'tank_levl', 'equals': '1'}]}), 'tank_levl', 'tank_level')
            self.assertIn('not in the vocabulary', said)
            said = refused(self, plain({'all': [{'form': 'value', 'term': 'leak_alrm', 'equals': '1'}]}), 'leak_alarm')
            self.assertLessEqual(len(re.findall(r'"([^"]+)"', said.split('closest')[-1])), 3)   # at most three near matches
            said = refused(self, plain({'all': [{'form': 'value', 'term': 'zzz_qqq', 'equals': '1'}]}), 'zzz_qqq')
            self.assertNotIn('closest', said)   # nothing near: none offered
        refused(self, plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, then=[{'form': 'set', 'term': 'pump_run_cmdd', 'to': '0'}]), 'pump_run_cmd')

    def test_a_term_with_a_near_miss_in_the_vocabulary_carries_a_question(self):
        item = check(plain({'all': [{'form': 'value', 'term': 'dose_mode', 'equals': '6'}]}))
        self.assertEqual([q['key'] for q in item['questions']], ['near:dose-mode|dose_mode'])
        item = check(plain({'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 6}]}))
        self.assertEqual(item['questions'], [])
        self.assertEqual(rule_items.near_misses(VOCABULARY), [('dose-mode', 'dose_mode'), ('flow_sensor_0k', 'flow_sensor_ok'), ('leak_alarm', 'leak_alarms')])

    def test_a_sentence_that_fits_no_form_becomes_a_question(self):
        e = entry('R12.2')
        item = check({k: e[k] for k in ('kind', 'when', 'then')})
        self.assertEqual((item['when'], item['then']), (None, None))   # nothing of the unknown form is kept: no form is invented
        self.assertEqual([q['kind'] for q in item['questions']], ['no_form'])
        self.assertEqual(item['questions'][0]['forms'], ['hysteresis'])
        self.assertEqual(rule_items.forms_used(item), [])
        item = check({'no_form': 'the band adapts to the fluid', 'kind': 'state'})   # or the person says it fits none
        self.assertEqual([q['kind'] for q in item['questions']], ['no_form'])
        with speaking('en'):
            self.assertIn('fits no form', rule_items.says(item))
        refused(self, plain({'all': [{'form': 'value', 'term': 'dose_mode'}]}), 'equals')   # a known form with a missing field is refused, not a question

    def test_groups_are_all_or_any_and_nest_one_level(self):
        nested = {'any': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}, {'all': [{'form': 'value', 'term': 'flow_sensor_ok', 'equals': '0'},
                                                                                            {'form': 'threshold', 'term': 'flow_rate', 'op': 'lt', 'value': 5}]}]}
        self.assertEqual(check(plain(nested))['when'], nested)
        refused(self, plain({'any': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}))   # an any-group of one is not a choice
        refused(self, plain({'all': []}))
        refused(self, plain({'or': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}))
        deep = {'all': [{'any': [{'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}, {'form': 'value', 'term': 'stop_cmd', 'equals': '1'}]},
                                 {'form': 'value', 'term': 'start_cmd', 'equals': '1'}]}]}
        refused(self, plain(deep))   # three levels: write it as two items

    def test_event_and_state_rules_must_match_their_conditions(self):
        edge = {'all': [{'form': 'edge', 'term': 'stop_cmd', 'from': '0', 'to': '1'}]}
        self.assertEqual(check(plain(edge, kind='event'))['kind'], 'event')
        refused(self, plain(edge, kind='state'), 'event')
        refused(self, plain({'all': [{'form': 'value', 'term': 'stop_cmd', 'equals': '1'}]}, kind='event'), 'edge')
        refused(self, plain(edge, kind='other'))

    def test_a_timer_starts_from_an_output_edge_and_a_derived_condition_from_any_other(self):
        timer = {'form': 'timer', 'after': {'form': 'edge', 'term': 'pump_run_cmd', 'from': '1', 'to': '0'}, 'at_least': {'value': 30, 'unit': 's'}}
        self.assertEqual(check(plain({'all': [timer]}, kind='event'))['when']['all'][0], timer)
        refused(self, plain({'all': [{**timer, 'after': {'form': 'edge', 'term': 'stop_cmd', 'from': '0', 'to': '1'}}]}, kind='event'), 'output')
        derived = {'form': 'derived', 'after': {'form': 'edge', 'term': 'start_cmd', 'from': '0', 'to': '1'}, 'at_least': {'value': 20, 'unit': 's'}}
        self.assertEqual(check(plain({'all': [derived]}, kind='event'))['when']['all'][0], derived)
        refused(self, plain({'all': [{**derived, 'after': {'form': 'value', 'term': 'start_cmd', 'equals': '1'}}]}, kind='event'), 'edge')
        refused(self, plain({'all': [{**derived, 'at_least': {'value': 0, 'unit': 's'}}]}, kind='event'))
        refused(self, plain({'all': [{**derived, 'at_least': {'value': 3, 'unit': 'hours'}}]}, kind='event'), 'hours')

    def test_a_state_name_in_either_spelling_is_read_through_the_state_map(self):
        for spelled in ('Standby', 'Stand-by', 'standby'):
            item = check(plain({'all': [{'form': 'value', 'term': 'pump_state', 'equals': spelled}]}, start=spelled,
                               then=[{'form': 'reach', 'state': spelled}]))
            self.assertEqual(item['start'], 'Standby')
            self.assertEqual(item['then']['results'][0]['state'], 'Standby')
            self.assertEqual(item['when']['all'][0]['equals'], '2')   # a state term holds the code; the name is the map's
        with speaking('en'):
            refused(self, plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, start='Standbye'), 'Standbye', 'Standby')
        refused(self, plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, then=[{'form': 'forbidden', 'from': 'Fault', 'to': 'Fault'}]))
        with self.assertRaises(rule_items.RuleItemRefused):   # a state named with no state map given
            rule_items.validate(plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, start='Standby'), VOCABULARY, None)

    def test_results_set_outputs_and_ordered_results_are_more_than_one(self):
        refused(self, plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, then=[{'form': 'set', 'term': 'stop_cmd', 'to': '0'}]), 'input')
        refused(self, plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, then={'ordered': True, 'results': [{'form': 'set', 'term': 'leak_alarm', 'to': '1'}]}))
        refused(self, {**plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}), 'then': []})   # plain() fills an empty then
        item = check(plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, then={'ordered': True, 'results': [
            {'form': 'set', 'term': 'leak_alarm', 'to': '1'}, {'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}))
        self.assertIn('ordered', rule_items.forms_used(item))

    def test_link_kinds_are_validated(self):
        target = 'reqrule:0123456789ab-a'
        base = plain({'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]})
        self.assertEqual(check({**base, 'links': [{'kind': 'verifies', 'to': target}]}, targets={target})['links'], [{'kind': 'verifies', 'to': target}])
        self.assertEqual(check({**base, 'links': [{'kind': 'uses', 'to': target, 'state': 'Stand-by'}]}, targets={target})['links'],
                         [{'kind': 'uses', 'to': target, 'state': 'Standby'}])
        refused(self, {**base, 'links': [{'kind': 'uses', 'to': target}]}, 'state', targets={target})   # "uses" names the state it reaches
        refused(self, {**base, 'links': [{'kind': 'verifies', 'to': target, 'state': 'Standby'}]}, targets={target})   # "verifies" reaches none
        refused(self, {**base, 'links': [{'kind': 'depends', 'to': target}]}, 'depends', targets={target})
        refused(self, {**base, 'links': [{'kind': 'verifies', 'to': 'reqrule:ffffffffffff-a'}]}, targets={target})   # no such item
        with self.assertRaises(rule_items.RuleItemRefused):   # not itself
            check({**base, 'links': [{'kind': 'verifies', 'to': target}]}, targets={target}, self_id=target)
        refused(self, {**base, 'links': [{'kind': 'verifies', 'to': target}, {'kind': 'verifies', 'to': target}]}, targets={target})   # once each

    def test_says_reads_each_form_in_english_and_chinese(self):
        ids = {e['clause']: f'reqrule:{n:012x}-a' for n, e in enumerate(ITEMS)}
        for e in ITEMS:
            item = check({k: filled(v, ids) for k, v in e.items() if k in ('kind', 'start', 'when', 'then', 'links')}, targets=set(ids.values()))
            with speaking('en'):
                english = rule_items.says(item, STATE_NAMES)
            with speaking('zh'):
                chinese = rule_items.says(item, STATE_NAMES)
            self.assertIsNone(CJK.search(english), (e['clause'], english))
            self.assertIsNotNone(CJK.search(chinese), (e['clause'], chinese))
        with speaking('en'):
            self.assertEqual(rule_items.says(check({k: entry('R1.1')[k] for k in ('kind', 'start', 'when', 'then')}), STATE_NAMES),
                             'Event rule. From Standby, when start_cmd changes from 0 to 1: enter Priming.')
            self.assertEqual(rule_items.says(check({k: entry('R3.3')[k] for k in ('kind', 'when', 'then')}), STATE_NAMES),
                             'State rule. When not (pump_state is 6 (Maintenance)) and tank_level < 10 %: set first_fault to dry_run.')
            self.assertEqual(rule_items.says(check({k: entry('R5.1')[k] for k in ('kind', 'when', 'then')}), STATE_NAMES),
                             'Event rule. When leak_sensor changes from 0 to 1: in this order, set leak_alarm to 1; then set pump_run_cmd to 0; then set inlet_valve_cmd to 0.')
        with speaking('zh'):
            self.assertEqual(rule_items.says(check({k: entry('R1.1')[k] for k in ('kind', 'start', 'when', 'then')}), STATE_NAMES),
                             '事件规则。从 Standby 起，当 start_cmd 从 0 变为 1 时：进入 Priming。')

    def test_rule_ids_have_one_spelling_policy(self):
        given = 'reqrule:0123456789ab-a'
        for spelled in (given, ' reqrule:0123456789ab-a ', 'REQRULE:0123456789AB-A', '0123456789ab-a', 'ｒｅｑｒｕｌｅ:０１２３４５６７８９ａｂ-ａ'):
            self.assertEqual(rule_items.resolve_id(spelled), given, spelled)
        for wrong in (None, 3, '', 'reqrule:0123456789ab', 'reqrule:0123456789ab-', 'reqrule:0123456789a-a', 'objtype:x', 'reqrule:0123456789ab-a-b', 'reqrule:0123456789ab-toolongsuffix'):
            self.assertIsNone(rule_items.resolve_id(wrong), wrong)

    def test_the_clause_anchor_ignores_the_clause_number_and_spacing(self):
        a = rule_items.anchor('document:x', 'R4.1 When the line pressure has stayed above 8 bar, the controller shall enter Fault.')
        self.assertEqual(a, rule_items.anchor('document:x', 'R5.3  When the line  pressure has stayed above 8 bar, the controller shall enter Fault.'))
        self.assertNotEqual(a, rule_items.anchor('document:x', 'R4.1 When the line pressure has stayed above 9 bar, the controller shall enter Fault.'))
        self.assertNotEqual(a, rule_items.anchor('document:y', 'R4.1 When the line pressure has stayed above 8 bar, the controller shall enter Fault.'))
        self.assertEqual(rule_items.clause_of('R1.1 Starts here. R1.2 When it rains, close it. R1.3 Done.', 'When it rains'), ('R1.2 When it rains, close it.', 'R1.2'))

    def test_the_module_asks_no_model(self):
        source = Path(rule_items.__file__).read_text(encoding='utf-8')
        for door in ('ask_model', 'model_gateway', 'agent_harness', 'workspace_llm', 'complete_json'):
            self.assertNotIn(door, source)


# --- through the service ----------------------------------------------------------------------------------------------------------------------------

def must(response) -> dict:
    status, body = response
    if status != 200:
        raise AssertionError(f'{status} {body}')
    return body


def confirm_type(bob, name, column=None):
    page = must(bob.get(f'/api/workspace/types/{name}'))
    node = next(p for p in page['properties'] if p['column'] == column)['meanings'] if column else page
    must(bob.post('/api/workspace/types/confirm', {'id': name, 'version': node['version'], 'seen': node['seen'], **({'column': column} if column else {})}))


def dosing_basis(ann, bob, confirm=True) -> dict:
    """The vocabulary and the state map put forward by ann (and confirmed by bob unless `confirm` is false), and the specification ann uploaded and bob
    confirmed. Returns the document."""
    must(ann.post('/api/workspace/datasets/upload', {'files': [part('vocabulary.csv', (FIXTURE / 'vocabulary.csv').read_text(encoding='utf-8')),
                                                             part('pump-states.csv', (FIXTURE / 'pump-states.csv').read_text(encoding='utf-8'))]}))
    must(ann.post('/api/workspace/types', {'english_name': 'term', 'name': 'Term', 'dataset': 'vocabulary', 'key': ['term'],
                                           'properties': [{'column': c} for c in ('term', 'kind', 'values', 'unit', 'description')]}))
    must(ann.post('/api/workspace/types', {'english_name': 'pump_state_map', 'name': 'Pump state', 'dataset': 'pump-states', 'key': ['state_id'],
                                           'properties': [{'column': 'state_id'}, {'column': 'pump_state', 'enum': True}, {'column': 'description'}],
                                           'enums': {'pump_state': STATE_MAP}}))
    if confirm:
        confirm_basis(bob)
    doc = must(ann.post('/api/workspace/documents/upload', part(SPEC_NAME, SPEC)))
    return must(bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']}))


def confirm_basis(bob):
    confirm_type(bob, 'term')
    confirm_type(bob, 'pump_state_map', 'pump_state')
    confirm_type(bob, 'pump_state_map')


def passage_of(client, doc: dict, quote: str) -> str:
    found = must(client.get(f'/api/workspace/documents/{url_quote(doc["id"], safe="")}'))
    return next(p['id'] for p in found['passages'] if quote in p['text'])


class DosingCase(SigningTestCase):
    """A service with ann and bob (builders) and vera (a viewer): the vocabulary and the state map as types bob confirmed, and the specification ann
    uploaded and bob confirmed."""

    def start(self, basis=True):
        self.model = NoModel()
        ctx = self.service(gateway=self.model)
        self.base, self.out = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        team = self.people(self.base, 'ann', 'bob', 'carl', 'vera', roles={'vera': 'viewer'})
        self.admin, self.ann, self.bob, self.carl, self.vera = team['admin'], team['ann'], team['bob'], team['carl'], team['vera']
        self.doc = dosing_basis(self.ann, self.bob, confirm=basis)
        self.ids = {}

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def confirm_basis(self):
        confirm_basis(self.bob)

    def put_doc(self, text, name, confirm=True, builders_only=False):
        doc = self.ok(self.ann.post('/api/workspace/documents/upload', part(name, text, builders_only=builders_only)))
        if confirm:
            doc = self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']}))
        return doc

    def passage(self, quote, doc=None):
        return passage_of(self.ann, doc or self.doc, quote)

    def payload(self, e: dict, doc=None, **changes) -> dict:
        body = {'document': (doc or self.doc)['id'], 'passage': self.passage(e['quote'], doc), 'quote': e['quote'], 'suffix': 'a', 'vocabulary': 'term', 'states': STATES,
                **{k: filled(v, self.ids) for k, v in e.items() if k in ('kind', 'start', 'when', 'then', 'links', 'no_form')}}
        return {**body, **changes}

    def propose(self, clause, who=None, status=200, **changes):
        e = entry(clause)
        response = (who or self.ann).post(ITEMS_URL, self.payload(e, **changes))
        body = self.ok(response, status)
        if status == 200:
            self.ids[clause] = body['id']
        return body

    def propose_all(self):
        for e in ITEMS:
            self.propose(e['clause'])

    def read(self, item_id, who=None, status=200, **more):
        return self.ok((who or self.bob).get(f'{ITEMS_URL}/{url_quote(item_id, safe="")}', **more), status)

    def confirm(self, clause_or_id, who=None, status=200, answered=None):
        item_id = self.ids.get(clause_or_id, clause_or_id)
        item = self.read(item_id)
        if answered is None:
            answered = [q['key'] for q in item['questions'] if q['kind'] == 'near_miss']
        return self.ok((who or self.bob).post(f'{ITEMS_URL}/confirm', {'id': item_id, 'version': item['version'], 'answered': answered}), status)


class RuleItemServiceTests(DosingCase):
    def test_each_form_reads_back_as_stored(self):
        self.start()
        self.propose_all()
        used = set()
        for e in ITEMS:
            got = self.read(self.ids[e['clause']])
            used |= set(got['forms'])
            self.assertEqual((got['document'], got['quote'], got['clause'], got['state']), (self.doc['id'], e['quote'], e['clause'], 'checked'))
            if e.get('expect_question'):
                self.assertEqual((got['when'], got['then']), (None, None))
                continue
            self.assertEqual({k: got[k] for k in ('kind', 'start', 'when', 'then', 'links')}, canonical(e, self.ids), e['clause'])
            self.assertTrue(got['says'])
        self.assertEqual(used, set(rule_items.CATALOGUE))   # the fixture uses every form of the catalogue
        listed = self.ok(self.bob.get(f'{ITEMS_URL}?document={url_quote(self.doc["id"], safe="")}'))
        self.assertEqual([i['id'] for i in listed['items']], [self.ids[e['clause']] for e in ITEMS])   # in the document's order
        self.assertEqual(self.model.calls, 0)

    def test_the_fixture_makes_four_questions(self):
        self.start()
        self.propose_all()
        listed = self.ok(self.bob.get(f'{ITEMS_URL}?document={url_quote(self.doc["id"], safe="")}', headers=EN))
        self.assertEqual(sorted(q['key'] for q in listed['questions']), ['near:dose-mode|dose_mode', 'near:flow_sensor_0k|flow_sensor_ok', 'near:leak_alarm|leak_alarms', 'no_form'])
        no_form = next(q for q in listed['questions'] if q['key'] == 'no_form')
        self.assertEqual(no_form['items'], [self.ids['R12.2']])
        self.assertIn('fits no form', no_form['says'])

    def test_a_quote_must_be_word_for_word_in_the_passage(self):
        self.start()
        self.propose('R1.1', status=400, quote='When start_cmd changes from 1 to 0')
        self.propose('R1.1', status=400, passage='p999')
        self.propose('R1.1', status=400, quote='When')   # too short to anchor
        self.propose('R1.1', status=400, suffix='Not A Suffix')
        self.propose('R1.1', status=400, vocabulary='nothing_here')

    def test_a_no_form_item_cannot_be_confirmed(self):
        self.start()
        self.propose('R12.2')
        said = self.confirm('R12.2', status=409)
        self.assertIn('error', said)
        # proposing a reading in a catalogue form on the same clause and suffix replaces the question
        self.propose('R12.2', when={'all': [{'form': 'threshold', 'term': 'flow_rate', 'op': 'gt', 'value': 5}]}, then=[{'form': 'set', 'term': 'pump_run_cmd', 'to': '1'}])
        self.assertEqual(self.read(self.ids['R12.2'])['questions'], [])
        self.confirm('R12.2')

    def test_two_person_rule_and_changed_since_rule_apply(self):
        self.start()
        self.propose('R1.1')
        self.confirm('R1.1', who=self.ann, status=403)   # who put it forward does not confirm it
        self.confirm('R1.1')
        item = self.read(self.ids['R1.1'])
        self.assertEqual((item['state'], item['confirmed_by'], item['proposed_by']), ('confirmed', 'Bob', 'Ann'))
        # bob changes what bob confirmed: it goes back, and bob cannot confirm his own change
        self.propose('R1.1', who=self.bob, then=[{'form': 'reach', 'state': 'Dosing'}])
        self.assertEqual(self.read(self.ids['R1.1'])['state'], 'checked')
        self.confirm('R1.1', who=self.bob, status=403)
        self.confirm('R1.1', who=self.carl)
        # proposing the same content again changes nothing
        before = self.read(self.ids['R1.1'])
        self.propose('R1.1', who=self.bob, then=[{'form': 'reach', 'state': 'Dosing'}])
        self.assertEqual(self.read(self.ids['R1.1'])['version'], before['version'])

    def test_a_near_miss_question_is_answered_by_whoever_confirms(self):
        self.start()
        self.propose('R2.3')
        said = self.confirm('R2.3', answered=[], status=409)
        self.assertIn('dose-mode', said['error'])
        self.confirm('R2.3', answered=['near:dose-mode|dose_mode'])

    def test_confirmation_waits_for_the_vocabulary_the_state_map_and_what_it_refers_to(self):
        self.start(basis=False)
        self.propose('R1.1')
        self.assertIn('Term', self.confirm('R1.1', status=409)['error'])   # the vocabulary type is not confirmed
        self.confirm_basis()
        self.confirm('R1.1')
        self.propose('R4.1')
        self.propose('R9.1')
        self.confirm('R9.1', status=409)   # it refers to R4.1, which waits
        self.confirm('R4.1')
        self.confirm('R9.1')

    def test_a_duration_never_lasts_a_reference_and_an_edge_is_never_negated(self):
        refers = {'form': 'refers_to', 'item': 'reqrule:0123456789ab-a'}
        refused(self, plain({'all': [{'form': 'duration', 'of': refers, 'at_least': {'value': 2, 'unit': 's'}}]}), targets={'reqrule:0123456789ab-a'})
        edge = {'form': 'edge', 'term': 'start_cmd', 'from': '0', 'to': '1'}
        for negated in (edge, {'form': 'derived', 'after': edge, 'at_least': {'value': 2, 'unit': 's'}}):
            refused(self, plain({'all': [{'form': 'not', 'of': negated}]}))
            refused(self, plain({'all': [edge, {'form': 'not', 'of': negated}]}, kind='event'))
        check(plain({'all': [{'form': 'not', 'of': {'form': 'value', 'term': 'start_cmd', 'equals': '1'}}]}))   # a value it holds can be negated

    def test_a_removed_document_moves_its_rule_items_to_needs_look(self):
        self.start()
        self.propose('R1.1')
        self.confirm('R1.1')
        self.propose('R3.1')
        doc = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))
        self.ok(self.carl.post('/api/workspace/documents/remove', {'id': self.doc['id'], 'version': doc['version'], 'reason': 'replaced by another specification'}))
        item = self.read(self.ids['R1.1'])
        self.assertEqual(item['state'], 'needs_look')
        self.assertIn(SPEC_NAME, item['reason'])
        self.assertEqual(self.read(self.ids['R3.1'])['state'], 'checked')   # one that waited still waits
        self.confirm('R1.1', status=409)   # the cited document is gone: the citation does not stand
        self.assertEqual(self.vera.get(f'{ITEMS_URL}/{url_quote(self.ids["R1.1"], safe="")}')[0], 404)   # a viewer never sees it

    def test_a_document_sent_back_moves_its_rule_items_to_needs_look(self):
        self.start()
        for clause in ('R1.1', 'R4.1', 'R9.1', 'R3.1'):
            self.propose(clause)
        for clause in ('R1.1', 'R4.1', 'R9.1'):
            self.confirm(clause)
        other = self.put_doc('# Panel notes\n\nThe pump run command shall be 0 when the line pressure has stayed above 8 bar.\n', 'panel-notes.md')
        quote = 'The pump run command shall be 0 when the line pressure has stayed above 8 bar'
        body = self.ok(self.ann.post(ITEMS_URL, {'document': other['id'], 'passage': self.passage(quote, other), 'quote': quote, 'vocabulary': 'term', 'states': STATES,
                                                 'kind': 'state', 'when': {'all': [{'form': 'refers_to', 'item': self.ids['R4.1'], 'said': 'R4.1'}]},
                                                 'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}))
        self.ids['panel'] = body['id']
        self.confirm('panel')
        doc = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))
        self.ok(self.carl.post('/api/workspace/documents/send-back', {'id': self.doc['id'], 'version': doc['version'], 'reason': 'clause R4 is being rewritten'}))
        states = {c: self.read(self.ids[c])['state'] for c in ('R1.1', 'R4.1', 'R9.1', 'R3.1', 'panel')}
        self.assertEqual(states, {'R1.1': 'needs_look', 'R4.1': 'needs_look', 'R9.1': 'needs_look', 'R3.1': 'checked', 'panel': 'needs_look'})   # panel reads R4.1
        self.assertIn(SPEC_NAME, self.read(self.ids['R1.1'])['reason'])
        self.confirm('R1.1', status=409)   # the cited document waits: the citation does not stand
        doc = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))
        self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': self.doc['id'], 'version': doc['version']}))
        self.confirm('R1.1')
        # a new version of the file: the items that cite it need another look again, and are cited again before they are confirmed
        self.put_doc(SPEC.replace('20 s after', '25 s after'), SPEC_NAME, confirm=True)
        self.assertEqual(self.read(self.ids['R1.1'])['state'], 'needs_look')
        self.confirm('R1.1', status=409)
        self.propose('R1.1')   # cited again, on the new version
        self.confirm('R1.1', who=self.carl)

    def test_a_viewer_sees_only_confirmed_items_on_documents_they_may_read(self):
        self.start()
        self.propose('R1.1')
        self.propose('R2.3')
        self.confirm('R1.1')
        hidden = self.put_doc('# Service notes\n\nWhen dose_mode is 6, the controller shall enter Maintenance.\n', 'service-notes.md', builders_only=True)
        quote = 'When dose_mode is 6, the controller shall enter Maintenance'
        body = self.ok(self.ann.post(ITEMS_URL, {'document': hidden['id'], 'passage': self.passage(quote, hidden), 'quote': quote, 'vocabulary': 'term', 'states': STATES,
                                                 **{k: entry('R2.3')[k] for k in ('kind', 'when', 'then')}}))
        self.ids['hidden'] = body['id']
        self.confirm('hidden')
        seen = self.ok(self.vera.get(ITEMS_URL))
        self.assertEqual([i['id'] for i in seen['items']], [self.ids['R1.1']])
        self.assertNotIn('problems', seen['items'][0])
        self.read(self.ids['R2.3'], who=self.vera, status=404)   # waiting
        self.read(self.ids['hidden'], who=self.vera, status=404)   # on a builders-only document
        self.read('reqrule:ffffffffffff-a', who=self.vera, status=404)   # the same answer as for an item that is not there
        self.assertEqual(self.vera.post(f'{ITEMS_URL}/confirm', {'id': self.ids['R2.3'], 'version': 1})[0], 403)   # a viewer confirms nothing
        self.assertEqual(self.vera.post(ITEMS_URL, {})[0], 403)

    def test_rule_ids_go_through_one_resolver(self):
        """D-4 for rule ids: the read route, the confirm route, a link's target and a reference's target are asked about the same spellings and must agree."""
        self.start()
        self.propose('R1.1')
        given = self.ids['R1.1']
        spellings = {'exact': given, 'padded': f'  {given} ', 'upper': given.upper(), 'bare': given[len('reqrule:'):], 'fullwidth': given.translate({ord(c): ord(c) + 0xFEE0 for c in 'abcdef0123456789'}),
                     'other_suffix': given[:-1] + 'z', 'cut': given[:-3], 'nothing': 'reqrule:ffffffffffff-a', 'type_id': 'objtype:term'}
        verdicts = {}
        for name, spelled in spellings.items():
            read = self.bob.get(f'{ITEMS_URL}/{url_quote(spelled, safe="")}')
            confirm = self.bob.post(f'{ITEMS_URL}/confirm', {'id': spelled, 'version': -1})
            link = self.ann.post(ITEMS_URL, self.payload(entry('R2.3'), suffix='l', links=[{'kind': 'verifies', 'to': spelled}]))
            refer = self.ann.post(ITEMS_URL, self.payload(entry('R2.3'), suffix='r', when={'all': [{'form': 'refers_to', 'item': spelled}]}))
            found = {'read': read[0] == 200 and read[1]['id'] == given, 'confirm': confirm[0] == 409,   # found, at another version than the one sent
                     'link': link[0] == 200 and link[1]['links'][0]['to'] == given, 'refer': refer[0] == 200 and refer[1]['when']['all'][0]['item'] == given}
            self.assertIn(confirm[0], (404, 409), (name, confirm))
            verdicts[name] = found
            self.assertEqual(len(set(found.values())), 1, (name, found))
        self.assertEqual({n for n, v in verdicts.items() if v['read']}, {'exact', 'padded', 'upper', 'bare', 'fullwidth'})


if __name__ == '__main__':
    unittest.main()
