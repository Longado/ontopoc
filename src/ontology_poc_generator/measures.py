"""Confirmed measures (card confirmed-measures, G7 P18): the number people quote, defined once over one object type, confirmed by a second person, and read
by name through OntoPoc Query's one door, `measure(name)` (ontopoc_query), which code expands into the structured query the engine already runs.

    POST /api/workspace/measures           {english_name, name, description?, other_names?, type, agg, column?, equals?, view?, ratio?, time?, by?}
    POST /api/workspace/measures/update    {id, version, ...the fields to change}
    POST /api/workspace/measures/confirm   {id, version}
    POST /api/workspace/measures/delete    {id, version}
    GET  /api/workspace/measures           the measures the reader may see
    GET  /api/workspace/measures/<id>      one (measure:<English name>)

What one holds: one aggregation (`agg`: count, sum, avg, share of one meaning of a code column, or ratio of two measures) over one confirmed object type; an
optional confirmed view of it as its filter (a measure has no filter language of its own); a time column with the grains it may be grouped by (month, year);
and the dimensions it may be sliced by (`by`: the type's own columns, and columns one many-to-one relation away), at most MAX_BY. Its unit is worked out from
the column's value type (value_types.unit_of), compared and never converted; whether it adds up across groups and periods (count and sum do) is worked out
too, never declared.

It is a tracked definition (workspace_store.TRACKED): put forward by a builder at the page (no token writes one: access.SIGNED_IN_POSTS), confirmed by another
whom no row rule or hidden column limits on any type it reads (access.PERSON_ONLY_POSTS, D19 through object_types.write_confirmation). It reads (element_dep)
its type, its view, the derived property it measures, the relations of its dimensions, its column's value type and the two measures of a ratio: a change to
any of them sends it to needs another look. Any edit puts it forward again; an edit of what it computes (VALUE_FIELDS) also sends the ratios over it back.

The confirmation keeps the whole-data value then, with the dataset versions read, as evidence: a stored fact only a reader no rule limits on any type it reads
is shown (as checked_numbers._limited). It has no read path of its own: every number it gives goes through the engine, over the reader's rows.

Who sees one: a builder every one; a viewer a confirmed one. Either only when no column it reads is kept from them and they may open its type: anything else
is a 404 in the words of a missing one. A dimension on a column kept from them is absent from its `by`."""
from __future__ import annotations

import json

from ontology_poc_generator import other_names, value_types
from ontology_poc_generator.derived_properties import DERIVED_PREFIX, derived_id, derived_visible
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import keeping
from ontology_poc_generator.name_checks import claim_of
from ontology_poc_generator.named_views import ORDERED_TEXT
from ontology_poc_generator.object_types import (
    ENGLISH_NAME, MAX_DESCRIPTION, MAX_NAME, TypeRefused, _content, _flag_readers, _text, _types_read, _visible, current_dataset, dataset_columns, element_row,
    held_note, limited_on, refuse_if_limited, type_id, write_confirmation, write_elements)
from ontology_poc_generator.object_relations import relation_id
from ontology_poc_generator.object_views import view_id
from ontology_poc_generator.type_access import hidden_columns, reads_hidden
from ontology_poc_generator.workspace_store import SelfConfirmation, log_line, may_confirm

PREFIX = 'measure:'
AGGS = ('count', 'sum', 'avg', 'share', 'ratio')
ADDITIVE = ('count', 'sum')   # adds up across groups and periods: a board may draw it as a pie or total it
GRAINS = ('month', 'year')
TIME_TYPES = ('date', 'datetime', 'month')
NUMBER_TYPES = ('integer', 'decimal')
MAX_BY = 12
MAX_MEASURES = 500
WORDING = ('name', 'description', 'other_names')
VALUE_FIELDS = ('type', 'agg', 'column', 'equals', 'view', 'ratio', 'time', 'by')
FIELDS = ('english_name', *WORDING, *VALUE_FIELDS)
AGG_WORDS = {'count': ('数量', 'count'), 'sum': ('合计', 'sum'), 'avg': ('平均', 'average'), 'share': ('占比', 'share'), 'ratio': ('比值', 'ratio')}
CLAIM = {'sum': 'sum', 'avg': 'mean'}   # the statistic a name may say for each aggregation (name_checks.claim_of)


def measure_id(english_name: str) -> str:
    return f'{PREFIX}{english_name}'


# --- reading and writing ---------------------------------------------------------------------------------------------------------------------------------

class _Reading:
    """One read of the file (a deferred read transaction), or the caller's transaction."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.own = not self.conn.in_transaction
        if self.own:
            self.conn.execute('BEGIN')

    def __exit__(self, *exc):
        if self.own and self.conn.in_transaction:
            self.conn.execute('COMMIT')


class _Writing:
    """A transaction that reads, then writes: the write lock from its first statement."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute('BEGIN IMMEDIATE')

    def __exit__(self, kind, exc, trace):
        if self.conn.in_transaction:
            self.conn.execute('ROLLBACK' if kind else 'COMMIT')


def _builder(user: dict | None) -> bool:
    return user is None or user.get('role') in ('builder', 'admin')


def _missing() -> TypeRefused:
    return TypeRefused(tr('没有这个度量', 'There is no such measure'), 404)


def _all(conn) -> list[dict]:
    return [element_row(conn, e) for (e,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id', (len(PREFIX), PREFIX)).fetchall()]


def _row(conn, user: dict | None, given) -> dict:
    """The row of a measure this person may see; any other answers as a missing one."""
    row = element_row(conn, given) if isinstance(given, str) and given.startswith(PREFIX) else None
    if row is None or not row['content_json'] or not visible(conn, row, user):
        raise _missing()
    return row


def _version(row: dict, payload: dict) -> None:
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        raise TypeRefused(tr('要写你看到的版本（version）', 'Give the version you read (version)'))
    if version != row['version']:
        raise TypeRefused(tr('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again'), 409)


# --- the definition as written ---------------------------------------------------------------------------------------------------------------------------

def _type_of(conn, english, user: dict | None) -> tuple[dict, dict, dict]:
    """(type row, its content, its dataset's columns) of a confirmed type this person may see whole (no column kept from them)."""
    row = element_row(conn, type_id(english)) if isinstance(english, str) and ENGLISH_NAME.fullmatch(english) else None
    if row is None or not row['content_json'] or not _visible(conn, row, user):
        raise TypeRefused(tr('没有这个对象类型', 'There is no such object type'), 404)
    if hidden_columns(conn, row['element_id'], user):
        raise TypeRefused(tr('这个对象类型有属性不让你看：建在它上面的度量要由看得到全部属性的人来写', 'This object type has properties you cannot see: a measure on it must be written by someone who can see every property'), 403)
    content = _content(row)
    if row['state'] != 'confirmed':
        raise TypeRefused(tr(f'对象类型“{content["name"]}”还没有确认：度量建在已确认的类型上', f'The object type "{content["name"]}" is not confirmed: a measure is built on a confirmed type'), 409)
    dataset = current_dataset(conn, content['dataset'])
    if dataset is None:
        raise TypeRefused(tr(f'数据集“{content["dataset"]}”已经不在了', f'The dataset "{content["dataset"]}" is gone'), 409)
    return row, content, dataset_columns(conn, dataset['id'])


def _columns(content: dict) -> list[str]:
    return list(dict.fromkeys([*content['key'], *(p['column'] for p in content['properties'])]))


def _prop(content: dict, column: str) -> dict | None:
    return next((p for p in content['properties'] if p['column'] == column), None)


def _derived(conn, type_english: str, name) -> dict | None:
    """A confirmed derived property of the type, by its English name or its name: {'english_name', 'name', 'content'}."""
    for (element_id,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id', (len(f'{DERIVED_PREFIX}{type_english}:'), f'{DERIVED_PREFIX}{type_english}:')).fetchall():
        row = element_row(conn, element_id)
        if row and row['content_json']:
            c = _content(row)
            if name in (c.get('english_name'), c.get('name')):
                return {'english_name': c['english_name'], 'name': c['name'], 'content': c, 'row': row}
    return None


def _options(content: dict, cols: dict, agg: str) -> list[str]:
    """The columns an aggregation may take on this type: numbers for sum and average, code columns for a share."""
    if agg == 'share':
        return [p['column'] for p in content['properties'] if p.get('enum')]
    return [p['column'] for p in content['properties'] if not p.get('enum') and (cols.get(p['column']) or {}).get('type') in NUMBER_TYPES]


def _layered(content: dict, cols: dict) -> str | None:
    """The key column that makes the type one row per thing per period or version (a snapshot or version table), as derived_properties._layers reads it."""
    from ontology_poc_generator.derived_properties import VERSION_WORD
    if len(content['key']) < 2:
        return None
    return next((k for k in content['key'] if (cols.get(k) or {}).get('type') in ORDERED_TEXT or VERSION_WORD.search(k)), None)


def _check(conn, payload: dict, user: dict | None, old: dict | None = None) -> dict:
    """The definition as written, checked; what an edit already holds (its old name and description) is not refused again by a newer rule."""
    with keeping(old):
        return _check_body(conn, payload, user, old)


def _check_body(conn, payload: dict, user: dict | None, old: dict | None = None) -> dict:
    """The definition as written (an edit: what it does not say is kept), checked. Unknown fields are refused."""
    allowed = {*FIELDS, 'who', *(('id', 'version') if old is not None else ())}
    extra = sorted(set(payload) - allowed)
    if extra:
        raise TypeRefused(tr(f'没有这些字段：{"、".join(extra)}', f'No such field: {", ".join(extra)}'))
    if old is not None and 'english_name' in payload and payload['english_name'] != old['english_name']:
        raise TypeRefused(tr('英文名不能改', 'The English name cannot be changed'))
    given = {**(old or {}), **{k: payload[k] for k in FIELDS if k in payload}}
    english = given.get('english_name')
    if not isinstance(english, str) or not ENGLISH_NAME.fullmatch(english):
        raise TypeRefused(tr('英文名只能用字母、数字和下划线，字母开头，最多 40 个字符', 'The English name may use only letters, digits and underscores, must start with a letter, and is at most 40 characters'))
    name = _text(given.get('name'), tr('名称', 'The name'), MAX_NAME, field='name')
    description = _text(given.get('description') or '', tr('说明', 'The description'), MAX_DESCRIPTION, required=False, prose=True, field='description')
    also = other_names.clean(given.get('other_names'), tr(f'“{name}”', f'"{name}"'), 'other_names')
    agg = given.get('agg')
    if agg not in AGGS:
        raise TypeRefused(tr(f'算法要是 {", ".join(AGGS)} 之一', f'The aggregation must be one of {", ".join(AGGS)}'))
    row, tcontent, cols = _type_of(conn, given.get('type'), user)
    content = {'name': name, 'english_name': english, 'description': description, 'type': tcontent['english_name'], 'agg': agg}
    claim = claim_of(name)
    if claim is not None and (CLAIM.get(agg) != claim[0] if agg in CLAIM else claim[0] not in ('sum',)):
        said = {'sum': tr('合计', 'a total'), 'mean': tr('平均', 'an average'), 'median': tr('中位数', 'a median'), 'max': tr('最大值', 'a maximum'), 'min': tr('最小值', 'a minimum')}.get(claim[0], claim[0])
        raise TypeRefused(tr(f'名字“{name}”里的“{claim[1]}”说的是{said}，算法却是{AGG_WORDS[agg][0]}：别人会照名字读它，请改名字或改算法',
                             f'The name "{name}" says "{claim[1]}", which is {said}, but the aggregation is {AGG_WORDS[agg][1]}: others will read it by its name, so change the name or the aggregation'))
    column = given.get('column')
    if agg in ('sum', 'avg', 'share'):
        derived = _derived(conn, tcontent['english_name'], column) if agg != 'share' and column not in _columns(tcontent) else None
        if derived is not None and derived_visible(conn, derived['row'], user):
            d = derived['content']
            if derived['row']['state'] != 'confirmed' or d.get('kind') == 'ai' or (d.get('kind') == 'function' and d.get('output_type') not in NUMBER_TYPES) or d.get('fn') in ('latest', 'value'):
                raise TypeRefused(tr(f'派生属性“{d["name"]}”不是已确认的数：只有已确认、算出数的派生属性能求和或求平均', f'The derived property "{d["name"]}" is not a confirmed number: only a confirmed derived property that gives a number can be added up or averaged'))
            content.update(column=d['name'], derived=d['english_name'])
        else:
            options = _options(tcontent, cols, agg)
            if column not in options:
                prop = _prop(tcontent, column) if isinstance(column, str) else None
                what = tr('代码列不能求和或求平均：它的值是代码，不是数', 'A code column is never added up or averaged: its values are codes, not numbers') if prop and prop.get('enum') and agg != 'share' \
                    else tr('占比要选一个有含义的代码列', 'A share needs a code column with meanings') if agg == 'share' else tr('要选一个数字列', 'It needs a number column')
                raise TypeRefused(tr(f'“{column}”不能用来算{AGG_WORDS[agg][0]}。{what}；能用的列：{"、".join(options) or "（没有）"}', f'"{column}" cannot be used for the {AGG_WORDS[agg][1]}. {what}; the columns you can use: {", ".join(options) or "(none)"}'),
                                  detail={'aggregation_options': options})
            content['column'] = column
            if agg == 'share':
                from ontology_poc_generator.object_views import meaning_labels
                labels = sorted(set(meaning_labels(conn, tcontent['english_name'], column).values()))
                if given.get('equals') not in labels:
                    raise TypeRefused(tr(f'占比要选“{column}”的一个含义：{"、".join(labels) or "（还没有）"}', f'A share needs one meaning of "{column}": {", ".join(labels) or "(none yet)"}'))
                content['equals'] = given['equals']
    elif column not in (None, '') or given.get('equals') not in (None, ''):
        raise TypeRefused(tr(f'{AGG_WORDS[agg][0]}不选列', f'A {AGG_WORDS[agg][1]} takes no column'))
    if agg in ('sum', 'avg'):
        layer = _layered(tcontent, cols)
        named = element_row(conn, view_id(str(given['view']))) if given.get('view') not in (None, '') else None
        if named is not None and named['content_json'] and _content(named)['type'] == tcontent['english_name'] and _content(named).get('latest') is not None \
                and not reads_hidden(conn, named['element_id'], user, _content(named)):   # on this type's own view that keeps only the latest, which is what the refusal offers; any other view reads as one that is not there (checked below)
            layer = None
        if layer is not None:
            word = tr('快照', 'snapshot') if (cols.get(layer) or {}).get('type') in ORDERED_TEXT else tr('版本', 'version')
            raise TypeRefused(tr(f'“{tcontent["name"]}”每样东西按“{layer}”存了多条记录（{word}，“{layer}”是主键的一部分）：把它们{AGG_WORDS[agg][0]}，同一件事会被每个{word}算一遍。可以先确认一个“只留最新”的视图，在视图上算',
                                 f'"{tcontent["name"]}" keeps several records of each thing by "{layer}" (a {word}: "{layer}" is part of its key), so a {AGG_WORDS[agg][1]} would count the same thing once per {word}. Confirm a "keep only the latest" view and build the measure on it'),
                              detail={'offer': [{'view': 'latest', 'order': layer}]})
    view = given.get('view')
    if view not in (None, ''):
        vrow = element_row(conn, view_id(str(view)))
        if vrow is None or not vrow['content_json'] or _content(vrow)['type'] != tcontent['english_name'] or reads_hidden(conn, vrow['element_id'], user, _content(vrow)):
            raise TypeRefused(tr(f'“{tcontent["name"]}”没有视图“{view}”', f'"{tcontent["name"]}" has no view "{view}"'))
        if _content(vrow).get('latest') is None and agg in ('sum', 'avg') and _layered(tcontent, cols):
            raise TypeRefused(tr('这个视图没有“只留最新”', 'This view does not keep only the latest'))
        content['view'] = view
    time = given.get('time')
    if time is not None:
        if not isinstance(time, dict) or set(time) - {'column', 'grains'}:
            raise TypeRefused(tr('时间要写成 {column, grains}', 'The time must be written {column, grains}'))
        dates = [c for c in _columns(tcontent) if (cols.get(c) or {}).get('type') in TIME_TYPES]
        if time.get('column') not in dates:
            raise TypeRefused(tr(f'时间列要选一个日期、日期时间或年月列：{"、".join(dates) or "（没有）"}', f'The time column must be a date, date and time, or month column: {", ".join(dates) or "(none)"}'))
        grains = time.get('grains') or list(GRAINS)
        if not isinstance(grains, list) or not grains or not all(isinstance(g, str) for g in grains) or not set(grains) <= set(GRAINS):
            raise TypeRefused(tr(f'时间只能按 {" 或 ".join(GRAINS)} 分组', f'Time is grouped only by {" or ".join(GRAINS)}'))
        content['time'] = {'column': time['column'], 'grains': [g for g in GRAINS if g in grains]}
    content['by'] = _dimensions(conn, given.get('by'), tcontent, user)
    if agg == 'ratio':
        content['ratio'] = _ratio(conn, given.get('ratio'), content, user)
    elif given.get('ratio') not in (None, {}):
        raise TypeRefused(tr('只有比值写 ratio', 'Only a ratio takes ratio'))
    content['unit'] = _unit(conn, content, tcontent)
    if also:
        content = other_names.put(content, also)
    return content


def _dimensions(conn, given, tcontent: dict, user: dict | None) -> list[dict]:
    """[{via: [], column} | {via: [relation], column}]: the type's own columns, and columns of the type one many-to-one relation away."""
    if given in (None, []):
        return []
    if not isinstance(given, list) or not all(isinstance(d, dict) and set(d) <= {'via', 'column'} for d in given):
        raise TypeRefused(tr('切分的维度要写成列表：[{column} 或 {via: [关系], column}]', 'Dimensions must be a list: [{column} or {via: [relation], column}]'))
    if len(given) > MAX_BY:
        raise TypeRefused(tr(f'一个度量最多 {MAX_BY} 个维度', f'A measure takes at most {MAX_BY} dimensions'))
    out = []
    for d in given:
        via = d.get('via') or []
        if via == []:
            if d.get('column') not in _columns(tcontent):
                raise TypeRefused(tr(f'“{tcontent["name"]}”没有列“{d.get("column")}”', f'"{tcontent["name"]}" has no column "{d.get("column")}"'))
        else:
            if not isinstance(via, list) or len(via) != 1 or not isinstance(via[0], str):
                raise TypeRefused(tr('维度最多走一条关系', 'A dimension goes at most one relation away'))
            rrow = element_row(conn, relation_id(via[0]))
            rc = _content(rrow) if rrow and rrow['content_json'] else None
            one_side = None
            if rc is not None and rrow['state'] == 'confirmed':
                if rc['from'] == tcontent['english_name'] and rc['cardinality'] in ('many_to_one', 'one_to_one'):
                    one_side = rc['to']
                elif rc['to'] == tcontent['english_name'] and rc['cardinality'] in ('one_to_many', 'one_to_one'):
                    one_side = rc['from']
            orow = element_row(conn, type_id(one_side)) if one_side else None
            if one_side and (orow is None or not _visible(conn, orow, user) or reads_hidden(conn, rrow['element_id'], user, rc)):   # a type or a join column kept from them: the relation is not there
                one_side = None
            if one_side is None:
                raise TypeRefused(tr(f'“{via[0]}”不是从“{tcontent["name"]}”出发、已确认的多对一关系：维度只能走这样一条关系', f'"{via[0]}" is not a confirmed many-to-one relation from "{tcontent["name"]}": a dimension may go only through one such relation'))
            if d.get('column') not in _columns(_content(orow)) or d.get('column') in hidden_columns(conn, orow['element_id'], user):
                raise TypeRefused(tr(f'“{one_side}”没有列“{d.get("column")}”', f'"{one_side}" has no column "{d.get("column")}"'))
        entry = {'via': list(via), 'column': d['column']}
        if entry in out:
            raise TypeRefused(tr(f'维度“{d["column"]}”写了两次', f'The dimension "{d["column"]}" is written twice'))
        out.append(entry)
    return out


def _ratio(conn, given, content: dict, user: dict | None) -> dict:
    """{numerator, denominator}: two measures on the same type and time, each a count or a sum (additive), neither a ratio."""
    if not isinstance(given, dict) or set(given) != {'numerator', 'denominator'}:
        raise TypeRefused(tr('比值要写 {numerator, denominator}，两个度量的英文名', 'A ratio needs {numerator, denominator}, the English names of two measures'))
    out = {}
    for which in ('numerator', 'denominator'):
        row = element_row(conn, measure_id(str(given[which]))) if isinstance(given[which], str) else None
        if row is None or not row['content_json'] or not visible(conn, row, user):
            raise TypeRefused(tr(f'没有度量“{given[which]}”', f'There is no measure "{given[which]}"'))
        part = _content(row)
        if row['element_id'] == measure_id(content['english_name']):   # an edit reads the measure as it was: not as a part of what it becomes
            raise TypeRefused(tr(f'“{part["name"]}”就是这个比值本身：比值不能用自己算', f'"{part["name"]}" is this ratio itself: a ratio cannot be made of itself'))
        if part['agg'] == 'ratio':
            raise TypeRefused(tr(f'“{part["name"]}”本身是比值：比值不能再套比值', f'"{part["name"]}" is itself a ratio: a ratio cannot be made of ratios'))
        if part['agg'] not in ADDITIVE:
            raise TypeRefused(tr(f'“{part["name"]}”是{AGG_WORDS[part["agg"]][0]}，不能相加：比值的两边要是数量或合计', f'"{part["name"]}" is a {AGG_WORDS[part["agg"]][1]}, which does not add up: both sides of a ratio must be a count or a sum'))
        if part['type'] != content['type'] or part.get('time') != content.get('time'):
            raise TypeRefused(tr(f'“{part["name"]}”的对象类型或时间和这个比值不一样：两边要在同一个类型、同一个时间上', f'"{part["name"]}" has another object type or time than this ratio: both sides must be on the same type and time'))
        out[which] = row['element_id']
    return out


def _unit(conn, content: dict, tcontent: dict) -> str | None:
    """The measure's unit symbol: a sum or an average keeps its column's; a count and a share have none; a ratio of equal units has none, a numerator's unit over a
    unitless denominator keeps it, and anything else is refused naming both."""
    if content['agg'] in ('sum', 'avg'):
        prop = _prop(tcontent, content['column'])
        return value_types.unit_of(conn, prop) if prop else None
    if content['agg'] != 'ratio':
        return None
    top, bottom = (_content(element_row(conn, content['ratio'][w])).get('unit') for w in ('numerator', 'denominator'))
    if top == bottom:
        return None
    if bottom is None:
        return top
    raise TypeRefused(tr(f'分子的单位是 {top or "（没有）"}，分母的单位是 {bottom}：单位只比较、不换算，这个比值说不清单位', f'The numerator\'s unit is {top or "(none)"} and the denominator\'s is {bottom}: units are compared, never converted, so this ratio has no unit it can say'))


def _reads(conn, content: dict) -> list[str]:
    """What it reads (element_dep): its type, view, derived property, the relations of its dimensions, its column's value type and the measures of a ratio."""
    out = [type_id(content['type'])]
    if content.get('view'):
        out.append(view_id(content['view']))
    if content.get('derived'):
        out.append(derived_id(content['type'], content['derived']))
    out += [relation_id(d['via'][0]) for d in content.get('by') or [] if d['via']]
    trow = element_row(conn, type_id(content['type']))
    prop = _prop(_content(trow), content.get('column')) if trow and content.get('column') else None
    use = value_types.use_of(prop) if prop else None
    if use:
        out.append(use)
    out += list((content.get('ratio') or {}).values())
    return list(dict.fromkeys(out))


def _clash(conn, content: dict, element_id: str | None) -> None:
    """409 when its English name or its name is, in any case, the English name or the name of another measure (measure(name) reads either): one word names one."""
    mine = {content['english_name'].casefold(), content['name'].casefold()}
    for other in _all(conn):
        if other['element_id'] == element_id:
            continue
        theirs = {other['element_id'][len(PREFIX):].casefold(), *((_content(other)['name'].casefold(),) if other['content_json'] else ())}
        taken = mine & theirs
        if taken:
            said = next(n for n in (content['english_name'], content['name']) if n.casefold() in taken)
            raise TypeRefused(tr(f'已经有叫“{said}”的度量了（英文名或名称）', f'There is already a measure called "{said}" (its English name or its name)'), 409)


def _as_written(content: dict) -> dict:
    """A stored definition as a person writes it, for _check: no worked-out unit or derived property's English name; the measures of a ratio by English name."""
    kept = {k: v for k, v in content.items() if k not in ('unit', 'derived')}
    if kept.get('ratio'):
        kept['ratio'] = {w: e[len(PREFIX):] for w, e in kept['ratio'].items()}
    return kept


def check_again(conn, content: dict, user: dict | None) -> None:
    """Its definition checked again as it stands now (what it reads may have changed since it was written: a part of a ratio that became an average, a column
    whose unit moved): a refusal, or a definition that would now be written differently, is a 409 that says to edit it."""
    try:
        now = _check(conn, {}, user, _as_written(content))
    except TypeRefused as exc:
        raise TypeRefused(tr(f'它的定义现在通不过检查，要先改：{exc}', f'Its definition no longer passes its checks, so edit it first: {exc}'), 409, exc.detail) from None
    if now != content:
        raise TypeRefused(tr('它读到的定义变了，它现在会写成另一个样子：请先改它，再确认', 'What it reads has changed, so it would now be written differently: edit it, then confirm it'), 409)


def edit_kind(old: dict, new: dict) -> str | None:
    """'value' when an edit changes what it computes, 'wording' when only its words, None when nothing."""
    if any(old.get(k) != new.get(k) for k in VALUE_FIELDS):
        return 'value'
    return 'wording' if old != new else None


def says(content: dict, type_name: str | None = None) -> str:
    """What it computes, in words written by code from the definition."""
    of = type_name or content['type']
    what = {'count': tr(f'{of}的数量', f'the number of {of}'), 'sum': tr(f'{of}的“{content.get("column")}”合计', f'the sum of "{content.get("column")}" over {of}'),
            'avg': tr(f'{of}的“{content.get("column")}”平均', f'the average of "{content.get("column")}" over {of}'),
            'share': tr(f'{of}里“{content.get("column")}”是“{content.get("equals")}”的占比', f'the share of {of} whose "{content.get("column")}" is "{content.get("equals")}"'),
            'ratio': tr(f'{(content.get("ratio") or {}).get("numerator", "")[len(PREFIX):]} 除以 {(content.get("ratio") or {}).get("denominator", "")[len(PREFIX):]}',
                        f'{(content.get("ratio") or {}).get("numerator", "")[len(PREFIX):]} divided by {(content.get("ratio") or {}).get("denominator", "")[len(PREFIX):]}')}[content['agg']]
    return what + (tr(f'（视图“{content["view"]}”的行）', f' (rows of the view "{content["view"]}")') if content.get('view') else '')


# --- who may see it, and who may judge it --------------------------------------------------------------------------------------------------------------

def _calculation_visible(conn, row: dict, type_english: str, user: dict | None) -> bool:
    """Check the calculation itself. Optional grouping dimensions are filtered separately by shown_by."""
    if not row or not row['content_json']:
        return False
    content = _content(row)
    if content['type'] != type_english or reads_hidden(conn, row['element_id'], user, content):
        return False
    if content.get('derived'):
        prop = element_row(conn, derived_id(type_english, content['derived']))
        return bool(prop and prop['content_json'] and derived_visible(conn, prop, user))
    return True


def visible(conn, row: dict, user: dict | None) -> bool:
    """A builder sees every measure, a viewer a confirmed one; either only when they may open its type and no column it reads is kept from them (the parts of a
    ratio included)."""
    if not row or not row['content_json']:
        return False
    if user is not None and user.get('role') == 'viewer' and row['state'] != 'confirmed':
        return False
    content = _content(row)
    trow = element_row(conn, type_id(content['type']))
    if trow is None or not _visible(conn, trow, user) or not _calculation_visible(conn, row, content['type'], user):
        return False
    return all(_calculation_visible(conn, element_row(conn, e), content['type'], user) for e in (content.get('ratio') or {}).values())


def shown_by(conn, content: dict, user: dict | None) -> list[dict]:
    """Its dimensions as this person may slice by them: one on a column kept from them, or on a type they may not open, is absent."""
    out = []
    for d in content.get('by') or []:
        if d['via']:
            rrow = element_row(conn, relation_id(d['via'][0]))
            rc = _content(rrow) if rrow and rrow['content_json'] else None
            other = (rc['to'] if rc['from'] == content['type'] else rc['from']) if rc else None
            orow = element_row(conn, type_id(other)) if other else None
            if orow is None or not _visible(conn, orow, user) or d['column'] in hidden_columns(conn, orow['element_id'], user) or reads_hidden(conn, rrow['element_id'], user, rc):
                continue
        elif d['column'] in hidden_columns(conn, type_id(content['type']), user):
            continue
        out.append(d)
    return out


def may_judge(conn, row: dict, user: dict | None) -> bool:
    """A builder who may open every type it reads and whom no row rule or hidden column limits on any of them (the evidence is its value over all the data)."""
    from ontology_poc_generator.type_access import can_access
    return _builder(user) and all(can_access(conn, t, user) for t in _types_read(row, conn)) and not limited_on(conn, row, user)


def waiting_on(conn, content: dict) -> list[str]:
    """The definitions it reads that are not confirmed now, by id."""
    return [e for e in _reads(conn, content) if (r := element_row(conn, e)) is None or r['state'] != 'confirmed']


# --- what a person reads ---------------------------------------------------------------------------------------------------------------------------------

def last_confirmation(conn, element_id: str) -> tuple | None:
    """(confirmed_by, confirmed_at, dataset_versions_json, snapshot_json) of its latest confirmation since it was last put forward anew: a measure deleted and
    put forward again under the same English name starts unconfirmed (its delete's log line says up to which confirmation the earlier one had)."""
    ended = 0
    for (before,) in conn.execute("SELECT before_json FROM log WHERE element_id = ? AND change = 'deleted'", (element_id,)).fetchall():
        try:
            ended = max(ended, int((json.loads(before or '{}') or {}).get('confirmations_to') or 0))
        except (TypeError, ValueError):
            continue
    return conn.execute('SELECT confirmed_by, confirmed_at, dataset_versions_json, snapshot_json FROM confirmation WHERE element_id = ? AND id > ? ORDER BY id DESC LIMIT 1',
                        (element_id, ended)).fetchone()


def _confirmed_line(conn, row: dict, user: dict | None) -> dict | None:
    """Who confirmed it last, when, on which data versions; the whole-data value then only to a reader no rule limits on any type it reads."""
    if row['state'] != 'confirmed':   # the previous calculation may have had different readers
        return None
    found = last_confirmation(conn, row['element_id'])
    if found is None:
        return None
    out = {'by': found[0], 'confirmed_at': found[1], 'datasets': json.loads(found[2] or '{}')}
    if found[3] and not limited_on(conn, row, user):
        out['value'] = json.loads(found[3]).get('value')
    return out


def view(conn, user: dict | None, row: dict) -> dict:
    """One measure as this person reads it."""
    content, element_id = _content(row), row['element_id']
    trow = element_row(conn, type_id(content['type']))
    tname = _content(trow)['name'] if trow and trow['content_json'] else content['type']
    body = {'id': element_id, 'english_name': content['english_name'], 'name': content['name'], 'description': content['description'],
            **({'other_names': other_names.of(content)} if other_names.of(content) else {}), 'type': content['type'], 'agg': content['agg'],
            **{k: content[k] for k in ('column', 'equals', 'view', 'time', 'ratio') if content.get(k)},
            'by': shown_by(conn, content, user), 'unit': value_types.unit_view(content.get('unit')), 'additive': content['agg'] in ADDITIVE,
            'says': says(content, tname), 'state': row['state'], 'version': row['version'], 'proposed_by': row['proposed_by']}
    if row['state'] == 'needs_look':
        from ontology_poc_generator.object_types import reason_for
        reason, hidden = reason_for(conn, row, user)
        body['reason'] = reason or hidden
    confirmed = _confirmed_line(conn, row, user)
    if confirmed is not None:
        body['confirmed'] = confirmed
    if row['state'] != 'confirmed' and _builder(user):
        waits = waiting_on(conn, content)
        full = may_judge(conn, row, user)
        body.update(can_confirm=bool(full and (user is None or may_confirm(conn, row, user.get('id'))) and not waits), waiting_for=waits)
        if full:
            body['held'] = held_note(conn, row)
    return body


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/measures: the measures this person may see, in id order."""
    with _Reading(conn):
        return {'measures': [view(conn, user, r) for r in _all(conn) if visible(conn, r, user)]}


def read(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/measures/<id>."""
    with _Reading(conn):
        return view(conn, user, _row(conn, user, given))


def entry_of(conn, row: dict, user: dict | None, sc: dict, parts: dict | None = None) -> dict | None:
    """The catalog entry of a measure this person may use in a question or a query (workspace_questions.scope), or None: its type, view, derived property, the
    relations of its dimensions and (`parts`, {element id: entry}) the parts of a ratio all in their scope, and no column it reads kept from them. Its dimensions
    are those they may slice by."""
    content = _content(row)
    t = sc['types'].get(content['type'])
    if t is None or not visible(conn, row, user):
        return None
    props = {p['column'] for p in t['content']['properties']} | set(t['content']['key'])
    if content.get('derived'):
        if not any(d['content']['english_name'] == content['derived'] and d['content']['type'] == content['type'] for d in sc['derived'].values()):
            return None
    elif content.get('column') and content['column'] not in props:
        return None
    if content.get('view') and content['view'] not in sc['views']:
        return None
    if content.get('time') and content['time']['column'] not in props:
        return None
    if content['agg'] == 'ratio' and not all(e in (parts if parts is not None else {}) for e in content['ratio'].values()):
        return None
    dims = [d for d in shown_by(conn, content, user) if (not d['via'] and d['column'] in props) or (d['via'] and d['via'][0] in sc['relations'])]
    found = last_confirmation(conn, row['element_id'])
    return {'id': row['element_id'], 'name': content['name'], 'english_name': content['english_name'], 'version': row['version'], 'type': content['type'],
            'agg': content['agg'], **{k: content[k] for k in ('column', 'equals', 'view', 'time', 'ratio') if content.get(k)}, 'by': dims,
            'unit': content.get('unit'), 'confirmed_by': found[0] if found and row['state'] == 'confirmed' else None}


def in_scope(conn, user: dict | None, sc: dict) -> dict:
    """{name: catalog entry} of the confirmed measures this person may use (entry_of), the parts of a ratio first."""
    out, by_id = {}, {}
    rows = [r for r in _all(conn) if r['content_json'] and r['state'] == 'confirmed']
    for row in sorted(rows, key=lambda r: _content(r)['agg'] == 'ratio'):
        entry = entry_of(conn, row, user, sc, by_id)
        if entry is not None:
            out[entry['name']] = by_id[row['element_id']] = entry
    return out


def waiting_for_viewer(conn, user: dict | None) -> list[dict]:
    """For a viewer: the measures they would read were they confirmed, that were confirmed once and now wait for a confirmer (rows)."""
    if user is None or user.get('role') != 'viewer':
        return []
    out = []
    for row in _all(conn):
        if row['content_json'] and row['state'] in ('proposed', 'checked', 'needs_look') and \
                last_confirmation(conn, row['element_id']) is not None and visible(conn, {**row, 'state': 'confirmed'}, user):
            out.append(row)
    return out


# --- writing -----------------------------------------------------------------------------------------------------------------------------------------------

def propose(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/measures: put forward by `who`, waiting for another builder to confirm it."""
    if not _builder(user):
        raise TypeRefused(tr('写度量要搭建者', 'Writing a measure needs a builder'), 403)
    with _Writing(conn):
        content = _check(conn, payload, user)
        element_id = measure_id(content['english_name'])
        _clash(conn, content, None)
        if conn.execute('SELECT COUNT(*) FROM element_state WHERE substr(element_id, 1, ?) = ?', (len(PREFIX), PREFIX)).fetchone()[0] >= MAX_MEASURES:
            raise TypeRefused(tr(f'一个工作区最多 {MAX_MEASURES} 个度量', f'A workspace holds at most {MAX_MEASURES} measures'), 409)
        write_elements(conn, [(element_id, 'checked', None, who, content, None, who)], {element_id: _reads(conn, content)})
        return view(conn, user, element_row(conn, element_id))


def update(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/measures/update {id, version, ...}: any change puts it forward again as `who`'s; a change of what it computes also sends back the ratios
    over it, in the same write. The same content changes nothing."""
    if not _builder(user):
        raise TypeRefused(tr('改度量要搭建者', 'Editing a measure needs a builder'), 403)
    with _Writing(conn):
        row = _row(conn, user, payload.get('id'))
        _version(row, payload)
        old = _content(row)
        new = _check(conn, payload, user, _as_written(old))
        _clash(conn, new, row['element_id'])
        kind = edit_kind(old, new)
        if kind is None:
            return {**view(conn, user, row), 'edit': None}
        element_id = row['element_id']
        reason = tr(f'度量“{old["name"]}”改了，要重新确认', f'The measure "{old["name"]}" changed and needs confirming again')
        write_elements(conn, [(element_id, 'checked', None, who, new, None, who)], {element_id: _reads(conn, new)}, {element_id: row['version']},
                       (lambda c: _flag_readers(c, element_id, reason, [])) if kind == 'value' else None)
        return {**view(conn, user, element_row(conn, element_id)), 'edit': kind}


def confirm(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/measures/confirm {id, version}: its whole-data value is worked out through the engine (read first, in one read transaction), then it is
    confirmed by `who` with that value and the dataset versions read, unless they may not judge it (403), wrote or changed it since it was last confirmed (403), it
    or the data moved since (409), or something it reads is not confirmed (409)."""
    if not _builder(user):
        raise TypeRefused(tr('确认度量要搭建者', 'Confirming a measure needs a builder'), 403)
    from ontology_poc_generator import workspace_questions as wq   # it reads this module
    with _Reading(conn):
        row = _row(conn, user, payload.get('id'))
        refuse_if_limited(conn, row, user)
        if not may_judge(conn, row, user):
            raise TypeRefused(tr('要由能打开它读到的每一个类型的人来确认', 'Needs someone who can open every type it reads'), 403)
        _version(row, payload)
        if row['state'] == 'confirmed':
            raise TypeRefused(tr('已经确认过了', 'Already confirmed'), 409)
        content = _content(row)
        waits = waiting_on(conn, content)
        if waits:
            raise TypeRefused(tr(f'它用到的{"、".join(waits)}还没有确认，要先确认它们', f'It uses {", ".join(waits)}, which are not confirmed yet. Confirm them first'), 409)
        if not (user is None or may_confirm(conn, row, user.get('id'))):
            raise TypeRefused(held_note(conn, row) or tr('这一条是你自己提的，要另一位来确认', 'You put this forward yourself, so someone else must confirm it'), 403)
        check_again(conn, content, user)
        value, datasets = wq.measure_value(conn, user, row)
    with _Writing(conn):
        again = _row(conn, user, payload.get('id'))
        _version(again, payload)
        if any((d := current_dataset(conn, name)) is None or d['version'] != version for name, version in datasets.items()):
            raise TypeRefused(tr('数据在你确认的时候变了，请刷新后重新看一遍', 'The data changed while you were confirming. Refresh and look again'), 409)
        try:
            write_confirmation(conn, row['element_id'], content, None, who, None, datasets, version=row['version'], reads=_reads(conn, content), snapshot={'value': value})
        except SelfConfirmation as exc:
            raise TypeRefused(str(exc), 403) from None
        return view(conn, user, element_row(conn, row['element_id']))


def delete(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/measures/delete {id, version}: refused (409) while a ratio uses it, naming those this person may see."""
    if not _builder(user):
        raise TypeRefused(tr('删度量要搭建者', 'Deleting a measure needs a builder'), 403)
    with _Writing(conn):
        row = _row(conn, user, payload.get('id'))
        _version(row, payload)
        element_id = row['element_id']
        readers = [element_row(conn, r) for (r,) in conn.execute('SELECT element_id FROM element_dep WHERE depends_on = ? ORDER BY element_id', (element_id,))]
        if readers:
            named = [_content(r)['name'] for r in readers if r and visible(conn, r, user)]   # those they may not see are neither named nor counted
            raise TypeRefused(tr(f'还有度量在用它，不能删{"：" + "、".join(named) if named else ""}', f'Measures still use it, so it cannot be deleted{": " + ", ".join(named) if named else ""}'), 409)
        conn.execute('DELETE FROM element_dep WHERE element_id = ?', (element_id,))
        conn.execute('DELETE FROM element_state WHERE element_id = ?', (element_id,))
        last = conn.execute('SELECT MAX(id) FROM confirmation WHERE element_id = ?', (element_id,)).fetchone()[0]
        log_line(conn, who or tr('未署名', 'unsigned'), element_id, 'deleted', before={'state': row['state'], 'name': _content(row)['name'], **({'confirmations_to': last} if last else {})})
        return {'id': element_id, 'deleted': True}
