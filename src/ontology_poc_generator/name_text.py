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
U+XXXX and the field.

Beside the character rules a name has a stored form and two ways to compare (the rule table of the name-normalization card):
- stored_form(text): NFC with every run of whitespace one space, trimmed. A name a person chooses is stored so; a header is stored NFC only.
- key(text): NFKC(casefold(NFKC(text with its spaces folded))). Two names with one key are one name: a person-chosen name that takes another's key is refused (a twin).
  Stored text is never rewritten; the key is worked out, never stored. It is the same on Unicode 14 and 17 for every character Unicode 14 assigns
  (tests/name_key_unicode14.json), and a character a later Unicode assigns is refused in a name apart from the emoji and three Han blocks.
- skeleton(text): the key with the look-alike letters of other scripts read as the Latin letter they pass for. A name is also a twin of one it has the skeleton of.
- mixed_script_refusal(text): a word (a run of letters and marks) that mixes Latin letters with Cyrillic, Armenian, Cherokee, Coptic or Lisu ones. Refused in a
  name a person chooses (refused_in_name), kept in a column header (header_refusal), where the file's own words stand.
- resolve_name(text, names): the stored name a text means: the text itself, its NFC form, or the one name with its key; two with one key raise AmbiguousName."""
from __future__ import annotations

import contextlib
import contextvars
import unicodedata

from ontology_poc_generator.lang import tr
from ontology_poc_generator.marker_text import LOOK_ALIKE_LETTERS, invisible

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
# The blocks whose unassigned code points a name may hold (a later Unicode assigns them, and none of them has a decomposition): the Han unified blocks, not the
# compatibility ideographs (U+F900-U+FAFF), the radicals (U+2E80-U+2FDF) or the supplement (U+2F800 on), which decompose. Emoji (PICTOGRAPHS) are the other.
HAN_UNASSIGNED_OK = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0x20000, 0x2F7FF))
# Scripts whose letters pass for Latin ones: a word that mixes one of them with Latin letters is refused in a name (Greek is not among them: a unit and a delta are
# written with it beside Latin).
LOOK_ALIKE_SCRIPTS = ('CYRILLIC', 'ARMENIAN', 'CHEROKEE', 'COPTIC', 'LISU')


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
    kind = unicodedata.category(c)
    if kind in ('Co', 'Cn'):   # private use, or a code point Unicode has not assigned (one assigned later may decompose and move its key): not in a name, but emoji and the Han blocks
        return not (_in(c, PICTOGRAPHS) or _in(c, HAN_UNASSIGNED_OK))
    return (kind in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') or c in BIDI or c in SPACERS or c == '\u2800' or invisible(c))


def _script_of(c: str) -> str | None:
    """'latin' for a Latin letter (full-width ones too), the name of a look-alike script (LOOK_ALIKE_SCRIPTS) for a letter of it, None for any other letter."""
    if c.isascii():
        return 'latin' if c.isalpha() else None
    given = unicodedata.name(c, '')
    if given.startswith(('LATIN', 'FULLWIDTH LATIN')):
        return 'latin'
    return next((script for script in LOOK_ALIKE_SCRIPTS if given.startswith(script)), None)


def mixed_script_refusal(text: str) -> str | None:
    """'U+XXXX' of the first letter of a look-alike script in a word (a run of letters and combining marks) that also holds a Latin letter, or None. A name is read
    word by word: a Russian word beside a Latin one is fine; a Cyrillic a inside a Latin word is not."""
    word: list[str] = []
    for c in (*text, ' '):
        if unicodedata.category(c)[0] in 'LM':
            word.append(c)
            continue
        scripts = [_script_of(w) for w in word]
        if 'latin' in scripts:
            bad = next((w for w, s in zip(word, scripts) if s not in (None, 'latin')), None)
            if bad is not None:
                return f'U+{ord(bad):04X}'
        word = []
    return None


def refused_in_name(text: str, field: str | None = None, scripts: bool = True) -> str | None:
    """The first character a name may not hold, as 'U+XXXX', or None. With scripts (a name a person chooses), a word that mixes Latin with a look-alike script is
    refused too, naming the foreign letter. A text the same field held before passes unchanged (keeping)."""
    if _kept(text, field):
        return None
    tags = _flag_tags(text)
    bad = next((c for i, c in enumerate(text) if _name_refused(text, i, tags)), None)
    if bad is not None:
        return f'U+{ord(bad):04X}'
    return mixed_script_refusal(text) if scripts else None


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
    return None if _kept(label, 'column') or _kept(label.lstrip('\ufeff').strip(), 'column') else refused_in_name(text, scripts=False)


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


# --- the stored form, the key and the skeleton ------------------------------------------------------------------------------------------------------------

def _spaced(text: str) -> str:
    return ' '.join(text.split())


def stored_form(text: str) -> str:
    """A name as it is stored when a person chooses it: NFC, every run of whitespace (of any width) one space, trimmed."""
    return _spaced(unicodedata.normalize('NFC', text))


def key(text: str) -> str:
    """What two names are compared by: NFKC of the case-folded NFKC of the text with its spaces folded, its spaces folded again (NFKC of a spacing mark makes a
    space). The two passes matter (a case fold of an NFKC text can leave something NFKC would change again: 26 code points), and the result is idempotent on every
    scalar value."""
    return _spaced(unicodedata.normalize('NFKC', unicodedata.normalize('NFKC', _spaced(text)).casefold()))


def _skeleton_map() -> dict[str, str]:
    """The reviewed look-alike table (marker_text) as a map from a letter of another script to the one Latin letter it passes for, built to be read by a person
    comparing names: a Latin letter or a digit is never a key (so l, 1 and 0 stay themselves, and Invoice and lnvoice stay apart), no target is ever rewritten
    (y stays y), and the capital Eta is an h, not an n."""
    table = {k: v for k, v in LOOK_ALIKE_LETTERS.items() if not k.isascii() and len(v) == 1 and v.isascii() and v.isalpha()}
    table['\u03b7'] = 'h'   # Eta (the small letter is what key() leaves of the capital): H, not n
    table['\u029f'] = 'l'   # small capital L: the reviewed table reads it as i
    return table


SKELETON = _skeleton_map()


def skeleton(text: str) -> str:
    """The key with every look-alike letter of another script read as the Latin letter it passes for (SKELETON): two names with one skeleton read alike."""
    return ''.join(SKELETON.get(c, c) for c in key(text))


def twin(text: str, others) -> str | None:
    """The first of `others` that reads as the same name as `text` (the same skeleton, so the same key too), or None."""
    wanted = skeleton(text)
    return next((other for other in others if isinstance(other, str) and skeleton(other) == wanted), None)


def quote(text: str) -> str:
    """A name between quotation marks, in the asker's language."""
    return tr(f'“{text}”', f'"{text}"')


_HOWS = {'character form': '字符的组合方式', 'spacing': '空格', 'case': '大小写', 'width or compatibility form': '全角半角或兼容写法', 'case, width or spacing': '大小写宽度或空格',
         'look-alike letters': '长得像的字母'}


def difference(a: str, b: str) -> str:
    """In what two names that read alike differ, in English words (a key of _HOWS): the form of their characters, their spacing, their case, their width, or look-alike letters."""
    c, d = unicodedata.normalize('NFC', a), unicodedata.normalize('NFC', b)
    if c == d:
        return 'character form'
    if _spaced(c) == _spaced(d):
        return 'spacing'
    if c.casefold() == d.casefold():
        return 'case'
    if unicodedata.normalize('NFKC', c) == unicodedata.normalize('NFKC', d):
        return 'width or compatibility form'
    return 'case, width or spacing' if key(a) == key(b) else 'look-alike letters'


def difference_text(a: str, b: str) -> str:
    """difference(a, b) in the asker's language."""
    how = difference(a, b)
    return tr(_HOWS[how], how)


class AmbiguousName(ValueError):
    """A text that means more than one stored name; `names` are the stored names it could mean."""

    def __init__(self, names):
        self.names = list(names)
        super().__init__(tr('这个名字对得上不止一个，请写出它的原名', 'This name matches more than one: write its exact name'))   # names none: they may be kept from the asker, and a caller that may list them has `names`


def resolve_name(text: str, names) -> str | None:
    """The stored name `text` means, or None. The text itself first, then its NFC form, then the one stored name with its key. Two stored names with that key (rows
    kept from before the rule) raise AmbiguousName: it never picks. A look-alike is not a way to find a name."""
    names = [n for n in names if isinstance(n, str)]
    for found in (text, stored_form(text)):
        if found in names:
            return found
    wanted = key(text)
    hits = [n for n in names if key(n) == wanted]
    if len(hits) > 1:
        raise AmbiguousName(hits)
    return hits[0] if hits else None


def unchanged(text: str, field: str | None) -> bool:
    """Whether `text` is what the same field of the old definition held (keeping): a clash check is skipped for it, field by field and never for a whole row."""
    return _kept(text, field)


def kept_values(field: str) -> frozenset:
    """The texts the old definition (or the dataset an upload updates) holds in `field` while a keeping() block runs: for 'column', the dataset's own column names."""
    return _KEPT.get().get(field, frozenset())
