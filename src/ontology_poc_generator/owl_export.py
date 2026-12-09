"""The team workspace's confirmed definitions as two Turtle files, schema only, for another tool to read:

- ontology.ttl: OWL. A class per object type with its key (owl:hasKey), a datatype property per property with its range, an object property per relation with
  its cardinality as functional or inverse-functional (many to many: neither; it and a join on several column pairs say what they join on in an rdfs:comment,
  as no axiom can), code meanings as a SKOS concept scheme per code column, and views and derived properties as annotated
  resources whose definition is text, not an axiom. Each definition carries who confirmed it, when and on which data versions, as annotations.
- shapes.ttl: SHACL for what code already checks: a key filled with one value (and, for a key of one column, not repeated), the codes of a code column that have
  a meaning, a relation's cardinality (many to many: the type check only, no count on either side), and the type's confirmed value rules (value_rules) that SHACL Core says exactly: "not empty", number bounds, the order of
  two dates (with each of the two checked to be a date). A rule marked report only is a warning. A conditional rule, the order of two months and a code rule whose code list is not in
  the file are left out and counted on the type's shape.

Read from workspace_questions.scope as the person asking: the same confirmed set, and the same words, as describe_definitions and the standing sheet
(agent_access). Nothing that waits, nothing that person may not see, no column kept from them: what is left out leaves no trace, so their file is the file of a
workspace without it. The meanings of a column marked "don't send values" are left out, as the sheet leaves them blank. No row of data, no count of the data.

Written by hand, like the earlier screen's exporter (ttl_export, which this does not use): no RDF library at run time. Every name minted here is the base, a fixed
word, an English name the product already checks, or a hash; what people typed (names, columns, descriptions) and codes are only ever escaped literals.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import os
import re
import zipfile

from decimal import Decimal

from ontology_poc_generator.agent_access import STANDING_PATH, _last_confirmation, _says, readable_rules
from ontology_poc_generator import other_names, value_types
from ontology_poc_generator.object_relations import as_list, columns_text
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import TypeRefused, _content, type_id
from ontology_poc_generator.type_access import hidden_values
from ontology_poc_generator.value_rules import NUMBER_TYPES, says as rule_says
from ontology_poc_generator.workspace_questions import scope

SCHEMA_PATH = '/api/workspace/agent/schema'
BASE_ENV = 'ONTOPOC_IRI_BASE'
DEFAULT_BASE = 'urn:ontopoc:'
VOCAB = 'urn:ontopoc:vocab:'
# https://host[:port]/path/ ending in "/", or urn:<name>: with optional parts ending in ":" or "/": characters an IRI takes as they are
_BASE = re.compile(r'https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?/([A-Za-z0-9._~-]+/)*|urn:[A-Za-z0-9][A-Za-z0-9-]{1,31}:([A-Za-z0-9._~-]+[:/])*')
_DATETIME = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?')

PREFIXES = ('@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .\n@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n'
            '@prefix owl: <http://www.w3.org/2002/07/owl#> .\n@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n'
            '@prefix skos: <http://www.w3.org/2004/02/skos/core#> .\n@prefix sh: <http://www.w3.org/ns/shacl#> .\n'
            f'@prefix op: <{VOCAB}> .\n')

# Only datatypes in OWL 2's datatype map: xsd:date and xsd:gYearMonth are not in it, so a date is written as xsd:dateTime and a month as text, each with a note.
RANGES = {'integer': 'xsd:integer', 'decimal': 'xsd:decimal', 'text': 'xsd:string', 'boolean': 'xsd:boolean', 'datetime': 'xsd:dateTime', 'date': 'xsd:dateTime', 'month': 'xsd:string'}
TYPE_NOTES = {
    'date': ('A column of days. OWL 2 has no date-only datatype, so the range is xsd:dateTime: write a day as that day at 00:00:00, for example 2024-01-05T00:00:00.',
             '一列日期。OWL 2 没有只到日的数据类型，所以值域写成 xsd:dateTime：一天写成当天 00:00:00，例如 2024-01-05T00:00:00。'),
    'month': ('A column of months, written YYYY-MM (for example 2024-01). OWL 2 has no month datatype, so the range is xsd:string.',
              '一列月份，写成 YYYY-MM（例如 2024-01）。OWL 2 没有月份的数据类型，所以值域写成 xsd:string。'),
    'datetime': ('In the data a time may be written with a space and without seconds; as xsd:dateTime it is YYYY-MM-DDThh:mm:ss.',
                 '数据里的时间可能用空格分开、不带秒；写成 xsd:dateTime 是 YYYY-MM-DDThh:mm:ss。'),
    'boolean': ('In the data a yes/no column may be written as a pair such as 是/否 or Y/N; as xsd:boolean it is true or false.',
                '数据里的是否列可能写成 是/否、Y/N 这样的一对；写成 xsd:boolean 是 true 或 false。'),
}
NOT_AN_AXIOM = ('What this definition says is in op:definitionText. That text is not an OWL axiom: OntoPoc works it out on the rows, and nothing in this file lets a reasoner work it out.',
                '这条定义说的是 op:definitionText 里的话。这段话不是 OWL 公理：OntoPoc 在数据行上算它，这个文件里没有任何东西能让推理机算出它。')
KEPT_MEANINGS = ('This column is marked "don\'t send values", so its meanings are not written here, as in the standing sheet.',
                 '这一列被设成“取值不对模型开放”，所以含义不写在这里，和定义状态表一样。')
KEPT_FROM_MODELS = ('A column it reads is marked "don\'t send values", so its meanings are not written here, as in the standing sheet.',
                    '它读的一列被设成“取值不对模型开放”，所以含义不写在这里，和定义状态表一样。')
SEVERAL_COLUMNS_NOTE = ('核心 SHACL 写不出“几列合起来不重复”：由几列组成的主键，这里只检查每一列都填了、只有一个值，不检查组合有没有重复。',
                        'Core SHACL cannot say "no two objects share these values together": for a key of several columns, these shapes check only that each column is filled with one value, not that the combination is unique.')
# How data must be written for the rule shapes to judge a cell as value_rules does, and what a warning is. In the file's header and in docs/STANDARDS*.md, word for word.
RULES_NOTE = ('Value rules are written for data in which each cell is one value as it is written, without the blanks around it, typed as the ontology file says, '
              'and an empty cell (nothing, or only blanks) is no value. A cell of a code column is the exception: it is written exactly as stored, blanks included, '
              'because OntoPoc compares a code as stored. A rule marked report only has sh:severity sh:Warning; a broken one still makes sh:conforms false, '
              'so read sh:resultSeverity to see which results must hold.',
              '值规则的写法假定：数据里每个格子是一个值，照原样写、去掉两头的空白，数据类型按本体文件；空着的格子（没有值，或只有空白）不写值。'
              '代码列的格子是例外：按存的原样写，两头的空白也留着，因为 OntoPoc 比代码时按存的原样比。'
              '标为“只报告”的规则写成 sh:severity sh:Warning；它不满足时 sh:conforms 仍是 false，要看 sh:resultSeverity 才知道哪些结果是必须满足的。')
# A filled number cell must be a plain number (value_rules._PLAIN): said on the value as written, since xsd:decimal also takes +5, .5 and 12.
PLAIN_NUMBER = r'^-?[0-9]+(\.[0-9]+)?$'
# A date or a date and time as the ontology file says to write it: no zone, no fraction of a second, no 24:00 (value_rules._day reads none of them as a date)
DATE_TIME = r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]$'
BOUNDS = {'gt': 'sh:minExclusive', 'ge': 'sh:minInclusive', 'lt': 'sh:maxExclusive', 'le': 'sh:maxInclusive'}
# Why a rule is not written as a shape, in the order the reasons are listed
LEFT_OUT = {
    'when': ('{n} conditional ("when … is …, … must be …"): SHACL Core 2017 has no direct form for a condition',
             '条件规则（“当……是……时，……要是……”）{n} 条：SHACL Core 2017 没有直接写条件的办法'),
    'months': ('{n} on the order of two month columns: a month is text in these files, and SHACL would compare text, not months',
               '两个月份列比先后的规则 {n} 条：月份在这些文件里是文字，SHACL 比的会是文字，不是月份'),
    'codes': ('{n} on the codes of a column whose code list is not in this file',
              '要求是写了含义的代码之一、但代码表不在这个文件里的规则 {n} 条'),
}
# What a real OWL tool said, and how far that goes: a run by hand on one sample, not something the tests repeat. Change it only with a new run.
OWL_TOOL_RUN = ('Outside the test suite, ROBOT 1.9.10 (on the OWL API) was run once, by hand, on a sample of this file made from OntoPoc\'s test data by this version, '
                'not by the test suite: the HermiT reasoner read it without error, and ROBOT\'s profile check put that sample in OWL 2 DL and OWL 2 RL, not in OWL 2 EL or QL. '
                'This file itself has not been checked, and no profile is claimed for it.',
                '测试之外，ROBOT 1.9.10（基于 OWL API）在这一版用 OntoPoc 测试数据生成的样例文件上手工跑过一次，不是测试自动跑的：HermiT 推理机读它没有报错，'
                'ROBOT 的语言子集检查说那个样例属于 OWL 2 DL 和 OWL 2 RL，不属于 OWL 2 EL 和 QL。这个文件本身没有检查过，不声称它属于哪个子集。')
VOCAB_TERMS = {
    'definitionId': ('The id of the definition in OntoPoc, as in the standing sheet.', '定义在 OntoPoc 里的编号，和定义状态表一样。'),
    'confirmedBy': ('Who confirmed it last.', '最后是谁确认的。'),
    'confirmedAt': ('When it was confirmed last.', '最后一次确认的时间。'),
    'confirmedOnData': ('A dataset and its version that the last confirmation was made on.', '最后一次确认是在哪个数据集的哪一版上。'),
    'dataset': ('The dataset whose rows are the objects of this type.', '这个类型的对象来自哪个数据集的行。'),
    'column': ('The column of the dataset that this property is.', '这个属性是数据集里的哪一列。'),
    'codeList': ('The concept scheme of the meanings of this code column.', '这个代码列的含义所在的概念体系。'),
    'cardinality': ('The cardinality the relation was confirmed with: many_to_one, one_to_many or one_to_one.', '关系确认时的基数：many_to_one、one_to_many 或 one_to_one。'),
    'definitionText': ('What the definition says, in the words of the standing sheet.', '定义说的话，和定义状态表的写法一样。'),
    'note': ('A note for a person reading the file.', '给读这个文件的人的说明。'),
    'madeAt': ('When this file was made.', '这个文件是什么时候生成的。'),
    'standing': ('Where the live standing of each definition is read.', '每条定义现在的状态在哪里读。'),
}


# The SKOS terms the file uses, declared with the kinds the SKOS Reference gives them (S1, S2, S3, S10, S15), so that an OWL tool does not have to guess.
SKOS_KINDS = (('skos:Concept', 'owl:Class'), ('skos:ConceptScheme', 'owl:Class'), ('skos:inScheme', 'owl:ObjectProperty'), ('skos:hasTopConcept', 'owl:ObjectProperty'),
              ('skos:prefLabel', 'owl:AnnotationProperty'), ('skos:notation', 'owl:DatatypeProperty'))
ALT_LABEL = ('skos:altLabel', 'owl:AnnotationProperty')   # S10 too; declared only in a file that has an other name, so a file without any is as it was
# Value types and shared properties (shared_definitions): written, with their prefixes and terms, only in a file where a column uses one, so a file without is as it was
QUDT_PREFIXES = '@prefix qudt: <http://qudt.org/schema/qudt/> .\n@prefix unit: <http://qudt.org/vocab/unit/> .\n'
VALUE_TYPE_TERM = ('valueType', ('The value type this property uses (a datatype the property\'s values belong to).', '这个属性用的值类型（它的值属于的数据类型）。'))
HAS_UNIT_NOTE = ('Declared here as an annotation, as the SKOS terms are: QUDT itself types qudt:hasUnit as an object property. A unit is compared, never converted.',
                 '这里把它声明成注释属性，和 SKOS 的词一样；QUDT 自己把 qudt:hasUnit 定为对象属性。单位只比较，不换算。')
FACETS = {'gt': 'xsd:minExclusive', 'ge': 'xsd:minInclusive', 'lt': 'xsd:maxExclusive', 'le': 'xsd:maxInclusive'}


def _alt(names: list[str]) -> list[tuple[str, str]]:
    """A definition's other names, as SKOS alternative labels."""
    return [('skos:altLabel', literal(n)) for n in names]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def base() -> str:
    """The base every name in the files starts with: ONTOPOC_IRI_BASE when it is set, else urn:ontopoc:. A value that is not a plain base is refused (409),
    rather than replaced by the default quietly, because every name would change."""
    value = os.environ.get(BASE_ENV, '').strip() or DEFAULT_BASE
    if not _BASE.fullmatch(value):
        raise TypeRefused(tr(f'{BASE_ENV} 要写成 https://主机名/路径/（以 / 结尾）或 urn:名字:，只用字母、数字和 . _ ~ -，现在的值用不了',
                             f'{BASE_ENV} must be written as https://host/path/ (ending in /) or urn:name:, with only letters, digits and . _ ~ -; the value set now cannot be used'), 409)
    return value


def literal(text: str, lang: str | None = None) -> str:
    """A Turtle string literal of any text: quotes, backslashes, line breaks and other control characters escaped; a lone surrogate (not text) becomes U+FFFD."""
    out = []
    for ch in text:
        code = ord(ch)
        if ch in '\\"':
            out.append('\\' + ch)
        elif ch in '\n\r\t':
            out.append({'\n': '\\n', '\r': '\\r', '\t': '\\t'}[ch])
        elif code < 0x20 or code == 0x7f:
            out.append(f'\\u{code:04X}')
        elif 0xD800 <= code <= 0xDFFF:
            out.append('�')
        else:
            out.append(ch)
    return '"' + ''.join(out) + '"' + (f'@{lang}' if lang else '')


def _both(pair: tuple[str, str]) -> str:
    return f'{literal(pair[0], "en")} , {literal(pair[1], "zh")}'


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]


class _Names:
    """The names minted under one base: from English names the product checks, and hashes of what people typed."""

    def __init__(self, root: str):
        self.root = root

    def __call__(self, *parts: str) -> str:
        return '<' + self.root + '/'.join(parts) + '>'

    def type(self, name):
        return self('type', name)

    def column(self, type_name, column):
        return self('type', type_name, 'column', _hash(column))

    def codes(self, type_name, column):
        return self('type', type_name, 'column', _hash(column), 'codes')

    def relation(self, name):
        return self('relation', name)

    def view(self, name):
        return self('view', _hash(name))

    def derived(self, type_name, name):
        return self('type', type_name, 'derived', name)


def _statement(subject: str, kinds: list[str], facts: list[tuple[str, str]]) -> str:
    lines = [f'{subject} a {" , ".join(kinds)}'] + [f'    {p} {o}' for p, o in facts]
    return ' ;\n'.join(lines) + ' .\n'


def _stamp(conn, element_id: str) -> list[tuple[str, str]]:
    """Who confirmed it last, when and on which data versions, as the standing sheet says it."""
    last = _last_confirmation(conn, element_id)
    out = [('op:definitionId', literal(element_id))]
    if last['confirmed_by']:
        out.append(('op:confirmedBy', literal(last['confirmed_by'])))
    if last['confirmed_at']:
        at = last['confirmed_at']
        out.append(('op:confirmedAt', f'{literal(at)}^^xsd:dateTime' if _DATETIME.fullmatch(at) else literal(at)))
    out += [('op:confirmedOnData', literal(f'{n} v{v}')) for n, v in (last['data_versions'] or {}).items()]
    return out


def _said(text: str | None) -> list[tuple[str, str]]:
    # no language tag: the sentence is in the asker's language, the names inside it in whatever language they were written
    return [('op:definitionText', literal(text))] if text else []


def _code(value: str, kind: str) -> str:
    return f'{literal(value)}^^xsd:integer' if kind == 'integer' else literal(value)


def left_out_note(counts: dict[str, int]) -> tuple[str, str]:
    """What a type's shape says about its confirmed value rules that are not written as shapes: how many of each kind, and why."""
    kinds = [k for k in LEFT_OUT if counts.get(k)]
    return ('Confirmed value rules of this type that are not written as shapes: ' + '; '.join(LEFT_OUT[k][0].format(n=counts[k]) for k in kinds) + '.',
            '这个类型已确认、但没有写成 SHACL 的值规则：' + '；'.join(LEFT_OUT[k][1].format(n=counts[k]) for k in kinds) + '。')


def _bound(number, kind: str) -> str:
    """A rule's bound as a literal: a whole number on an integer column as xsd:integer, anything else as xsd:decimal written out in full (0.0000001, never 1e-07)."""
    if isinstance(number, int) and kind == 'integer':
        return f'{literal(str(number))}^^xsd:integer'
    return f'{literal(format(Decimal(str(number)), "f"))}^^xsd:decimal'


def _rule_shape(rule: dict, kinds: dict[str, str], listed: set[str], column) -> tuple[list[str], str | None]:
    """([the column each of its shapes is on and its constraints], None) for a rule SHACL Core says exactly; ([], a key of LEFT_OUT) for one it does not;
    ([], None) for a code rule whose code list is already written as sh:in. `column(c)`: the name of a column's property."""
    c, check = rule['column'], rule['check']
    plain = f'sh:pattern {literal(PLAIN_NUMBER)}'
    if check == 'not_empty':
        return [f'sh:path {column(c)} ; sh:minCount 1'], None
    if check in BOUNDS and kinds[c] in NUMBER_TYPES:
        return [f'sh:path {column(c)} ; {BOUNDS[check]} {_bound(rule["value"], kinds[c])} ; {plain}'], None
    if check == 'between' and kinds[c] in NUMBER_TYPES:
        return [f'sh:path {column(c)} ; sh:minInclusive {_bound(rule["low"], kinds[c])} ; sh:maxInclusive {_bound(rule["high"], kinds[c])} ; {plain}'], None
    if check == 'in_codes':
        return [], (None if c in listed else 'codes')
    if check == 'not_before':   # the other column is never after this one; a row with either cell empty has no pair of values to compare
        if 'month' in (kinds[c], kinds[rule['other']]):
            return [], 'months'
        # each of the two is a date and time written the one way the ontology file gives: without this a reader compares 20260105T00:00:00 as if it were a date
        written = f'sh:datatype {RANGES["datetime"]} ; sh:pattern {literal(DATE_TIME)}'
        return [f'sh:path {column(rule["other"])} ; sh:lessThanOrEquals {column(c)} ; {written}', f'sh:path {column(c)} ; {written}'], None
    return [], 'when'


def _facets(rules: list[dict], base: str) -> list[str]:
    """A value type's number bounds as OWL 2 datatype facets (rdfs:Datatype with owl:withRestrictions); a rule that is no bound (not empty) is not a facet."""
    if base not in NUMBER_TYPES:
        return []
    out = []
    for r in rules:
        if r['check'] in FACETS:
            out.append(f'[ {FACETS[r["check"]]} {_bound(r["value"], base)} ]')
        elif r['check'] == 'between':
            out += [f'[ xsd:minInclusive {_bound(r["low"], base)} ]', f'[ xsd:maxInclusive {_bound(r["high"], base)} ]']
    return out


def _settled_uses(conn, content: dict) -> dict:
    """The type's content with only the uses whose shared definitions are all confirmed now: the file says what is confirmed, nothing that waits."""
    if not value_types.uses_of(content):
        return content
    keep = lambda p: not value_types.use_of(p) or not value_types.waiting_uses(conn, {'properties': [p]})
    return {**content, 'properties': [p if keep(p) else {k: v for k, v in p.items() if k not in value_types.USE_KEYS} for p in content['properties']]}


def _shared_statements(conn, uses: list[str], n) -> list[str]:
    """The value types and shared properties the written columns use (each once, value types first): a value type as an rdfs:Datatype, its bounds as facets and
    its unit as qudt:hasUnit; a shared property as a datatype property whose range is its value type, with no domain (several would mean their intersection)."""
    out = []
    held = {}
    for use in uses:
        for element_id, row in value_types.chain(conn, use):
            held[element_id] = row
    for element_id in sorted(held, key=lambda e: (not e.startswith(value_types.VALUE_TYPE_PREFIX), e)):
        c = held[element_id]['content']
        name = element_id.partition(':')[2]
        facts = [('rdfs:label', literal(c['name']))] + _alt(other_names.of(c)) + ([('rdfs:comment', literal(c['description']))] if c.get('description') else [])
        facts += _stamp(conn, element_id)
        if element_id.startswith(value_types.VALUE_TYPE_PREFIX):
            facets = _facets(c.get('rules') or [], c['base'])
            facts.append(('owl:equivalentClass', f'[ a rdfs:Datatype ; owl:onDatatype {RANGES[c["base"]]} ; owl:withRestrictions ( {" ".join(facets)} ) ]' if facets else RANGES[c['base']]))
            if c.get('unit'):
                facts.append(('qudt:hasUnit', f'unit:{value_types.unit_row(c["unit"])["qudt"]}'))
            out.append(_statement(n('valuetype', name), ['rdfs:Datatype'], facts))
        else:
            facts.append(('rdfs:range', n('valuetype', c['value_type'])))
            out.append(_statement(n('property', name), ['owl:DatatypeProperty'], facts))
    return out


def joined_note(c: dict, names: dict) -> tuple[str, str] | None:
    """What a relation joins on, in words, for one that OWL and SHACL Core cannot say with an axiom: many to many (through a link dataset or on a shared key) and a
    join on several column pairs. None for a single-key relation, whose column pair stays in op:definitionText only, as it always was."""
    ends = {e: f'{names[e]} ({columns_text(c[f"{e}_column"])})' for e in ('from', 'to')}
    no_axiom = ('OWL and SHACL Core have no axiom for the columns a relation joins on, so they are said here as text.',
                'OWL 和核心 SHACL 没有公理能说一个关系按哪些列连接，所以写成这里的文字。')
    link = c.get('link')
    if c['cardinality'] == 'many_to_many' and link:
        return (f'Many to many through the link dataset {link["dataset"]}: each of its rows relates the {ends["from"]} its {columns_text(link["from_column"])} names to the '
                f'{ends["to"]} its {columns_text(link["to_column"])} names. No count limit on either side. {no_axiom[0]}',
                f'多对多，经过链接表 {link["dataset"]}：它的每一行把 {columns_text(link["from_column"])} 指的{ends["from"]}和 {columns_text(link["to_column"])} 指的{ends["to"]}连起来。'
                f'两边都不限个数。{no_axiom[1]}')
    if c['cardinality'] == 'many_to_many':
        return (f'Many to many on a shared key: each {ends["from"]} is related to every {ends["to"]} with equal values in these columns, pair by pair. No count limit on '
                f'either side. {no_axiom[0]}',
                f'多对多，按共有的键：每个{ends["from"]}和这些列逐一相等的每个{ends["to"]}相连。两边都不限个数。{no_axiom[1]}')
    if len(as_list(c['from_column'])) > 1:
        return (f'Joined on several columns, pair by pair: {ends["from"]} to {ends["to"]}. {no_axiom[0]}', f'按几列逐一对应连接：{ends["from"]}对{ends["to"]}。{no_axiom[1]}')
    return None


def _header(made: datetime, root: str, what: tuple[str, str], more: list[tuple[str, str]] = ()) -> str:
    lines = [
        ('OntoPoc: ' + what[0], 'OntoPoc：' + what[1]),
        (f'Made {made.isoformat(timespec="seconds")} for the person who downloaded it, from the confirmed definitions they may see. No row of data is in it.',
         f'生成于 {made.isoformat(timespec="seconds")}，只含下载它的人能看到的已确认定义，不含任何数据行。'),
        (f'A snapshot: whether each definition is still confirmed is read live at GET {STANDING_PATH}.', f'这是快照：每条定义现在是不是还已确认，以 GET {STANDING_PATH} 为准。'),
        (f'Names start with {root} and are names only: what people typed and codes are never part of a name.', f'名字都以 {root} 开头，只是名字：人写的文字和代码取值不进名字。'),
        ('Annotations (op:) carry no logical meaning: nothing in this file enforces "confirmed".', '注释（op:）没有逻辑含义：文件里没有任何东西能保证“已确认”。'),
        ('Some edits keep a definition confirmed (a type\'s new description, a relation\'s new name): they are written as they read now, as in the standing sheet.',
         '有些改动不会让定义失去“已确认”（类型改了说明、关系改了名字）：这里按现在的写法写出，和定义状态表一样。'),
        ('In OntoPoc\'s tests, rdflib reads both files and pyshacl runs the shapes.', 'OntoPoc 的测试里，rdflib 读两个文件，pyshacl 运行规则文件。'),
        ('Check data with the SHACL shapes and inference off. A reasoner does not check: it reads two objects with the same key as one object.',
         '检查数据用 SHACL 规则，并关掉推理。推理机不做检查：它会把主键相同的两个对象读成同一个对象。'),
        *more]
    return ''.join(f'# {en}\n' for en, _ in lines) + ''.join(f'# {zh}\n' for _, zh in lines)


def files(conn, user: dict | None, now: datetime | None = None) -> dict[str, str]:
    """{'ontology.ttl': Turtle, 'shapes.ttl': Turtle}: the confirmed definitions this person may see, as the standing sheet lists them."""
    root = base()
    made = (now or _now()).astimezone(timezone.utc)
    n = _Names(root)
    sc = scope(conn, user)
    types = sc['types']
    onto = [_header(made, root, ('the confirmed definitions of one workspace, as OWL (schema only).', '一个工作区已确认的定义，写成 OWL（只有结构）。'), [OWL_TOOL_RUN]), PREFIXES]
    onto.append(_statement(n('ontology'), ['owl:Ontology'], [
        ('rdfs:label', _both(('OntoPoc confirmed definitions', 'OntoPoc 已确认的定义'))), ('op:madeAt', f'{literal(made.isoformat(timespec="seconds"))}^^xsd:dateTime'),
        ('op:standing', literal(STANDING_PATH)),
        ('rdfs:comment', _both(('A snapshot of the confirmed definitions one person may see. No row of data. Annotations carry no logical meaning; check data with the SHACL shapes.',
                                '一个人能看到的已确认定义的快照。不含数据行。注释没有逻辑含义；检查数据用 SHACL 规则。')))]))
    onto += [_statement(f'op:{term}', ['owl:AnnotationProperty'], [('rdfs:comment', _both(words))]) for term, words in VOCAB_TERMS.items()]
    onto.append(''.join(f'{term} a {kind} .\n' for term, kind in SKOS_KINDS))
    declared = len(onto) - 1   # where altLabel is declared too, once one is written
    wrote = []   # every other name written as an alternative label: what decides the declaration, never the file's text
    used = []   # the shared definitions the written columns use: what decides the shared statements, prefixes and terms

    def alt(names):
        wrote.extend(names)
        return _alt(names)

    shapes = {}   # type name -> property shapes
    left_out = {}   # type name -> {why: how many of its value rules are not written as shapes}
    ruled = False   # whether any value rule is written or counted: only then does the header speak of rules
    keys = []     # (type name, key property): a key of one column, whose repeats SHACL can see
    for name, t in types.items():
        content = _settled_uses(conn, t['content'])
        cls = n.type(name)
        columns = {p['column'] for p in content['properties']}
        facts = [('rdfs:label', literal(content['name']))] + alt(other_names.of(content)) + ([('rdfs:comment', literal(content['description']))] if content['description'] else [])
        facts += [('op:dataset', literal(content['dataset']))] + _stamp(conn, t['row']['element_id'])
        if set(content['key']) <= columns:   # a key column kept from this person: no key rather than half of one
            facts.append(('owl:hasKey', '( ' + ' '.join(n.column(name, c) for c in content['key']) + ' )'))
            own = shapes.setdefault(name, [])
            own += [f'[ sh:path {n.column(name, c)} ; sh:minCount 1 ; sh:maxCount 1 ]' for c in content['key']]
            if len(content['key']) == 1:
                keys.append((name, n.column(name, content['key'][0])))
        onto.append(_statement(cls, ['owl:Class'], facts))
        meanings = sc['meanings'].get(name, {})
        kept = hidden_values(conn, type_id(name))
        listed = set()   # the code columns whose codes are written as sh:in
        for p in content['properties']:
            facts = [('rdfs:label', literal(p['name'])), *alt(other_names.of(p)), ('op:column', literal(p['column'])), ('rdfs:domain', cls)]
            facts += [('rdfs:range', RANGES[p['type']])] if p['type'] in RANGES else []
            facts += [('op:note', _both(TYPE_NOTES[p['type']]))] if p['type'] in TYPE_NOTES else []
            if p['column'] in meanings:
                facts.append(('op:codeList', n.codes(name, p['column'])))
            use = value_types.use_of(p)
            if use:   # a shared property: this column is one of its sub-properties; a value type alone: said by an annotation (op:valueType)
                used.append(use)
                facts.append(('rdfs:subPropertyOf', n('property', p['shared'])) if use.startswith(value_types.SHARED_PREFIX) else ('op:valueType', n('valuetype', p['value_type'])))
            onto.append(_statement(n.column(name, p['column']), ['owl:DatatypeProperty', 'owl:FunctionalProperty'], facts))
        for column, m in meanings.items():
            scheme = n.codes(name, column)
            facts = [('rdfs:label', literal(f'{content["name"]}.{column}'))] + _stamp(conn, m['row']['element_id'])
            if column in kept:
                facts.append(('op:note', _both(KEPT_MEANINGS)))
            else:
                facts += _said(_says(conn, sc, 'meaning', _content(m['row'])))
                kind = next(p['type'] for p in content['properties'] if p['column'] == column)
                also = other_names.meaning_names(_content(m['row'])['values'])
                wrote.extend(n for label in m['labels'].values() for n in also.get(label, []))
                facts += [('skos:hasTopConcept', f'[ a skos:Concept ; skos:inScheme {scheme} ; skos:notation {literal(v)} ; skos:prefLabel {literal(label)}'
                           + ''.join(f' ; skos:altLabel {literal(n)}' for n in also.get(label, [])) + ' ]') for v, label in m['labels'].items()]
                if m['labels']:
                    listed.add(column)
                    shapes.setdefault(name, []).append(f'[ sh:path {n.column(name, column)} ; sh:in ( {" ".join(_code(v, kind) for v in m["labels"])} ) ]')
            onto.append(_statement(scheme, ['skos:ConceptScheme'], facts))
        kinds = {p['column']: p['type'] for p in content['properties']}
        said = {p['column']: p['name'] for p in content['properties']}
        for rule in readable_rules(value_types.effective(conn, content)):   # the type's value rules this person may read, in the order they are kept, then those its columns inherit
            bodies, why = _rule_shape(rule, kinds, listed, lambda c: n.column(name, c))
            ruled = ruled or bool(bodies) or why is not None
            for body in bodies:
                shapes.setdefault(name, []).append(f'[ {body}{" ; sh:severity sh:Warning" if rule.get("report_only") else ""} ; sh:message {literal(rule_says(rule, said))} ]')
            if why:
                left_out.setdefault(name, {})[why] = left_out.get(name, {}).get(why, 0) + 1
    for name, r in sc['relations'].items():
        c = r['content']
        kinds = ['owl:ObjectProperty'] + (['owl:FunctionalProperty'] if c['cardinality'] in ('many_to_one', 'one_to_one') else []) \
            + (['owl:InverseFunctionalProperty'] if c['cardinality'] in ('one_to_many', 'one_to_one') else [])
        facts = [('rdfs:label', literal(c['name']))] + ([('rdfs:comment', literal(c['description']))] if c.get('description') else [])
        joined = joined_note(c, {e: types[c[e]]['content']['name'] for e in ('from', 'to')})
        facts += [('rdfs:comment', _both(joined))] if joined else []
        facts += [('op:cardinality', literal(c['cardinality']))] + _said(_says(conn, sc, 'relation', c)) + _stamp(conn, r['row']['element_id'])
        facts += [('rdfs:domain', n.type(c['from'])), ('rdfs:range', n.type(c['to']))]
        onto.append(_statement(n.relation(name), kinds, facts))
        rel = n.relation(name)
        if c['cardinality'] == 'many_to_many':   # the type check only: an object may have any number of links either way
            shapes.setdefault(c['from'], []).append(f'[ sh:path {rel} ; sh:class {n.type(c["to"])} ]')
            continue
        shapes.setdefault(c['from'], []).append(f'[ sh:path {rel} ; sh:class {n.type(c["to"])}' + (' ; sh:maxCount 1 ]' if c['cardinality'] != 'one_to_many' else ' ]'))
        if c['cardinality'] != 'many_to_one':
            shapes.setdefault(c['to'], []).append(f'[ sh:path [ sh:inversePath {rel} ] ; sh:maxCount 1 ]')
    for name, v in sc['views'].items():
        c = v['content']
        facts = [('rdfs:subClassOf', n.type(c['type'])), ('rdfs:label', literal(c['name']))] + alt(other_names.of(c)) + ([('rdfs:comment', literal(c['description']))] if c.get('description') else [])
        facts += _said(_says(conn, sc, 'view', c)) + _stamp(conn, v['row']['element_id']) + [('op:note', _both(NOT_AN_AXIOM))]
        onto.append(_statement(n.view(name), ['owl:Class'], facts))
    derived = [(element_id, d, True) for element_id, d in sc['derived'].items()] + [(element_id, d, False) for element_id, d in sc['derived_kept_back'].items()]
    for element_id, d, open_text in sorted(derived, key=lambda x: x[0]):
        c = d['content']
        facts = [('rdfs:label', literal(c['name'])), *alt(other_names.of(c)), ('rdfs:domain', n.type(c['type']))] + ([('rdfs:range', RANGES[c['output_type']])] if c.get('output_type') in RANGES else [])
        facts += (_said(_says(conn, sc, 'derived', c)) if open_text else []) + _stamp(conn, element_id)
        facts.append(('op:note', _both(NOT_AN_AXIOM if open_text else KEPT_FROM_MODELS)))
        onto.append(_statement(n.derived(c['type'], c['english_name']), ['owl:DatatypeProperty'], facts))

    if wrote:
        onto[declared] += f'{ALT_LABEL[0]} a {ALT_LABEL[1]} .\n'
    if used:
        onto[1] += QUDT_PREFIXES
        onto[declared] += _statement(f'op:{VALUE_TYPE_TERM[0]}', ['owl:AnnotationProperty'], [('rdfs:comment', _both(VALUE_TYPE_TERM[1]))]) + _statement('qudt:hasUnit', ['owl:AnnotationProperty'], [('rdfs:comment', _both(HAS_UNIT_NOTE))])
        onto += _shared_statements(conn, list(dict.fromkeys(used)), n)
    out = [_header(made, root, ('SHACL shapes for what OntoPoc checks on the confirmed definitions (schema only).', '已确认定义里 OntoPoc 会检查的规则，写成 SHACL（只有结构）。'),
                   [('No other tool has read the shapes.', '别的工具没有读过规则文件。'), (SEVERAL_COLUMNS_NOTE[1], SEVERAL_COLUMNS_NOTE[0]), *([RULES_NOTE] if ruled else [])]), PREFIXES]
    for name in types:
        if shapes.get(name) or left_out.get(name):
            out.append(_statement(n('shape', 'type', name), ['sh:NodeShape'], [
                ('rdfs:label', literal(types[name]['content']['name'])), ('sh:targetClass', n.type(name)),
                *([('rdfs:comment', _both(left_out_note(left_out[name])))] if left_out.get(name) else []),
                *([('sh:property', ' ,\n        '.join(shapes[name]))] if shapes.get(name) else [])]))
    for name, prop in keys:   # the values of a key of one column: each is held by one object at most
        out.append(_statement(n('shape', 'type', name, 'key'), ['sh:NodeShape'], [('sh:targetObjectsOf', prop), ('sh:property', f'[ sh:path [ sh:inversePath {prop} ] ; sh:maxCount 1 ]')]))
    return {'ontology.ttl': '\n'.join(onto), 'shapes.ttl': '\n'.join(out)}


ZIP_NAME = 'ontopoc-definitions-owl.zip'
TURTLE = 'text/turtle; charset=utf-8'


def download(conn, user: dict | None, which: str | None = None) -> tuple[str, str, bytes]:
    """(content type, file name, bytes): both files in a zip, or one of them with which = 'ontology' or 'shapes'."""
    if which not in (None, 'ontology', 'shapes'):
        raise TypeRefused(tr('file 只能是 ontology 或 shapes', 'file must be ontology or shapes'), 404)
    made = _now()
    written = files(conn, user, made)
    if which is not None:
        return TURTLE, f'ontopoc-{which}.ttl', written[f'{which}.ttl'].encode('utf-8')
    packed = io.BytesIO()
    stamp = made.astimezone(timezone.utc).timetuple()[:6]
    with zipfile.ZipFile(packed, 'w', zipfile.ZIP_DEFLATED) as z:
        for file_name, text in written.items():
            z.writestr(zipfile.ZipInfo(file_name, date_time=stamp), text.encode('utf-8'), compress_type=zipfile.ZIP_DEFLATED)
    return 'application/zip', ZIP_NAME, packed.getvalue()
