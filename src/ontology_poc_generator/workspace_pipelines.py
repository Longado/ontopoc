"""Pipelines on the workspace: a pipeline is one element (pipeline:<name>) with a person's definition (the steps of pipelines.py), a state, a confirmation snapshot
and what it reads (element_dep). It reads datasets (and the views and meanings its steps use), and the datasets it writes read it: element_dep has
input dataset <- pipeline <- output dataset <- the types built on it, which is the chain a stale flag follows.

States are the workspace's: checked (a person saved it and the definition checks ran), confirmed (another builder looked, and did not edit it), needs_look (it was
confirmed and its data moved). Saving a changed definition puts it forward again and sends everything that reads it (the output's types, their views and saved
answers) to needs_look with the cause 定义改了; a new version of an input dataset sends it to needs_look with the cause 数据变了 (pipeline_problems, called by
recheck_dependents). A type built on a pipeline's output cannot be confirmed before the pipeline is (object_types.unconfirmed_producers). The output dataset is not
an element: `outputs` of a pipeline's detail says whether the data in it is stale against the pipeline's definition and its inputs, and why.

A run (run_now) writes the outputs as new datasets or new versions, each recording the run and the input versions it came from, after checking every output
(columns, key unique and not empty); it changes nothing when an output is refused. Preview and the dry run of a confirmation run on a connection that may only read.
Pipelines are a builder's: a viewer sees none. A pipeline may not read a dataset a row rule holds back (it would carry the held-back rows to a dataset anyone may
see), nor one this person may not see; a pipeline that reads one is not shown to them.
"""
from __future__ import annotations

import copy
import hashlib
import json
import time

from ontology_poc_generator import log_chain, model_ledger, pipeline_llm, pipeline_python, pipeline_regex, rights
from ontology_poc_generator.accounts import two_person
from ontology_poc_generator.assistant_checks import drafted_mark
from ontology_poc_generator.draft_receipts import spend as spend_receipt
from ontology_poc_generator.actor import actor_id_for
from ontology_poc_generator.object_types import (
    MAX_DESCRIPTION, MAX_NAME, PIPELINE_PREFIX, stale_note, TYPE_PREFIX, VIEW_PREFIX, TypeRefused, _content, _flag, _flag_readers, _state_view, _text, dataset_columns,
    element_row, held_note, keep_unsaid, log_entries, one_telling, recheck_after_write, unconfirmed_producers, write_confirmation)
from ontology_poc_generator.pipeline_expr import COLUMN_TYPE, FUNCTION_DOCS, compile_expression, error_condition
from ontology_poc_generator.pipeline_funcs import guess_formats, number_text, prepare_patterns, register
from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.pipeline_llm import LlmRun, LlmService, cache_counts, contract_of, effective
from ontology_poc_generator.pipeline_llm_review import review_rows, review_state
from ontology_poc_generator.pipeline_ops import AGGREGATIONS, CAST_TYPES, CATALOG, UPSTREAM, aggregation_options, lpad_notices, new_context, shift_notices, visible
from ontology_poc_generator.pipelines import (
    HOWS, OUTPUT_CAP, OUTPUT_STORED_CAP, ROW_CAP, RUN_SECONDS, PipelineRunError, check_pipeline, compile_pipeline, dataset_key, deadline, needed_steps, run_pipeline, workspace_datasets)
from ontology_poc_generator.row_rules import has_rules
from ontology_poc_generator.type_access import dataset_hidden, view_input_hidden
from ontology_poc_generator.workspace_store import (
    DRAFTED_BY_MODEL, DRAFTED_MODEL_COLUMNS, SelfConfirmation, StaleElement, _key_of, _whole, apply_upload, carry_model_marks, current_dataset, dataset_records, declared_key, element_state_writes, fan_origins, input_versions, keys_made_one, log_line, not_measured, now_text, pipeline_editors, plan_upload)
from ontology_poc_generator.object_views import view_summary, view_visible
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import keeping

PREVIEW_ROWS = 100
TRIAL_ROWS = 100
TRIAL_SHOWN = 5
TOP_VALUES = 5
MAX_BODY_SPEC = 200_000   # the characters of a definition's JSON


def pipeline_id(name: str) -> str:
    return f'{PIPELINE_PREFIX}{name}'


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _canonical(spec) -> str:
    return json.dumps(spec, ensure_ascii=False, sort_keys=True)


# --- what a pipeline reads ----------------------------------------------------------------------------------------------------------------------------

def _row_ruled(conn, dataset_name: str) -> bool:
    return any(has_rules(conn, element_id) for (element_id,) in conn.execute(
        "SELECT element_id FROM element_dep WHERE depends_on = ? AND element_id LIKE 'objtype:%'", (f'dataset:{dataset_name}',)))


def resolve_inputs(conn, engine, spec, user: dict | None) -> dict:
    """What the inputs of a definition are now: {'datasets' (the engine's: name or name@vN -> table, rows, columns), 'views' (a confirmed view as a temporary table of
    the rows it keeps, on the connection the engine runs on), 'versions' ({name or name@vN or view:<name>: the dataset version read}), 'reads' (what the pipeline
    depends on), 'cleanup' (the temporary tables to drop)}. TypeRefused for an input this person may not use: a dataset they cannot see, one a row rule holds back, a view
    that is not confirmed."""
    steps = spec.get('steps') if isinstance(spec, dict) else None
    ids, views, versions, reads, cleanup = {}, {}, {}, [], []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict) or step.get('type') != 'input':
            continue
        if isinstance(step.get('dataset'), str):
            name = step['dataset']
            if dataset_hidden(conn, name, user):
                raise TypeRefused(tr(f'没有叫“{name}”的数据集', f'There is no dataset called "{name}"'), 404)
            if _row_ruled(conn, name):
                raise TypeRefused(tr(f'“{name}”的行受行规则限制，不能做管道的输入：管道会把没权限看的行带到别的数据集里', f'The rows of "{name}" are limited by a row rule, so it cannot be a pipeline input: the pipeline would carry rows you may not see into another dataset'), 409)
            pinned = step.get('version')
            found = conn.execute('SELECT id, version FROM dataset WHERE name = ? AND version = ?', (name, pinned)).fetchone() if isinstance(pinned, int) and not isinstance(pinned, bool) \
                else (lambda d: (d['id'], d['version']) if d else None)(current_dataset(conn, name))
            if found is None:
                raise TypeRefused(tr(f'没有叫“{name}”的数据集', f'There is no dataset called "{name}"') + (tr(f'的第 {pinned} 版', f' version {pinned}') if pinned is not None else ''), 404)
            ids[dataset_key(step)] = found[0]
            versions[dataset_key(step)] = found[1]
            reads.append(f'dataset:{name}')
        elif isinstance(step.get('view'), str):
            view = element_row(conn, f'{VIEW_PREFIX}{step["view"]}')
            if view is None or not view_visible(conn, view, user) or view_input_hidden(conn, view['element_id'], user):
                raise TypeRefused(tr(f'没有叫“{step["view"]}”的视图', f'There is no view called "{step["view"]}"'), 404)
            if view['state'] != 'confirmed':
                raise TypeRefused(tr(f'视图“{step["view"]}”还没有确认（{view["state"]}），不能做管道的输入', f'The view "{step["view"]}" is not confirmed ({view["state"]}), so it cannot be a pipeline input'), 409)
            content = _content(view)
            summary = view_summary(conn, content)
            if summary['problems']:
                raise TypeRefused(tr(f'视图“{step["view"]}”现在读不了：{"；".join(summary["problems"])}', f'The view "{step["view"]}" cannot be read now: {"; ".join(summary["problems"])}'), 409)
            if _row_ruled(conn, summary['dataset']):
                raise TypeRefused(tr(f'视图“{step["view"]}”的数据集受行规则限制，不能做管道的输入', f'The dataset of the view "{step["view"]}" is limited by a row rule, so it cannot be a pipeline input'), 409)
            dataset = current_dataset(conn, summary['dataset'])
            table = f'pv_{len(cleanup)}'
            engine.execute(f'DROP TABLE IF EXISTS temp.{table}')
            row = table_row(engine, _q(dataset['table_name']))   # rowid, or its other name when a column is called rowid (sql_names)
            engine.execute(f'CREATE TEMP TABLE {table} AS SELECT * FROM {_q(dataset["table_name"])} WHERE {row} IN (SELECT value FROM json_each(?))', (json.dumps(summary['positions']),))
            cleanup.append(table)
            cols = dataset_columns(conn, dataset['id'])
            views[step['view']] = {'table': table, 'rows': len(summary['positions']), 'columns': [{'name': n, 'type': c['type']} for n, c in cols.items()], 'source': dataset['name']}
            versions[f'view:{step["view"]}'] = dataset['version']
            reads.append(view['element_id'])
    return {'datasets': workspace_datasets(conn, ids), 'views': views, 'versions': versions, 'reads': reads, 'cleanup': cleanup}


def drop_temporary(engine, resolved: dict) -> None:
    for table in resolved['cleanup']:
        engine.execute(f'DROP TABLE IF EXISTS temp.{table}')


def build_context(conn, user: dict | None = None) -> tuple[dict, dict]:
    """(the context the operators read, {"dataset.column": the id of the element holding its meanings}): meanings that are confirmed, and the columns that are code
    lists in any state (a type says so, or someone wrote meanings for them), which a sum or average refuses."""
    meanings, ids, codes = {}, {}, set()
    for element_id, content, state in conn.execute("SELECT element_id, content_json, state FROM element_state WHERE element_id LIKE 'enum:%' AND content_json IS NOT NULL"):
        c = json.loads(content)
        origin = f'{c["dataset"]}.{c["column"]}'
        codes.add(origin)
        ids[origin] = element_id
        if state == 'confirmed':
            by_label: dict[str, list[str]] = {}
            for e in c['values']:
                if e['label']:
                    by_label.setdefault(e['label'], []).append(e['value'])
            meanings[origin] = by_label
    unsent = {f'{json.loads(content)["dataset"]}.{column}' for type_id, column in conn.execute('SELECT type_id, column_name FROM value_privacy')
              for (content,) in conn.execute('SELECT content_json FROM element_state WHERE element_id = ? AND content_json IS NOT NULL', (type_id,))}
    ai = set()
    for dataset, column, mark in conn.execute('SELECT d.name, m.column_name, m.mark FROM column_mark m JOIN dataset d ON d.id = m.dataset_id'):   # a column a pipeline wrote carries its marks on (any version of the dataset: the safer reading)
        (unsent if mark == 'unsent' else ai).add(f'{dataset}.{column}')
    ai |= {f'{dataset}.{column}' for dataset, column in conn.execute('SELECT d.name, c.name FROM dataset d JOIN "column" c ON c.dataset_id = d.id WHERE substr(d.origin, 1, ?) = ?',
                                                                     (len(DRAFTED_BY_MODEL), DRAFTED_BY_MODEL)) if column in DRAFTED_MODEL_COLUMNS}   # the columns of a drafted case set the model wrote (model_written_columns), any version too
    for content, in conn.execute("SELECT content_json FROM element_state WHERE element_id LIKE 'objtype:%' AND content_json IS NOT NULL"):
        c = json.loads(content)
        codes |= {f'{c["dataset"]}.{p["column"]}' for p in c['properties'] if p['enum']}
    fan = {f'{name}.{column}': origin for dataset_id, name in conn.execute('SELECT DISTINCT c.dataset_id, c.name FROM current_dataset c JOIN column_fan f ON f.dataset_id = c.dataset_id')
           for column, origin in fan_origins(conn, dataset_id).items()}   # the current version only: a later clean run takes the mark off
    ctx = new_context(meanings, codes, unsent, ai, fan)
    ctx['python_gate'] = lambda: pipeline_python.gate(conn, user)   # asked only when a Python step is about to run: the runtime check is not paid by pipelines without one
    return ctx, ids


# --- who may see and what is allowed ------------------------------------------------------------------------------------------------------------------

def _datasets_of(spec) -> list[str]:
    return [s['dataset'] for s in (spec.get('steps') or []) if isinstance(s, dict) and s.get('type') == 'input' and isinstance(s.get('dataset'), str)]


def _views_of(spec) -> list[str]:
    return [s['view'] for s in (spec.get('steps') or []) if isinstance(s, dict) and s.get('type') == 'input' and isinstance(s.get('view'), str)]


def pipeline_visible(conn, row: dict, user: dict | None) -> bool:
    """A pipeline is a builder's, and not shown to a person who may not see a dataset it reads, or a view (or the type or dataset under the view)."""
    if user is not None and user['role'] == 'viewer':
        return False
    spec = _content(row)['spec']
    if any(dataset_hidden(conn, name, user) for name in _datasets_of(spec)):
        return False
    for name in _views_of(spec):
        view = element_row(conn, f'{VIEW_PREFIX}{name}')
        if view is not None and (not view_visible(conn, view, user) or view_input_hidden(conn, view['element_id'], user)):
            return False
    return True


def runnable(row: dict) -> bool:
    """Whether a pipeline may be run by a schedule: its definition has been confirmed by someone. A pipeline whose confirmation went stale because the data it reads
    moved (cause 数据变了, on itself) still is: that move is what the run is for, and a schedule that waited for a person to confirm after every new version could
    never follow its upstream. One whose logic was changed since, or that was never confirmed, is not."""
    return row['state'] == 'confirmed' or (row['state'] == 'needs_look' and row['cause'] == 'data' and row['via'] == 'self')


class ScheduledDefinitionChanged(ValueError):
    """The scheduled occurrence no longer has the confirmed definition it started with."""


def _pipeline_row(conn, name, user: dict | None, *, scheduled_version: int | None = None) -> dict:
    row = element_row(conn, pipeline_id(str(name)))
    if row is None or not pipeline_visible(conn, row, user):
        raise TypeRefused(tr('没有这条管道', 'No such pipeline'), 404)
    if scheduled_version is not None and (not runnable(row) or _content(row)['definition_version'] != scheduled_version):
        raise ScheduledDefinitionChanged(tr('准备运行期间管道定义或确认状态变了，本次调度已跳过', 'The pipeline definition or its confirmation changed during preparation. This scheduled run was skipped'))
    return row


def producer_of(conn, dataset_name: str) -> str | None:
    """The id of the pipeline that writes this dataset, if one does."""
    found = conn.execute("SELECT depends_on FROM element_dep WHERE element_id = ? AND depends_on LIKE 'pipeline:%'", (f'dataset:{dataset_name}',)).fetchone()
    return found[0] if found else None


def _upstream(conn, dataset_name: str, seen: set[str]) -> set[str]:
    """Every dataset this one is made from, through the pipelines that write it."""
    producer = producer_of(conn, dataset_name)
    if producer is None:
        return seen
    for (depends_on,) in conn.execute("SELECT depends_on FROM element_dep WHERE element_id = ? AND depends_on LIKE 'dataset:%'", (producer,)).fetchall():
        name = depends_on[len('dataset:'):]
        if name not in seen:
            seen.add(name)
            _upstream(conn, name, seen)
    return seen


def _check_outputs(conn, spec: dict, own: str, user: dict | None) -> None:
    """Each output is a dataset that is new, or that this pipeline already writes, or that a person says (mode "new_version") it is to take over; never one another
    pipeline writes, one a person may not see, or one this pipeline reads (a loop)."""
    reads = set(_datasets_of(spec))
    for step in spec['steps']:
        if step['type'] != 'output':
            continue
        name, mode = step['name'], step.get('mode')
        if mode not in (None, 'new', 'new_version'):
            raise TypeRefused(tr(f'输出“{name}”的 mode 只能是 new（新数据集）或 new_version（接管已有的数据集写新版本）', f'The mode of the output "{name}" must be new (a new dataset) or new_version (take over an existing dataset and write new versions)'))
        if dataset_hidden(conn, name, user):
            raise TypeRefused(tr(f'没有叫“{name}”的数据集可以写入，也不能用这个名字新建', f'There is no dataset called "{name}" to write to, and this name cannot be used to create one'), 409)
        producer = producer_of(conn, name)
        if producer not in (None, own):
            raise TypeRefused(tr(f'数据集“{name}”已经是管道“{_content(element_row(conn, producer))["name"]}”的输出，一个数据集只能有一条管道写', f'The dataset "{name}" is already an output of the pipeline "{_content(element_row(conn, producer))["name"]}", and a dataset can only be written by one pipeline'), 409)
        if current_dataset(conn, name) is not None and producer is None and mode != 'new_version':
            raise TypeRefused(tr(f'已经有叫“{name}”的数据集，不是管道写的。要让这条管道接管它、以后写它的新版本，输出里写 "mode": "new_version"；要新建，请换一个名字', f'A dataset called "{name}" already exists and was not written by a pipeline. To let this pipeline take it over and write its new versions from now on, write "mode": "new_version" in the output; to create a new one, use another name'), 409)
        if (step.get('write') or 'replace') != 'replace' and (declared := declared_key(conn, name)) is not None and _key_names(step) != declared:
            raise TypeRefused(tr(f'输出“{name}”上的对象类型声明的主键是 {"、".join(declared)}，这个输出的主键要和它一样才能按主键更新或追加：换一个主键会改变对象的身份', f'The object types on the output "{name}" declare the key {", ".join(declared)}; an output that updates by key or appends must use the same key, because another key changes what an object is'), 409)
        upstream = reads | {n for r in reads for n in _upstream(conn, r, set())}
        if name in upstream:
            raise TypeRefused(tr(f'输出“{name}”也是这条管道（或它上游的管道）要读的数据，会绕成一圈', f'The output "{name}" is also data this pipeline (or a pipeline upstream of it) reads, which would go in a circle'), 409)


def _key_names(step: dict) -> list[str]:
    """The columns that make the key of an output step as written (pipelines._output): its one column, or the column built from several."""
    key = step.get('key')
    cols = key.get('columns') if isinstance(key, dict) else None
    if not cols:
        return []
    return list(cols) if len(cols) == 1 and not key.get('as') else [key.get('as') or tr('键', 'key')]


def _last_written(conn, pipeline: str | None, dataset_name: str) -> dict | None:
    """The latest version of this dataset this pipeline wrote: {'id', 'write', 'key'} (what the pipeline recorded in the version's changes), or None."""
    if pipeline is None:
        return None
    for dataset_id, changes in conn.execute('SELECT id, changes_json FROM dataset WHERE name = ? ORDER BY version DESC', (dataset_name,)):
        made = (json.loads(changes) if changes else {}).get('pipeline') or {}
        if made.get('id') == pipeline:
            return {'id': dataset_id, 'write': made.get('write'), 'key': made.get('key')}
    return None


def _key_changed(conn, pipeline: str | None, step: dict, key: list[str]) -> bool:
    """An output that updates by key or appends, whose last version this pipeline wrote that way on another key: the rows stored were merged on the old one."""
    last = _last_written(conn, pipeline, step['name'])
    if not (last and last['write'] in ('upsert', 'append') and last['key'] is not None and list(last['key']) != list(key)):
        return False
    existing = current_dataset(conn, step['name'])
    if not last['key'] and key and existing and existing['rows_stored'] <= OUTPUT_STORED_CAP:   # from no key to a key: nothing is rewritten when the rows stored already tell themselves apart by it
        rows = dataset_records(conn, existing, _whole(existing, 'write'))
        filled = all(r.get(c) not in (None, '') for r in rows for c in key)
        return not (filled and len({_key_of(r, key) for r in rows}) == len(rows))
    return True


def _outputs(spec: dict) -> list[str]:
    return [s['name'] for s in spec['steps'] if s['type'] == 'output']


def _may_write(conn, names, user: dict | None) -> None:
    """Refused (403, with the reason code) when one of these outputs backs a type this person may not edit (rights.may_write_dataset): a run writes them, and
    writing, editing or confirming the definition decides what a later run writes there, so an off-list pair cannot write a listed type's rows through it.
    An output kept from them is left to _check_outputs, which says it is not there."""
    rights.refuse_dataset(conn, user, [n for n in dict.fromkeys(names) if not dataset_hidden(conn, n, user)], TypeRefused, detail=lambda code: {'code': code})


def _may_write_now(conn, names, user: dict | None) -> None:
    """_may_write inside the run's write: an output kept from the runner since the run began is not there for them now (the words _check_outputs says), so it is
    refused here rather than left out of the check and written. The edit lists first, then sight, in the order of the checks before the run (run_now)."""
    _may_write(conn, names, user)
    for name in dict.fromkeys(names):
        if dataset_hidden(conn, name, user):
            raise TypeRefused(tr(f'没有叫“{name}”的数据集可以写入，也不能用这个名字新建', f'There is no dataset called "{name}" to write to, and this name cannot be used to create one'), 409)


def _may_write_outputs(conn, spec: dict, user: dict | None) -> None:
    _may_write(conn, _outputs(spec), user)


# --- the definition a person writes -------------------------------------------------------------------------------------------------------------------

def check_definition(conn, engine, payload: dict, user: dict | None, name: str | None = None, own: str | None = None, outputs_free: bool = True) -> dict:
    """{'content' (name, description, spec), 'reads', 'outputs', 'versions', 'ctx', 'resolved'} for a pipeline as a person wrote it: its inputs may be used, every step
    and operator checks against the columns it reads (names and types), the outputs are free to write (unless `outputs_free` is off: a preview of a draft does not write).
    TypeRefused says what is wrong. The caller drops the temporary tables (drop_temporary) when done."""
    name = _text(payload.get('name') if name is None else name, tr('管道的名字', 'the pipeline name'), MAX_NAME, field='name')
    if ':' in name or '/' in name or '?' in name or '#' in name or name in ('options', 'new'):
        raise TypeRefused(tr('管道的名字不能有冒号、斜杠、问号、井号，也不能叫 options 或 new', 'A pipeline name cannot contain a colon, slash, question mark or hash, and cannot be called options or new'))
    description = _text(payload.get('description') or '', tr('说明', 'description'), MAX_DESCRIPTION, required=False, prose=True, field='description')
    spec = payload.get('spec')
    if not isinstance(spec, dict) or len(_canonical(spec)) > MAX_BODY_SPEC:
        raise TypeRefused(tr('管道要写成 {"steps": […]}，不能太大', 'A pipeline must be written as {"steps": [...]} and cannot be too big'))
    resolved = resolve_inputs(conn, engine, spec, user)
    try:
        ctx, meaning_ids = build_context(conn, user)
        checked = check_pipeline(spec, resolved['datasets'], resolved['views'], ctx)
        if outputs_free:
            _check_outputs(conn, checked, own or pipeline_id(name), user)
    except (ValueError, TypeRefused) as exc:
        drop_temporary(engine, resolved)
        if isinstance(exc, TypeRefused):
            raise
        raise TypeRefused(str(exc)) from None
    reads = [*dict.fromkeys(resolved['reads']), *(meaning_ids[o] for o in sorted(ctx['used']) if o in meaning_ids)]
    outputs = [s['name'] for s in checked['steps'] if s['type'] == 'output']
    return {'content': {'name': name, 'description': description, 'spec': checked}, 'reads': reads, 'outputs': outputs, 'versions': resolved['versions'], 'ctx': ctx, 'resolved': resolved}


def _write(conn, change: tuple, reads: list[str], outputs: list[str], version_row: tuple | None, versions: dict | None = None, after=None) -> None:
    """The element, what it reads, the datasets it writes and the definition version, all or nothing (and `after(conn)` in the same transaction)."""
    element_id = change[0]
    try:
        with one_telling(conn), element_state_writes(conn, [change], versions):   # what the edit sends back is told once it is written
            conn.execute('DELETE FROM element_dep WHERE element_id = ?', (element_id,))
            conn.executemany('INSERT OR IGNORE INTO element_dep(element_id, depends_on) VALUES (?, ?)', [(element_id, r) for r in reads])
            conn.execute("DELETE FROM element_dep WHERE depends_on = ? AND element_id LIKE 'dataset:%'", (element_id,))
            conn.executemany('INSERT OR IGNORE INTO element_dep(element_id, depends_on) VALUES (?, ?)', [(f'dataset:{o}', element_id) for o in outputs])
            if version_row:
                conn.execute('INSERT INTO pipeline_version(pipeline_id, version, definition_json, saved_by, saved_by_user_id, saved_at) VALUES (?, ?, ?, ?, ?, ?)', version_row)
            if after:
                after(conn)
    except StaleElement:
        raise TypeRefused(stale_note(), 409) from None


def _flag_takeover(conn, name: str, datasets: list[str]) -> None:
    """A pipeline nobody has confirmed writes (or is now to write) these datasets: what is confirmed on them, types, views, other pipelines, goes to needs_look for new
    data and says which pipeline, since confirming a type means confirming the pipeline under it too (unconfirmed_producers). Inside the caller's transaction."""
    for dataset in datasets:
        _flag(conn, f'dataset:{dataset}', tr(f'数据集“{dataset}”现在由管道“{name}”写，这条管道还没有确认', f'The dataset "{dataset}" is now written by the pipeline "{name}", which is not confirmed yet'), pipeline_id(name), [], 'data', 'self')


def _version_row(element_id: str, version: int, content: dict, who: str | None) -> tuple:
    return (element_id, version, json.dumps({'spec': content['spec'], 'description': content['description']}, ensure_ascii=False, sort_keys=True), who, actor_id_for(who), now_text())


def _change(content: dict, version: int, versions: dict, who: str | None) -> tuple:
    anchors = {'definition_version': version, 'inputs': versions}
    return (pipeline_id(content['name']), 'checked', f'pipeline:{content["name"]}@d{version}', who, {**content, 'definition_version': version}, anchors, who)


def _saved_steps(payload: dict) -> list:
    spec = payload.get('spec')
    return spec.get('steps') or [] if isinstance(spec, dict) else []


def _python_steps(spec) -> set:
    steps = spec.get('steps') if isinstance(spec, dict) else None
    return {json.dumps(pipeline_python.step_fields(s), ensure_ascii=False, sort_keys=True) for s in steps or [] if isinstance(s, dict) and s.get('type') == 'python'}


def refuse_token_python(user: dict | None, old_spec, new_spec) -> None:
    """A token (an agent, a script) never creates, changes or removes a Python step: the whole step counts (where it reads from, what it reads, what it writes,
    its code), not only the code. 403 before anything is checked or written."""
    if user is not None and user.get('token_id') is not None and _python_steps(old_spec) != _python_steps(new_spec):
        raise TypeRefused(tr('Python 步骤只能由建设者在页面上写或改，令牌和智能体不行', 'Only a builder at the page can write or change a Python step, not a token or an agent'), 403)


def create_pipeline(conn, payload: dict, who: str | None, user: dict | None, engine=None) -> dict:
    """Put a pipeline forward (state checked, the person who wrote it its proposer): {'id', 'definition_version'}."""
    engine = engine or conn
    refuse_token_python(user, None, payload.get('spec'))
    found = check_definition(conn, engine, payload, user)
    try:
        _may_write(conn, found['outputs'], user)
    except TypeRefused:
        drop_temporary(engine, found['resolved'])
        raise
    if mark := drafted_mark(conn, payload, who, user, 'pipeline', _saved_steps(payload), None, found['content']['name']):
        found['content'] = {**found['content'], 'drafted': mark}
    try:
        element_id = pipeline_id(found['content']['name'])
        if element_row(conn, element_id):
            raise TypeRefused(tr(f'已经有叫“{found["content"]["name"]}”的管道', f'A pipeline called "{found["content"]["name"]}" already exists'), 409)
        for (other,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'pipeline:%'"):
            if other.casefold() == element_id.casefold():
                raise TypeRefused(tr(f'已经有叫“{other[len(PIPELINE_PREFIX):]}”的管道（名字不分大小写）', f'A pipeline called "{other[len(PIPELINE_PREFIX):]}" already exists (names are not case-sensitive)'), 409)
        _write(conn, _change(found['content'], 1, found['versions'], who), found['reads'], found['outputs'], _version_row(element_id, 1, found['content'], who), None,
               lambda c: _flag_takeover(c, found['content']['name'], found['outputs']))
        spend_receipt(conn, payload, user)
    finally:
        drop_temporary(engine, found['resolved'])
    return {'id': found['content']['name'], 'definition_version': 1}


def update_pipeline(conn, payload: dict, who: str | None, user: dict | None, engine=None) -> dict:
    """{id, version, description?, spec?}: save a changed definition. A changed spec is a new definition version: the pipeline is put forward again as this person's,
    and what read it (the datasets it writes, the types on them, their views, saved answers) goes to needs_look, cause 定义改了. A pipeline that was sent back, or a
    model's draft, is put forward again by saving it. A new description is a change of the pipeline exactly as a changed step is (the Leader's ruling, 2026-11-23: a
    pipeline is a definition, and no words stand beside a confirmation nobody gave them): a new definition version, saved by this person, who may not confirm it
    (_editors), with what reads it sent back the same way; words put back are another change, as steps put back are. 409 when the version has moved. The name is the id."""
    engine = engine or conn
    row = _pipeline_row(conn, payload.get('id'), user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('这条管道在你打开之后被改了，请刷新后再改', 'This pipeline was changed after you opened it. Refresh and edit again'), 409)
    old = _content(row)
    refuse_token_python(user, old['spec'], payload.get('spec', old['spec']))
    with keeping(old):   # a name or text it already holds is not refused again by a newer rule
        found = check_definition(conn, engine, keep_unsaid({**payload, 'spec': payload.get('spec', old['spec'])}, old), user, old['name'], row['element_id'])   # what is not sent stays
    try:
        _may_write(conn, [*_outputs(old['spec']), *found['outputs']], user)   # what it wrote and what it will write
        new, element_id = found['content'], row['element_id']
        if mark := drafted_mark(conn, payload, who, user, 'pipeline', _saved_steps(payload), old.get('drafted'), old['name']):   # saved from the assistant's draft: who, when (an ordinary save keeps it)
            new = {**new, 'drafted': mark}
        changed = _canonical(new['spec']) != _canonical(old['spec']) or new['description'] != old['description']   # its words are part of it, as its steps are
        if changed or row['state'] in ('proposed', 'rejected'):
            version = old['definition_version'] + (1 if changed else 0)
            after = (lambda c: _flag_readers(c, element_id, tr(f'管道“{old["name"]}”的定义改了（第 {version} 版）', f'The definition of the pipeline "{old["name"]}" changed (version {version})'), [], 'definition')) if changed else None
            _write(conn, _change(new, version, found['versions'], who), found['reads'], found['outputs'], _version_row(element_id, version, new, who) if changed else None,
                   {element_id: row['version']}, after)
            spend_receipt(conn, payload, user)
            return {'id': old['name'], 'state': 'checked', 'definition_version': version, 'changed': changed}
        return {'id': old['name'], 'state': row['state'], 'definition_version': old['definition_version'], 'changed': False}
    finally:
        drop_temporary(engine, found['resolved'])


# --- running: preview, review, run -------------------------------------------------------------------------------------------------------------------

def _execute(engine, spec: dict, resolved: dict, ctx: dict, upto=None, after=None, llm=None) -> dict:
    """`llm`: the model's part of the run (pipeline_llm.LlmRun) when the pipeline has an LLM step."""
    return run_pipeline(engine, spec, resolved['datasets'], resolved['views'], ctx['codes'], ROW_CAP, {**ctx, 'llm': llm}, upto, after)


def llm_scope(name: str | None, user: dict | None, spec: dict) -> str:
    """Whose the kept answers of this definition are: a saved pipeline's own (whoever asks, the same checks stand in front of them), and for a draft that is not saved this person's,
    for what it reads. What one person tried on a draft is not another's to read, and trying the same text is no way to learn that it was tried."""
    if name:
        return pipeline_id(name)
    reads = sorted(f'{kind}:{s[kind]}' for s in spec.get('steps') or [] if isinstance(s, dict) and s.get('type') == 'input' for kind in ('dataset', 'view') if isinstance(s.get(kind), str))
    return 'draft:' + hashlib.sha256(json.dumps([user['id'] if user else None, reads], ensure_ascii=False).encode()).hexdigest()[:20]


def llm_run(conn, service, scope: str, mode: str, lease=None, known=None, limit=None) -> LlmRun:
    """The model's part of a run for the answers kept under `scope` (llm_scope): "cache" reads kept answers (and `known`, what the step before the run was told), "run" calls the model."""
    return LlmRun(conn, service or LlmService(), scope, mode, lease, known, limit)


def node_stats(conn, table: str, columns: list[dict]) -> list[dict]:
    """Per column of a table: how many are empty, how many distinct values, the smallest and the largest and (for numbers) the mean; for text the length range and
    the commonest values. Over every row (basis full), not a sample."""
    out = []
    for c in visible(columns):
        q = _q(c['name'])
        nulls = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {q} IS NULL OR TRIM(CAST({q} AS TEXT)) = ''").fetchone()[0]
        stat = {'name': c['name'], 'type': c['type'], 'nulls': nulls, 'distinct': conn.execute(f'SELECT COUNT(DISTINCT {q}) FROM {table}').fetchone()[0],
                **({'model_written': True} if c.get('ai') else {})}   # its min, max and commonest values are what a model wrote (model_text.LABELS)
        if c['type'] in ('integer', 'decimal'):
            low, high, mean = conn.execute(f'SELECT MIN(CAST({q} AS REAL)), MAX(CAST({q} AS REAL)), AVG(CAST({q} AS REAL)) FROM {table}').fetchone()
            stat |= {'min': _plain(low), 'max': _plain(high), 'mean': None if mean is None else round(mean, 4)}
        else:
            low, high = conn.execute(f'SELECT MIN({q}), MAX({q}) FROM {table}').fetchone()
            stat |= {'min': low, 'max': high}
            if c['type'] in ('text', 'month'):
                stat['length'] = list(conn.execute(f'SELECT MIN(LENGTH({q})), MAX(LENGTH({q})) FROM {table}').fetchone())
            stat['top'] = [{'value': v, 'rows': n} for v, n in conn.execute(f'SELECT {q}, COUNT(*) FROM {table} WHERE {q} IS NOT NULL GROUP BY {q} ORDER BY 2 DESC, 1 LIMIT {TOP_VALUES}')]
        out.append(stat)
    return out


def _plain(value):
    return None if value is None else int(value) if float(value).is_integer() else round(float(value), 4)


def _column_info(columns: list[dict], ctx: dict) -> list[dict]:
    """The columns a person sees with their types, the badge (new or replaced) a step gave them, and what each may be used for: its confirmed meanings, the
    aggregations it may have."""
    options = aggregation_options(columns, ctx['codes'])
    return [{**{k: c[k] for k in ('name', 'type', 'badge', 'aggregation', 'origin', 'english_name', 'extracted', 'split', 'cut', 'json', 'constant', 'renamed_from') if k in c},
             'code': c.get('origin') in ctx['codes'], 'meanings': ctx['meanings'].get(c.get('origin')), 'aggregations': options[c['name']],
             **({'model_written': True} if c.get('ai') else {})} for c in visible(columns)]   # made from what a model wrote: its cells are labelled (check D-1)


def preview(conn, engine, payload: dict, user: dict | None, llm: LlmService | None = None) -> dict:
    """{id | spec, node, operator?, rows?}: the first rows of one node, computed from the inputs up to it (with `operator`, only the first operators of a transform node
    up to that one), with the node's report (rows in and out, what each operator affected, the join's fan-out, the output's key), its columns and their statistics over
    all rows (basis full)."""
    engine = engine or conn
    spec, name = _spec_of(conn, payload, user)
    node = payload.get('node')
    if not isinstance(node, str) or node not in {s['id'] for s in spec.get('steps', []) if isinstance(s, dict)}:
        raise TypeRefused(tr('要写预览哪一个步骤（node）', 'Say which step to preview (node)'))
    spec = {**copy.deepcopy(spec), 'steps': [s for s in copy.deepcopy(spec['steps']) if s.get('id') in needed_steps(spec, [node])]}   # what the node reads and nothing after it: a step further down that is wrong does not stop this one
    if payload.get('operator') is not None:
        step = next(s for s in spec['steps'] if s['id'] == node)
        if step.get('type') != 'transform' or not isinstance(payload['operator'], int) or not 0 <= payload['operator'] < len(step['operators']):
            raise TypeRefused(tr('预览到第几个操作（operator）要写成这个转换步骤里的序号，从 0 数起', 'The operator to preview up to must be its position in this transform step, counting from 0'))
        step['operators'] = step['operators'][:payload['operator'] + 1]
    found = check_definition(conn, engine, {'name': name or 'preview', 'spec': spec}, user, outputs_free=False)
    captured = {}

    def take(c, report, compiled):
        if report['id'] == node:
            limit = min(max(int(payload.get('rows') or PREVIEW_ROWS), 1), PREVIEW_ROWS)
            cols = [c2['name'] for c2 in visible(compiled['columns'])]
            captured['rows'] = [list(r) for r in c.execute(f'SELECT {", ".join(_q(n) for n in cols)} FROM {compiled["table"]} ORDER BY {table_row(c, compiled["table"])} LIMIT {limit}')]
            captured['stats'] = node_stats(c, compiled['table'], compiled['columns'])
            captured['columns'] = _column_info(compiled['columns'], found['ctx'])
    try:
        register(engine)
        result = _execute(engine, found['content']['spec'], found['resolved'], found['ctx'], needed_steps(found['content']['spec'], [node]), take, llm_run(conn, llm, llm_scope(name, user, spec), 'cache'))
    except (ValueError, PipelineRunError) as exc:
        raise TypeRefused(str(exc), 409, python_detail(exc)) from None
    finally:
        drop_temporary(engine, found['resolved'])
    report = next(n for n in result['nodes'] if n['id'] == node)
    if report['type'] == 'output':
        report['output']['status'] = output_status(conn, report['output'], _output_step(found['content']['spec'], node), name)
    return {'node': {k: v for k, v in report.items() if k not in ('sql', 'column_types')}, 'columns': captured['columns'], 'rows': captured['rows'], 'stats': captured['stats'],
            'basis': 'full', 'inputs': found['versions'], 'limit': PREVIEW_ROWS}


def summary(conn, engine, payload: dict, user: dict | None, llm: LlmService | None = None) -> dict:
    """{id | spec}: every node's report (rows in and out, what each operator did, the join's fan-out, an output's key and status line, its columns with types) from a run
    on the current data with nothing written and no rows returned: what the graph shows on each card. A draft that does not check still shows the steps before the first one
    that is wrong, with `error` saying what is wrong and `checked_steps` how many were run; one whose first step is wrong is refused with the reason (409 or 400)."""
    engine = engine or conn
    spec, name = _spec_of(conn, payload, user)
    steps = spec.get('steps') if isinstance(spec, dict) else None
    first_error, found = None, None
    for count in ([len(steps), *range(len(steps) - 1, 0, -1)] if isinstance(steps, list) and steps else [None]):
        try:
            found = check_definition(conn, engine, {'name': name or 'preview', 'spec': spec if count in (None, len(steps)) else {**spec, 'steps': steps[:count]}}, user, outputs_free=False)
            break
        except TypeRefused as exc:
            first_error = first_error or exc
    if found is None:
        raise first_error
    try:
        register(engine)
        result = _execute(engine, found['content']['spec'], found['resolved'], found['ctx'], llm=llm_run(conn, llm, llm_scope(name, user, spec), 'cache'))
    except (ValueError, PipelineRunError) as exc:
        raise TypeRefused(str(exc), 409) from None
    finally:
        drop_temporary(engine, found['resolved'])
    nodes = [{k: v for k, v in n.items() if k != 'sql'} for n in result['nodes']]
    for n in nodes:
        if n['type'] == 'output':
            n['output']['status'] = output_status(conn, n['output'], _output_step(found['content']['spec'], n['id']), name)
    first_error = str(first_error) if first_error else None
    return {'nodes': nodes, 'inputs': found['versions'], 'error': first_error, 'checked_steps': len(found['content']['spec']['steps'])}


def columns_at(conn, engine, payload: dict, user: dict | None) -> dict:
    """{id | spec, step, operator?}: the columns a transform's operator reads (what the operators before it left), with types, meanings and the aggregations each may have:
    what the operator forms offer to pick from."""
    engine = engine or conn
    found, compiled, _ = _columns_before(conn, engine, payload, user)
    try:
        return {'columns': _column_info(compiled['columns'], found['ctx'])}
    finally:
        drop_temporary(engine, found['resolved'])


def _output_step(spec: dict, node: str) -> dict:
    return next(s for s in spec['steps'] if s['id'] == node)


def _spec_of(conn, payload: dict, user: dict | None) -> tuple[dict, str | None]:
    """(the definition a request is about, the name of the pipeline it belongs to or None): a draft sent as `spec` (an editor's unsaved changes, which may belong to the
    saved pipeline `id`), else the saved pipeline `id`."""
    saved = _pipeline_row(conn, payload['id'], user) if payload.get('id') is not None else None
    if isinstance(payload.get('spec'), dict):
        return payload['spec'], _content(saved)['name'] if saved else None
    if saved is None:
        raise TypeRefused(tr('要写是哪条管道（id），或者一份还没保存的定义（spec）', 'Say which pipeline (id), or give a definition that is not saved yet (spec)'))
    return _content(saved)['spec'], _content(saved)['name']


def output_status(conn, report: dict, step: dict, pipeline: str | None = None) -> dict:
    """The status line of an output: 匹配 (the columns it must have are all there), 丢列 (and some columns of the step it reads are left out), 错误 (a column the dataset
    it writes to already has is missing, so writing would break what reads it). The columns required are those of the dataset's current version when it exists, else the
    columns chosen. A column is matched by its name. An output that updates by key or appends keeps what people added, so its required columns are those of the version this
    pipeline last wrote (none when it has written none)."""
    shown = [c['name'] for c in report['columns']]
    existing = current_dataset(conn, step['name'])
    base = existing
    if existing and (step.get('write') or 'replace') != 'replace':
        last = _last_written(conn, pipeline, step['name'])
        base = {'id': last['id']} if last else None
    required = [r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ? ORDER BY position', (base['id'],))] if base else shown
    matched = sum(1 for r in required if r in shown)
    dropped = len(report['dropped'])
    if matched < len(required):
        missing = [r for r in required if r not in shown]
        return {'state': 'error', 'matched': matched, 'required': len(required), 'dropped': dropped, 'missing': missing, 'text': tr(f'错误 ({matched}/{len(required)})：缺 {"、".join(missing)}', f'Error ({matched}/{len(required)}): missing {", ".join(missing)}')}
    if dropped:
        return {'state': 'dropped', 'matched': matched, 'required': len(required), 'dropped': dropped, 'missing': [], 'text': tr(f'丢列 ({matched}/{len(required)}, {dropped} 列丢弃)', f'Columns dropped ({matched}/{len(required)}, {dropped} dropped)')}
    return {'state': 'match', 'matched': matched, 'required': len(required), 'dropped': 0, 'missing': [], 'text': tr(f'匹配 ({matched}/{len(required)} 必需列)', f'Match ({matched}/{len(required)} required columns)')}


def _compact(nodes: list[dict]) -> list[dict]:
    """What a run record keeps of each node: the counts, what each operator did, the join's report and the output's key report, not the SQL."""
    return [{k: v for k, v in n.items() if k not in ('sql', 'column_types')} for n in nodes]


def _inputs_now(conn, content: dict) -> dict:
    """The dataset versions the definition would read now: the version a step pins, else the current one."""
    out = {}
    for step in content['spec']['steps']:
        if step['type'] == 'input' and 'dataset' in step:
            current = current_dataset(conn, step['dataset'])
            out[dataset_key(step)] = step['version'] if step.get('version') is not None else current['version'] if current else None
        elif step['type'] == 'input':
            view = element_row(conn, f'{VIEW_PREFIX}{step["view"]}')
            type_row = element_row(conn, f'{TYPE_PREFIX}{_content(view)["type"]}') if view else None
            current = current_dataset(conn, _content(type_row)['dataset']) if type_row else None
            out[f'view:{step["view"]}'] = current['version'] if current else None
    return out


def review(conn, engine, payload: dict, user: dict | None, llm: LlmService | None = None) -> dict:
    """{id}: what a second person reads before confirming: the steps that changed since the last confirmation (ADD / MOD / DEL, with before and after), and the
    statistics of every node's output then (kept with that confirmation) and now (a run on the current data, nothing written)."""
    engine = engine or conn
    row = _pipeline_row(conn, payload.get('id'), user)
    content = _content(row)
    last = _last_confirmation(conn, row['element_id'])
    before_spec = last['content']['spec'] if last else None
    stats_now = _dry_run(conn, engine, row, user, llm)
    return {'id': content['name'], 'ai_nodes': ai_nodes(conn, content, llm.model if llm else None), 'definition_version': content['definition_version'], 'compared_with': last['content']['definition_version'] if last else None,
            'changes': diff_specs(before_spec, content['spec']), 'stats_before': last['anchors']['stats'] if last and last['anchors'] else None, 'rows_before': last['anchors'].get('rows') if last and last['anchors'] else None,
            'stats_now': stats_now['stats'],
            'rows_now': stats_now['rows'], 'inputs_now': stats_now['inputs'], 'failures': stats_now['failures']}


def _last_confirmation(conn, element_id: str) -> dict | None:
    """The latest confirmation snapshot: {'content' (the definition confirmed), 'versions' (the dataset versions it was confirmed on), 'anchors' (what was kept with it:
    the statistics of each node's output then)}."""
    found = conn.execute('SELECT content_json, dataset_versions_json, snapshot_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
    return None if not found else {'content': json.loads(found[0]), 'versions': json.loads(found[1]), 'anchors': json.loads(found[2]) if found[2] else None}


def diff_specs(old: dict | None, new: dict) -> list[dict]:
    """Per step: ADD, MOD or DEL with the step as it was and as it is."""
    before = {s['id']: s for s in (old or {}).get('steps', [])}
    after = {s['id']: s for s in new['steps']}
    out = [{'id': i, 'change': 'ADD', 'before': None, 'after': s} for i, s in after.items() if i not in before]
    out += [{'id': i, 'change': 'MOD', 'before': before[i], 'after': s} for i, s in after.items() if i in before and _canonical(before[i]) != _canonical(s)]
    out += [{'id': i, 'change': 'DEL', 'before': s, 'after': None} for i, s in before.items() if i not in after]
    return out


def _dry_run(conn, engine, row: dict, user: dict | None, llm: LlmService | None = None) -> dict:
    """The pipeline run on the current data with nothing written: the statistics of each node, rows per node, failures per node and the inputs read. TypeRefused (409) when
    it cannot be run."""
    engine = engine or conn
    content = _content(row)
    resolved = resolve_inputs(conn, engine, content['spec'], user)
    ctx, _ = build_context(conn, user)
    stats = {}
    try:
        register(engine)
        result = _execute(engine, content['spec'], resolved, {**ctx, 'pattern_budget': pipeline_regex.BUDGET_RUN}, None,   # the whole data, as a run reads it
                          lambda c, report, compiled: stats.__setitem__(report['id'], node_stats(c, compiled['table'], compiled['columns'])),
                          llm_run(conn, llm, pipeline_id(content['name']), 'cache'))
        problems = _output_problems(conn, result['nodes'], content['spec'], content['name'])
        if problems:
            raise TypeRefused(tr('；', '; ').join(problems), 409)
    except TypeRefused:
        raise
    except (ValueError, PipelineRunError) as exc:
        raise TypeRefused(tr(f'按现在的数据运行不了：{exc}', f'It cannot run on the data as it is now: {exc}'), 409) from None
    finally:
        drop_temporary(engine, resolved)
    return {'stats': stats, 'rows': {n['id']: n.get('rows_out') for n in result['nodes']}, 'inputs': resolved['versions'],
            'failures': {n['id']: n['failures'] for n in result['nodes'] if n.get('failures')}}


def _output_problems(conn, nodes: list[dict], spec: dict, pipeline: str | None = None, once: bool = False) -> list[str]:
    """What stops each output being written: a column the dataset already has is missing, a key that repeats (the keys listed) or is empty, no rows."""
    problems, guest = [], _python_steps(spec)   # with a Python step, key values may be the guest's text: counts only, never the values
    for n in nodes:
        if n['type'] != 'output' or n.get('skipped'):
            continue
        step = _output_step(spec, n['id'])
        out, name, mode = n['output'], step['name'], step.get('write') or 'replace'
        status = output_status(conn, out, step, pipeline)
        if mode != 'replace' and once and current_dataset(conn, name) and (status['state'] == 'error' or _key_changed(conn, pipeline, step, out['key'] or [])):
            pass   # asked to be written once as a replace: the key or the columns changed, and the rows stored are rewritten
        elif status['state'] == 'error':
            problems.append(tr(f'输出“{name}”{status["text"]}', f'Output "{name}" {status["text"]}')
                            + (tr('。按主键更新或追加不会丢掉别人加的列，但这条管道不再写这一列；要改定义后整表写一次，运行时写上 replace_once: true', '. An output that updates by key or appends keeps the columns people added, but this pipeline no longer writes this one; to change the definition and write the whole dataset once, run with replace_once: true') if mode != 'replace' else ''))
        elif mode != 'replace' and _key_changed(conn, pipeline, step, out['key'] or []):
            problems.append(tr(f'输出“{name}”的主键改了：已有的行是按旧主键合并的，没有写入。要按新主键整表写一次，运行时写上 replace_once: true；这会丢掉别人加的行和列',
                               f'The key of the output "{name}" changed: the rows stored were merged on the old key, so nothing was written. To write the whole dataset once on the new key, run with replace_once: true; this drops the rows and columns people added'))
        if out['duplicate_keys'] and guest:
            problems.append(tr(f'输出“{name}”的主键有 {out["duplicate_keys"]["count"]} 个重复，多出 {out["duplicate_keys"]["extra_rows"]} 行；管道里有 Python 步骤，所以这里不列出重复的值，在预览里看',
                               f'The key of the output "{name}" has {out["duplicate_keys"]["count"]} repeats, {out["duplicate_keys"]["extra_rows"]} extra rows; the pipeline has a Python step, so the repeated values are not listed here: see them in the preview'))
        elif out['duplicate_keys']:
            shown = '、'.join(tr(f'{" + ".join(map(str, e["key"]))}（{e["rows"]} 行）', f'{" + ".join(map(str, e["key"]))} ({e["rows"]} rows)') for e in out['duplicate_keys']['examples'][:10])
            problems.append(tr(f'输出“{name}”的主键有 {out["duplicate_keys"]["count"]} 个重复：{shown}', f'The key of the output "{name}" has {out["duplicate_keys"]["count"]} repeats: {shown}') + (tr('等', 'etc.') if out['duplicate_keys']['count'] > 10 else ''))
        if out['empty_keys']:
            problems.append(tr(f'输出“{name}”有 {out["empty_keys"]} 行的主键是空的', f'The output "{name}" has {out["empty_keys"]} rows with an empty key'))
        if not n['rows_out'] and not (mode != 'replace' and current_dataset(conn, name)):   # an empty run is nothing new for an output that updates or appends
            problems.append(tr(f'输出“{name}”没有一行，没有写数据集', f'The output "{name}" has no rows, so no dataset was written'))
    return problems


def _holds(conn, nodes: list[dict], spec: dict, pipeline: str | None) -> list[dict]:
    """The outputs a run is held for until it is run once as a replace (replace_once): [{'dataset', 'reason': 'key' (the key changed) | 'columns' (a column it kept is no longer written)}]."""
    held = []
    for n in nodes:
        if n['type'] != 'output' or n.get('skipped'):
            continue
        step = _output_step(spec, n['id'])
        if (step.get('write') or 'replace') == 'replace' or current_dataset(conn, step['name']) is None:
            continue
        if output_status(conn, n['output'], step, pipeline)['state'] == 'error':
            held.append({'dataset': step['name'], 'reason': 'columns'})
        elif _key_changed(conn, pipeline, step, n['output']['key'] or []):
            held.append({'dataset': step['name'], 'reason': 'key'})
    return held


def _keys_made_one_problems(spec: dict, made_one: dict) -> list[str]:
    """An output whose distinct keys would be stored as one key (keys_made_one): refused, naming the keys, rather than written with a key that repeats under a run
    that said it does not."""
    problems, guest = [], _python_steps(spec)
    for step_id, merged in made_one.items():
        if not merged:
            continue
        name = _output_step(spec, step_id)['name']
        if guest:   # a Python step's values may be the guest's text: the count only
            problems.append(tr(f'输出“{name}”有 {len(merged)} 个主键存进数据集后会变成同一个（数据集里的数字只保留到小数点后 10 位）；管道里有 Python 步骤，所以这里不列出这些值；先取整或换一个主键',
                               f'In the output "{name}", {len(merged)} keys would become one key once stored (a dataset keeps a number to 10 decimal places); the pipeline has a Python step, so the values are not listed here; round it first or pick another key'))
            continue
        shown = tr('、', ', ').join(tr(f'{m["from"][0]} 和 {m["from"][1]} 都存成 {m["stored"]}', f'{m["from"][0]} and {m["from"][1]} are both stored as {m["stored"]}') for m in merged[:5])
        problems.append(tr(f'输出“{name}”有 {len(merged)} 个主键存进数据集后会变成同一个：{shown}。数据集里的数字只保留到小数点后 10 位，一个主键写成 3 和 3.00 也是同一个；先取整或换一个主键',
                           f'In the output "{name}", {len(merged)} keys would become one key once stored: {shown}. A dataset keeps a number to 10 decimal places, and a key written 3 and 3.00 is one key; round it first or pick another key'))
    return problems


def _as_text(value, kind: str) -> str | None:
    if value is None:
        return None
    if kind == 'boolean':
        return 'true' if str(value).lower() in ('1', 'true') else 'false'
    return number_text(value) if isinstance(value, (int, float)) else str(value)


def python_detail(exc) -> dict | None:
    """What the page shows of a Python step that failed (its record, with the guest's stderr tail, which the page escapes); None for any other failure."""
    return {'python': exc.detail} if isinstance(exc, pipeline_python.PythonStepFailed) else None


def _record(conn, run_id: int, **fields) -> None:
    sets = ', '.join(f'{k} = ?' for k in fields)
    conn.execute(f'UPDATE pipeline_run SET {sets} WHERE id = ?', (*(json.dumps(v, ensure_ascii=False) if k.endswith('_json') else v for k, v in fields.items()), run_id))


def fill_answers(conn, engine, payload: dict, user: dict | None, llm: LlmService | None = None, *,
                 scheduled_version: int | None = None) -> dict:
    """{id}: the model's part of a run of a saved pipeline, done before the run takes the lock uploads and confirms need: every row of an AI step that has no kept answer is asked
    (at most MAX_RUN_CALLS of them, refused with the count before the first call), each batch kept as it comes back. {step id: {key hash: what came back}}, which run_now
    reads (the rows that failed are not kept, so they travel in this). Nothing is written but the answers."""
    row = _pipeline_row(conn, payload.get('id'), user, scheduled_version=scheduled_version)
    content, element_id = _content(row), row['element_id']
    asking = [s['id'] for s in content['spec']['steps'] if s['type'] == 'llm']
    if not asking:
        return {}
    _may_write_outputs(conn, content['spec'], user)   # a run its outputs' edit lists refuse is not paid for either
    _check_outputs(conn, content['spec'], element_id, user)   # a run that cannot be written is not paid for
    resolved = resolve_inputs(conn, engine, content['spec'], user)
    try:
        ctx, _ = build_context(conn, user)
        register(engine)
        with deadline(engine, RUN_SECONDS) as lease:
            run = llm_run(conn, llm, element_id, 'run', lease, limit=pipeline_llm.MAX_RUN_CALLS)
            with model_ledger.acting(job_kind='pipeline', job_id=element_id):   # the rows' model calls are one job of this pipeline (model_ledger)
                _execute(engine, content['spec'], resolved, {**ctx, 'pattern_budget': pipeline_regex.BUDGET_RUN}, needed_steps(content['spec'], asking), None, run)
    except (ValueError, PipelineRunError) as exc:
        if isinstance(exc, TypeRefused):
            raise
        raise TypeRefused(str(exc), 409) from None
    finally:
        drop_temporary(engine, resolved)
        engine.commit()   # the answers table the run wrote opened a transaction on the engine: left open, a later read of the stored tables would hold off the run's own write
    return run.results


def run_now(conn, engine, payload: dict, who: str | None, user: dict | None, llm: LlmService | None = None, filled: dict | None = None, *,
            scheduled_version: int | None = None) -> dict:
    """{id}: run the pipeline now on the current data of its inputs. The model is not called here: an AI step reads the answers kept (and `filled`, what fill_answers was told
    just before). Every output is checked first (its columns against the dataset it writes to, its key unique and not
    empty, at least a row); if any is refused nothing is written and the run is failed with the reasons. Otherwise each output is a new dataset or a new version, recording the
    run and the input versions, and what reads it is checked again (recheck_after_write). The run is kept either way: status, who, when, how long, rows and failures per
    node, the versions read, what was written. Returns the run (see run_detail)."""
    engine = engine or conn
    python_drift(conn)
    replace_once = payload.get('replace_once') is True   # an output whose key or columns changed is written once as a replace
    row = _pipeline_row(conn, payload.get('id'), user, scheduled_version=scheduled_version)
    content, element_id = _content(row), row['element_id']
    _may_write_outputs(conn, content['spec'], user)   # before the run is kept: refused, as an upload to the same dataset would be
    started, started_at = time.monotonic(), now_text()
    run_id = conn.execute('INSERT INTO pipeline_run(pipeline_id, definition_version, status, who, who_user_id, started_at) VALUES (?, ?, ?, ?, ?, ?)',
                          (element_id, content['definition_version'], 'running', who, actor_id_for(who), started_at)).lastrowid
    resolved = None
    try:
        resolved = resolve_inputs(conn, engine, content['spec'], user)
        ctx, _ = build_context(conn, user)
        ctx['run'] = {'id': run_id, 'at': started_at}   # what a constant of the run's time writes, on every row: when this run started, and which run it was
        _record(conn, run_id, input_versions_json=resolved['versions'])
        _check_outputs(conn, content['spec'], element_id, user)
        outputs, made_one = {}, {}
        feeds = needed_steps(content['spec'], [s['id'] for s in content['spec']['steps'] if s['type'] == 'output'])

        def take(c, report, compiled):
            if report['type'] == 'output':
                held = sum(len(r) for r in outputs.values()) + report['rows_out']
                if held > OUTPUT_CAP:   # said before the rows are read into memory
                    raise PipelineRunError(tr(f'输出一共 {held:,} 行，超过一次运行最多 {OUTPUT_CAP:,} 行，没有写数据集。先在前面过滤，或汇总后再输出', f'The output has {held:,} rows in all, more than the {OUTPUT_CAP:,} allowed in one run, so no dataset was written. Filter earlier, or summarize before the output'))
                cols = compiled['output']['columns']
                read = c.execute(f'SELECT {", ".join(_q(col["name"]) for col in cols)} FROM {compiled["table"]} ORDER BY {table_row(c, compiled["table"])}').fetchall()
                outputs[report['id']] = [[_as_text(v, col['type']) for v, col in zip(r, cols)] for r in read]
                at = [[col['name'] for col in cols].index(k) for k in compiled['output'].get('key') or ()]
                if at:   # the key was checked on the values computed; a dataset keeps their text, which must tell the same keys apart
                    made_one[report['id']] = keys_made_one(([r[i] for i in at], [w[i] for i in at]) for r, w in zip(read, outputs[report['id']]))
        register(engine)
        with deadline(engine, RUN_SECONDS):
            result = _execute(engine, content['spec'], resolved, {**ctx, 'pattern_budget': pipeline_regex.BUDGET_RUN}, feeds, take, llm_run(conn, llm, element_id, 'cache', known=filled))
        if any((n.get('llm') or {}).get('pending') for n in result['nodes']):   # rows that arrived after the model was asked have no answer
            raise PipelineRunError(tr('数据在问模型的这段时间里变了，有的行还没有答案，没有写数据集。请再运行一次', 'The data changed while the model was being asked, and some rows have no answer yet, so no dataset was written. Run it again'))
        problems = _output_problems(conn, result['nodes'], content['spec'], content['name'], replace_once)
        problems += _keys_made_one_problems(content['spec'], made_one)
        if problems:
            stopped = PipelineRunError('；'.join(problems))
            stopped.holds = _holds(conn, result['nodes'], content['spec'], content['name'])   # what a person may release by running it once as a replace
            raise stopped
        written = _write_outputs(conn, content, row, run_id, resolved['versions'], result['nodes'], outputs, who, result.get('repeated') or {}, result.get('copies') or {}, user, replace_once)
    except (TypeRefused, ValueError) as exc:   # PipelineRunError is a ValueError
        with log_chain.atomic(conn):   # the failed record and its line: both or neither
            _record(conn, run_id, status='failed', error=str(exc), finished_at=now_text(), duration_ms=round((time.monotonic() - started) * 1000), outputs_json={'kept': _kept(conn, content['spec']), **({'stored': True} if isinstance(exc, StoredDataError) or getattr(exc, 'holds', None) else {}), **({'holds': exc.holds} if getattr(exc, 'holds', None) else {})},   # a failed run wrote nothing: what it keeps stands where its writes would
                    **({'nodes_json': [{'id': exc.detail.get('id'), 'type': 'python', 'python': exc.detail}]} if isinstance(exc, pipeline_python.PythonStepFailed) else {}))   # the guest's words stay in the record, never in the error
            log_line(conn, who or '未署名', element_id, 'run_failed', after={'run': run_id, 'error': STORED_REFUSED() if isinstance(exc, StoredDataError) or getattr(exc, 'holds', None) else str(exc)})   # the audit is read by people who may not see the output
        return run_detail(conn, content['name'], run_id, user)
    except BaseException as exc:   # something not ours (the database): the run is not left "running"
        _record(conn, run_id, status='failed', error=tr(f'运行出错：{exc}', f'Run failed: {exc}'), finished_at=now_text(), duration_ms=round((time.monotonic() - started) * 1000), outputs_json={'kept': _kept(conn, content['spec'])})
        raise
    finally:
        if resolved:
            drop_temporary(engine, resolved)
    failures = {n['id']: n['failures'] for n in result['nodes'] if n.get('failures')}
    with log_chain.atomic(conn):   # the success record and its line: both or neither
        _record(conn, run_id, status='success', finished_at=now_text(), duration_ms=round((time.monotonic() - started) * 1000), nodes_json=_compact(result['nodes']),
                failures_json=failures, outputs_json=written)
        log_line(conn, who or '未署名', element_id, 'run', after={'run': run_id, 'outputs': [w['dataset'] for w in written],
                                                                  **({'replace_once': who or '未署名'} if any(w.get('replace_once') for w in written) else {})})
    return run_detail(conn, content['name'], run_id, user)


class StoredDataError(PipelineRunError):
    """A run refused because of what the output already holds (its rows, its keys, its size): the words say so, and only a reader who may see the output is told which."""


STORED_REFUSED = lambda: tr('输出里已有的数据让这次运行写不了，没有写入。看得到这个输出的人能读到详情', 'The data the output already holds stopped this run from writing, and nothing was written. Someone who can see the output can read the details')


def _kept(conn, spec: dict) -> list[dict]:
    """What each output still holds after a run that wrote nothing: the version current and its rows."""
    kept = []
    for step in spec['steps']:
        current = current_dataset(conn, step['name']) if step['type'] == 'output' else None
        if current:
            kept.append({'dataset': step['name'], 'version': current['version'], 'rows': current['rows_stored']})
    return kept


def _merge_plan(conn, name: str, existing: dict, records: list[dict], write: str, key: list[str]) -> dict:
    """The plan for an output that updates by key or appends onto the dataset it already has. ValueError (in words) for a key that cannot be matched without guessing, or a
    repeated key an append would add."""
    if existing['rows_stored'] > OUTPUT_STORED_CAP:   # both read the whole stored version into memory, and an append writes it again
        raise StoredDataError(tr(f'输出“{name}”里已经存了 {existing["rows_stored"]:,} 行，超过按主键更新或追加最多 {OUTPUT_STORED_CAP:,} 行（在内存里做）；没有写入', f'The output "{name}" already holds {existing["rows_stored"]:,} rows, more than the {OUTPUT_STORED_CAP:,} an update by key or an append handles (it works in memory); nothing was written'))
    if write == 'upsert':
        try:
            return plan_upload(conn, name, records, mode='update_by_key', key_columns=key, rows_in=len(records), blanks_write=True)
        except ValueError as exc:
            raise StoredDataError(tr(f'输出“{name}”现有的数据按主键合并不了：{exc}', f'The data the output "{name}" already holds cannot be merged by key: {exc}')) from None
    stored = dataset_records(conn, existing, _whole(existing, 'write'))
    if key:
        have = {_key_of(r, key) for r in stored}
        again = [r for r in records if _key_of(r, key) in have]
        if again:
            first = tr('、', ', ').join(' | '.join(str(r.get(c)) for c in key) for r in again[:3])
            raise StoredDataError(tr(f'输出“{name}”有 {len(again)} 行的主键已经在数据里（最先的几个：{first}），追加会让主键重复，没有写入', f'The output "{name}" has {len(again)} rows whose key is already in the data (the first few: {first}); appending would repeat the key, so nothing was written'))
    columns = list(dict.fromkeys([*(k for r in stored for k in r), *(k for r in records for k in r)]))
    plan = plan_upload(conn, name, [{c: r.get(c) for c in columns} for r in [*stored, *records]], mode='overwrite', rows_in=len(stored) + len(records))
    plan['changes'] = {'appended_rows': len(records), 'rows_before': existing['rows_stored']}
    return plan


def _write_outputs(conn, content: dict, row: dict, run_id: int, versions: dict, nodes: list[dict], outputs: dict, who: str | None, marks: dict | None = None,
                   copies: dict | None = None, user: dict | None = None, replace_once: bool = False) -> list[dict]:
    """Every output as a new dataset or a new version, carrying the run, the definition version and the input versions: all of them in one transaction, so a second
    output that cannot be written takes the first back. When the pipeline is not confirmed, what is confirmed on its outputs goes to needs_look (_flag_takeover). After
    the write, what reads each output is checked again. What the run sends back is told once for the whole run (one_telling)."""
    with one_telling(conn):   # one run, one notice per person
        signer = who or '未署名'
        written = []
        measured_inputs = not any(not_measured(conn, d) for d in input_versions(conn, versions))   # an input written before marking leaves this unmeasured too
        conn.execute('BEGIN IMMEDIATE')   # apply_upload joins a transaction its caller holds
        try:
            _may_write_now(conn, [s['name'] for s in content['spec']['steps'] if s['type'] == 'output' and s['id'] in outputs], user)   # again, in the write: a list changed while it computed holds
            for step in content['spec']['steps']:
                if step['type'] != 'output' or step['id'] not in outputs:
                    continue
                report = next(n for n in nodes if n['id'] == step['id'])['output']
                columns, key, write = report['columns'], report['key'] or [], step.get('write') or 'replace'
                repeated = (marks or {}).get(step['id']) or {}   # {column: None (this pipeline's join copied it) or the pipeline upstream that did}
                records = [dict(zip([c['name'] for c in columns], r)) for r in outputs[step['id']]]
                existing = current_dataset(conn, step['name'])
                forced = write != 'replace' and existing is not None and replace_once and (output_status(conn, report, step, content['name'])['state'] == 'error' or _key_changed(conn, content['name'], step, key))
                merging = write != 'replace' and existing is not None and not forced
                if merging and not records:   # nothing new: the dataset stays as it is, and no version is written
                    written.append({'dataset': step['name'], 'version': existing['version'], 'rows': 0, 'created_version': False, 'mode': write, 'write': write, 'recheck_error': None})
                    continue
                plan = _merge_plan(conn, step['name'], existing, records, write, key) if merging else plan_upload(conn, step['name'], records, mode='overwrite' if existing else None, rows_in=len(records))
                plan['changes'] = {**plan['changes'], 'pipeline': {'id': content['name'], 'run': run_id, 'definition_version': content['definition_version'], 'inputs': versions,
                                                                   **({'write': write, 'key': key} if write != 'replace' else {}), **({'replace_once': who or '未署名'} if forced else {})}}
                done = apply_upload(conn, plan, signer, origin=f'pipeline:{content["name"]}@run{run_id}')
                if merging and done['created']:
                    carry_model_marks(conn, done['dataset'], [existing], signer)   # a column that held what a model wrote still does, by its content
                conn.executemany('INSERT OR IGNORE INTO column_mark(dataset_id, column_name, mark) VALUES (?, ?, ?)',
                                 [(done['dataset']['id'], c['name'], mark) for c in columns for mark in ('unsent', 'ai') if c.get(mark)])
                conn.executemany('INSERT OR IGNORE INTO column_fan(dataset_id, column_name, origin) VALUES (?, ?, ?)',
                                 [(done['dataset']['id'], name, origin or content['name']) for name, origin in repeated.items()])
                copied = (copies or {}).get(step['id']) or {}   # the rows the marks stand on, by place: a new version's row numbers (import_records writes them in order)
                conn.executemany('INSERT OR IGNORE INTO column_fan_side(dataset_id, column_name, side, measured) VALUES (?, ?, ?, ?)',
                                 [(done['dataset']['id'], column, side, measured) for column, side, measured in copied.get('sides', ())])
                conn.executemany('INSERT OR IGNORE INTO fan_copy(dataset_id, side, n, source) VALUES (?, ?, ?, ?)',
                                 [(done['dataset']['id'], side, place, source) for side, place, source in copied.get('rows', ())])
                if measured_inputs:   # this version's copies were measured: only then is it read as measured (workspace_store.not_measured)
                    conn.execute('INSERT OR IGNORE INTO column_fan_measured(dataset_id) VALUES (?)', (done['dataset']['id'],))
                if done['created'] and row['state'] != 'confirmed':
                    _flag_takeover(conn, content['name'], [step['name']])
                written.append({'dataset': step['name'], 'version': done['dataset']['version'], 'rows': len(records), 'created_version': done['created'], 'mode': plan['mode'],
                                **({'write': write} if write != 'replace' else {}), **({'replace_once': True} if forced else {}), 'recheck_error': None})
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        for item in written:
            if item['created_version']:
                item['recheck_error'] = recheck_after_write(conn, item['dataset'], signer)
    return written


# --- confirming ---------------------------------------------------------------------------------------------------------------------------------------

def _editors(conn, element_id: str) -> set[int]:
    """The accounts that saved a definition version since the last confirmation (all of them when it was never confirmed): the one who confirms must not be among them.
    The same set every other kind's rule reads (workspace_store.changers, may_confirm), so the sentence a held person reads is the same too (held_note)."""
    return pipeline_editors(conn, element_id)


def waiting_on(conn, content: dict) -> list[dict]:
    """What a pipeline stands on that is not confirmed: the views and meanings it reads, and the pipelines whose output it reads."""
    out = []
    for (depends_on,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ? ORDER BY depends_on', (pipeline_id(content['name']),)).fetchall():
        if depends_on.startswith(('objview:', 'enum:')):
            dep = element_row(conn, depends_on)
            if dep is None or dep['state'] != 'confirmed':
                out.append({'id': depends_on, 'name': _content(dep)['name'] if dep and depends_on.startswith('objview:') else depends_on, 'state': dep['state'] if dep else None})
        elif depends_on.startswith('dataset:'):
            out += [{'id': pipeline_id(n), 'name': n, 'state': 'unconfirmed'} for n in unconfirmed_producers(conn, depends_on[len('dataset:'):])]
    return out


def pipeline_state(conn, row: dict, user: dict | None) -> dict:
    """_state_view, and that whoever edited the definition since it was last confirmed cannot confirm it, nor one whose inputs are not confirmed."""
    state = _state_view(conn, row, user)
    editors = _editors(conn, row['element_id']) if two_person(conn)['active'] else set()
    waiting = waiting_on(conn, _content(row))
    names = {i: n for i, n in conn.execute('SELECT id, display_name FROM user')} if editors else {}
    editor_names = {names.get(e, str(e)) for e in editors}
    mine = user is not None and user.get('id') in editors
    return {**state, 'can_confirm': state['can_confirm'] and not mine and not waiting, 'waiting_on': waiting, 'editors': sorted(editor_names),
            'confirmers': [n for n in state['confirmers'] if n not in editor_names] if not waiting else []}


def confirm_pipeline(conn, payload: dict, who: str | None, user: dict | None, engine=None, llm: LlmService | None = None) -> dict:
    """{id, version, seen: {inputs: {dataset: version}}}: confirm what the person looked at. Another builder who did not edit the definition since it was last confirmed
    (SelfConfirmation otherwise while two-person confirmation is active); the version they saw and the input versions they saw (409 when either moved); what the pipeline
    stands on confirmed. The pipeline is run on the current data with nothing written, refused if it cannot be, and the statistics of every node are kept with the
    confirmation: they are what the next person's review is compared with."""
    engine = engine or conn
    row = _pipeline_row(conn, payload.get('id'), user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('确认要带上你看到的那一版；它在你看过之后被改了，请刷新后重新看一遍', 'Confirming needs the version you saw, and it was changed after you looked. Refresh and look again'), 409)
    if row['state'] == 'confirmed':
        raise TypeRefused(tr('已经确认过了', 'Already confirmed'), 409)
    if row['state'] == 'rejected':
        raise TypeRefused(tr('已经被退回了：要先按退回的理由改，再重新提出', 'It was sent back: change it as the reason says, then propose it again'), 409)
    content, element_id = _content(row), row['element_id']
    _may_write_outputs(conn, content['spec'], user)   # confirming lets a schedule write what it says, with nobody watching
    if two_person(conn)['active'] and user is not None and user.get('id') in _editors(conn, element_id):
        raise SelfConfirmation(held_note(conn, row) or tr('这条管道的定义你改过，要另一位来确认', 'You changed the definition of this pipeline, so someone else has to confirm it'))
    waiting = waiting_on(conn, content)
    if waiting:
        names = tr('、', ', ').join(f'“{w["name"]}”' for w in waiting)
        raise TypeRefused(tr(f'管道用到的{names}还没有确认，要先确认它们', f'The pipeline uses {names}, which is not confirmed yet. Confirm it first'), 409)
    if not isinstance(payload.get('seen'), dict):
        raise TypeRefused(tr('确认要带上你看到的输入数据版本（seen）', 'Confirming needs the input data versions you saw (seen)'))
    now = _inputs_now(conn, content)
    if payload['seen'].get('inputs') != now:
        read = '、'.join(tr(f'{k} 第 {v} 版', f'{k} version {v}') for k, v in now.items())
        raise TypeRefused(tr(f'数据在你看过之后变了：现在读的是 {read}，和你看到的不一样，请刷新后重新看一遍', f'The data changed after you looked: what it reads now is {read}, which is not what you saw. Refresh and look again'), 409)
    dry = _dry_run(conn, engine, row, user, llm)
    anchors = {'definition_version': content['definition_version'], 'inputs': dry['inputs'], **({'python': hashes} if (hashes := pipeline_python.step_hashes(content['spec'])) else {})}
    write_confirmation(conn, element_id, content, f'pipeline:{content["name"]}@d{content["definition_version"]}', who, anchors, dry['inputs'], row['version'],
                       snapshot={'stats': dry['stats'], 'rows': dry['rows'], 'inputs': dry['inputs']})
    return {'state': 'confirmed'}


def python_drift(conn) -> list[str]:
    """Confirmed pipelines whose Python steps are not, hash for hash, the ones confirmed (pipeline_python.step_sha256: the code, what it reads and writes, the
    bootstrap, the runtime and wasmtime, the limits) go to needs_look, and what reads them with them. A new runtime version therefore sends the outputs back
    for another look even when nobody edited the pipeline. Called before a run (manual or scheduled) and when the service starts. Returns what moved."""
    rows = conn.execute("SELECT element_id, content_json, anchors_json FROM element_state WHERE element_id LIKE 'pipeline:%' AND state = 'confirmed' AND content_json IS NOT NULL").fetchall()
    drifted = []
    for element_id, content_json, anchors_json in rows:
        now = pipeline_python.step_hashes(json.loads(content_json).get('spec') or {})
        if now and (json.loads(anchors_json) if anchors_json else {}).get('python') != now:
            drifted.append(element_id)
    moved: list[str] = []
    if not drifted:
        return moved
    with one_telling(conn):
        conn.execute('BEGIN IMMEDIATE')
        try:
            for element_id in drifted:
                _flag(conn, element_id, tr('Python 步骤的代码、运行环境或限制和确认时不一样了，要再看一遍', 'The Python step\'s code, runtime or limits are not the ones confirmed; it needs another look'),
                      None, moved, 'definition', 'self')
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    return moved


def pipeline_problems(conn, row: dict) -> list[str]:
    """For a confirmed pipeline, after a dataset moved: what is different now, in words (empty when every input it reads is the version it was confirmed on and the
    definition still checks)."""
    was = (json.loads(row['anchors_json']) if row['anchors_json'] else {}).get('inputs', {})
    problems = []
    for key, version in was.items():
        if key.startswith('view:') or '@v' in key:   # a view moves with its own state; a pinned version does not move
            continue
        now = current_dataset(conn, key)
        if now is None:
            problems.append(tr(f'数据集“{key}”已经不在了', f'The dataset "{key}" no longer exists'))
        elif now['version'] != version:
            problems.append(tr(f'数据变了：{key} 第 {version} 版 → 第 {now["version"]} 版（{now["who"] or "未署名"}上传），管道读的是它', f'The data changed: {key} version {version} → version {now["version"]} (uploaded by {now["who"] or "unsigned"}), which the pipeline reads'))
    if not problems:
        resolved = None
        try:
            resolved = resolve_inputs(conn, conn, _content(row)['spec'], None)
            ctx, _ = build_context(conn)
            check_pipeline(_content(row)['spec'], resolved['datasets'], resolved['views'], ctx)
        except (ValueError, TypeRefused) as exc:
            problems.append(tr(f'按现在的数据，管道过不了检查：{exc}', f'On the data as it is now, the pipeline fails its checks: {exc}'))
        finally:
            if resolved:
                drop_temporary(conn, resolved)
    return problems


# --- AI columns ---------------------------------------------------------------------------------------------------------------------------------------

def ai_nodes(conn, content: dict, model: str | None = None) -> list[dict]:
    """The LLM steps of a pipeline and where each stands for a person who confirms it: its sample review (labelled rows, the count, whether it passed, whether it was made
    with the prompt, model and output the step has now) and the answers it has kept."""
    element_id = pipeline_id(content['name'])
    return [{'id': s['id'], 'name': s['name'], 'model': s.get('model'), 'review': review_state(conn, element_id, s, model), 'rows': review_rows(conn, element_id, s),
             'cache': cache_counts(conn, element_id, s['id'], contract_of(effective(s), model or s.get('model')))}
            for s in content['spec']['steps'] if s['type'] == 'llm']


def ai_uncleared(conn, dataset_name: str, model: str | None = None, _seen: frozenset = frozenset()) -> dict[str, str]:
    """{column: why} for the columns of a dataset that a pipeline's LLM step wrote, directly or through the pipelines in between (the mark travels with the dataset), and that
    cannot yet be a key or a confirmed code meaning: the sample review of every LLM step that feeds the output has not passed, or the pipeline is not confirmed (by someone who
    did not edit it), or the same is so of a pipeline upstream that wrote the column. Empty for a dataset no pipeline writes."""
    producer = producer_of(conn, dataset_name)
    row = element_row(conn, producer) if producer else None
    if row is None or dataset_name in _seen:
        return {}
    content = _content(row)
    spec = content['spec']
    resolved = resolve_inputs(conn, conn, spec, None)
    try:
        ctx, _ = build_context(conn)
        compiled = {s['id']: s for s in compile_pipeline(spec, resolved['datasets'], resolved['views'], ctx)}
    finally:
        drop_temporary(conn, resolved)
    out = next((s for s in spec['steps'] if s['type'] == 'output' and s['name'] == dataset_name), None)
    if out is None:
        return {}
    marked = [c['name'] for c in compiled[out['id']]['columns'] if c.get('ai')]
    if not marked:
        return {}
    feeding = [n for n in ai_nodes(conn, content, model) if n['id'] in needed_steps(spec, [out['id']])]
    unreviewed = [n['name'] for n in feeding if not n['review']['passed']]
    why = tr(f'AI 生成的列：{content["name"]} 里的「{"、".join(unreviewed)}」样本审核还没有通过', f'AI-generated column: the sample review of "{", ".join(unreviewed)}" in {content["name"]} has not passed yet') if unreviewed else \
        tr(f'AI 生成的列：管道“{content["name"]}”还没有另一位确认', f'AI-generated column: the pipeline "{content["name"]}" is not confirmed by a second person yet') if row['state'] != 'confirmed' else None
    for upstream in _datasets_of(spec):
        if why is None:
            why = next(iter(ai_uncleared(conn, upstream, model, _seen | {dataset_name}).values()), None)
    return {c: why for c in marked} if why else {}


# --- what the pages read ------------------------------------------------------------------------------------------------------------------------------

def _run_line(r: tuple) -> dict:
    return {'id': r[0], 'status': r[1], 'who': r[2], 'started_at': r[3], 'finished_at': r[4], 'duration_ms': r[5], 'definition_version': r[6]}


RUN_COLUMNS = 'id, status, who, started_at, finished_at, duration_ms, definition_version'


def output_states(conn, row: dict) -> list[dict]:
    """The datasets the pipeline writes and whether what is in them is stale against it: written by a run of an older definition (定义改了), or from older input
    versions (数据变了), or not written yet. `confirmed` says whether the pipeline that wrote them is."""
    content = _content(row)
    last = conn.execute(f"SELECT id, definition_version, input_versions_json, outputs_json FROM pipeline_run WHERE pipeline_id = ? AND status = 'success' ORDER BY id DESC LIMIT 1",
                        (row['element_id'],)).fetchone()
    now = _inputs_now(conn, content)
    out = []
    for step in content['spec']['steps']:
        if step['type'] != 'output':
            continue
        current = current_dataset(conn, step['name'])
        state = {'dataset': step['name'], 'version': current['version'] if current else None, 'confirmed': row['state'] == 'confirmed', 'built': last is not None and current is not None,
                 'run': last[0] if last else None, 'stale': False, 'cause': None, 'word': None, 'reason': None}
        if last and current:
            was = json.loads(last[2] or '{}')
            if last[1] != content['definition_version']:
                state |= {'stale': True, 'cause': 'definition', 'word': tr('定义改了', 'Definition changed'), 'reason': tr(f'管道的定义从第 {last[1]} 版改成了第 {content["definition_version"]} 版，这份数据还是旧定义算的', f'The definition of the pipeline changed from version {last[1]} to version {content["definition_version"]}, and this data was still worked out from the old definition')}
            elif any(now.get(k) != v for k, v in was.items() if '@v' not in k):
                moved = next(k for k, v in was.items() if '@v' not in k and now.get(k) != v)
                state |= {'stale': True, 'cause': 'data', 'word': tr('数据变了', 'Data changed'), 'reason': tr(f'{moved} 从第 {was[moved]} 版变成了第 {now.get(moved)} 版，这份数据还是旧数据算的', f'{moved} changed from version {was[moved]} to version {now.get(moved)}, and this data was still worked out from the old data')}
        if (step.get('write') or 'replace') != 'replace':   # only an output that does not replace says so: the page of a replace is what it was
            state |= {'write': step['write'], 'write_text': _write_text(step)}
        out.append(state)
    return out


def _write_text(step: dict) -> str:
    """What an output that updates by key or appends does, in words, and that a person's changes to it are not yet checked against a later run."""
    key = ', '.join(_key_names(step))
    if step['write'] == 'upsert':
        return tr(f'按主键更新（{key}）。主键相同的行，只更新这条管道写出的列，源数据里的空值也会写入。其他行和列都保留，包括别人加的。源数据里没有了的行不会被删除；别人删掉的行下一次运行会回来：要让某行一直排除，请用这条管道不写的列。别人改过的、这条管道写的单元格，现在还没有保护：下一次运行会照样覆盖。',
                  f'Update by key ({key}). Rows with a matching key are updated in the columns this pipeline writes, an empty value from the source included. Other rows and columns stay, including ones people added. A row the source no longer has is not removed, and a row a person deletes comes back at the next run: to keep a row out, use a column this pipeline does not write. Cells in the columns this pipeline writes that people changed are not yet protected: the next run overwrites them.')
    return tr(f'追加（{"主键 " + key if key else "没有主键：运行两次会把行加两次"}）。每次运行加入自己的行；主键已经在这里的运行会停下，不改任何东西。别人对这份数据的修改，现在还没有保护。',
              f'Append ({"key " + key if key else "no key: running twice adds the rows twice"}). Each run adds its rows. A run whose key is already here stops and changes nothing. Changes people make to this data are not yet protected against a later run.')


def list_pipelines(conn, user: dict | None) -> list[dict]:
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'pipeline:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if not pipeline_visible(conn, row, user):
            continue
        content = _content(row)
        last = conn.execute(f'SELECT {RUN_COLUMNS} FROM pipeline_run WHERE pipeline_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
        first = conn.execute('SELECT saved_by FROM pipeline_version WHERE pipeline_id = ? ORDER BY version LIMIT 1', (element_id,)).fetchone()
        out.append({'id': content['name'], 'name': content['name'], 'description': content['description'], 'definition_version': content['definition_version'],
                    'outputs': output_states(conn, row), 'last_run': _run_line(last) if last else None, 'created_by': first[0] if first else None, **pipeline_state(conn, row, user)})
    return out


def pipeline_detail(conn, name: str, user: dict | None, llm: LlmService | None = None) -> dict:
    row = _pipeline_row(conn, name, user)
    content = _content(row)
    ctx, _ = build_context(conn)
    versions = [{'version': v, 'saved_by': by, 'saved_at': at} for v, by, at in conn.execute(
        'SELECT version, saved_by, saved_at FROM pipeline_version WHERE pipeline_id = ? ORDER BY version DESC', (row['element_id'],))]
    last = _last_confirmation(conn, row['element_id'])
    return {'id': content['name'], 'name': content['name'], 'description': content['description'], 'spec': content['spec'], 'definition_version': content['definition_version'],
            'versions': versions, 'outputs': output_states(conn, row), 'inputs_now': _inputs_now(conn, content), 'changes_since_confirmed': diff_specs(last['content']['spec'] if last else None, content['spec']),
            'confirmed_definition_version': last['content']['definition_version'] if last else None, 'ai_nodes': ai_nodes(conn, content, llm.model if llm else None),
            **pipeline_state(conn, row, user)}


def pipeline_versions(conn, name: str, user: dict | None, frm=None, to=None) -> dict:
    """The definition versions kept (who saved each, when), and with `frm` and `to` the ADD / MOD / DEL of the steps between two of them."""
    row = _pipeline_row(conn, name, user)
    kept = {v: (json.loads(d), by, at) for v, d, by, at in conn.execute('SELECT version, definition_json, saved_by, saved_at FROM pipeline_version WHERE pipeline_id = ?', (row['element_id'],))}
    out = {'versions': [{'version': v, 'saved_by': kept[v][1], 'saved_at': kept[v][2], 'steps': len(kept[v][0]['spec']['steps'])} for v in sorted(kept, reverse=True)]}
    if frm is not None and to is not None:
        if frm not in kept or to not in kept:
            raise TypeRefused(tr('没有这个定义版本', 'No such definition version'), 404)
        out['changes'] = diff_specs(kept[frm][0]['spec'], kept[to][0]['spec'])
        out['spec'] = kept[to][0]['spec']
    return out


def run_list(conn, name: str, user: dict | None) -> list[dict]:
    row = _pipeline_row(conn, name, user)
    return [_run_line(r) for r in conn.execute(f'SELECT {RUN_COLUMNS} FROM pipeline_run WHERE pipeline_id = ? ORDER BY id DESC', (row['element_id'],))]


def run_detail(conn, name: str, run_id: int, user: dict | None) -> dict:
    """One run: status, who, when, duration, the versions it read, rows and what each operator did per node, failures per node, what it wrote (the new versions) and, for
    a failed one, why."""
    row = _pipeline_row(conn, name, user)
    found = conn.execute(f'SELECT {RUN_COLUMNS}, input_versions_json, nodes_json, failures_json, outputs_json, error FROM pipeline_run WHERE id = ? AND pipeline_id = ?',
                         (run_id, row['element_id'])).fetchone()
    if found is None:
        raise TypeRefused(tr('没有这次运行', 'No such run'), 404)
    loads = lambda text: json.loads(text) if text else None
    outputs = loads(found[10]) or []
    kept, error = [], found[11]
    unseen = lambda dataset: dataset_hidden(conn, dataset, user) or (user is not None and user['role'] != 'admin' and _row_ruled(conn, dataset))
    if isinstance(outputs, dict):   # a failed run: what each output still holds, not what was written
        outputs, shown, stored = [], outputs.get('kept') or [], outputs.get('stored')
        if stored and any(unseen(k['dataset']) for k in shown):   # the words of a refusal made of the output's own rows (keys, counts) go only to a reader who may see them
            error = STORED_REFUSED()
        holds = [h for h in (loads(found[10]) or {}).get('holds') or [] if not unseen(h['dataset'])]
        for k in shown:
            if dataset_hidden(conn, k['dataset'], user):   # a dataset this person may not see is not named to them
                continue
            rows = None if user is not None and user['role'] != 'admin' and _row_ruled(conn, k['dataset']) else k['rows']   # nor the size of rows a rule keeps from them (an admin holds every row)
            kept.append({'dataset': k['dataset'], 'version': k['version'], 'rows': rows})
    else:
        holds = []
        # a run that wrote: a dataset kept from this reader is not named to them, nor its version or size
        outputs = [o for o in outputs if not unseen(o['dataset'])]
    return {**_run_line(found), 'input_versions': loads(found[7]), 'nodes': loads(found[8]) or [], 'failures': loads(found[9]) or {}, 'outputs': outputs, 'error': error,
            **({'hold': holds} if holds else {}),
            **({'kept': kept, 'kept_text': [(tr(f'失败。“{k["dataset"]}”第 {k["version"]} 版仍是当前版本，{k["rows"]:,} 行，没有变化。', f'Failed. "{k["dataset"]}": Version {k["version"]} is still current, {k["rows"]:,} rows, unchanged.') if k['rows'] is not None else
                                            tr(f'失败。“{k["dataset"]}”第 {k["version"]} 版仍是当前版本，没有变化。', f'Failed. "{k["dataset"]}": Version {k["version"]} is still current, unchanged.')) for k in kept]} if kept else {})}


def pipeline_log(conn, name: str, user: dict | None) -> list[dict]:
    return log_entries(conn, [_pipeline_row(conn, name, user)['element_id']], user)


# --- the expression editor, the operator picker ---------------------------------------------------------------------------------------------------------

def options(llm: LlmService | None = None) -> dict:
    """What the editors list: the operators by category, the functions by group (a click inserts the template), the aggregations, the join kinds, the types a column can be converted to."""
    groups: dict[str, list] = {}
    for group, name, template, what in FUNCTION_DOCS:
        groups.setdefault(group, []).append({'name': name, 'template': template, 'text': what})
    return {'operators': [{'op': o, 'name': n, 'category': c, 'text': t} for o, n, c, t in CATALOG], 'functions': [{'group': g, 'functions': f} for g, f in groups.items()],
            'aggregations': [{'fn': k, 'name': v} for k, v in AGGREGATIONS.items()], 'joins': list(HOWS), 'cast_types': [{'to': k, 'name': v} for k, v in CAST_TYPES.items()],
            'model': llm.model if llm else None, 'model_ready': bool(llm and llm.gateway is not None)}


def _columns_before(conn, engine, payload: dict, user: dict | None):
    """(spec up to the operator, the columns the expression reads, the step id): the columns a transform's operator sees, i.e. after the operators before it. `step` is the
    transform and `operator` its place (default: after all of them); a draft in `spec` or a saved pipeline in `id`."""
    spec, name = _spec_of(conn, payload, user)
    step_id = payload.get('step')
    steps = spec.get('steps') if isinstance(spec.get('steps'), list) else []
    step = next((s for s in steps if isinstance(s, dict) and s.get('id') == step_id and s.get('type') == 'transform'), None)
    if step is None:
        raise TypeRefused(tr('要写表达式在哪个转换步骤里（step）', 'Say which transform step the expression is in (step)'))
    spec = {**copy.deepcopy(spec), 'steps': [s for s in copy.deepcopy(steps) if s.get('id') in needed_steps(spec, [step_id])]}
    at = payload.get('operator')
    next(s for s in spec['steps'] if s['id'] == step_id)['operators'] = step['operators'][:at] if isinstance(at, int) and not isinstance(at, bool) and at >= 0 else step['operators']
    found = check_definition(conn, engine, {'name': name or 'preview', 'spec': spec}, user, outputs_free=False)
    compiled = {s['id']: s for s in compile_pipeline(found['content']['spec'], found['resolved']['datasets'], found['resolved']['views'], found['ctx'])}
    return found, compiled[step_id], step_id


def check_expression(conn, engine, payload: dict, user: dict | None) -> dict:
    """{id | spec, step, operator?, expression, type?}: 校验 an expression against the columns its operator reads, without running anything: {'ok', 'errors', 'type',
    'fields'}. A field that does not exist or a type that does not fit is named."""
    engine = engine or conn
    found, compiled, _ = _columns_before(conn, engine, payload, user)
    try:
        columns = [{'name': c['name'], 'type': c['type']} for c in visible(compiled['columns'])]
        wanted = payload.get('type')
        result = compile_expression(payload.get('expression'), columns, None if wanted is None else {'decimal': 'number'}.get(wanted, wanted))
        return {'ok': result['ok'], 'errors': result['errors'], 'type': result['type'], 'column_type': COLUMN_TYPE.get(result['type']), 'fields': result['fields'],
                'columns': [{'name': c['name'], 'type': c['type']} for c in columns]}
    finally:
        drop_temporary(engine, found['resolved'])


def trial_expression(conn, engine, payload: dict, user: dict | None, llm: LlmService | None = None) -> dict:
    """{id | spec, step, operator?, expression, rows?}: 试算 on the first rows (default 100) of what the operator reads: the values for the first 5 with the fields they came
    from, and how many of the rows gave no result although their fields had values. Labelled 样本: it is the first rows, not the whole table. A date made from a date is set against it
    (the notices of pipeline_ops.calc)."""
    engine = engine or conn
    found, compiled, step_id = _columns_before(conn, engine, payload, user)
    try:
        columns = [{'name': c['name'], 'type': c['type']} for c in visible(compiled['columns'])]
        result = compile_expression(payload.get('expression'), columns)
        if not result['ok']:
            return {'ok': False, 'errors': result['errors'], 'basis': tr('样本', 'Sample')}
        sample = min(max(int(payload.get('rows') or TRIAL_ROWS), 1), 1000)
        out = {}

        def take(c, report, comp):
            if report['id'] != step_id:
                return
            table = comp['table']
            fields = result['fields']
            patterns = pipeline_regex.current()
            patterns.begin_step()   # the expression tried is a step of its own, with the preview budget
            row = table_row(c, table)   # rowid, or its other name when a column is called rowid (sql_names)
            prepare_patterns(c, f'{table} ORDER BY {row} LIMIT {max(sample, TRIAL_SHOWN)}', result.get('patterns'), row=row)
            shown = f'SELECT {"".join(_q(f) + ", " for f in fields)}{result["sql"]} FROM (SELECT * FROM {table} ORDER BY {row} LIMIT {TRIAL_SHOWN})'
            out['rows'] = [{'fields': dict(zip(fields, r[:-1])), 'value': r[-1]} for r in c.execute(shown, result['params'])]
            failing, params = error_condition(result['sql'], result['params'], fields)
            counted = c.execute(f'SELECT COUNT(*), COALESCE(SUM({failing}), 0) FROM (SELECT * FROM {table} ORDER BY {row} LIMIT {sample})', params).fetchone()
            out['rows_tried'], out['errors'] = counted
            if result['type'] in ('date', 'datetime'):
                by_name = {col['name']: col for col in columns}
                out['notices'] = shift_notices(c, f'(SELECT * FROM {table} ORDER BY {row} LIMIT {sample})', result['sql'], result['params'],
                                                [by_name[f] for f in fields if by_name[f]['type'] in ('date', 'datetime')], result['truncates'])
            longer = lpad_notices(c, f'(SELECT * FROM {table} ORDER BY {row} LIMIT {sample})', result)
            if longer:
                out['notices'] = out.get('notices', []) + longer
        register(engine)
        _execute(engine, found['content']['spec'], found['resolved'], found['ctx'], needed_steps(found['content']['spec'], [step_id]), take, llm_run(conn, llm, llm_scope(payload.get('id'), user, found['content']['spec']), 'cache'))
        return {'ok': True, 'type': result['type'], 'errors': out['errors'], 'rows': out['rows'], 'rows_tried': out['rows_tried'], 'notices': out.get('notices', []), 'basis': tr('样本', 'Sample')}
    except (ValueError, PipelineRunError) as exc:
        raise TypeRefused(str(exc), 409) from None
    finally:
        drop_temporary(engine, found['resolved'])


def format_guess(payload: dict) -> dict:
    """{examples: [text]}: how many of the examples each known date format reads, best first."""
    examples = payload.get('examples')
    if not isinstance(examples, list) or not examples or len(examples) > 200 or not all(isinstance(e, str) for e in examples):
        raise TypeRefused(tr('要贴几个日期的样例（examples），最多 200 个', 'Give a few example dates (examples), at most 200'))
    return {'formats': guess_formats(examples)[:6]}
