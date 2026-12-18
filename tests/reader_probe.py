"""The reader probe (card row-rule-checkpoint 2.3, CI check 1, the mechanism): while the tests of MODULES run, every statement the service runs on a
dataset's table is checked against whose work it is (reader_rows.acting), so a read that tells a row-limited person about rows they may not read fails
the test that made it, whether or not any test compares what they were told.

Inside the work of a person a row rule or a kept column limits (a request, work after its response, a thread it started with lang.carry, a schedule run
for its maker), every dataset table a statement reads (each ds_N after FROM or JOIN: every one, not only the first) must carry its own marker:
  - /*reader:<key>:ds_N*/ whose limit (reader_rows.KNOWN) is at least as narrow as the person's own, recomputed here from the definitions
    (reader_rows.own_limit: row_rules.restriction and type_access.hidden_columns): every clause of theirs is in it, and the columns it removes include
    theirs. row_rules.without_rules(person), None and every row's key fail. A marker for another recipient (narrower for none of the person's clauses)
    is allowed only at a listed site;
  - /*whole:<purpose>:ds_N*/, allowed only at a site of WHOLE_DATA_SITES, each listed with its one reason.
A table nothing of which is kept from the person (no row rule reaches its dataset for them, no column of it is kept from them) needs no marker: every row
of it is one of their own, so what is read there tells them of nothing hidden; the moment a rule or a kept column reaches it, it does.
Outside anyone's work (a thread nobody's request or schedule started), a read must carry a whole marker. A test's own calls (the main thread and the
threads a test started, heavy_probe._a_tests_own) are not checked, nor schema reads (PRAGMA) and writes into a table.

The site of a read is the service's function just above reader_rows (the one that called rows, everything or whole_marker's statement), never the
innermost frame. It is on around the classes of MODULES as the suite runs them (tests/__init__.py, beside the heavy-work probe), and
tests/test_reader_rows_gate.py checks it covers every module and fails on what it guards."""
from __future__ import annotations

import collections
import contextlib
import json
import re
import sqlite3
import sys
import threading
import traceback
from unittest import mock

from tests import heavy_probe

MODULES = (*heavy_probe.ROUTES, 'tests.test_row_rule_leaks_undo', 'tests.test_action_choices', 'tests.test_action_drafts', 'tests.test_agent_action_requests',
           'tests.test_mcp_server', 'tests.test_mcp_ask_filter', 'tests.test_mcp_relations', 'tests.test_mcp_rules', 'tests.test_mcp_form', 'tests.test_mcp_open_items',
           'tests.test_mcp_wrong_hidden', 'tests.test_mcp_model_filters', 'tests.test_notices', 'tests.test_notify_more', 'tests.test_reader_rows',
           'tests.test_row_rule_approvals', 'tests.test_row_rule_open_items', 'tests.test_row_rule_all_row_facts', 'tests.test_derived_column_sql')
TABLE = re.compile(r'\bds_\d+\b')
MARKER = re.compile(r'/\*(reader|whole):([0-9a-z]+):(ds_\d+)\*/')
READ = re.compile(r'\b(?:FROM|JOIN)\s+(?:/\*(?:reader|whole):[0-9a-z]+:ds_\d+\*/\s*)*"?(ds_\d+)"?', re.IGNORECASE)
PLACES = 'the row numbers of every row and no cell (COUNT, MIN, MAX, ROW_NUMBER of the row number): a row\'s place among all rows is its address, the same for everyone'
RELATION_CHECK = 'the relation check kept for the team (check_relation with record): its counts set the relation\'s standing; the asker is answered over their own rows (_as_read)'
DERIVED_CHECK = 'a derived property\'s standing on the team\'s data (evaluate with no reader: recheck_dependents after a write, a view\'s formulas); a reader\'s values are worked out over their rows'
WHOLE_DATA_SITES: dict[tuple[str, str], str] = {
    # (the service's function that read, purpose): why every row is read there while a limited person's work runs. 'recipient': a reader's rows of another person.
    ('explorer._frame', 'integrity'): PLACES,
    ('explorer._numbers_of', 'integrity'): PLACES,
    ('object_actions._find', 'integrity'): 'the row that holds a key, over every row: whether a key is taken is the team\'s fact; who may be told is decided after (_may_read, O5, O7)',
    ('object_actions._allowed_values', 'integrity'): 'an approval checks a value exists in its source column over every row (everyone=True); the submitter\'s choices are read over their rows',
    ('rule_items._vocabulary_of', 'integrity'): 'a rule item\'s standing on the team\'s vocabulary (_basis, whole=True); a proposer\'s terms are read over their rows',
    ('object_relations._rows', 'integrity'): RELATION_CHECK,
    ('relation_checks._side_numbers', 'integrity'): RELATION_CHECK,
    ('object_relations._unmatched_sample', 'integrity'): RELATION_CHECK,
    ('object_relations._check_relation', 'integrity'): RELATION_CHECK,
    ('object_relations._pairing', 'integrity'): 'a relation\'s standing after a write, kept for the team (relation_problems): which pairs the confirmed relation joins on every row',
    ('derived_properties._tables', 'integrity'): DERIVED_CHECK,
    ('derived_properties._orphans', 'integrity'): DERIVED_CHECK,
    ('derived_properties._evaluate_statistic', 'integrity'): DERIVED_CHECK,
    ('derived_properties._evaluate_function', 'integrity'): DERIVED_CHECK,
    ('ai_properties._rows', 'write'): 'the team\'s recompute of an AI property over every row, its review and its sample (refused to a row-limited person); the card says how many calls it would make, a count and no cell',
    ('object_actions.plan_step', 'write'): 'the approval of a chain plans its step over every row it will write (everyone=True) and stops on one the request did not show; the submit reads the runner\'s rows',
    ('workspace_store.import_records', 'write'): 'the version a write makes (an upload, an action\'s write), read in that write: its row count and its columns\' numbers',
    ('workspace_store.check_key', 'integrity'): 'a type\'s key checked over every row for its standing (_type_problems): the key every action and relation resolves on is the team\'s',
    ('workspace_store.plan_upload', 'write'): 'the plan of a write (an upload, an approved action): the version it replaces, merged or compared row by row',
    ('workspace_store.check_key', 'write'): 'the key of the version an upload writes, checked in that write',
    ('object_actions.decide', 'write'): 'an approved delete writes the version without the row: every other row is written back',
    ('object_actions.chain_readable', 'integrity'): 'whether a person may read every object a chain reaches: each found by its key over every row, then judged by their own rule',
    ('object_actions._seen_by_submitter', 'integrity'): 'which objects an approval\'s step reaches that the submitter may read (O5): each found by its key over every row, then judged by their rule',
    ('notices._every_row', 'integrity'): 'a notice\'s run on the team\'s data: who a relation reaches (deliver) and an aggregate condition (_aggregate, by row number, as the statistic is keyed); how many it reached and whether a condition held go only to who reads every row read (counts_readable, _aggregates_readable)',
    ('object_views.view_summary', 'integrity'): 'a view\'s definition checked on the team\'s data (the rows it keeps, by row number); a reader is told only its rows among theirs (list_views, explorer._select)',
}
# --- facts about every row that reach a reader without a read in their work -----------------------------------------------------------------------------
# The probe sees a statement on a dataset's table in a limited person's work. A fact worked out over every row and then kept (a view's kept rows, a pipeline
# run's fan marks) or decided on (a count against a cap) reaches that person with no such statement, or through one only a test that puts them in front of
# it makes. Each function of the service that works one out is listed with every function that calls it (tests/test_reader_rows_gate.py holds the list
# to the source: a new caller fails until it is classed), and how what it says reaches a row-limited person:
#   PER_READER  it is worked out over the person's own rows there (and the read carries their marker, which the probe checks)
#   ROOT_ONLY   only a person no row rule limits gets there (an admin's route, a dataset hidden from everyone else)
#   GUARDED     a row-limited person is refused, or told no figure of it (restriction, limited_on, refuse_if_limited, a row-ruled input refused)
#   OPEN        it reaches them unguarded: a known leak, kept here so it is seen (OPEN_AT_MOST)
#   NAMES       it reads only what the fact names (a column, its type), none of the figures
#   PATH        it reads the figures only to choose what to do; no figure of them reaches anyone's output
PER_READER, ROOT_ONLY, GUARDED, OPEN, NAMES, PATH = 'per reader', 'root only', 'guarded', 'OPEN', 'names', 'path'
FAN_MINE = ('measured over every output row of a pipeline run (column_fan) for the team; for a person a row rule limits, with their reader, over their rows only '
            '(column_fan_side, fan_copy: a source row on two of their rows)')
ALL_ROW_FACTS: dict[str, dict[str, tuple[str, str]]] = {
    'object_relations.shared_pairs': {
        'workspace_questions.scope': (PER_READER, 'the pairs a shared key makes over the asker\'s rows (the scope\'s reader), against MAX_SHARED_PAIRS; the refusal names only the cap'),
    },
    'workspace_questions.measure_value': {   # a measure's value over every row, kept with its confirmation (measures)
        'measures.confirm': (GUARDED, 'refuse_if_limited and may_judge (limited_on over every type it reads: its type, its dimensions, its view, the paths of its derived '
                                      'properties, the parts of a ratio) before the read'),
    },
    'measures._confirmed_line': {   # the confirmation snapshot of a measure: that value, read back
        'measures.view': (GUARDED, 'the value only to a reader limited_on finds free on every type it reads; the rest read who and when'),
    },
    'object_relations._pair_count': {
        'object_relations.shared_pairs': (PER_READER, 'tables read under the reader\'s marker (reader_rows.where)'),
        'object_relations._check_many': (GUARDED, 'the tables check_relation hands it: every row for the team\'s kept check (its numbers reach a limited person only '
                                                   'through reason_for, or replaced by relation_detail / _as_read), a temporary copy of their rows when asked with a user'),
    },
    'object_views.view_summary': {
        'object_views.list_views': (PER_READER, 'a person a row rule limits: view_summary with their reader, so the latest rule picks among their rows only'),
        'explorer._select': (PER_READER, 'a person a row rule limits: view_summary with their reader, so the latest rule picks among their rows only'),
        'object_views.create_view': (GUARDED, 'kept for the team; a person a row rule limits is told no count (restriction)'),
        'object_views.update_view': (GUARDED, 'kept for the team; the response holds no count'),
        'object_views.confirm_view': (GUARDED, 'refuse_if_limited'),
        'object_views.view_problems': (GUARDED, 'a confirmed view\'s reason after a dataset moved, read through reason_for (limited_on)'),
        'object_views.new_value_reason': (GUARDED, 'the same reason, through reason_for (limited_on)'),
        'object_views._keep_out': (GUARDED, 'writes the changed view for the team; the response holds no count'),
        'review_queue._item': (PER_READER, 'a person a row rule limits on the view\'s type: view_summary with their reader (its problems over their rows); the limited note, no count, no seen, no new values'),
        'workspace_pipelines.resolve_inputs': (GUARDED, 'a view on a row-ruled dataset is refused as a pipeline input'),
    },
    'workspace_store.fan_marks': {
        'object_types.type_detail': (PER_READER, FAN_MINE),
        'explorer._fan_notes': (PER_READER, FAN_MINE),
        'review_queue._type_lines': (PER_READER, FAN_MINE),
        'workspace_datasets.dataset_detail': (ROOT_ONLY, 'a row-ruled dataset, or one a pipeline wrote from rows kept from the person, is hidden from all but admins (dataset_hidden)'),
    },
    'workspace_store.fan_origins': {
        'workspace_store.fan_marks': (PER_READER, 'only with a reader, and with that reader: the number columns whose mark stands over their rows'),
        'workspace_store.fan_pipelines': (PER_READER, f'{FAN_MINE}; it refuses a sum or an average in Q&A (workspace_questions._fanned) and marks a derived function'),
        'workspace_pipelines.build_context': (GUARDED, 'a pipeline\'s own context; a row-ruled dataset is refused as its input'),
    },
    'pipelines._copies': {
        'pipelines.run_pipeline': (OPEN, 'a side an aggregate, a union or an earlier pipeline settled is kept with measured 0: its mark, worked out over every output row, stands for every reader'),
    },
    # the stored column profile (table "column": distinct_count, missing_count, value_counts_json), counted over every row of a version: it may choose a
    # path, and no figure of it is shown to a row-limited person. NAMES: the caller reads only column names or the type each reads as.
    'object_types.dataset_columns': {
        'ai_properties._readable_rows': (NAMES, 'the columns a limited reader\'s rows are read with'),
        'ai_properties._ready': (NAMES, 'inputs that are gone'),
        'batch_confirm._meaning_values': (GUARDED, 'limited_on: no counts now or then for a limited person'),
        'cited_rules.findings': (NAMES, 'whether a column is there; the overlap is counted over the reader\'s rows'),
        'dbt_import._model': (ROOT_ONLY, 'its datasets are those dataset_hidden lets through: a row-ruled one is admins\' only'),
        'dbt_import._relation': (NAMES, 'whether a column is there'),
        'dbt_import._relation_jobs': (NAMES, 'whether a column is there'),
        'derived_properties._chain': (OPEN, 'save-time type check over all rows; one bit to a row-limited builder; see the card (names and types; the column types decide the trial\'s problems)'),
        'derived_properties._condition_codes': (GUARDED, 'new code values and their rows reach list_derived (_line) only for a person no row rule limits on the property\'s types, '
                                                         'whatever the trial says; a needs-look reason through reason_for (limited_on)'),
        'derived_properties._statistic_body': (NAMES, 'names and types'),
        'derived_properties.check_definition': (OPEN, 'save-time type check over all rows; one bit to a row-limited builder; see the card'),
        'derived_properties.check_expression': (NAMES, 'names and types'),
        'derived_properties.check_names_free': (NAMES, 'names'),
        'derived_properties.derived_form': (NAMES, 'names and types; the sample is read over the reader\'s rows'),
        'derived_properties.derived_shape': (NAMES, 'names and types'),
        'downloads.type_file': (NAMES, 'types'),
        'explorer._frame': (NAMES, 'columns that are gone'),
        'measures._type_of': (NAMES, 'names and types: which columns a measure may add up, count a share of or group by time; no figure'),
        'notices._aggregate': (NAMES, 'whether a column is there, and its type'),
        'object_relations._check_many': (NAMES, 'whether the link columns are there'),
        'object_relations._check_relation': (NAMES, 'whether the key and shown columns are there'),
        'object_relations.link_datasets': (NAMES, 'names and types, of datasets dataset_hidden lets through'),
        'object_relations.relation_columns': (NAMES, 'names and types'),
        'object_type_suggest._described': (ROOT_ONLY, 'distinct and missing go into the model prompt only for a dataset _readable_dataset lets through (dataset_hidden)'),
        'object_type_suggest._keep': (ROOT_ONLY, 'through check_definition (dataset_hidden); the counts only pick the code columns'),
        'object_types._enum_now_problems': (ROOT_ONLY, 'only from confirm_element, after refuse_if_limited'),
        'object_types._enum_problems': (GUARDED, 'values and rows go into a needs-look reason: reason_for, log_entries and may_see_definition (limited_on)'),
        'object_types._new_codes': (GUARDED, 'new values and rows go into a view\'s reason: reason_for, log_entries and may_see_definition (limited_on)'),
        'object_types._rules_readout': (NAMES, 'whether the columns are there; broken rows are counted over the reader\'s rows'),
        'object_types._type_problems': (NAMES, 'presence and type'),
        'object_types._whole_pass': (NAMES, 'presence'),
        'object_types.check_definition': (PATH, 'the counts decide whether a column may be a code column; the refusal names no figure (and dataset_hidden first)'),
        'object_types.confirm_element': (ROOT_ONLY, 'refuse_if_limited before any read'),
        'object_types.create_type': (ROOT_ONLY, 'check_definition: dataset_hidden; the response holds no count'),
        'object_types.key_preview': (NAMES, 'types; repeated keys come from check_key (dataset_hidden)'),
        'object_types.propose_meanings': (ROOT_ONLY, '403 when a row rule limits the person, before the read'),
        'object_types.type_detail': (GUARDED, '_meaning_view drops rows, values and seen under a row rule; enum_candidate is worked out over their rows (_columns_read)'),
        'object_types.type_objects': (NAMES, 'presence'),
        'object_types.update_type': (ROOT_ONLY, 'check_definition: dataset_hidden'),
        'object_views._read_problems': (PER_READER, 'with a reader (list_views, explorer._select, the queue: a person a row rule limits) the types and values are worked out over their rows, so whether '
                                                     'the latest column can be put in order is decided on them; without one it is the team\'s check, reaching others through confirm_view (refuse_if_limited) and reason_for'),
        'object_views.check_definition': (OPEN, 'save-time type check over all rows; one bit to a row-limited builder; see the card (a latest rule on a column a hidden value makes text: 400; LatestOrderTests)'),
        'object_views.view_form': (NAMES, 'names and type'),
        'review_queue._item': (GUARDED, 'limited_by_rule (limited_on): no seen counts, no meaning counts'),
        'shared_definitions._counts': (NAMES, 'presence; rule counts come from _rule_pass'),
        'type_meaning_draft.draft_type_meanings': (NAMES, 'presence, after refuse_if_limited'),
        'workspace_pipelines.resolve_inputs': (NAMES, 'names and type; a row-ruled dataset is refused as an input'),
        'workspace_questions._engine_views': (NAMES, 'types, for the view\'s kept positions over the reader\'s rows'),
    },
}
# every function whose SQL or keys name the stored profile's columns (test_reader_rows_gate holds it to the source)
PROFILE_SITES: dict[str, tuple[str, str]] = {
    'workspace_store.<module>': ('schema', 'the CREATE TABLE'),
    'table_forms.<module>': ('schema', 'the shipped CREATE TABLE forms the restore check compares a backup with; text only, never run'),
    'workspace_store._describe': ('made', 'works the profile out over the rows it is given'),
    'workspace_store.describe_groups': ('made', 'works the same profile out from a staged column\'s value groups, for import_records (streaming import)'),
    'workspace_store.import_records': ('written', 'a version\'s profile written with it (every row: a write)'),
    'object_types.dataset_columns': ('read', 'every caller is in ALL_ROW_FACTS[\'object_types.dataset_columns\']'),
    'object_types._columns_read': (PER_READER, '_describe over the reader\'s rows for a person a row rule limits'),
    'object_views._read_problems': (PER_READER, '_describe over the reader\'s rows, with a reader (a person a row rule limits on the view\'s type)'),
    'workspace_datasets.dataset_detail': (ROOT_ONLY, 'a row-ruled dataset is admins\' only (dataset_hidden; tests.test_row_rule_leaks_2.ColumnProfileTests)'),
    'workspace_datasets._near_key': (ROOT_ONLY, 'only from dataset_detail, after dataset_hidden'),
}
OPEN_AT_MOST = 4   # the OPEN entries above: the fan mark of a side not measured row by row, and the three save-time type checks (a card); a new one is a new leak, not a new entry


# --- per-reader paths, held while the tests run ---------------------------------------------------------------------------------------------------------
# The classes above say how a fact reaches a person; a few paths are checked as the tests run too, so that taking a fix back fails every probed test that walks
# the path as a person a row rule limits, not only the test written for it. A producer runs in its all-row form (ALL_ROW_FORMS: whether its arguments ask for
# every row, and the dataset it would read) in the work of a person a row rule limits on that dataset, with one of its listed callers above it on the stack
# (READER_PATHS, with a test on that caller's locals when only some of its calls must be per reader): a finding, as an unmarked read is.
def _type_dataset(conn, english: str | None) -> str | None:
    found = conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (f'objtype:{english}',)).fetchone() if english else None
    return json.loads(found[0]).get('dataset') if found else None


def _dataset_named(conn, dataset_id) -> str | None:
    found = conn.execute('SELECT name FROM dataset WHERE id = ?', (dataset_id,)).fetchone()
    return found[0] if found else None


ALL_ROW_FORMS = {   # producer: (its parameters with their defaults, as the source writes them; whether these arguments ask for every row; the dataset it reads then)
    'object_views.view_summary': ({'conn': None, 'content': None, 'reader': None}, lambda a: a['reader'] is None,
                                  lambda conn, a: _type_dataset(conn, a['content'].get('type'))),
    'workspace_store.fan_marks': ({'conn': None, 'dataset_id': None, 'reader': None}, lambda a: a['reader'] is None, lambda conn, a: _dataset_named(conn, a['dataset_id'])),
    'workspace_store.fan_origins': ({'conn': None, 'dataset_id': None, 'reader': None}, lambda a: a['reader'] is None, lambda conn, a: _dataset_named(conn, a['dataset_id'])),
    'derived_properties.open_new_values': ({'conn': None, 'row': None}, lambda a: True,   # on every derived line it is called for, whatever the property's state
                                           lambda conn, a: _type_dataset(conn, (json.loads(a['row']['content_json']).get('types') or [None])[-1])),
    'object_actions._find': ({'conn': None, 'type_content': None, 'dataset': None, 'key': None, 'ambiguous_as_missing': False, 'reader': False, 'every': False, 'index': None,
                              'grouped': False},
                             lambda a: a['reader'] is False and not a['every'] and a['index'] is None, lambda conn, a: (a['dataset'] or {}).get('name')),   # an index: read by key_index
}
READER_PATHS: dict[tuple[str, str], tuple[str, object]] = {   # (producer, caller anywhere above it): (why it is per reader there, a test on the caller's locals or None)
    ('object_views.view_summary', 'object_views.list_views'): ('the view\'s counts a person reads: over their rows (the latest rule)', None),
    ('object_views.view_summary', 'explorer._select'): ('the view\'s rows a person reads: over their rows (the latest rule)', None),
    ('workspace_store.fan_marks', 'object_types.type_detail'): ('the fan note on a type\'s page', None),
    ('workspace_store.fan_marks', 'explorer._fan_notes'): ('the fan note on the explorer\'s table and chart', None),
    ('workspace_store.fan_marks', 'review_queue._type_lines'): ('the fan note in the queue', None),
    ('workspace_store.fan_origins', 'workspace_store.fan_pipelines'): ('what refuses a sum in Q&A and marks a derived function, for a person (not the team\'s standing, user None)',
                                                                        lambda loc: loc.get('user') is not None),
    ('derived_properties.open_new_values', 'derived_properties._line'): ('new code values and their rows on the derived page: none for a limited reader', None),
    ('object_actions._find', 'object_actions.plan_step'): ('a chain\'s create key at the submit: over the runner\'s rows (the approval reads every row)', lambda loc: not loc.get('everyone')),
}


STORE_READERS = {'dataset_records', '_records_in_chunks', 'each_record', '_repeated_keys'}   # the store's readers: a site is the function above them (as above reader_rows)


def _site(stack) -> str:
    """The service's function a read was made for: just above the outermost reader_rows frame when one is on the stack, else the innermost function of
    the service outside the store's readers (STORE_READERS)."""
    frames = [f for f in stack if '/ontology_poc_generator/' in f.filename]
    inner = [i for i, f in enumerate(frames) if f.filename.endswith('/reader_rows.py')]
    if inner:
        above = frames[:inner[0]]
        return f'{above[-1].filename.rsplit("/", 1)[1][:-3]}.{above[-1].name}' if above else '?'
    for f in reversed(frames):
        if not (f.filename.endswith('/workspace_store.py') and f.name in STORE_READERS):
            return f'{f.filename.rsplit("/", 1)[1][:-3]}.{f.name}'
    return '?'


def _where() -> str:
    frames = [f for f in traceback.extract_stack() if '/ontology_poc_generator/' in f.filename]
    return ' > '.join(f'{f.filename.rsplit("/", 1)[1][:-3]}.{f.name}' for f in frames[-5:])


def _named(module: str) -> str:
    return module if module.startswith('tests.') else f'tests.{module}'


def probed(cls) -> bool:
    if _named(getattr(cls, '__module__', '') or '') in MODULES:
        return True
    for name, module in list(sys.modules.items()):
        if module is not None and _named(name) in MODULES and any(value is cls for value in vars(module).values()):
            return True
    return False


class Probe:
    def __init__(self):
        self.lock = threading.Lock()
        self.busy = threading.local()
        self.found_list: list = []
        self.seen_up_to = 0
        self.statements = 0   # statements on a dataset table checked (in someone's limited work, or nobody's)
        self.open_reads = 0   # of them, reads of a table nothing of which is kept from the person (no marker needed)
        self.sites: collections.Counter = collections.Counter()
        self.whole: collections.Counter = collections.Counter()
        self._patches: list = []

    def start(self) -> None:
        heavy_probe.STATEMENT_HOOKS.append(self.check)
        if not getattr(sqlite3.connect, 'probing', False):
            p = mock.patch.object(sqlite3, 'connect', heavy_probe._probing(sqlite3.connect, lambda cursor, rows: None))
            p.start()
            self._patches.append(p)
        for producer in ALL_ROW_FORMS:
            self._wrap(producer)

    def _wrap(self, producer: str) -> None:
        """Every name the service holds `producer` by, wrapped with _all_row (READER_PATHS) while the probe is on."""
        import functools
        import importlib
        module, name = producer.split('.')
        original = getattr(importlib.import_module(f'ontology_poc_generator.{module}'), name)   # perhaps the heavy-work probe's wrapper: hence the parameters listed

        @functools.wraps(original)
        def wrapped(*args, **kwargs):
            self._all_row(producer, args, kwargs)
            return original(*args, **kwargs)
        for held in [m for n, m in list(sys.modules.items()) if n.startswith('ontology_poc_generator') and m is not None]:
            for attr, value in list(vars(held).items()):
                if value is original:
                    p = mock.patch.object(held, attr, wrapped)
                    p.start()
                    self._patches.append(p)

    def _all_row(self, producer: str, args, kwargs) -> None:
        if getattr(self.busy, 'on', False):
            return
        from ontology_poc_generator import reader_rows
        acting, user = reader_rows.acting()
        if not acting or user is None or user.get('role') == 'admin':
            return
        here = threading.current_thread()
        if here is threading.main_thread() or heavy_probe._a_tests_own(here):
            return
        params, whole, dataset_of = ALL_ROW_FORMS[producer]
        arguments = {**params, **dict(zip(params, args)), **kwargs}
        if not whole(arguments):
            return
        frame, callers = sys._getframe(2), []
        while frame is not None:
            if '/ontology_poc_generator/' in frame.f_code.co_filename:
                callers.append((f'{frame.f_code.co_filename.rsplit("/", 1)[1][:-3]}.{frame.f_code.co_name}', frame.f_locals))
            frame = frame.f_back
        hit = [c for c, local in callers if (producer, c) in READER_PATHS and (READER_PATHS[producer, c][1] is None or READER_PATHS[producer, c][1](local))]
        if not hit:
            return
        self.busy.on = True
        try:
            conn = arguments['conn']
            name = dataset_of(conn, arguments)
            if name is None or reader_rows.own_limit(conn, name, user)[0] is None:
                return
            with self.lock:
                self.found_list.append(f'{producer} over every row of {name} for {user.get("display_name")}, under {hit[0]} (READER_PATHS: per reader there): {_where()}')
        finally:
            self.busy.on = False

    def stop(self) -> None:
        if self.check in heavy_probe.STATEMENT_HOOKS:
            heavy_probe.STATEMENT_HOOKS.remove(self.check)
        for p in reversed(self._patches):
            p.stop()
        self._patches = []

    # --- the check ---------------------------------------------------------------------------------------------------------------------------------------
    def _limited(self, conn, user) -> bool:
        if user is None or user.get('role') == 'admin':
            return False
        from ontology_poc_generator.row_rules import restriction
        if any(user.get('id') not in json.loads(ids) for (ids,) in conn.execute('SELECT user_ids_json FROM column_access').fetchall()):
            return True
        return any(restriction(conn, t, user) is not None for (t,) in conn.execute('SELECT DISTINCT type_id FROM row_rule').fetchall())

    def check(self, cursor, sql) -> None:
        if not isinstance(sql, str) or 'ds_' not in sql or getattr(self.busy, 'on', False):
            return
        here = threading.current_thread()
        if here is threading.main_thread() or heavy_probe._a_tests_own(here):
            return
        head = sql.lstrip()[:16].upper()
        if head.startswith(('PRAGMA', 'DELETE', 'DROP', 'UPDATE')):
            return
        read = set(READ.findall(sql))
        if not read:
            return
        from ontology_poc_generator import reader_rows
        acting, user = reader_rows.acting()
        self.busy.on = True
        try:
            conn = cursor.connection
            if acting and not self._limited(conn, user):
                return
            marks: dict[str, list] = {}
            for kind, key, table in MARKER.findall(sql):
                marks.setdefault(table, []).append((kind, key))
            stack = traceback.extract_stack()[:-2]
            site = _site(stack)
            said = []
            with self.lock:
                self.statements += 1
                self.sites[site] += 1
            for table in sorted(read):
                kinds = marks.get(table) or []
                if not kinds and acting and self._whole_for(conn, table, user):   # nothing of this table is kept from them: what they read is their own rows
                    with self.lock:
                        self.open_reads += 1
                    continue
                if not kinds:
                    said.append(f'{table} read unmarked at {site} ({"nobody" if not acting else user.get("display_name")}): {_where()}')
                    continue
                for kind, key in kinds:
                    if kind == 'whole':
                        with self.lock:
                            self.whole[(site, key)] += 1
                        if (site, key) not in WHOLE_DATA_SITES:
                            said.append(f'{table} read whole for {key} at {site}, not a listed site ({"nobody" if not acting else user.get("display_name")}): {_where()}')
                    elif not acting:
                        said.append(f'{table} read for a reader at {site} in nobody\'s work: {_where()}')
                    else:
                        if not self._narrow(conn, table, key, user):
                            with self.lock:
                                self.whole[(site, 'recipient')] += 1
                            if (site, 'recipient') not in WHOLE_DATA_SITES:
                                said.append(f'{table} read for a limit wider than {user.get("display_name")}\'s at {site}: {_where()}')
            if said:
                with self.lock:
                    self.found_list.extend(said)
        finally:
            self.busy.on = False

    def _whole_for(self, conn, table: str, user) -> bool:
        """No row and no column of this table is kept from the person: every row is their own (a dataset no row rule or kept column reaches)."""
        from ontology_poc_generator import reader_rows
        found = conn.execute('SELECT name FROM dataset WHERE table_name = ?', (table,)).fetchone()
        if found is None:
            return False
        clauses, removed = reader_rows.own_limit(conn, found[0], user)
        return clauses is None and not removed

    def _narrow(self, conn, table: str, key: str, user) -> bool:
        from ontology_poc_generator import reader_rows
        limit = reader_rows.known(key)
        if limit is None:
            return False
        found = conn.execute('SELECT name FROM dataset WHERE table_name = ?', (table,)).fetchone()
        if found is None:
            return False
        clauses, removed = reader_rows.own_limit(conn, found[0], user)
        mine, gone = reader_rows._canonical_limit(clauses, removed)
        theirs, theirs_gone = limit
        if mine is not None and (theirs is None or not set(mine) <= set(theirs)):
            return False
        return gone <= theirs_gone

    def found(self) -> list[str]:
        with self.lock:
            new = self.found_list[self.seen_up_to:]
            self.seen_up_to = len(self.found_list)
        if not new:
            return []
        counted = collections.Counter(new)
        return [f'{len(new)} reads of a dataset table not as the reader may read: ' + ' | '.join(f'{n}× {s}' for s, n in counted.most_common(12))]


class ReaderProbeFailure(AssertionError):
    pass


LAST: list = []
TOTALS = {'statements': 0, 'open_reads': 0, 'sites': collections.Counter(), 'whole': collections.Counter()}


def class_started(cls, result) -> None:
    if not probed(cls) or getattr(result, '_reader_probe', None) is not None:
        return
    probe = Probe()
    probe.cls = cls
    probe.start()
    result._reader_probe = probe


def class_ended(result) -> None:
    probe = getattr(result, '_reader_probe', None)
    if probe is None:
        return
    result._reader_probe = None
    probe.stop()
    LAST.append(probe)
    del LAST[:-64]
    TOTALS['statements'] += probe.statements
    TOTALS['open_reads'] += probe.open_reads
    TOTALS['sites'].update(probe.sites)
    TOTALS['whole'].update(probe.whole)
    said = probe.found()
    if said:
        from unittest.suite import _ErrorHolder
        try:
            raise ReaderProbeFailure('; '.join(said))
        except ReaderProbeFailure:
            result.addError(_ErrorHolder(f'tearDownClass ({probe.cls.__module__}.{probe.cls.__qualname__}) reader probe'), sys.exc_info())


def after_test(test, result) -> None:
    probe = getattr(result, '_reader_probe', None)
    if probe is None:
        return
    said = probe.found()
    if said:
        try:
            raise ReaderProbeFailure('; '.join(said))
        except ReaderProbeFailure:
            result.addFailure(test, sys.exc_info())


# --- the row-number gap: a row's place among the rows is not its number ------------------------------------------------------------------------------------

def gap_rows(path) -> None:
    """Every dataset table of the workspace at `path` renumbered one up: row 1 left empty, the rows, their order and every cell as they were. A row's place
    among the rows (1, 2, 3...) is then the number of the row before it: code that takes one for the other reads another row's values, for a row-limited
    person perhaps a row they may not read (G6 step 2). The answers must not change."""
    from ontology_poc_generator import query_sql
    from ontology_poc_generator.sql_names import table_row
    from ontology_poc_generator.workspace_store import _quote, open_workspace
    conn = open_workspace(path)
    try:
        conn.execute('BEGIN IMMEDIATE')
        tables = [t for (t,) in conn.execute('SELECT d.table_name FROM dataset d JOIN sqlite_master m ON m.name = d.table_name AND m.type = ?', ('table',)).fetchall()]
        for table in tables:
            row = table_row(conn, _quote(table))   # rowid, or its other name (sql_names)
            conn.execute(f'UPDATE {_quote(table)} SET {row} = {row} + ?', (GAP_FAR,))   # out of the way first: no number is held twice on the way
            conn.execute(f'UPDATE {_quote(table)} SET {row} = {row} - ?', (GAP_FAR - 1,))
        conn.execute('UPDATE fan_copy SET n = n + ?', (GAP_FAR,))   # what is kept by row number moves with its row
        conn.execute('UPDATE fan_copy SET n = n - ?', (GAP_FAR - 1,))
        conn.execute('COMMIT')
    finally:
        conn.close()
    query_sql.KEY_CHECKS.clear()   # the tables were changed in place, which no import does


GAP_FAR = 1 << 40


class GapWorld:
    """Mixed in before a test case of the row-rule leak tests: its world's tables have a row-number gap from the moment their data is in (LeakCase.world,
    AiPropertyCase.team), and every expectation of the test must still hold."""

    @contextlib.contextmanager
    def service(self, *args, **more):
        with super().service(*args, **more) as (base, out):
            self.gap_path = out / 'workspace.sqlite'
            yield base, out

    def world(self, base, *args, **more):
        team = super().world(base, *args, **more)
        gap_rows(self.gap_path)
        return team

    def team(self, base, *args, **more):
        team = super().team(base, *args, **more)
        gap_rows(self.gap_path)
        return team
