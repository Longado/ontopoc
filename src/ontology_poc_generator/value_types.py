"""Value types and shared properties as a type's columns read them (card G7): the closed unit table, which shared definitions a type uses, the rules a column
inherits from them, and the unit check of a derived formula. The definitions themselves are written, confirmed and listed in shared_definitions.py.

    valuetype:<English name>    {name, english_name, description, other_names?, base, unit?, rules?}
    sharedprop:<English name>   {name, english_name, description, other_names?, value_type, rules?}
    a type's property           {column, name, type, enum, ...} plus `value_type: <English name>` or `shared: <English name>`, only when it uses one

A unit is a row of UNITS: a symbol, a QUDT local name, a quantity kind and the names a person reads, in Chinese and English. It is a fixed list, not a
vocabulary a person edits; a unit outside it is refused, naming the nearest symbols. A unit is declared and compared, never converted: nothing here holds a
factor, and no number changes value because of a unit (`%` and no unit are two different things).

The rules a column inherits are the value type's and then the shared property's, each tagged `from` with the element it came from. They are expanded when a
type's rules are counted (effective): never stored on the type, and the type's own `rules` key stays its own (its cap of value_rules.MAX_RULES counts only those).
A type that uses nothing is read exactly as before: effective gives back the same object."""
from __future__ import annotations

import difflib
import json

from ontology_poc_generator.lang import TrMap, tr

VALUE_TYPE_PREFIX = 'valuetype:'
SHARED_PREFIX = 'sharedprop:'
USE_KEYS = ('value_type', 'shared')   # the keys a type's property names its shared definition by: one of them, never both
_MARKS = ('"value_type": ', '"shared": ')   # how a use is written in a type's stored content (json.dumps with its default separators)

# symbol, QUDT local name (http://qudt.org/vocab/unit/), quantity kind (http://qudt.org/vocab/quantitykind/). No factors.
_ROWS = (
    ('s', 'SEC', 'Time'), ('ms', 'MilliSEC', 'Time'), ('us', 'MicroSEC', 'Time'), ('min', 'MIN', 'Time'),
    ('h', 'HR', 'Time'), ('d', 'DAY', 'Time'), ('V', 'V', 'Voltage'), ('mV', 'MilliV', 'Voltage'),
    ('kV', 'KiloV', 'Voltage'), ('A', 'A', 'ElectricCurrent'), ('mA', 'MilliA', 'ElectricCurrent'), ('W', 'W', 'Power'),
    ('kW', 'KiloW', 'Power'), ('Wh', 'W-HR', 'Energy'), ('kWh', 'KiloW-HR', 'Energy'), ('J', 'J', 'Energy'),
    ('Ah', 'A-HR', 'ElectricCharge'), ('mAh', 'MilliA-HR', 'ElectricCharge'), ('Ω', 'OHM', 'Resistance'), ('mΩ', 'MilliOHM', 'Resistance'),
    ('°C', 'DEG_C', 'Temperature'), ('K', 'K', 'Temperature'), ('%', 'PERCENT', 'DimensionlessRatio'), ('Pa', 'PA', 'Pressure'),
    ('kPa', 'KiloPA', 'Pressure'), ('MPa', 'MegaPA', 'Pressure'), ('bar', 'BAR', 'Pressure'), ('m', 'M', 'Length'),
    ('mm', 'MilliM', 'Length'), ('cm', 'CentiM', 'Length'), ('km', 'KiloM', 'Length'), ('kg', 'KiloGM', 'Mass'),
    ('g', 'GM', 'Mass'), ('N', 'N', 'Force'), ('N·m', 'N-M', 'Torque'), ('Hz', 'HZ', 'Frequency'),
    ('kHz', 'KiloHZ', 'Frequency'), ('rpm', 'REV-PER-MIN', 'AngularVelocity'), ('L', 'L', 'Volume'), ('m/s', 'M-PER-SEC', 'Velocity'),
    ('km/h', 'KiloM-PER-HR', 'Velocity'), ('dB', 'DeciB', 'SoundPressureLevel'),
)
UNIT_NAMES = TrMap({
    's': ('秒', 'second'), 'ms': ('毫秒', 'millisecond'), 'us': ('微秒', 'microsecond'), 'min': ('分钟', 'minute'),
    'h': ('小时', 'hour'), 'd': ('天', 'day'), 'V': ('伏特', 'volt'), 'mV': ('毫伏', 'millivolt'),
    'kV': ('千伏', 'kilovolt'), 'A': ('安培', 'ampere'), 'mA': ('毫安', 'milliampere'), 'W': ('瓦特', 'watt'),
    'kW': ('千瓦', 'kilowatt'), 'Wh': ('瓦时', 'watt hour'), 'kWh': ('千瓦时', 'kilowatt hour'), 'J': ('焦耳', 'joule'),
    'Ah': ('安时', 'ampere hour'), 'mAh': ('毫安时', 'milliampere hour'), 'Ω': ('欧姆', 'ohm'), 'mΩ': ('毫欧', 'milliohm'),
    '°C': ('摄氏度', 'degree Celsius'), 'K': ('开尔文', 'kelvin'), '%': ('百分比', 'percent'), 'Pa': ('帕斯卡', 'pascal'),
    'kPa': ('千帕', 'kilopascal'), 'MPa': ('兆帕', 'megapascal'), 'bar': ('巴', 'bar'), 'm': ('米', 'metre'),
    'mm': ('毫米', 'millimetre'), 'cm': ('厘米', 'centimetre'), 'km': ('千米', 'kilometre'), 'kg': ('千克', 'kilogram'),
    'g': ('克', 'gram'), 'N': ('牛顿', 'newton'), 'N·m': ('牛米', 'newton metre'), 'Hz': ('赫兹', 'hertz'),
    'kHz': ('千赫', 'kilohertz'), 'rpm': ('转每分', 'revolution per minute'), 'L': ('升', 'litre'), 'm/s': ('米每秒', 'metre per second'),
    'km/h': ('千米每时', 'kilometre per hour'), 'dB': ('分贝', 'decibel'),
})   # what a person reads, in Chinese and English
UNITS = tuple({'symbol': s, 'qudt': q, 'quantity': k, 'zh': dict.__getitem__(UNIT_NAMES, s)[0], 'en': dict.__getitem__(UNIT_NAMES, s)[1]} for s, q, k in _ROWS)
_ALSO = {'\u00b5s': 'us', '\u03bcs': 'us', 'sec': 's', 'msec': 'ms', 'ohm': '\u03a9', '\u2126': '\u03a9', 'mohm': 'm\u03a9', '\u2103': '\u00b0C', 'degc': '°C', 'n.m': 'N·m', 'n*m': 'N·m',
         'l': 'L', 'rev/min': 'rpm', 'r/min': 'rpm'}   # other spellings a lab writes, read as the row they mean
_BY_SYMBOL = {u['symbol']: u for u in UNITS}
_SPELLINGS: dict[str, str] = {}   # a symbol and a QUDT name as written (mA is not MA); a name or another spelling in any case
for _u in UNITS:
    for _word in (_u['symbol'], _u['qudt'], _u['zh']):
        _SPELLINGS.setdefault(_word, _u['symbol'])
    for _word in (_u['en'], _u['en'] + 's'):
        _SPELLINGS.setdefault(_word.casefold(), _u['symbol'])
for _word, _symbol in _ALSO.items():
    _SPELLINGS.setdefault(_word.casefold(), _symbol)


def unit_symbol(text) -> str | None:
    """The symbol of the unit this text names (a symbol, the QUDT name, the Chinese or English name, or another known spelling), None for anything else. The
    symbol and the QUDT name are matched as written (mA is not MA), a name in any case."""
    if not isinstance(text, str) or not text.strip():
        return None
    word = text.strip()
    return _SPELLINGS.get(word) or _SPELLINGS.get(word.casefold())


def nearest(text: str) -> list[str]:
    """Up to three symbols whose spellings are closest to what was written."""
    words = list(_SPELLINGS)
    found = difflib.get_close_matches(text.strip().casefold(), [w.casefold() for w in words], n=12, cutoff=0.5)
    out = []
    for f in found:
        symbol = next(_SPELLINGS[w] for w in words if w.casefold() == f)
        if symbol not in out:
            out.append(symbol)
    return out[:3]


def unit_row(symbol: str | None) -> dict | None:
    return _BY_SYMBOL.get(symbol) if symbol else None


def unit_view(symbol: str | None) -> dict | None:
    """A unit as a page shows it: its symbol, QUDT name, quantity kind and its name in the reader's language."""
    row = unit_row(symbol)
    return None if row is None else {'symbol': row['symbol'], 'qudt': row['qudt'], 'quantity': row['quantity'], 'name': tr(row['zh'], row['en'])}


def value_type_id(english: str) -> str:
    return f'{VALUE_TYPE_PREFIX}{english}'


def shared_id(english: str) -> str:
    return f'{SHARED_PREFIX}{english}'


def use_of(prop: dict) -> str | None:
    """The element a type's property uses, or None."""
    if prop.get('shared'):
        return shared_id(prop['shared'])
    if prop.get('value_type'):
        return value_type_id(prop['value_type'])
    return None


def uses_of(content: dict) -> list[str]:
    """The shared definitions a type's properties use, in property order, each once: what the type reads besides its dataset (element_dep)."""
    return list(dict.fromkeys(u for p in content.get('properties') or [] if (u := use_of(p))))


def adopts(content_json: str | None) -> bool:
    """Whether a type's stored content uses any shared definition, read from the text alone (a false yes only means its rules are counted)."""
    return bool(content_json) and any(m in content_json for m in _MARKS)


def _stored(conn, element_id: str, override: dict | None = None) -> dict | None:
    if override and element_id in override:   # as an edit would make it (shared_definitions.reach)
        return {'state': 'checked', 'content': override[element_id]}
    found = conn.execute('SELECT state, content_json FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
    return {'state': found[0], 'content': json.loads(found[1])} if found and found[1] else None


def chain(conn, element_id: str, override: dict | None = None) -> list[tuple[str, dict]]:
    """[(element id, its stored row: state and content)] of what a use reads, the value type first: a value type alone, or a shared property's value type and
    then the shared property. A definition that is not there is left out (the type's own check says so)."""
    held = _stored(conn, element_id, override)
    if held is None:
        return []
    if element_id.startswith(SHARED_PREFIX):
        under = _stored(conn, value_type_id(held['content']['value_type']), override)
        return [*([(value_type_id(held['content']['value_type']), under)] if under else []), (element_id, held)]
    return [(element_id, held)]


def value_type_of(conn, prop: dict) -> dict | None:
    """The stored content of the value type a property uses (directly or through its shared property), or None."""
    use = use_of(prop)
    found = [content for element_id, content in chain(conn, use)] if use else []
    return found[0]['content'] if found and found[0]['content'].get('base') else None


def unit_of(conn, prop: dict) -> str | None:
    """The unit symbol of a property, from its value type; None for one without a unit or one that uses nothing."""
    held = value_type_of(conn, prop)
    return held.get('unit') if held else None


def inherited_rules(conn, content: dict, override: dict | None = None) -> list[dict]:
    """The rules each using column inherits, in property order: its value type's, then its shared property's, each on the column and tagged `from`. `override`:
    {element id: content} read in place of what is stored."""
    out = []
    for p in content.get('properties') or []:
        use = use_of(p)
        if not use:
            continue
        for element_id, held in chain(conn, use, override):
            out += [{'column': p['column'], **r, 'from': element_id} for r in held['content'].get('rules') or []]
    return out


def effective(conn, content: dict) -> dict:
    """The type's content with the rules it counts: its own, then the inherited ones (inherited_rules). A type that uses nothing is given back as it is."""
    if not content or not any(use_of(p) for p in content.get('properties') or []):
        return content
    own = [r for r in content.get('rules') or [] if 'from' not in r]
    rules = [*own, *inherited_rules(conn, content)]
    out = {k: v for k, v in content.items() if k != 'rules'}
    return {**out, 'rules': rules} if rules else out


def using_types(conn, element_id: str) -> list[str]:
    """The English names of the object types that use this shared definition, directly or (a value type) through a shared property that uses it, sorted."""
    readers = [r for (r,) in conn.execute('SELECT element_id FROM element_dep WHERE depends_on = ?', (element_id,))]
    out = {r[len('objtype:'):] for r in readers if r.startswith('objtype:')}
    for r in readers:
        if r.startswith(SHARED_PREFIX):
            out |= {t[len('objtype:'):] for (t,) in conn.execute("SELECT element_id FROM element_dep WHERE depends_on = ? AND element_id LIKE 'objtype:%'", (r,))}
    return sorted(out)


def waiting_uses(conn, content: dict) -> list[str]:
    """The shared definitions a type uses, directly or under a shared property, that are not confirmed now (or are not there): it waits for them."""
    out = []
    for use in uses_of(content):
        held = chain(conn, use)
        if not held or held[-1][0] != use:
            out.append(use)
        out += [element_id for element_id, row in held if row['state'] != 'confirmed']
    return list(dict.fromkeys(out))


def label(element_id: str) -> str:
    """A shared definition by its kind and English name."""
    kind, _, name = element_id.partition(':')
    return tr(f'值类型 {name}', f'the value type {name}') if kind + ':' == VALUE_TYPE_PREFIX else tr(f'共享属性 {name}', f'the shared property {name}')


# --- the unit of a derived formula -------------------------------------------------------------------------------------------------------------------

_ANY = object()   # a literal: it takes the unit of what it meets
_KEEPS = ('round', 'abs', 'ceil', 'floor', 'mod')   # the result has the unit of the first argument
_ONE_OF = ('coalesce',)   # every argument is a possible result


class _Mixed(Exception):
    pass


def _said(unit) -> str:
    return tr('没有单位', 'no unit') if unit == '' else tr(f'“{unit}”', f'"{unit}"')


def _same(op: str, a, b):
    if a is _ANY:
        return b
    if b is _ANY or a == b:
        return a
    raise _Mixed(tr(f'“{op}”两边的单位不同：{_said(a)}和{_said(b)}。单位只比较，不换算：先把两列写成同一个单位',
                    f'The two sides of "{op}" have different units: {_said(a)} and {_said(b)}. Units are compared, never converted: put both in one unit first'))


def _unit(node, units: dict):
    kind = node[0]
    if kind in ('num', 'str', 'bool', 'null'):
        return _ANY
    if kind == 'field':
        return units.get(node[1]) or ''
    if kind == 'neg':
        return _unit(node[1], units)
    if kind == 'not':
        _unit(node[1], units)
        return ''
    if kind == 'bin':
        left, right = _unit(node[2], units), _unit(node[3], units)
        return _same(node[1], left, right) if node[1] in ('+', '-') else ''
    if kind == 'cmp':
        _same(node[1], _unit(node[2], units), _unit(node[3], units))
        return ''
    if kind == 'call':
        name, args = node[1], node[2]
        found = [_unit(a, units) for a in args]
        if name in _KEEPS and found:
            return found[0]
        if name == 'if' and len(found) == 3:
            return _same('if', found[1], found[2])
        if name == 'case' and found:
            values = [found[i] for i in range(1, len(found), 2)] + ([found[-1]] if len(found) % 2 else [])
            out = _ANY
            for v in values:
                out = _same('case', out, v)
            return out
        if name in _ONE_OF and found:
            out = _ANY
            for v in found:
                out = _same(name, out, v)
            return out
        return ''
    return ''


def formula_unit_problem(expression: str, units: dict[str, str | None]) -> str | None:
    """Why a formula over columns with these units ({column: unit symbol or None}) cannot stand: +, -, a comparison, or the branches of if, case and coalesce over
    two different units (a unit and no unit are different), naming both. None when it stands, or when no column it could read has a unit (nothing is checked then,
    as before units existed). × and ÷ give no unit. A text that does not parse is left to the formula's own check."""
    if not any(units.values()):
        return None
    from ontology_poc_generator.pipeline_expr import ExprError, parse   # pipeline_expr reads nothing of this module
    try:
        tree = parse(expression)
    except ExprError:
        return None
    try:
        _unit(tree, units)
    except _Mixed as exc:
        return str(exc)
    except RecursionError:
        return None
    return None
