"""Which characters a name or a description may hold. A name is what people pick among, so it must read as it is stored: it refuses the control characters (a
tab is let through), the bidi embeddings, overrides and isolates (U+202A-U+202E, U+2066-U+2069: the right-to-left override turns a name around) and the
invisible spacers that make two names look alike (U+200B, U+2060, U+FEFF, U+00AD, U+180E and the Hangul and Halfwidth fillers U+115F, U+1160, U+3164, U+FFA0).
It lets through what scripts and emoji need: the zero-width non-joiner and joiner (after a script that uses them or an emoji, not after ASCII or Latin text), the direction marks LRM and RLM, the variation selectors (U+FE00-U+FE0F and
U+E0100-U+E01EF; after ASCII only on 0-9, # and *), the emoji tag characters, and the script-specific format characters (U+0600, U+061C, U+17B4 and the like). Prose (a description, a note)
refuses only the control characters (a tab and a line break are let through; a caller that wants one line says so itself) and the bidi class (the
Trojan-source class); everything else passes. A refusal names the character as U+XXXX and the field."""
from __future__ import annotations

import unicodedata

from ontology_poc_generator.lang import tr

BIDI = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
SPACERS = frozenset('\u200b\u2060\ufeff\u00ad\u180e\u115f\u1160\u3164\uffa0')


def _control(c: str, let: str) -> bool:
    return c not in let and unicodedata.category(c) == 'Cc'


JOINERS = frozenset('\u200c\u200d')
KEYCAP_BASES = frozenset('0123456789#*')


def _selector(c: str) -> bool:
    return '\ufe00' <= c <= '\ufe0f' or '\U000e0100' <= c <= '\U000e01ef'


def _base_of(text: str, i: int) -> str | None:
    """The character a joiner or selector at text[i] stands on: the one before it, past marks, variation selectors and tag characters; None at the start."""
    j = i - 1
    while j >= 0 and (unicodedata.category(text[j]).startswith('M') or _selector(text[j]) or '\U000e0020' <= text[j] <= '\U000e007f'):
        j -= 1
    return text[j] if j >= 0 else None


def _uses_joiner(base: str | None) -> bool:
    """Whether a joiner may follow this character: a letter or digit of a script other than Latin (Arabic, Indic, Khmer, Sinhala, CJK ...) or an emoji symbol (So, Sk)."""
    if base is None or base.isascii():
        return False
    kind = unicodedata.category(base)
    if kind in ('So', 'Sk'):
        return True
    return kind[0] in 'LN' and 'LATIN' not in unicodedata.name(base, 'LATIN')


def _spoofing_joiner(text: str, i: int) -> bool:
    c = text[i]
    if c in JOINERS:
        return not _uses_joiner(_base_of(text, i))
    if _selector(c):   # a selector after ASCII stands only on a keycap base (1 FE0F 20E3)
        return i > 0 and text[i - 1].isascii() and text[i - 1] not in KEYCAP_BASES
    return False


def refused_in_name(text: str) -> str | None:
    """The first character a name may not hold, as 'U+XXXX', or None. A zero-width (non-)joiner stands only after a letter or digit of a script that uses it or after
    an emoji symbol, never after ASCII or Latin text or at the start; a variation selector after ASCII stands only after a keycap base (0-9, #, *)."""
    bad = next((c for i, c in enumerate(text) if _control(c, '\t') or c in BIDI or c in SPACERS or _spoofing_joiner(text, i)), None)
    return None if bad is None else f'U+{ord(bad):04X}'


def refused_in_prose(text: str) -> str | None:
    """The first character prose may not hold (a control character but a tab or a line break, a bidi embedding, override or isolate), as 'U+XXXX', or None."""
    bad = next((c for c in text if _control(c, '\t\n') or c in BIDI), None)
    return None if bad is None else f'U+{ord(bad):04X}'


def refusal(what: str, code: str, prose: bool = False) -> str:
    """What a refusal says: the field and the character."""
    if prose:
        return tr(f'{what}里有控制字符或改变文字方向的字符 {code}，请删掉', f'{what} holds {code}, a control character or one that changes the text direction; take it out')
    return tr(f'{what}里有控制字符或改变文字方向、不可见的字符 {code}，请删掉', f'{what} holds {code}, a control character or one that changes the text direction or cannot be seen; take it out')
