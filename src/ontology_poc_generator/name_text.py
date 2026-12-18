"""Which characters a name or a description may hold. A name is what people pick among, so it must read as it is stored. It is held to the strict refusal: a
control character (a tab is let through), the bidi embeddings, overrides and isolates (U+202A-U+202E, U+2066-U+2069), the invisible spacers, every format
character (Cf), every default-ignorable code point (marker_text.invisible), the line and paragraph separators and the blank braille U+2800. On top of that an
allow-list lets through only the sequences scripts and emoji need:
- ZWNJ and ZWJ after a letter (looking back past combining marks) of a script that uses joiners (Arabic, Syriac, N'Ko, Mongolian, the Brahmic scripts, Khmer,
  Sinhala, Myanmar, Tibetan): never after Latin, Han, Cyrillic, Greek, Hangul, Kana or a digit, nor at the start; and a ZWJ inside an emoji sequence (between two
  pictographs, past VS16 and skin-tone modifiers);
- VS16 and VS15 after a pictograph, VS16 after a keycap base (0-9, #, *); an ideographic variation selector (U+E0100-U+E01EF) after a Han ideograph; no other
  variation selector;
- tag characters only as one of the three RGI subdivision flags: U+1F3F4, the tags of gbeng, gbsct or gbwls, U+E007F; any other run is refused.
Prose (a description, a note) refuses only the control characters (a tab and a line break are let through; a caller that wants one line says so itself), the
bidi class (the Trojan-source class) and tag characters outside those three flags; LRM, RLM, ALM, joiners and selectors pass. A refusal names the character as
U+XXXX and the field."""
from __future__ import annotations

import contextlib
import contextvars
import unicodedata

from ontology_poc_generator.lang import tr
from ontology_poc_generator.marker_text import invisible

BIDI = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
SPACERS = frozenset('\u200b\u2060\ufeff\u00ad\u180e\u115f\u1160\u3164\uffa0')
JOINERS = frozenset('\u200c\u200d')
KEYCAP_BASES = frozenset('0123456789#*')
FLAG_BASE, TAG_END = '\U0001f3f4', '\U000e007f'
RGI_FLAGS = ('gbeng', 'gbsct', 'gbwls')   # England, Scotland, Wales: the only tag sequences the emoji standard lists

# Scripts whose words use the zero-width (non-)joiner, as groups of Unicode blocks (the standard library has no script property): a joiner needs a letter of the
# same group on both sides. The Indic blocks are one group each (a block of 128 code points holds one script).
JOINING_GROUPS = (('arabic', ((0x0600, 0x06FF), (0x0750, 0x077F), (0x0870, 0x08FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))), ('syriac', ((0x0700, 0x074F), (0x0860, 0x086F))),
                  ('nko', ((0x07C0, 0x07FF),)), ('mongolian', ((0x1800, 0x18AF),)), ('tibetan', ((0x0F00, 0x0FFF),)),
                  ('myanmar', ((0x1000, 0x109F), (0xA9E0, 0xA9FF), (0xAA60, 0xAA7F))), ('khmer', ((0x1780, 0x17FF), (0x19E0, 0x19FF))),
                  ('vedic', ((0xA8E0, 0xA8FF), (0x1CD0, 0x1CFF))), ('balinese', ((0x1B00, 0x1B7F),)), ('sundanese', ((0x1B80, 0x1BBF),)), ('javanese', ((0xA980, 0xA9DF),)),
                  ('cham', ((0xAA00, 0xAA5F),)), ('kharoshthi', ((0x10A00, 0x10A5F),)), ('brahmi', ((0x11000, 0x1107F),)), ('kaithi', ((0x11080, 0x110CF),)),
                  ('sharada', ((0x11180, 0x111DF),)), ('grantha', ((0x11300, 0x1137F),)), ('newa', ((0x11400, 0x1147F),)), ('siddham', ((0x11580, 0x115FF),)),
                  ('modi', ((0x11600, 0x1165F),)), ('hanifi', ((0x10D00, 0x10D3F),)), ('adlam', ((0x1E900, 0x1E95F),)))
INDIC = (0x0900, 0x0DFF)   # Devanagari to Sinhala: one script to a block of 128
# Pictographs (Extended_Pictographic, as ranges): the base of a VS16 and the two sides of an emoji ZWJ.
PICTOGRAPHS = ((0xA9, 0xA9), (0xAE, 0xAE), (0x203C, 0x203C), (0x2049, 0x2049), (0x2122, 0x2122), (0x2139, 0x2139), (0x2194, 0x2199), (0x21A9, 0x21AA),
               (0x231A, 0x231B), (0x2328, 0x2328), (0x2388, 0x2388), (0x23CF, 0x23CF), (0x23E9, 0x23F3), (0x23F8, 0x23FA), (0x24C2, 0x24C2), (0x25AA, 0x25AB),
               (0x25B6, 0x25B6), (0x25C0, 0x25C0), (0x25FB, 0x25FE), (0x2600, 0x2605), (0x2607, 0x2612), (0x2614, 0x2685), (0x2690, 0x2705), (0x2708, 0x2712),
               (0x2714, 0x2714), (0x2716, 0x2716), (0x271D, 0x271D), (0x2721, 0x2721), (0x2728, 0x2728), (0x2733, 0x2734), (0x2744, 0x2744), (0x2747, 0x2747),
               (0x274C, 0x274C), (0x274E, 0x274E), (0x2753, 0x2755), (0x2757, 0x2757), (0x2763, 0x2767), (0x2795, 0x2797), (0x27A1, 0x27A1), (0x27B0, 0x27B0),
               (0x27BF, 0x27BF), (0x2934, 0x2935), (0x2B05, 0x2B07), (0x2B1B, 0x2B1C), (0x2B50, 0x2B50), (0x2B55, 0x2B55), (0x3030, 0x3030), (0x303D, 0x303D),
               (0x3297, 0x3297), (0x3299, 0x3299), (0x1F000, 0x1F0FF), (0x1F10D, 0x1F10F), (0x1F12F, 0x1F12F), (0x1F16C, 0x1F171), (0x1F17E, 0x1F17F),
               (0x1F18E, 0x1F18E), (0x1F191, 0x1F19A), (0x1F1AD, 0x1F1E5), (0x1F201, 0x1F20F), (0x1F21A, 0x1F21A), (0x1F22F, 0x1F22F), (0x1F232, 0x1F23A),
               (0x1F23C, 0x1F23F), (0x1F249, 0x1F3FA), (0x1F400, 0x1FAFF), (0x1FC00, 0x1FFFD))
HAN = ((0x2E80, 0x2FDF), (0x3005, 0x3007), (0x3021, 0x3029), (0x3038, 0x303B), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0x20000, 0x323AF))
MODIFIERS = (0x1F3FB, 0x1F3FF)   # skin tones


_KEPT: contextvars.ContextVar = contextvars.ContextVar('name_text_kept', default={})


def _add(found: dict, field: str, value) -> None:
    values = [value] if isinstance(value, str) else [v for v in value if isinstance(v, str)] if isinstance(value, (list, tuple, set, frozenset)) else []
    if values:
        found[field] = found.get(field, frozenset()) | frozenset(values)


def fields_of(old) -> dict[str, frozenset]:
    """The texts an old definition holds, by the field that holds each: 'name', 'description', 'reverse_name', 'other_names', for each property (by its column)
    'property:<column>' and 'other_names:<column>', for each board component (by its id) 'title:<id>', for each filter 'filter_label:<field>' and
    'filter_field:<field>', each parameter 'param:<name>', each report section 'heading:<id>'. A text passes unchanged only in the field it was stored in."""
    found: dict[str, frozenset] = {}
    if not isinstance(old, dict):
        return found
    for field in ('name', 'description', 'reverse_name', 'other_names'):
        _add(found, field, old.get(field))
    for p in old.get('properties') or []:
        if isinstance(p, dict) and isinstance(p.get('column'), str):
            _add(found, f"property:{p['column']}", p.get('name'))
            _add(found, f"other_names:{p['column']}", p.get('other_names'))
    spec = old.get('spec') if isinstance(old.get('spec'), dict) else {}
    for c in spec.get('components') or []:
        if isinstance(c, dict):
            _add(found, f"title:{c.get('id')}", c.get('title'))
    for f in spec.get('filters') or []:
        if isinstance(f, dict):
            _add(found, f"filter_label:{f.get('field')}", f.get('label'))
            _add(found, f"filter_field:{f.get('field')}", f.get('field'))
    for q in spec.get('params') or []:
        if isinstance(q, dict):
            _add(found, f"param:{q.get('name')}", q.get('label'))
    for sec in spec.get('sections') or []:
        if isinstance(sec, dict):
            _add(found, f"heading:{sec.get('id')}", sec.get('heading'))
    return found


@contextlib.contextmanager
def keeping(old=None, **fields):
    """While it runs, a text that equals what the SAME field of the old definition holds (fields_of), or a header the dataset holds (column=[...]), is let through
    unchanged: a person who edits a description is not stopped by a name written before the rule. A text stored in a looser field (a description) does not pass
    in a stricter one (a name), and a new or changed text is checked as ever."""
    found = dict(_KEPT.get())
    for field, value in {**fields_of(old), **{k: frozenset(v) for k, v in fields.items()}}.items():
        found[field] = found.get(field, frozenset()) | frozenset(value)
    token = _KEPT.set(found)
    try:
        yield
    finally:
        _KEPT.reset(token)


def _kept(text: str, field: str | None) -> bool:
    return field is not None and text in _KEPT.get().get(field, ())


def _in(c: str, ranges) -> bool:
    n = ord(c)
    return any(low <= n <= high for low, high in ranges)


def _control(c: str, let: str) -> bool:
    return c not in let and unicodedata.category(c) == 'Cc'


def _tag(c: str) -> bool:
    return '\U000e0000' <= c <= '\U000e007f'


def _flag_tags(text: str) -> set[int]:
    """The places of the tag characters that make a flag: U+1F3F4 followed by the tags of exactly one of the three RGI subdivision flags (RGI_FLAGS) and U+E007F.
    Any other run is text a reader cannot see, whatever its letters."""
    kept = set()
    for i, c in enumerate(text):
        if c == FLAG_BASE:
            for code in RGI_FLAGS:
                end = i + 1 + len(code)
                if text[i + 1:end] == ''.join(chr(0xE0000 + ord(letter)) for letter in code) and text[end:end + 1] == TAG_END:
                    kept.update(range(i + 1, end + 1))
    return kept


def _letter_before(text: str, i: int) -> str | None:
    """The character before text[i], past combining marks and variation selectors; None at the start."""
    j = i - 1
    while j >= 0 and (unicodedata.category(text[j]).startswith('M') or '\ufe00' <= text[j] <= '\ufe0f'):
        j -= 1
    return text[j] if j >= 0 else None


def _pictograph_before(text: str, i: int) -> bool:
    j = i - 1
    while j >= 0 and (text[j] in '\ufe0e\ufe0f' or MODIFIERS[0] <= ord(text[j]) <= MODIFIERS[1]):
        j -= 1
    return j >= 0 and _in(text[j], PICTOGRAPHS)


def _joining_group(c: str) -> str | None:
    """The joining-script group of a letter (L*), or None."""
    if not unicodedata.category(c).startswith('L'):
        return None
    n = ord(c)
    if INDIC[0] <= n <= INDIC[1]:
        return f'indic{n >> 7}'
    return next((name for name, ranges in JOINING_GROUPS if any(low <= n <= high for low, high in ranges)), None)


def _joiner_ok(text: str, i: int) -> bool:
    """A joiner stands between two letters of one joining script (past combining marks on the left), or between two pictographs for a ZWJ."""
    left = _letter_before(text, i)
    group = _joining_group(left) if left is not None else None
    if group is not None and i + 1 < len(text) and _joining_group(text[i + 1]) == group:
        return True
    return text[i] == '\u200d' and _pictograph_before(text, i) and i + 1 < len(text) and _in(text[i + 1], PICTOGRAPHS)


def _name_refused(text: str, i: int, tags: set[int]) -> bool:
    c = text[i]
    if c == '\t':
        return False
    if c in JOINERS:
        return not _joiner_ok(text, i)
    if c in '\ufe0e\ufe0f':
        return not (i > 0 and (_in(text[i - 1], PICTOGRAPHS) or (c == '\ufe0f' and text[i - 1] in KEYCAP_BASES)))
    if '\U000e0100' <= c <= '\U000e01ef':
        return not (i > 0 and _in(text[i - 1], HAN))
    if _tag(c):
        return i not in tags
    return (unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') or c in BIDI or c in SPACERS or c == '\u2800' or invisible(c))


def refused_in_name(text: str, field: str | None = None) -> str | None:
    """The first character a name may not hold, as 'U+XXXX', or None."""
    if _kept(text, field):
        return None
    tags = _flag_tags(text)
    bad = next((c for i, c in enumerate(text) if _name_refused(text, i, tags)), None)
    return None if bad is None else f'U+{ord(bad):04X}'


def refused_in_prose(text: str, field: str | None = None) -> str | None:
    """The first character prose may not hold (a control character but a tab or a line break, a bidi embedding, override or isolate, a tag character outside a
    flag sequence), as 'U+XXXX', or None."""
    if _kept(text, field):
        return None
    tags = _flag_tags(text)
    bad = next((c for i, c in enumerate(text) if _control(c, '\t\n') or unicodedata.category(c) == 'Cs' or c in BIDI or (_tag(c) and i not in tags)), None)
    return None if bad is None else f'U+{ord(bad):04X}'


def header_refusal(label: str) -> str | None:
    """A column header's first refused character as 'U+XXXX', or None: a leading byte-order mark is ignored and a line break, CR or tab inside it is what the file
    wrote (Excel wraps long headers); the rest is held to the name rule. A header the dataset already holds passes (keeping)."""
    text = label.lstrip('\ufeff').replace('\n', ' ').replace('\r', ' ')
    return None if _kept(label, 'column') or _kept(label.lstrip('\ufeff').strip(), 'column') else refused_in_name(text)


def refused_column(columns, existing=()) -> tuple[int, str] | None:
    """(position from 1, 'U+XXXX') of the first column of a pull that the header rule refuses, or None. A column the dataset already holds is not asked again."""
    with keeping(column=list(existing)):
        for i, column in enumerate(columns, start=1):
            if isinstance(column, str) and (code := header_refusal(column)):
                return i, code
    return None


def refusal(what: str, code: str, prose: bool = False) -> str:
    """What a refusal says: the field and the character."""
    if prose:
        return tr(f'{what}里有控制字符或改变文字方向的字符 {code}，请删掉', f'{what} holds {code}, a control character or one that changes the text direction; take it out')
    return tr(f'{what}里有控制字符或改变文字方向、不可见的字符 {code}，请删掉', f'{what} holds {code}, a control character or one that changes the text direction or cannot be seen; take it out')
