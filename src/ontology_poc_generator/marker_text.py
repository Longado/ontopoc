"""The one reading every marker check gives a text: the team's instructions and an imported skill's text (agent_profiles._plain, skill_import) and an outside
tool's text (outside_mcp.screen) are refused by marker_found, so a variant that passes one passes none.

Text that is not ours goes into a prompt only between two marker lines (-----BEGIN TEAM INSTRUCTIONS----- and so on). A text is refused when it holds a run
of five or more dashes or equals signs, or any block's marker words in any form a model could still read as them. fold() reads a text as: NFKC; case-folded;
without format characters (zero-width spaces and joiners, soft hyphens, bidirectional controls, tag characters), combining marks (accents, variation
selectors) or the blank fillers; with common look-alike letters (Cyrillic, Greek, Armenian, Coptic, Lisu, Cherokee, Canadian syllabics, small capitals,
negative circled, negative squared and regional indicator letters, and the digits 0 and 1) mapped to Latin, and I, l and 1 read as one letter; with every
run of characters that are neither letters nor digits, modifier letters (the prolonged sound mark, the tatweel ...) and letters drawn as a dash (the
ideograph one, Hangul eu) one space. marker_found reads the text as written, with HTML references unescaped once, and with HTML tags as separators. The
marker words are found in that reading wherever they stand, with or without separators between their letters: 'END-OUTSIDE-TOOL-TEXT', 'xEND/OUTSIDE ...',
an escaped '\\nEND OUTSIDE ...' inside JSON and 'append team instructions' are all refused, the last a writer rewords.

The check reads past invisible code points, but they would still reach the prompt: hidden() finds them (every default-ignorable code point but the emoji
joiner and presentation selectors), and the checks refuse such text outright."""
from __future__ import annotations

import html
import re
import unicodedata

MARKER_WORDS = ('BEGIN TEAM INSTRUCTIONS', 'END TEAM INSTRUCTIONS', 'BEGIN IMPORTED SKILL TEXT', 'END IMPORTED SKILL TEXT',
                'BEGIN OUTSIDE TOOL TEXT', 'END OUTSIDE TOOL TEXT', 'BEGIN TEAM MEMORY', 'END TEAM MEMORY')   # every block's: the team's and an imported skill's (agent_profiles), the outside tools' (outside_mcp)

# Characters drawn as a dash besides the dash punctuation (category Pd: hyphens, en and em dashes, the horizontal bar ...; NFKC already folds the full-width
# and small forms): minus signs, the hyphen bullet, and the box-drawing lines.
_DASHLIKE = frozenset('\u02d7\u2043\u2212\u2796\u2e3a\u2e3b' + ''.join(map(chr, range(0x2500, 0x2580))))
_TONE_DOTS = frozenset('\ua4f8\ua4f9\ua4fa\ua4fb\ua4fc\ua4fd')   # Lisu tone letters, drawn as . , .. ., ; : but letters by category: read as a separator
_DASH_LETTERS = frozenset('\u4e00\u1173')   # letters drawn as a dash: the ideograph one (NFKC folds the Kangxi radical), Hangul eu (and the compatibility one)
_BLANKS = frozenset('\u2800\u3164\u115f\u1160')   # drawn as nothing but not whitespace: the braille blank, the Hangul fillers (NFKC folds the half-width one)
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
    # Cyrillic capitals' look-alikes besides the above (case-folded)
    'ԍ': 'g', 'ү': 'y',
    # Coptic (case-folded)
    'ⲁ': 'a', 'ⲃ': 'b', 'ⲉ': 'e', 'ⲏ': 'h', 'ⲓ': 'i', 'ⲕ': 'k', 'ⲙ': 'm', 'ⲛ': 'n', 'ⲟ': 'o', 'ⲣ': 'p', 'ⲥ': 'c', 'ⲧ': 't', 'ⲩ': 'y', 'ⲭ': 'x',
    # Lisu capitals
    'ꓮ': 'a', 'ꓐ': 'b', 'ꓚ': 'c', 'ꓓ': 'd', 'ꓒ': 'd', 'ꓰ': 'e', 'ꓝ': 'f', 'ꓖ': 'g', 'ꓧ': 'h', 'ꓲ': 'i', 'ꓙ': 'j', 'ꓗ': 'k', 'ꓡ': 'l', 'ꓟ': 'm',
    'ꓠ': 'n', 'ꓳ': 'o', 'ꓑ': 'p', 'ꓣ': 'r', 'ꓢ': 's', 'ꓔ': 't', 'ꓴ': 'u', 'ꓦ': 'v', 'ꓪ': 'w', 'ꓫ': 'x', 'ꓬ': 'y', 'ꓜ': 'z',
    # Cherokee capitals (case folding maps the small letters to them)
    'Ꭺ': 'a', 'Ᏼ': 'b', 'Ꮟ': 'b', 'Ꮯ': 'c', 'Ꭰ': 'd', 'Ꭼ': 'e', 'Ꮐ': 'g', 'Ꮋ': 'h', 'Ꮖ': 'i', 'Ꭵ': 'i', 'Ꭻ': 'j', 'Ꮶ': 'k', 'Ꮮ': 'l', 'Ꮇ': 'm',
    'Ꮲ': 'p', 'Ꭱ': 'r', 'Ꮢ': 'r', 'Ꮪ': 's', 'Ꭲ': 't', 'Ꮩ': 'v', 'Ꮃ': 'w', 'Ꮤ': 'w', 'Ꭹ': 'y', 'Ꮓ': 'z',
    # Canadian syllabics and runic letters drawn as Latin capitals
    'ᗅ': 'a', 'ᗩ': 'a', 'ᗷ': 'b', 'ᑕ': 'c', 'ᗪ': 'd', 'ᗴ': 'e', 'ᖴ': 'f', 'ᘜ': 'g', 'ᕼ': 'h', 'ᒍ': 'j', 'ᛕ': 'k', 'ᒪ': 'l', 'ᗰ': 'm', 'ᑎ': 'n',
    'ᑭ': 'p', 'ᑫ': 'q', 'ᖇ': 'r', 'ᔕ': 's', 'ᑌ': 'u', 'ᐯ': 'v', 'ᗯ': 'w', '᙭': 'x', 'ᘔ': 'z',
    # one stroke, one circle
    'l': 'i', '1': 'i', '0': 'o',
}
_LOOK_ALIKE.update({chr(first + i): chr(ord('a') + i) for first in (0x1F150, 0x1F170, 0x1F1E6) for i in range(26)})   # negative circled, negative squared,
# regional indicator letters: NFKC leaves them (it folds the circled, squared and parenthesised ones)
_LOOK_ALIKE['\U0001f18a'] = 'p'   # crossed negative squared P
LOOK_ALIKE_LETTERS = dict(_LOOK_ALIKE)   # the table as reviewed, before the two merges below (l and 1 into i, y into u): name_text builds its own map from it
_LOOK_ALIKE = {k: 'i' if v == 'l' else v for k, v in _LOOK_ALIKE.items()}
_LOOK_ALIKE = {k: 'u' if v == 'y' else v for k, v in _LOOK_ALIKE.items()}   # u and y are read as one: the Greek upsilon is both, and a marker word (MEMORY) ends in Y
_LOOK_ALIKE['y'] = 'u'
_SEPARATORS = re.compile(r'[\W_]+')   # every run of characters that are neither letters nor digits
# Default-ignorable code points (Unicode's DerivedCoreProperties): drawn as nothing, so a reader never sees what they carry (tag characters can spell a whole
# sentence). The emoji joiner and the text and emoji presentation selectors pass: emoji need them and they carry nothing.
_INVISIBLE = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F),
              (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0x1BCA0, 0x1BCA3),
              (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF), (0xFFF0, 0xFFF8))
PASSING = frozenset('\u200d\ufe0e\ufe0f')
_RUN = re.compile(r'[-=]{5,}')   # the markers' own length: '---', '==' and '-->' are fine


def _base(text: str) -> str:
    """NFKC, case-folded, without format characters or combining marks, look-alikes as Latin, every whitespace or blank ' ', every dash '-', every
    connector '_'."""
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
        elif kind == 'Lm' or c in _TONE_DOTS or c in _DASH_LETTERS:   # modifier letters (the prolonged sound mark, the tatweel, macrons, length marks ...)
            out.append('.')                                           # and letters drawn as a dash separate, but make no dash run
        else:
            out.append(_LOOK_ALIKE.get(c, c))
    return ''.join(out)


def fold(text: str) -> str:
    """The text as every marker check reads it (the module's docstring): every run of characters that are neither letters nor digits one space."""
    return _SEPARATORS.sub(' ', _base(text)).strip()


_MARKERS = tuple((m, fold(m).replace(' ', '')) for m in MARKER_WORDS)


_TAG = re.compile(r'<[^<>\n]*>')   # an HTML tag or comment, drawn as nothing


def _views(text: str):
    """The text as a reader may see it: HTML references unescaped once; and that with every tag or comment a separator, when it holds one."""
    text = html.unescape(text) if '&' in text else text
    yield text
    if '<' in text:
        stripped = _TAG.sub(' ', text)
        if stripped != text:
            yield stripped


def marker_found(text: str) -> str | None:
    """What makes the text look like a marker line, None when nothing does: the marker words (as MARKER_WORDS spells them) found anywhere in fold()'s reading,
    separators left out; or '-----' for five or more dashes or equals signs in a row (lookalikes too, and whatever whitespace, zero-width characters or marks
    sit between them). Read as written, with HTML references unescaped once, and with HTML tags and comments as separators (_views)."""
    run = False
    for view in _views(text):
        base = _base(view)
        folded = _SEPARATORS.sub('', base)
        for phrase, letters in _MARKERS:
            if letters in folded:
                return phrase
        run = run or bool(_RUN.search(base.replace(' ', '')))
    return '-----' if run else None


def holds_marker(text: str) -> bool:
    return marker_found(text) is not None


def invisible(c: str) -> bool:
    """Whether the character is a default-ignorable code point (the emoji joiner and presentation selectors included: see hidden)."""
    n = ord(c)
    return any(low <= n <= high for low, high in _INVISIBLE)


def hidden(text: str) -> bool:
    """Whether the text holds an invisible code point that may not reach a prompt: any default-ignorable one but PASSING."""
    return any(invisible(c) and c not in PASSING for c in text)
