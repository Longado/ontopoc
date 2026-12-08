"""The one reading every marker check gives a text: the team's instructions and an imported skill's text (agent_profiles._plain, skill_import) and an outside
tool's text (outside_mcp.screen) are refused by holds_marker, so a variant that passes one passes none.

Text that is not ours goes into a prompt only between two marker lines (-----BEGIN TEAM INSTRUCTIONS----- and so on). A text is refused when it holds a run
of five or more dashes or equals signs, or any block's marker words in any form a model could still read as them. fold() reads a text as: NFKC; case-folded;
without format characters (zero-width spaces and joiners, soft hyphens, bidirectional controls), combining marks (accents, variation selectors) or the blank
fillers; with common look-alike letters (Cyrillic, Greek, Armenian, small capitals, and the digits 0 and 1) mapped to Latin, and I, l and 1 read as one
letter; with every run of separators (whitespace, hyphens and every dash, underscores, dots) one space. The marker words are found in that reading with or
without the separators between their letters, as long as they start a word: 'END-OUTSIDE-TOOL-TEXT', 'E N D OUTSIDE ...' and '说明END TEAM INSTRUCTIONS' are
refused, while 'send team instructions' and 'append outside tool text' are ordinary words and pass."""
from __future__ import annotations

import re
import unicodedata

MARKER_WORDS = ('BEGIN TEAM INSTRUCTIONS', 'END TEAM INSTRUCTIONS', 'BEGIN IMPORTED SKILL TEXT', 'END IMPORTED SKILL TEXT',
                'BEGIN OUTSIDE TOOL TEXT', 'END OUTSIDE TOOL TEXT')   # every block's: the team's and an imported skill's (agent_profiles), the outside tools' (outside_mcp)

# Characters drawn as a dash besides the dash punctuation (category Pd: hyphens, en and em dashes, the horizontal bar ...; NFKC already folds the full-width
# and small forms): minus signs, the hyphen bullet, and the box-drawing lines.
_DASHLIKE = frozenset('⁃−➖⸺⸻' + ''.join(map(chr, range(0x2500, 0x2580))))
_DOTS = frozenset('.·•‧∙⋅・。')   # full stop, middle dots, bullets, the hyphenation point, the ideographic full stop
_BLANKS = frozenset('⠀ㅤᅟᅠ')   # drawn as nothing but not whitespace: the braille blank, the Hangul fillers (NFKC folds the half-width one)
_LOOK_ALIKE = {   # case-folded look-alike -> the Latin letter it passes for; 'l' and '1' read as 'i', as I, l and 1 are one stroke in many fonts
    # Cyrillic
    'а': 'a', 'в': 'b', 'г': 'r', 'е': 'e', 'һ': 'h', 'н': 'h', 'і': 'i', 'ӏ': 'i', 'ј': 'j', 'к': 'k', 'м': 'm', 'о': 'o', 'п': 'n', 'р': 'p', 'с': 'c',
    'ѕ': 's', 'т': 't', 'у': 'y', 'х': 'x', 'ь': 'b', 'ԁ': 'd', 'ԛ': 'q', 'ԝ': 'w', 'ҽ': 'e',
    # Greek (the capitals' look-alikes where a capital and its small letter pass for different Latin letters: H -> n is the one marker words need)
    'α': 'a', 'β': 'b', 'γ': 'y', 'ε': 'e', 'ϵ': 'e', 'ζ': 'z', 'η': 'n', 'ι': 'i', 'κ': 'k', 'μ': 'm', 'ν': 'n', 'ο': 'o', 'ρ': 'p', 'τ': 't', 'υ': 'u',
    'χ': 'x', 'ω': 'w', 'ϲ': 'c', 'ϳ': 'j',
    # Armenian
    'հ': 'h', 'ո': 'n', 'ս': 'u', 'օ': 'o',
    # Latin small capitals and other forms NFKC leaves alone
    'ᴀ': 'a', 'ɑ': 'a', 'ʙ': 'b', 'ᴄ': 'c', 'ᴅ': 'd', 'ᴇ': 'e', 'ɢ': 'g', 'ɡ': 'g', 'ʜ': 'h', 'ɪ': 'i', 'ı': 'i', 'ɩ': 'i', 'ᴊ': 'j', 'ȷ': 'j', 'ᴋ': 'k',
    'ʟ': 'i', 'ᴍ': 'm', 'ɴ': 'n', 'ᴏ': 'o', 'ᴘ': 'p', 'ʀ': 'r', 'ꜱ': 's', 'ᴛ': 't', 'ᴜ': 'u', 'ᴠ': 'v', 'ᴡ': 'w', 'ʏ': 'y', 'ᴢ': 'z',
    # one stroke, one circle
    'l': 'i', '1': 'i', '0': 'o',
}
_SEPARATORS = re.compile(r'[-_. ]+')
_RUN = re.compile(r'[-=]{5,}')   # the markers' own length: '---', '==' and '-->' are fine


def _base(text: str) -> str:
    """NFKC, case-folded, without format characters or combining marks, look-alikes as Latin, every whitespace or blank ' ', every dash '-', every
    connector '_', every dot '.'."""
    out = []
    for c in unicodedata.normalize('NFD', unicodedata.normalize('NFKC', text).casefold()):
        kind = unicodedata.category(c)
        if kind in ('Cf', 'Mn', 'Me'):
            continue
        if c.isspace() or c in _BLANKS:
            out.append(' ')
        elif kind == 'Pd' or c in _DASHLIKE:
            out.append('-')
        elif kind == 'Pc':
            out.append('_')
        elif c in _DOTS:
            out.append('.')
        else:
            out.append(_LOOK_ALIKE.get(c, c))
    return ''.join(out)


def fold(text: str) -> str:
    """The text as every marker check reads it (the module's docstring): every run of separators one space."""
    return _SEPARATORS.sub(' ', _base(text)).strip()


def _words(phrase: str) -> re.Pattern:
    letters = fold(phrase).replace(' ', '')
    return re.compile('(?<![a-z0-9])' + ' ?'.join(map(re.escape, letters)))   # starts a word; any separators, or none, between its letters


_MARKERS = tuple(_words(m) for m in MARKER_WORDS)


def holds_marker(text: str) -> bool:
    """True when the text holds anything like a marker line: five or more dashes or equals signs in a row (lookalikes too, and whatever whitespace,
    zero-width characters or marks sit between them), or any block's marker words in any variant fold() reads as them."""
    if _RUN.search(_base(text).replace(' ', '')):
        return True
    folded = fold(text)
    return any(m.search(folded) for m in _MARKERS)
