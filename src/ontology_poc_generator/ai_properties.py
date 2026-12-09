"""AI-generated derived properties (derived_properties, kind 'ai'): a property of a type whose value for each row comes from the model. It is not a new model path:
the property is one LLM step of the pipelines (pipeline_llm) held by the property, under the element id as its "pipeline" and the step id 'ai'. The prompt is
compiled, sent, answered, checked, kept and batched by pipeline_llm; its sample review is pipeline_llm_review's (the same labels, count and pass bar).

What it is defined by: the prompt (a template with `$列` inserts of the type's own columns, never one marked "don't send"), the output type (a category from a
fixed list, a number within a range, or a short text) and the pass mark of its sample review; the model is the one the service uses, recorded when it is saved.
Any change to the prompt, the output type, the columns it reads, the pass mark or the model is a change of what it computes (derived_properties.reset_reasons):
a confirmed one stops being confirmed, and the count of its review, made with the old contract, passes nothing until it is run again.

Values are kept per data version (ai_value: one row per row of the type's dataset version, with the agent, the prompt version and the model), never per object
across versions: a new version of the data has no values until someone recomputes, which is an explicit action, refused before the first call when it would make
more calls than a run of a pipeline may (MAX_RUN_CALLS), the answers kept by the content of the row (llm_cache) asked again for nothing. It asks only the rows that
have no value on this data version under this definition: a row that came back refused or unanswered keeps that, and a failed one is asked again only when the person
asks for it (retry_failed), at most once on a data version. An answer outside the output type (off the list, out of the range, too long) is refused for its row and
counted, never coerced; the row has no value.

The labelled rows of its sample review are rows of the data: a person shown the card reads only the labelled rows among the rows they may read (row rules), without the
columns kept from them, and the count of those they may not, a number only. A short text the model wrote is shown beside its label and never grouped or filtered on
(text_only_refusal): a category or a number is held to the list or the range, and may be.
"""
from __future__ import annotations

import hashlib
import json

from ontology_poc_generator import pipeline_llm
from ontology_poc_generator.agent_harness import AGENTS
from ontology_poc_generator import heavy_work, reader_rows
from ontology_poc_generator.pipeline_llm import _text
from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import TypeRefused, type_id
from ontology_poc_generator.pipeline_funcs import number_text
from ontology_poc_generator.pipeline_llm import (
    LlmError, LlmService, PROMPT_VERSION, _blank, cache_clear, cache_get, cache_put, call_many, compile_prompt, contract_of, effective, refuse_over,
    request_of, row_hash)
from ontology_poc_generator.pipeline_llm_review import SAMPLE_ROWS, draw, labels_of, remove_label, review_rows, review_state, run_review, save_labels
from ontology_poc_generator.row_rules import restriction
from ontology_poc_generator.type_access import hidden_columns, hidden_values
from ontology_poc_generator.workspace_store import current_dataset, log_line, note_contributor, now_text

AGENT = 'row_judge'   # the agent card the calls go out under (docs/AGENTS.md): the pipelines' row judge, one judgement per row
STEP = 'ai'
OUTPUTS = ('choice', 'number', 'text')
MAX_DRAW = 100


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def is_ai(content: dict | None) -> bool:
    return bool(content) and content.get('kind') == 'ai'


def element_of(content: dict) -> str:
    return f'derived:{content["type"]}:{content["english_name"]}'


def step_of(content: dict) -> dict:
    """The pipeline LLM step the property is: what pipeline_llm and pipeline_llm_review read."""
    output = content['output']
    return {'id': STEP, 'type': 'llm', 'model': content['model'], 'name': content['name'], 'template': 'empty', 'prompt': content['prompt'], 'output': output['kind'],
            **({'choices': output['choices']} if output['kind'] == 'choice' else {}), **({'range': [output['min'], output['max']]} if output['kind'] == 'number' else {}),
            **({'max_chars': output['max_chars']} if output['kind'] == 'text' else {}), 'min_match': content['min_match']}


def contract(content: dict) -> str:
    return contract_of(effective(step_of(content)), content['model'])


def is_text(content: dict | None) -> bool:
    """An AI property whose value is a short text the model wrote: shown labelled, never grouped or filtered on."""
    return is_ai(content) and content['output']['kind'] == 'text'


def text_only_refusal(name: str) -> str:
    return tr(f'「{name}」是 AI 生成的短文字，每一行是模型自己写的话，不能用来分组或筛选；类别或数（在列表或范围里）的 AI 属性可以',
              f'"{name}" is an AI-generated short text, words the model wrote for each row, so it cannot be used to group or filter; an AI property that is a category or a number (held to its list or range) can')


def output_words(output: dict) -> str:
    if output['kind'] == 'choice':
        return tr(f'从「{"、".join(output["choices"])}」里选一个', f'one of "{", ".join(output["choices"])}"')
    if output['kind'] == 'number':
        return tr(f'{number_text(output["min"])} 到 {number_text(output["max"])} 之间的一个数', f'a number from {number_text(output["min"])} to {number_text(output["max"])}')
    return tr(f'不超过 {output["max_chars"]} 个字的短文字', f'a short text of at most {output["max_chars"]} characters')


# --- the definition a person writes -------------------------------------------------------------------------------------------------------------------

def unsent_columns(conn, english_type: str) -> set[str]:
    return hidden_values(conn, type_id(english_type))


def _output(raw) -> dict:
    if not isinstance(raw, dict) or raw.get('kind') not in OUTPUTS:
        raise TypeRefused(tr('输出类型要选：类别（从固定的列表里选）、数（在一个范围里）或短文字', 'Choose the output type: a category (from a fixed list), a number (within a range) or a short text'))
    kind = raw['kind']
    if kind == 'choice':
        return {'kind': 'choice', 'choices': raw.get('choices')}
    if kind == 'number':
        return {'kind': 'number', 'min': raw.get('min'), 'max': raw.get('max')}
    return {'kind': 'text', 'max_chars': raw.get('max_chars')}


def check_body(conn, payload: dict, owner: dict, cols: dict, model: str | None) -> dict:
    """The part of an AI property's definition that is its own, checked: {prompt, output, model, prompt_version, agent, min_match, inputs, output_type}. The prompt
    may use the type's own columns (its key and properties) that are not marked "don't send"; one that is is refused by name, before anything is saved."""
    from ontology_poc_generator.derived_properties import _own_columns   # derived_properties reads this module
    if not model:
        raise TypeRefused(tr('本机服务没有模型凭据，不能定义 AI 生成的属性', 'This server has no model credentials, so an AI-generated property cannot be defined'), 503)
    prompt = payload.get('prompt')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > pipeline_llm.MAX_PROMPT:
        raise TypeRefused(tr(f'要写提示（prompt），最多 {pipeline_llm.MAX_PROMPT} 个字', f'Write the prompt, at most {pipeline_llm.MAX_PROMPT} characters'))
    own = [c for c in _own_columns(owner) if c in cols]
    unsent = unsent_columns(conn, owner['english_name'])
    try:
        _, used = compile_prompt(prompt.strip(), own)
    except LlmError as exc:
        raise TypeRefused(str(exc)) from None
    held = [c for c in used if c in unsent]
    if held:
        raise TypeRefused(tr(f'「{"、".join(held)}」标了不发送给模型（对象类型上关了“把取值发给模型”），不能写进提示', f'"{", ".join(held)}" is marked not to be sent to the model ("send values to the model" is off on the object type), so it cannot be used in the prompt'))
    output = _output(payload.get('output'))
    min_match = payload.get('min_match')
    if not isinstance(min_match, int) or isinstance(min_match, bool) or min_match < 1:
        raise TypeRefused(tr('样本审核至少要对上几行（min_match）要写成大于 0 的整数', 'The number of sample rows that must match (min_match) must be a whole number greater than 0'))
    body = {'prompt': prompt.strip(), 'output': output, 'model': model, 'prompt_version': PROMPT_VERSION, 'agent': AGENT, 'min_match': min_match,
            'inputs': [{'column': c, 'type': cols[c]['type']} for c in used], 'output_type': 'decimal' if output['kind'] == 'number' else 'text'}
    try:
        effective(step_of({**body, 'name': payload.get('name') or 'x'}))   # the step's own checks: the list, the range, the length
    except LlmError as exc:
        raise TypeRefused(str(exc)) from None
    return body


def form(conn, owner: dict, cols: dict, model: str | None) -> dict:
    """What the "Add AI property" form offers: the columns the prompt may use, the ones it may not (marked "don't send"), the output types, the model the service uses
    and the pass bar of the sample review."""
    from ontology_poc_generator.derived_properties import _own_columns
    from ontology_poc_generator.pipeline_llm_review import MIN_LABELLED, PASS_SHARE
    unsent = unsent_columns(conn, owner['english_name'])
    own = [c for c in _own_columns(owner) if c in cols]
    return {'allowed': [{'name': c, 'type': cols[c]['type']} for c in own if c not in unsent], 'unsent': [c for c in own if c in unsent], 'outputs': list(OUTPUTS),
            'model': model, 'prompt_version': PROMPT_VERSION, 'agent': AGENTS[AGENT], 'min_labelled': MIN_LABELLED, 'pass_share': PASS_SHARE,
            'max_short_text': pipeline_llm.MAX_SHORT_TEXT, 'max_choices': pipeline_llm.MAX_CHOICES}


# --- the values kept per data version -----------------------------------------------------------------------------------------------------------------

# Made the first time a value is kept, not with the rest of the schema: a workspace with no AI property has the tables it had before (the goldens of
# tests/test_pipeline_ops_main.py hash every table). One row per row of a dataset version: the definition's contract, what came back (answered, refused,
# unanswered, failed, skipped) and the agent, prompt version and model it came from. A new version has none until someone recomputes.
AI_VALUE = '''CREATE TABLE IF NOT EXISTS ai_value (
    element_id TEXT NOT NULL, dataset_id INTEGER NOT NULL REFERENCES dataset(id), row_id INTEGER NOT NULL, contract TEXT NOT NULL, status TEXT NOT NULL, value_json TEXT, message TEXT,
    agent TEXT NOT NULL, prompt_version TEXT NOT NULL, model TEXT, at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (element_id, dataset_id, row_id))'''
MAX_TRIES = 2   # a failed row: asked by the recompute that first reached it, and once more when a person asks for the failed ones again (retry_failed)


def has_values_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ai_value'").fetchone() is not None


def stored(conn, content: dict, dataset: dict) -> dict:
    """The values of this definition on this dataset version: {'rows': {row id: (status, value, message)}, 'computed': bool, 'stale': bool, 'computed_on': version or
    None, 'at', 'model', 'prompt_version', 'agent'}. stale: there are values of this definition, but on an earlier version of the data, none on this one."""
    element, now = element_of(content), contract(content)
    if not has_values_table(conn):
        return {'rows': {}, 'computed': False, 'stale': False, 'computed_on': None, 'at': None, 'model': None, 'prompt_version': None, 'agent': None}
    rows = {r: (s, json.loads(v) if v is not None else None, m) for r, s, v, m in conn.execute(
        'SELECT row_id, status, value_json, message FROM ai_value WHERE element_id = ? AND dataset_id = ? AND contract = ?', (element, dataset['id'], now))}
    stamp = conn.execute('SELECT at, model, prompt_version, agent FROM ai_value WHERE element_id = ? AND dataset_id = ? AND contract = ? LIMIT 1', (element, dataset['id'], now)).fetchone()
    if rows:
        return {'rows': rows, 'computed': True, 'stale': False, 'computed_on': dataset['version'], 'at': stamp[0], 'model': stamp[1], 'prompt_version': stamp[2], 'agent': stamp[3]}
    earlier = conn.execute('SELECT MAX(d.version) FROM ai_value a JOIN dataset d ON d.id = a.dataset_id WHERE a.element_id = ? AND a.contract = ? AND d.name = ?',
                           (element, now, dataset['name'])).fetchone()[0]
    return {'rows': {}, 'computed': False, 'stale': earlier is not None, 'computed_on': earlier, 'at': None, 'model': None, 'prompt_version': None, 'agent': None}


def values_line(conn, content: dict, user: dict | None = None) -> dict:
    """Where the values stand for a page: computed on which version, whether they are stale, and the counts of the rows by what came back. To a person a row
    rule limits, the counts are over the rows they may read, and the calls a recompute would make (which they may not press: it reads every row) are not said."""
    dataset = current_dataset(conn, _owner(conn, content)['dataset'])
    if dataset is None:
        return {'computed': False, 'stale': False, 'computed_on': None, 'now': None, 'counts': {}}
    found = stored(conn, content, dataset)
    limit = restriction(conn, type_id(content['type']), user)
    readable = None if limit is None else {i for i, _ in reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, user))}
    counts = {}
    for row_id, (status, _, _) in found['rows'].items():
        if readable is None or row_id in readable:
            counts[status] = counts.get(status, 0) + 1
    return {'computed': found['computed'], 'stale': found['stale'], 'computed_on': {dataset['name']: found['computed_on']} if found['computed_on'] is not None else None,
            'now': {dataset['name']: dataset['version']}, 'counts': counts, 'at': found['at'], 'model': found['model'], 'prompt_version': found['prompt_version'],
            'agent': found['agent'], **(_calls_ahead(conn, content) if limit is None else {'to_ask': None, 'to_retry': None})}


def _calls_ahead(conn, content: dict) -> dict:
    """{'to_ask', 'to_retry'}: the model calls a recompute would make now, and the more a retry of the failed rows would; said before the press. None when it
    could not run (the data or a column it reads is gone, or one is marked "don't send")."""
    try:
        plain = _plan(conn, content, False)
        retried = _plan(conn, content, True, plain['rows'])   # the rows read once
    except TypeRefused:
        return {'to_ask': None, 'to_retry': None}
    return {'to_ask': len(plain['todo']), 'to_retry': len(retried['todo']) - len(plain['todo'])}


def _owner(conn, content: dict) -> dict:
    from ontology_poc_generator.object_types import _content, element_row
    return _content(element_row(conn, type_id(content['type'])))


# --- the actions: draw, label, review, recompute ------------------------------------------------------------------------------------------------------

def _ready(conn, content: dict, service: LlmService | None, calls: bool) -> tuple[dict, list[str], list[str]]:
    """(the dataset, the column names the prompt may insert, the fields it uses), after the checks every action makes: the type's data is there, the columns it reads are
    still there and not marked "don't send", and (for an action that calls the model) the service uses the model the property was saved with."""
    owner = _owner(conn, content)
    dataset = current_dataset(conn, owner['dataset'])
    if dataset is None:
        raise TypeRefused(tr(f'数据集“{owner["dataset"]}”已经不在了', f'The dataset "{owner["dataset"]}" no longer exists'), 409)
    from ontology_poc_generator.object_types import dataset_columns
    cols = dataset_columns(conn, dataset['id'])
    fields = [i['column'] for i in content['inputs']]
    gone = [c for c in fields if c not in cols]
    if gone:
        raise TypeRefused(tr(f'{dataset["name"]} 第 {dataset["version"]} 版里没有这些列了：{"、".join(gone)}', f'{dataset["name"]} version {dataset["version"]} no longer has these columns: {", ".join(gone)}'), 409)
    held = [c for c in fields if c in unsent_columns(conn, content['type'])]
    if held:
        raise TypeRefused(tr(f'「{"、".join(held)}」现在标了不发送给模型，这个 AI 属性不再问模型：改提示，或在对象类型上把它放开', f'"{", ".join(held)}" is now marked not to be sent to the model, so this AI property asks the model nothing: change the prompt, or allow it on the object type'), 409)
    if calls:
        now = service.model if service is not None else None
        if service is None or service.gateway is None:
            raise TypeRefused(tr('本机服务没有模型凭据，不能调用模型', 'This server has no model credentials, so the model cannot be called'), 503)
        if now != content['model']:
            raise TypeRefused(tr(f'这个 AI 属性是用模型 {content["model"]} 定义的，服务现在用的是 {now}：先重新保存它（会退回等人确认），再审核和计算',
                                 f'This AI property was defined with model {content["model"]}, and the service now uses {now}: save it again first (it goes back to waiting for confirmation), then review and compute it'), 409)
    return dataset, list(cols), fields


def _rows(conn, dataset: dict, fields: list[str]) -> list[tuple[int, dict]]:
    """Every row, by row number: the team's recompute, its review and its sample (refused to a row-limited person: _action), and the calls a recompute would
    make, said on the card before the press (reader_rows 'write': the cost of the team's write, a count of calls and no cell)."""
    heavy_work.need()   # every row: during a request, in a slot of heavy_work
    table = _q(dataset['table_name'])
    row = table_row(conn, table)   # rowid, or its other name when a column is called rowid (sql_names)
    chosen = ', '.join([_q(f) for f in fields] or ['NULL'])   # only the prompt's columns: the rest is never read
    return [(r[0], {f: _text(v) for f, v in zip(fields, r[1:])})
            for r in conn.execute(f'SELECT {row}, {chosen} FROM {table} {reader_rows.whole_marker(dataset, "write")} ORDER BY {row}')]


def draw_rows(conn, content: dict, payload: dict) -> dict:
    """{n?, seed?}: rows with different content to label, drawn at random from the rows the prompt has something to ask of, leaving out those already labelled. No call."""
    dataset, names, fields = _ready(conn, content, None, calls=False)
    n = payload.get('n', SAMPLE_ROWS)
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_DRAW:
        raise TypeRefused(tr(f'样本要 1 到 {MAX_DRAW} 行', f'A sample must be 1 to {MAX_DRAW} rows'))
    skip = {l['row_hash'] for l in labels_of(conn, element_of(content), STEP)}
    chosen = draw(_rows(conn, dataset, fields), fields, n, payload.get('seed'), skip)
    return {'rows': [{'row_hash': row_hash(v, fields), 'fields': v} for _, v in chosen], 'fields': fields, 'basis': tr('样本', 'Sample'),
            'dataset': {dataset['name']: dataset['version']}}


# --- the review a confirmation stands on -------------------------------------------------------------------------------------------------------------

def review_fingerprint(conn, content: dict) -> str:
    """What the sample review is, as one value kept with a confirmation (confirm_derived): the labelled rows (by row hash), what was expected of each, what the model
    answered at the last count, the contract that count was made with and the prompt version."""
    element = element_of(content)
    last = conn.execute('SELECT contract, detail_json FROM llm_review WHERE pipeline_id = ? AND step_id = ?', (element, STEP)).fetchone()
    detail = {d['row_hash']: d.get('values') for d in json.loads(last[1])} if last and last[1] else {}
    rows = sorted([l['row_hash'], l['expected'], detail.get(l['row_hash'])] for l in labels_of(conn, element, STEP))
    said = json.dumps({'contract': last[0] if last else None, 'prompt_version': content['prompt_version'], 'rows': rows}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(said.encode()).hexdigest()


def review_stands(conn, content: dict, confirmed: str | None) -> bool:
    """Whether the review is the one the property was confirmed with (`confirmed`, its fingerprint then) and still passes: only then does putting an edit back
    confirm it again as it was (workspace_store.restore_if_back)."""
    return confirmed is not None and review_state(conn, element_of(content), step_of(content), content['model'])['passed'] and review_fingerprint(conn, content) == confirmed


def _hold(conn, content: dict, who: str | None, why: str) -> None:
    """A confirmed property whose review changed under it goes back to waiting for confirmation, as an edit of what it computes sends it back."""
    from ontology_poc_generator.derived_properties import send_back
    from ontology_poc_generator.object_types import element_row
    row = element_row(conn, element_of(content))
    if row is not None and row['state'] == 'confirmed':
        send_back(conn, row, who, why)


def label_rows(conn, content: dict, payload: dict, who: str | None, user: dict | None) -> dict:
    """{labels: [{fields, expected}], remove?: [row hash]}: the answers a person expects for rows, kept with the property (pipeline_llm_review.save_labels). A change of
    the labels makes the last count count nothing (it was made on other labels) and sends a confirmed property back."""
    _, names, _ = _ready(conn, content, None, calls=False)
    element, step = element_of(content), step_of(content)
    labels_before = sorted([l['row_hash'], l['expected']] for l in labels_of(conn, element, STEP))
    try:
        for gone in payload.get('remove') or []:
            remove_label(conn, element, STEP, gone)
        saved = save_labels(conn, element, step, names, payload['labels'], who, user['id'] if user else None) if payload.get('labels') else 0
    except LlmError as exc:
        raise TypeRefused(str(exc)) from None
    log_line(conn, who or '未署名', element, 'llm_labels', after={'saved': saved})
    if sorted([l['row_hash'], l['expected']] for l in labels_of(conn, element, STEP)) != labels_before:
        conn.execute('DELETE FROM llm_review WHERE pipeline_id = ? AND step_id = ?', (element, STEP))   # the count was of the labels before
        _hold(conn, content, who, tr('样本审核的标注改了', 'the labels of the sample review changed'))
        note_contributor(conn, element, user['id'] if user else None)   # a label removed leaves no name on the labels: kept with who changed it
    return {'saved': saved, 'review': review_state(conn, element, step, content['model']), 'labels': labels_of(conn, element, STEP)}


def review(conn, content: dict, service: LlmService | None, who: str | None, user: dict | None, lock=None) -> dict:
    """The labelled rows run through the property as it is now and counted against what was expected (pipeline_llm_review.run_review). This calls the model for the
    labelled rows it has no kept answer for, at most MAX_TRIAL_CALLS."""
    dataset, names, fields = _ready(conn, content, service, calls=True)
    element, step = element_of(content), step_of(content)
    present = {row_hash(v, fields) for _, v in _rows(conn, dataset, fields) if not all(_blank(v[f]) for f in fields)}
    try:
        result = run_review(conn, service, element, step, names, who, user['id'] if user else None, present, len(present))
    except LlmError as exc:
        raise TypeRefused(str(exc), 409) from None
    log_line(conn, who or '未署名', element, 'llm_review', after={'matched': result['matched'], 'total': result['total'], 'passed': result['passed']})
    with lock if lock is not None else _no_lock():
        if not result['passed']:   # a confirmed property whose review no longer passes is not confirmed
            _hold(conn, content, who, tr('样本审核不再通过', 'the sample review no longer passes'))
        note_contributor(conn, element, user['id'] if user else None)   # an earlier count's maker is not on the last one
    return {**result, 'review': review_state(conn, element, step, content['model'])}


def _plan(conn, content: dict, retry: bool, rows: list | None = None) -> dict:
    """What a recompute would do on the current data version: the rows it reaches (those with no value under this definition, and with `retry` the failed ones not yet
    asked MAX_TRIES times), the requests it would send for their different contents (none for content with a kept answer, or too long to send), and the rest."""
    dataset, _, fields = _ready(conn, content, None, calls=False)
    element, key = element_of(content), contract(content)
    eff = effective(step_of(content))
    parts, _ = compile_prompt(eff['prompt'], fields)
    rows = _rows(conn, dataset, fields) if rows is None else rows   # `rows`: an earlier plan's, on the same version in the same read
    have = {r: (s, t) for r, s, t in conn.execute('SELECT row_id, status, tries FROM ai_value WHERE element_id = ? AND dataset_id = ? AND contract = ?',
                                                   (element, dataset['id'], key))} if has_values_table(conn) else {}
    reached = [(rid, values) for rid, values in rows if rid not in have or (retry and have[rid][0] == 'failed' and have[rid][1] < MAX_TRIES)]
    distinct = {}
    for _, values in reached:
        if not all(_blank(values[f]) for f in fields):
            distinct.setdefault(row_hash(values, fields), values)
    kept = cache_get(conn, element, STEP, key, list(distinct))
    outcome, todo = {k: {'status': 'ok', 'values': v['values'], 'message': None} for k, v in kept.items()}, {}
    for k, values in distinct.items():
        if k in outcome:
            continue
        if any(len(v or '') > pipeline_llm.MAX_FIELD_CHARS for v in values.values()):
            outcome[k] = {'status': 'failed', 'values': None, 'message': tr(f'内容超过 {pipeline_llm.MAX_FIELD_CHARS} 字，没有发送', f'The content is over {pipeline_llm.MAX_FIELD_CHARS} characters and was not sent')}
            continue
        todo[k] = request_of(eff, parts, values)
    return {'dataset': dataset, 'fields': fields, 'eff': eff, 'key': key, 'rows': rows, 'have': have, 'reached': reached, 'outcome': outcome, 'todo': todo, 'kept': kept}


def recompute(conn, content: dict, service: LlmService | None, who: str | None, retry: bool = False) -> dict:
    """Work out the value of the rows of the current data version that have none under this definition, and keep them with that version (with `retry`, the failed rows
    once more, at most MAX_TRIES asks on a version). The rows whose content has a kept answer ask nothing; the rest are asked in the batches of a pipeline run, refused
    before the first call when they are more than MAX_RUN_CALLS. Every row is counted by what it has: answered, refused (outside the output type), unanswered, failed,
    skipped (nothing to ask)."""
    _ready(conn, content, service, calls=True)
    plan = _plan(conn, content, retry)
    dataset, fields, key, todo, outcome = plan['dataset'], plan['fields'], plan['key'], plan['todo'], plan['outcome']
    element = element_of(content)
    try:
        refuse_over(len(todo), pipeline_llm.MAX_RUN_CALLS, tr('这次重新计算', 'This recompute'))
    except LlmError as exc:
        raise TypeRefused(str(exc), 409) from None
    if todo:
        cache_clear(conn, element, STEP, key)   # answers kept under an earlier definition are not this one's
        outcome.update(call_many(service.gateway, plan['eff'], todo, lambda batch: cache_put(conn, element, STEP, key, content['model'], {k: g for k, g in batch.items() if g['status'] == 'ok'})))
    at, written, refused, statuses = now_text(), [], {}, {r: s for r, (s, _) in plan['have'].items()}
    for rid, values in plan['reached']:
        k = None if all(_blank(values[f]) for f in fields) else row_hash(values, fields)
        got = outcome.get(k) if k else None
        if got is None:
            status, value, message = 'skipped', None, pipeline_llm.skipped_text()
        elif got['status'] == 'ok':
            status, value, message = 'answered', got['values'][0], None
        else:
            status = {'off_list': 'refused', 'unanswered': 'unanswered'}.get(got['status'], 'failed')
            value, message = None, got['message']
            if status == 'refused':
                refused[got.get('answer', '')] = refused.get(got.get('answer', ''), 0) + 1
        statuses[rid] = status
        tries = plan['have'][rid][1] + 1 if rid in plan['have'] else 1
        written.append((element, dataset['id'], rid, key, status, None if value is None else json.dumps(value, ensure_ascii=False), message, AGENT, content['prompt_version'], content['model'], at, tries))
    counts = {'rows': len(plan['rows']), **{s: 0 for s in ('answered', 'refused', 'unanswered', 'failed', 'skipped')}}
    for status in statuses.values():
        counts[status] += 1
    if written:
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute(AI_VALUE)
            conn.execute('DELETE FROM ai_value WHERE element_id = ? AND dataset_id = ? AND contract != ?', (element, dataset['id'], key))   # an earlier definition's
            conn.executemany('INSERT OR REPLACE INTO ai_value(element_id, dataset_id, row_id, contract, status, value_json, message, agent, prompt_version, model, at, tries) '
                             'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', written)
            log_line(conn, who or '未署名', element, 'ai_values_computed', after={'dataset': dataset['name'], 'version': dataset['version'], **counts, 'called': len(todo), 'retry_failed': retry})
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    return {'counts': {**counts, 'called': len(todo), 'from_kept': len(plan['kept']), 'reached': len(written)}, 'refused_answers': refused,
            'computed_on': {dataset['name']: dataset['version']}, 'model': content['model'], 'prompt_version': content['prompt_version'], 'agent': AGENTS[AGENT],
            'cap': pipeline_llm.MAX_RUN_CALLS}


class _no_lock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _readable_rows(conn, content: dict, user: dict | None) -> set[str] | None:
    """The row hashes (of the prompt's columns) of the rows of the type's data this person may read, or None when they may read every row."""
    limit = restriction(conn, type_id(content['type']), user)
    if limit is None:
        return None
    dataset = current_dataset(conn, _owner(conn, content)['dataset'])
    if dataset is None:
        return set()
    from ontology_poc_generator.object_types import dataset_columns
    cols = dataset_columns(conn, dataset['id'])
    fields = [i['column'] for i in content['inputs'] if i['column'] in cols]
    rule, params = reader_rows.where(conn, dataset, reader_rows.reader_of(conn, user), list(cols), _q)   # the rows this person reads, picked in SQL
    heavy_work.need()   # every row they read: during a request, in a slot of heavy_work
    table = _q(dataset['table_name'])
    return {row_hash({f: _text(v) for f, v in zip(fields, r)}, fields)
            for r in conn.execute(f'SELECT {", ".join([_q(f) for f in fields] or ["NULL"])} FROM {table} WHERE {rule} ORDER BY {table_row(conn, table)}', params)}


def _shown(conn, content: dict, user: dict | None) -> tuple[list[dict], list[dict], int]:
    """(the review rows, the labels, how many labelled rows are not shown): the labelled rows among the rows this person may read, without the columns kept from them."""
    element, step = element_of(content), step_of(content)
    labels, rows = labels_of(conn, element, STEP), review_rows(conn, element, step)
    readable = _readable_rows(conn, content, user)
    keep = [readable is None or l['row_hash'] in readable for l in labels]
    hidden = hidden_columns(conn, type_id(content['type']), user)
    strip = lambda item: {**item, 'fields': {c: v for c, v in item['fields'].items() if c not in hidden}} if hidden else item
    return [strip(r) for r, k in zip(rows, keep) if k], [strip(l) for l, k in zip(labels, keep) if k], keep.count(False)


def page_line(conn, content: dict, user: dict | None) -> dict:
    """What the property's card reads of its AI part: the definition's own words, where the sample review stands (and the rows it counted), and the values."""
    element, step = element_of(content), step_of(content)
    from ontology_poc_generator.pipeline_llm_review import MIN_LABELLED
    unsent = unsent_columns(conn, content['type'])
    from ontology_poc_generator.derived_properties import _own_columns
    owner = _owner(conn, content)
    rows, labels, hidden = _shown(conn, content, user)
    return {'prompt': content['prompt'], 'output': content['output'], 'output_words': output_words(content['output']), 'model': content['model'],
            'prompt_version': content['prompt_version'], 'agent': AGENTS[AGENT], 'min_match': content['min_match'], 'inputs': [i['column'] for i in content['inputs']],
            'allowed': [c for c in _own_columns(owner) if c not in unsent], 'unsent': sorted(unsent),
            'review': review_state(conn, element, step, content['model']), 'review_rows': rows, 'labels': labels, 'rows_hidden': hidden,
            'values': values_line(conn, content, user), 'min_labelled': MIN_LABELLED}


def ready_to_confirm(conn, content: dict) -> list[str]:
    """What keeps an AI property from being confirmed, in words: the sample review has not passed with this definition, or its values are not worked out on the data
    as it is now. Empty when nothing does."""
    out = []
    state = review_state(conn, element_of(content), step_of(content), content['model'])
    if not state['passed']:
        if state['needs_rerun']:
            out.append(tr('样本审核是用改之前的定义做的，要重新跑一遍样本审核', 'The sample review was made with the definition before it changed: run the sample review again'))
        else:
            need = state['need_match']
            out.append(tr(f'样本审核还没有通过：要有人标注至少 {state["need_labelled"]} 行、对上至少 {need if need is not None else content["min_match"]} 行',
                          f'The sample review has not passed yet: someone must label at least {state["need_labelled"]} rows and at least {need if need is not None else content["min_match"]} must match'))
    values = values_line(conn, content)
    if not values['computed']:
        out.append(tr('值还没有在现在的数据上算出来：先“重新计算”', 'The values are not worked out on the data as it is now: recompute first'))
    return out


# --- the door ----------------------------------------------------------------------------------------------------------------------------------------

ROUTES = ('/derived/ai', '/derived/ai/update', '/derived/ai/draw', '/derived/ai/label', '/derived/ai/review', '/derived/ai/recompute')


def act(conn, route: str, payload: dict, who: str | None, user: dict | None, service: LlmService | None, lock) -> dict:
    """POST /api/workspace/types<route>: define or change one (under `lock`, the lock an upload takes), draw rows to label, keep labels (under it), run the sample
    review or recompute the values (these call the model, without it, as the pipelines' review does). A person a row rule or a column limit keeps from some of the
    data does none of it: the review and the values are of all of it."""
    from ontology_poc_generator.derived_properties import _derived_row, create_derived, time_limit, update_derived
    from ontology_poc_generator.object_types import _content, refuse_if_limited
    model = service.model if service is not None else None
    if route in ('/derived/ai', '/derived/ai/update'):
        with lock:
            with time_limit(conn):
                return (create_derived if route == '/derived/ai' else update_derived)(conn, payload, who, user, model=model, ai=True)
    row = _derived_row(conn, payload.get('type'), payload.get('english_name'), user)
    content = _content(row)
    if not is_ai(content):
        raise TypeRefused(tr('这不是 AI 生成的派生属性', 'This is not an AI-generated derived property'))
    refuse_if_limited(conn, row, user)
    if route == '/derived/ai/draw':
        return draw_rows(conn, content, payload)
    if route == '/derived/ai/label':
        with lock:
            return label_rows(conn, content, payload, who, user)
    if route == '/derived/ai/review':
        return review(conn, content, service, who, user, lock)
    return recompute(conn, content, service, who, payload.get('retry_failed') is True)
