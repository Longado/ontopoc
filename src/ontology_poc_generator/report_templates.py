"""Stage 4.3: report templates. A template is an outline of sections a person fills in, in the chat page or (not yet) on a clock.

A section has a heading and one of two things to answer it: a `question`, asked through the normal Q&A (workspace_questions.ask, in steps, the one place a model
is asked; the question is not kept as the person's own), or a `query`, an OntoPoc Query worked out by the board's own path (dashboards.evaluate), no model. A
question section may carry dimensions (`group_by`, a `period` {field, from, to} and `filters` [{field, value}]): code writes them as words after the question,
and the model's plan is checked like any question's. A query section holds its dimensions in its own text.

Filling a template in is the reader's own work: every section is answered under the access of the person who runs it (their row rules, the columns kept from
them, the types they may use, the definitions confirmed now), so two people get two reports from one template, and a section a person may not read is `closed`
for them and names nothing. The report lists, for each section, what it read: the types and properties (as this person may read them) and the query. A question
section's `reasoning` is the model's: it is in `prose`, labelled from_model, and its query text says query_model_written (model_text.LABELS). What is shown of a
report is worked out when it is asked for and kept nowhere.

Who. Only a person at the page makes, changes or deletes a template (access.SIGNED_IN_POSTS), never a token, and a token does not run one (a run can ask the
model, which spends the person's hourly allowance, ask_budget). Every change is a line of the log under the person's name (report_template_created, _changed,
_deleted). A template is the board's kind of thing, not a definition: it holds no number and no trust of its own (the trust is that of the definitions each
section reads), so it follows a board's states: private (the owner's draft, which admins also read) until its owner publishes it to named people or to everyone
who signs in. Its owner and admins change it; a reader is given its headings and the report, not the queries and questions it is made of.

A scheduled run of a template is not made: ask_schedules keeps `kind` in a table with a CHECK on it (question, board), which needs a migration of stored data to
take a third kind, and a scheduled run asks no model while a question section does."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone

from ontology_poc_generator import ask_budget, dashboards
from ontology_poc_generator.accounts import transaction
from ontology_poc_generator.dashboards import DashboardRefused
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import keeping
from ontology_poc_generator.name_text import refusal, refused_in_name, stored_form, unchanged
from ontology_poc_generator.ontopoc_query import QueryError, compile_query, is_graph, param_names
from ontology_poc_generator.workspace_store import log_write

SCHEMA = '''CREATE TABLE IF NOT EXISTS report_template (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, owner_id INTEGER NOT NULL, owner TEXT NOT NULL, spec_json TEXT NOT NULL, scope TEXT NOT NULL,
    visible_to_json TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)'''
COLUMNS = 'id, name, owner_id, owner, spec_json, scope, visible_to_json, version, created_at, updated_at'
MAX_NAME, MAX_HEADING, MAX_SECTIONS, MAX_TEMPLATES, MAX_FILTERS, MAX_FIELD = 60, 60, 10, 200, 4, 60
ANSWERED = ('answered', 'no_data')


def has_schema(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'report_template'").fetchone() is not None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _signer(user: dict | None) -> str:
    return user['display_name'] if user else tr('本机', 'local')


def _record(row) -> dict:
    i, name, owner_id, owner, spec, scope, visible, version, created, updated = row
    return {'id': i, 'name': name, 'owner_id': owner_id, 'owner': owner, 'spec': json.loads(spec), 'scope': scope, 'visible_to': json.loads(visible), 'version': version,
            'created_at': created, 'updated_at': updated}


# --- who may read and change one -----------------------------------------------------------------------------------------------------------------------

def _may_edit(user: dict | None, record: dict) -> bool:
    return dashboards._is_admin(user) or dashboards._owns(user, record)


def _may_open(user: dict | None, record: dict) -> bool:
    return _may_edit(user, record) or dashboards._published_to(user, record)


def _found(conn, user: dict | None, given) -> dict:
    row = conn.execute(f'SELECT {COLUMNS} FROM report_template WHERE id = ?', (given,)).fetchone() \
        if has_schema(conn) and isinstance(given, int) and not isinstance(given, bool) and -2 ** 63 <= given < 2 ** 63 else None
    record = _record(row) if row else None
    if record is None or not _may_open(user, record):
        raise DashboardRefused(tr('没有这个报告模板', 'There is no such report template'), 404)
    return record


# --- reading -------------------------------------------------------------------------------------------------------------------------------------------

def _summary(record: dict, user: dict | None) -> dict:
    return {'id': record['id'], 'name': record['name'], 'owner': record['owner'], 'scope': record['scope'], 'version': record['version'], 'updated_at': record['updated_at'],
            'sections': len(record['spec']['sections']), 'mine': dashboards._owns(user, record), 'may_change': _may_edit(user, record)}


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/report-templates: the templates this person may open, newest first."""
    if not has_schema(conn):
        return {'templates': []}
    records = [_record(r) for r in conn.execute(f'SELECT {COLUMNS} FROM report_template ORDER BY id DESC')]
    return {'templates': [_summary(r, user) for r in records if _may_open(user, r)]}


def detail(conn, user: dict | None, given: int) -> dict:
    """GET /api/workspace/report-templates/<id>: whoever may change it reads it whole; anyone else its headings (and which kind of section each is)."""
    record = _found(conn, user, given)
    if not _may_edit(user, record):
        return {**_summary(record, user), 'sections': [{'id': s['id'], 'heading': s['heading'], 'kind': 'query' if 'query' in s else 'question'} for s in record['spec']['sections']]}
    names = {i: n for i, n in conn.execute('SELECT id, display_name FROM user')}
    names.update({f'role:{i}': n for i, n in conn.execute('SELECT id, name FROM role_def')})
    return {**_summary(record, user), 'sections': record['spec']['sections'], 'visible_to': record['visible_to'], 'visible_names': [names.get(i, tr('（已删除）', '(deleted)')) for i in record['visible_to']]}


# --- the outline ---------------------------------------------------------------------------------------------------------------------------------------

def _line(value, what: str, limit: int, name: bool = False, field: str | None = None) -> str:
    """One line of text; a name (the template's, a section's heading) also holds nothing name_text refuses."""
    text = value.strip() if isinstance(value, str) else ''
    if not text or len(text) > limit or re.search(r'[\x00-\x1f\x7f]', text):
        raise DashboardRefused(tr(f'{what}要写一行字，最多 {limit} 个字符', f'{what} must be one line of at most {limit} characters'))
    if name and (code := refused_in_name(text, field)):
        raise DashboardRefused(refusal(what, code))
    return stored_form(text) if name and field == 'name' and not unchanged(text, field) else text   # a template's name is kept NFC with one space; the old name as it was written


def _day(value, what: str) -> str:
    try:
        if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            date.fromisoformat(value)
            return value
    except ValueError:
        pass
    raise DashboardRefused(tr(f'{what}要写成 年-月-日 的真实日期', f'{what} must be a real date written YYYY-MM-DD'))


def _dimensions(raw) -> dict:
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or set(raw) - {'group_by', 'period', 'filters'}:
        raise DashboardRefused(tr('维度只有 group_by、period 和 filters', 'Dimensions are group_by, period and filters only'))
    out = {}
    if raw.get('group_by') is not None:
        out['group_by'] = _line(raw['group_by'], tr('分组的字段', 'The group-by field'), MAX_FIELD)
    period = raw.get('period')
    if period is not None:
        if not isinstance(period, dict) or set(period) - {'field', 'from', 'to'}:
            raise DashboardRefused(tr('期间写成 {field, from, to}', 'A period is {field, from, to}'))
        start, end = _day(period.get('from'), tr('期间的开始', 'The start of the period')), _day(period.get('to'), tr('期间的结束', 'The end of the period'))
        if start > end:
            raise DashboardRefused(tr('期间的开始不能晚于结束', 'The period cannot start after it ends'))
        out['period'] = {'field': _line(period.get('field'), tr('期间的字段', 'The period field'), MAX_FIELD), 'from': start, 'to': end}
    filters = raw.get('filters') or []
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS or not all(isinstance(f, dict) and set(f) == {'field', 'value'} for f in filters):
        raise DashboardRefused(tr(f'筛选最多 {MAX_FILTERS} 项，每项写成 {{field, value}}', f'At most {MAX_FILTERS} filters, each {{field, value}}'))
    if filters:
        out['filters'] = [{'field': _line(f['field'], tr('筛选的字段', 'The filter field'), MAX_FIELD), 'value': _line(f['value'], tr('筛选的值', 'The filter value'), 100)} for f in filters]
    return out


def _forms(section: dict) -> tuple[str, str]:
    """The question as the model is asked it, in each language: the person's words, then the dimensions in code's words."""
    d = section.get('dimensions') or {}
    out = []
    for zh in (True, False):
        pick = (lambda a, b: a) if zh else (lambda a, b: b)
        text = section['question']
        if d.get('group_by'):
            text += pick(f'；按“{d["group_by"]}”分组', f'; grouped by "{d["group_by"]}"')
        if d.get('period'):
            p = d['period']
            text += pick(f'；期间：“{p["field"]}”从 {p["from"]} 到 {p["to"]}', f'; period: "{p["field"]}" from {p["from"]} to {p["to"]}')
        for f in d.get('filters') or []:
            text += pick(f'；只看“{f["field"]}”是“{f["value"]}”', f'; only where "{f["field"]}" is "{f["value"]}"')
        out.append(text)
    return out[0], out[1]


def _asked(section: dict) -> str:
    """The question in the language being spoken now. Its length is checked in both (_sections), so what was saved in one language is asked in the other."""
    return _forms(section)[0 if tr('zh', 'en') == 'zh' else 1]


def _sections(raw) -> list[dict]:
    from ontology_poc_generator.workspace_questions import MAX_QUESTION
    if not isinstance(raw, list) or not raw or len(raw) > MAX_SECTIONS or not all(isinstance(s, dict) for s in raw):
        raise DashboardRefused(tr(f'模板要有 1 到 {MAX_SECTIONS} 节', f'A template has 1 to {MAX_SECTIONS} sections'))
    out = []
    for i, s in enumerate(raw, 1):
        heading = _line(s.get('heading'), tr(f'第 {i} 节的标题', f'The heading of section {i}'), MAX_HEADING, name=True, field=f"heading:{s.get('id') if isinstance(s.get('id'), str) else f's{i}'}")
        if ('question' in s) == ('query' in s):
            raise DashboardRefused(tr(f'“{heading}”要写一个问题（question）或一条查询（query），不能两个都写，也不能都不写', f'"{heading}" needs a question or a query, not both and not neither'))
        if 'query' in s:
            text = s['query']
            if not isinstance(text, str) or not text.strip() or len(text) > dashboards.MAX_TEXT:
                raise DashboardRefused(tr(f'“{heading}”：要写一条本体查询，最多 {dashboards.MAX_TEXT} 个字符', f'"{heading}": write an ontology query of at most {dashboards.MAX_TEXT} characters'))
            try:
                if is_graph(text) or param_names(text):
                    raise DashboardRefused(tr(f'“{heading}”：报告里的查询要算一个数，不用 SELECT GRAPH，也不带 $参数', f'"{heading}": a report query computes a number, with no SELECT GRAPH and no $parameter'))
            except QueryError as exc:
                raise DashboardRefused(tr(f'“{heading}”：{exc}', f'"{heading}": {exc}')) from None
            if s.get('dimensions'):
                raise DashboardRefused(tr(f'“{heading}”：查询节的分组、期间和筛选写在查询里', f'"{heading}": a query section holds its group, period and filters in its query'))
            out.append({'id': f's{i}', 'heading': heading, 'query': text.strip()})
            continue
        question = _line(s['question'], tr(f'“{heading}”的问题', f'The question of "{heading}"'), MAX_QUESTION)
        section = {'id': f's{i}', 'heading': heading, 'question': question, 'dimensions': _dimensions(s.get('dimensions'))}
        if max(len(f) for f in _forms(section)) > MAX_QUESTION:
            raise DashboardRefused(tr(f'“{heading}”：问题加上维度超过 {MAX_QUESTION} 个字', f'"{heading}": the question with its dimensions is over {MAX_QUESTION} characters'))
        out.append(section)
    return out


def _checked(conn, user: dict | None, payload: dict, old: dict | None = None) -> tuple[str, list[dict], dict]:
    name = _line(payload.get('name', old['name'] if old else None), tr('模板的名字', 'The template name'), MAX_NAME, name=True, field='name')
    sections = _sections(payload.get('sections', old['spec']['sections'] if old else None))
    published = dashboards._publish(conn, {'scope': payload.get('scope', old['scope'] if old else 'private'),
                                          'visible_to': payload.get('visible_to', old['visible_to'] if old else [])}, old['visible_to'] if old else ())
    spec = {'components': [{'id': s['id'], 'title': s['heading'], 'text': s['query'], 'chart': {'kind': 'query'}} for s in sections if 'query' in s], 'filters': [], 'params': []}
    if spec['components']:   # a query the author cannot work out is refused here, not found out by the readers
        problem = next((c for c in dashboards.evaluate(conn, user, spec, {}, {}) if c['status'] != 'ok'), None)
        if problem:
            raise DashboardRefused(tr(f'“{problem["title"]}”：{problem["message"]}', f'"{problem["title"]}": {problem["message"]}'))
    return name, sections, published


# --- changing ------------------------------------------------------------------------------------------------------------------------------------------

def _writing(conn, make):
    """`make()` in one write transaction (BEGIN IMMEDIATE) with the table made first; inside a caller's transaction, in that one."""
    if conn.in_transaction:
        conn.execute(SCHEMA)
        return make()
    with transaction(conn):
        conn.execute(SCHEMA)
        return make()


def create(conn, user: dict | None, payload: dict) -> dict:
    """POST /api/workspace/report-templates {name, sections, scope?, visible_to?}: made private (a draft) unless published at once."""
    name, sections, published = _checked(conn, user, payload)

    def make():
        if conn.execute('SELECT COUNT(*) FROM report_template').fetchone()[0] >= MAX_TEMPLATES:
            raise DashboardRefused(tr(f'一个工作区最多 {MAX_TEMPLATES} 个报告模板', f'A workspace holds at most {MAX_TEMPLATES} report templates'))
        now = _now()
        ident = conn.execute('INSERT INTO report_template(name, owner_id, owner, spec_json, scope, visible_to_json, version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)',
                             (name, user['id'] if user else 0, _signer(user), json.dumps({'sections': sections}, ensure_ascii=False), published['scope'], json.dumps(published['visible_to']), now, now)).lastrowid
        log_write(conn, _signer(user), f'report_template:{ident}', 'report_template_created', {'name': name, 'scope': published['scope'], 'sections': len(sections)})
        return ident
    return detail(conn, user, _writing(conn, make))


def update(conn, user: dict | None, payload: dict) -> dict:
    """POST /api/workspace/report-templates/update {id, version, name?, sections?, scope?, visible_to?}: by its owner or an admin, on the version they read."""
    record = _found(conn, user, payload.get('id'))
    if not _may_edit(user, record):
        raise DashboardRefused(tr('只有模板的主人或管理员能改它', 'Only the template owner or an admin can change it'), 403)
    with keeping(record):   # a name or text it already holds is not refused again by a newer rule
        name, sections, published = _checked(conn, user, payload, record)

    def make():
        if conn.execute('SELECT version FROM report_template WHERE id = ?', (record['id'],)).fetchone() != (payload.get('version'),):
            raise DashboardRefused(tr('这个模板在你打开之后被改过，请刷新后再改', 'This template was changed after you opened it. Refresh and edit again'), 409)
        conn.execute('UPDATE report_template SET name = ?, spec_json = ?, scope = ?, visible_to_json = ?, version = version + 1, updated_at = ? WHERE id = ?',
                     (name, json.dumps({'sections': sections}, ensure_ascii=False), published['scope'], json.dumps(published['visible_to']), _now(), record['id']))
        log_write(conn, _signer(user), f'report_template:{record["id"]}', 'report_template_changed', {'name': name, 'scope': published['scope'], 'sections': len(sections), 'version': record['version'] + 1})
    _writing(conn, make)
    return detail(conn, user, record['id'])


def delete(conn, user: dict | None, payload: dict) -> dict:
    """POST /api/workspace/report-templates/delete {id}: by its owner or an admin."""
    record = _found(conn, user, payload.get('id'))
    if not _may_edit(user, record):
        raise DashboardRefused(tr('只有模板的主人或管理员能删它', 'Only the template owner or an admin can delete it'), 403)

    def make():
        conn.execute('DELETE FROM report_template WHERE id = ?', (record['id'],))
        log_write(conn, _signer(user), f'report_template:{record["id"]}', 'report_template_deleted', {'name': record['name']})
    _writing(conn, make)
    return {'deleted': record['id']}


# --- filling one in ------------------------------------------------------------------------------------------------------------------------------------

def _facts(result: dict) -> list[dict]:
    from ontology_poc_generator import ask_schedules
    return [{'kind': k, 'value': v, 'line': ask_schedules._fact_line(k, v)} for k, v in ask_schedules._facts(result)]


def _read(conn, user: dict | None, texts, names=()) -> dict:
    """What a section read, as this person may read it: the types and properties of the queries that compile for them, and the last query as code writes it.
    Never anything they cannot read: a query that does not compile for them adds nothing."""
    from ontology_poc_generator import board_chat
    from ontology_poc_generator.board_drafter import _drafting_catalog
    from ontology_poc_generator.workspace_questions import scope
    catalog, _ = _drafting_catalog(conn, user, scope(conn, user))
    types, properties, last = list(names), [], None
    for text in texts:
        try:
            found = board_chat._sources(compile_query(text, catalog), catalog)
        except (QueryError, KeyError, TypeError, AttributeError):
            continue
        types += found['types']
        properties += found['properties']
        last = board_chat._code_text(text, catalog)
    return {'types': list(dict.fromkeys(types)), 'properties': list(dict.fromkeys(properties)), 'query_text': last}


NOTHING = {'types': [], 'properties': [], 'query_text': None}


def _kept_names(conn, user: dict | None) -> list[str]:
    """What this person may not read, by every name it has (its name, its English name, its other names): the types kept from them, the columns kept from them on
    the types they may read (the column, its display name and its other names), and the views, relations, derived properties and measures they may not see.
    Each is judged by the helper that already says so for that kind of definition; nothing here is a rule of its own."""
    from ontology_poc_generator import measures, other_names, workspace_questions as wq
    from ontology_poc_generator.derived_properties import derived_visible
    from ontology_poc_generator.object_relations import _relation_visible
    from ontology_poc_generator.object_types import DERIVED_PREFIX, RELATION_PREFIX, TYPE_PREFIX, VIEW_PREFIX, _content, element_row
    from ontology_poc_generator.object_views import view_visible
    from ontology_poc_generator.type_access import hidden_columns
    hidden, shown = [], set()

    def own(content, into):
        into.extend([content.get('name'), content.get('english_name'), content.get('reverse_name'), *other_names.of(content)])

    kinds = ((TYPE_PREFIX, None), (VIEW_PREFIX, view_visible), (RELATION_PREFIX, _relation_visible), (DERIVED_PREFIX, derived_visible), (measures.PREFIX, measures.visible))
    for prefix, may in kinds:
        for (element_id,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ?', (len(prefix), prefix)).fetchall():
            row = element_row(conn, element_id)
            if row is None or not row['content_json']:   # no content, no names (and the visibility helpers read it)
                continue
            content = _content(row)
            if (may is None and not wq._may_see(conn, user, element_id)) or (may is not None and not may(conn, row, user)):
                own(content, hidden)
                for p in (content.get('properties') or []) if may is None else []:   # a type kept from the reader: every column of it too
                    if isinstance(p, dict):
                        hidden.extend([p.get('column'), p.get('name'), *other_names.of(p)])
                continue
            visible = []
            own(content, visible)
            if may is None:
                kept = hidden_columns(conn, element_id, user)
                hidden.extend(kept)
                for p in content.get('properties') or []:
                    if isinstance(p, dict):
                        (hidden if p.get('column') in kept else visible).extend([p.get('column'), p.get('name'), *other_names.of(p)])
            if row['state'] == 'confirmed':   # only what the question path can use (it reads confirmed definitions): a draft does not lift a kept name
                shown.update(n.lower() for n in visible if isinstance(n, str))
    # Careful rather than clever: a name that something the reader may read also has (a column of the same name on another type, a derived property called like a
    # visible column) is not held against a section. The model is told only what the reader may read, so it cannot reach the hidden one by that name.
    return [n for n in dict.fromkeys(hidden) if isinstance(n, str) and n and n.lower() not in shown]


def _names_kept(section: dict, kept: list[str]) -> bool:
    """Whether the author's own words for this section (its question and dimensions) name something kept from the reader."""
    from ontology_poc_generator.convention_sections import _mentions
    d = section.get('dimensions') or {}
    parts = [section['question'], d.get('group_by') or '', (d.get('period') or {}).get('field') or '', *(x for f in d.get('filters') or [] for x in (f['field'], f['value']))]
    text = ' '.join(parts).lower().replace('_', ' ')
    return any(_mentions(text, n, plural=True) for n in kept)


def _query_section(conn, user: dict | None, s: dict) -> dict:
    spec = {'components': [{'id': s['id'], 'title': s['heading'], 'text': s['query'], 'chart': {'kind': 'query'}}], 'filters': [], 'params': []}
    got = dashboards.evaluate(conn, user, spec, {}, {}, author=False)[0]
    base = {'id': s['id'], 'heading': s['heading'], 'kind': 'query'}
    if got.get('status') != 'ok':
        return {**base, 'status': 'closed', 'facts': [], 'sources': NOTHING}
    facts = _facts(got.get('result') or {})
    return {**base, 'status': 'answered' if facts else 'no_answer', 'facts': facts, 'sources': {**_read(conn, user, [s['query']]), 'query_model_written': False}}


def _question_section(conn, gateway, user: dict | None, s: dict, editor: bool, kept: list[str]) -> dict:
    from ontology_poc_generator import workspace_questions as wq
    base = {'id': s['id'], 'heading': s['heading'], 'kind': 'question', **({'question': s['question']} if editor else {})}   # a reader is given the heading and the answer, not what the author wrote
    failed = {**base, 'status': 'failed', 'facts': [], 'sources': NOTHING}
    if _names_kept(s, kept):   # the author's words name a type or column kept from this reader: not asked, and not said why
        return {**base, 'status': 'closed', 'facts': [], 'sources': NOTHING}
    try:
        if wq.model_missing(gateway):
            return failed
        result = wq.ask(conn, gateway, user, _asked(s), 'steps', keep=False)
    except wq.QaRefused:
        return failed
    if result.get('status') not in ANSWERED:
        return {**base, 'status': 'no_answer', 'facts': [], 'sources': NOTHING}
    facts = _facts(result) or ([{'kind': 'total', 'value': 0, 'line': tr('共 0', 'Total: 0')}] if result.get('status') == 'no_data' else [])
    steps = [t.get('query_text') for t in result.get('trace') or [] if isinstance(t, dict) and isinstance(t.get('query_text'), str)] or [result.get('query_text')]
    read = _read(conn, user, [q for q in steps if isinstance(q, str)], [t['name'] for t in result.get('types') or [] if isinstance(t, dict) and t.get('name')])
    if isinstance(result.get('query_text'), str):
        read['query_text'] = result['query_text']
    out = {**base, 'status': 'answered' if facts else 'no_answer', 'facts': facts, 'sources': {**read, 'query_model_written': True}}
    if isinstance(result.get('reasoning'), str) and result['reasoning'].strip():
        out['prose'] = {'text': result['reasoning'], 'from_model': True}   # the model's own words, labelled as such wherever they go
    return out


def _model_missing(gateway):
    from ontology_poc_generator.model_gateway import model_missing
    return model_missing(gateway)


def run(conn, gateway, user: dict | None, payload: dict) -> dict:
    """POST /api/workspace/report-templates/run {id}: the report for this person, each section answered under their own access, with what each read."""
    record = _found(conn, user, payload.get('id'))
    editor = _may_edit(user, record)
    # What is kept from the reader is held against the author's words only when the reader did not write them. Whoever may change a template wrote its text and is
    # shown it, and a section is asked within their own visible scope anyway; closing a section for them would tell them, for free, which names are kept from them
    # (an unknown name spends an ask, a kept one does not). For anyone else the text is not theirs to choose, so closing it tells them nothing they could probe.
    kept = _kept_names(conn, user) if not editor and any('question' in s for s in record['spec']['sections']) else []
    asking = [s for s in record['spec']['sections'] if 'question' in s and not _names_kept(s, kept)]
    if asking and not _model_missing(gateway):   # the person's hourly allowance for every section that will ask, before any model call: past it the whole run is a 429
        taken = 0
        try:
            for _ in asking:
                ask_budget.take(conn, user)
                taken += 1
        except ask_budget.AskBudgetSpent:
            for _ in range(taken):   # nothing was asked, so nothing is charged
                ask_budget.give_back(conn, user)
            raise
    sections = [_query_section(conn, user, s) if 'query' in s else _question_section(conn, gateway, user, s, editor, kept) for s in record['spec']['sections']]
    return {'template': {'id': record['id'], 'name': record['name'], 'version': record['version']}, 'read_at': _now(), 'sections': sections}
