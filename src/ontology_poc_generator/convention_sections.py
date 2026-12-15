"""Stage 4.4: imported convention files, split into sections and retrieved per question.

A skill folder imported onto an agent profile (skill_import) used to go into every prompt whole. A skill bigger than WHOLE_UNDER characters is now cut into
sections (at its headings, or every SECTION_CHARS characters where a file has none, or where one section is longer), and for each question only the sections
that bear on it go into the prompt. Retrieval is code and nothing else, no model and no embedding: BM25 (k1 1.5, b 0.75) over the question's words plus the
names (display and English) of the types and properties the question mentions, deterministic, so the same question gives the same sections. A section scores
only for a word it shares with the query; one under MIN_RATIO of the best score is left out, and at most TOP sections go in, in the files' own order, together
at most skill_import.MAX_CHARS characters per skill, the cap a whole skill had. A skill of WHOLE_UNDER characters or less goes in whole, as it always did.

The text of a section is a piece of a file that skill_import already checked (no marker lines, no control characters), so the block it goes into
(agent_profiles._skill_block) is as safe as before. The answer names every section used: its skill, file and heading (`cited`, with the answer's profile)."""
from __future__ import annotations

import math
import re

from ontology_poc_generator.skill_import import MAX_CHARS

SECTION_CHARS = 1500    # the most one section holds: a longer one is cut here
WHOLE_UNDER = 2000      # a skill of this many characters or fewer goes in whole
TOP = 4                 # sections per skill
MIN_RATIO = 0.3         # a section scoring under this share of the best one is left out
K1, B = 1.5, 0.75
VERSION = 'skill_sections.v1'   # added to the prompt version when a skill was cut

_HEADING = re.compile(r'^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$')
_OPEN = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')   # a fence opens on three or more of one character; a backtick fence's own line holds no backtick after it
_CLOSE = re.compile(r'^ {0,3}(`{3,}|~{3,})[ \t]*$')
_STOP = frozenset('a an and are as at be by do does for from how in is it many much of on or the to was were what when where which who why with'.split())


def _body(text: str) -> str:
    """The file without its front matter (a leading block between two lines of three dashes): the skill's name and description are told apart already."""
    lines = text.split('\n')
    if lines and lines[0].strip() == '---':
        for i in range(1, len(lines)):
            if lines[i].strip() == '---':
                return '\n'.join(lines[i + 1:])
    return text


def split(path: str, text: str) -> list[dict]:
    """The sections of one file, in order: [{'path', 'heading', 'text'}]. A heading line starts a section (and is its first line); text before the first heading
    is a section of its own with an empty heading; a heading with nothing under it holds none; a section over SECTION_CHARS is cut there. A heading inside a code
    fence cuts nothing."""
    sections, state = [], {'heading': '', 'lines': []}

    def close():
        text = '\n'.join(state['lines']).strip()
        if text and not (state['heading'] and text == state['lines'][0].strip()):
            sections.extend({'path': path, 'heading': state['heading'], 'text': text[i:i + SECTION_CHARS]} for i in range(0, len(text), SECTION_CHARS))

    fence = None   # (character, length) of the open fence
    for line in _body(text).split('\n'):
        if fence:
            closing = _CLOSE.match(line)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= fence[1]:
                fence = None
            state['lines'].append(line)
            continue
        opening = _OPEN.match(line)
        if opening and not (opening.group(1)[0] == '`' and '`' in opening.group(2)):
            fence = (opening.group(1)[0], len(opening.group(1)))
            state['lines'].append(line)
            continue
        found = _HEADING.match(line)
        if found:
            close()
            state['heading'], state['lines'] = found.group(2).strip(), [line]
        else:
            state['lines'].append(line)
    close()
    return sections


def _words(text: str) -> list[str]:
    """Latin words (lower case, a plural s taken off) and, of each run of Chinese characters, its pairs of neighbours (a lone character on its own)."""
    out = []
    for word in re.findall(r'[a-z0-9]+', text.lower()):
        if len(word) >= 2 and word not in _STOP:
            out.append(word[:-1] if len(word) > 3 and word.endswith('s') and not word.endswith('ss') else word)
    for run in re.findall(r'[一-鿿]+', text):
        out += [run[i:i + 2] for i in range(len(run) - 1)] if len(run) > 1 else [run]
    return out


def _mentions(question: str, name: str, plural: bool = False) -> bool:
    """Whether the question names this: a Chinese name anywhere in it, any other name only as a whole word (an underscore reads as a space on both sides), so
    a short name such as `id` is not found inside `valid`. `plural`: also its plural (retrieval keeps the exact word; the check on what a reader may not read is wider)."""
    name = name.lower().replace('_', ' ').strip()
    if not name:
        return False
    if not plural and re.search(r'[\u4e00-\u9fff]', name):
        return name in question
    if not plural:
        return re.search(rf'(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])', question) is not None
    # the wider reading for what a reader may not read: a hyphen, an underscore or a run of spaces is one space (in a Chinese name too), a plural is -s, -es, or
    # -ies after a consonant and y, and a name kept in the plural is found in the singular
    flat = lambda text: re.sub(r'[-_\s]+', ' ', text)
    name, question = flat(name), flat(question)
    if re.search(r'[\u4e00-\u9fff]', name):
        return name in question
    forms = {name}
    if name.endswith('ies') and len(name) > 4:
        forms.add(name[:-3] + 'y')
    if name.endswith('es') and len(name) > 3:
        forms.add(name[:-2])
    if name.endswith('s') and not name.endswith('ss') and len(name) > 3:
        forms.add(name[:-1])
    stems = [re.escape(f[:-1]) + '(?:y|ies)' if re.search(r'[^aeiou ]y$', f) else re.escape(f) + '(?:e?s)?' for f in sorted(forms)]
    return re.search(rf'(?<![a-z0-9])(?:{"|".join(stems)})(?![a-z0-9])', question) is not None


def terms(question: str, sc: dict) -> list[str]:
    """The query's words: the question's, and for each type or property of the scope the question mentions (by either name) the words of both its names."""
    folded = question.lower().replace('_', ' ')
    names = []
    for key, entry in (sc.get('types') or {}).items():
        content = entry['content']
        for pair in [(content.get('name'), key)] + [(p.get('name'), p.get('column')) for p in content.get('properties') or []]:
            pair = [n for n in dict.fromkeys(pair) if isinstance(n, str) and n]
            if any(_mentions(folded, n) for n in pair):
                names += pair
    return [*_words(question), *(w for n in names for w in _words(n.replace('_', ' ')))]


def cites(skill: str, sections: list[dict]) -> list[dict]:
    """The citations of these sections: each (file, heading) once, however many chunks of it went in."""
    seen = dict.fromkeys((s['path'], s['heading']) for s in sections)
    return [{'skill': skill, 'file': path, 'heading': heading} for path, heading in seen]


def select(sections: list[dict], query: list[str], cap: int = MAX_CHARS) -> list[dict]:
    """The sections that bear on the query: BM25, the best TOP not under MIN_RATIO of the first, within `cap` characters, in the order they were given."""
    if not sections or not query:
        return []
    docs = [_words(f'{s["heading"]} {s["text"]}') for s in sections]
    average = sum(len(d) for d in docs) / len(docs) or 1
    frequency = {w: sum(1 for d in docs if w in d) for w in set(query)}
    scores = []
    for index, d in enumerate(docs):
        score = 0.0
        for w in set(query):
            tf = d.count(w)
            if tf:
                idf = math.log(1 + (len(docs) - frequency[w] + 0.5) / (frequency[w] + 0.5))
                score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * len(d) / average))
        scores.append((score, index))
    ranked = sorted((x for x in scores if x[0] > 0), key=lambda x: (-x[0], x[1]))
    chosen, used = [], 0
    for score, index in ranked:
        if score < ranked[0][0] * MIN_RATIO or len(chosen) == TOP or used + len(sections[index]['text']) > cap:
            continue
        chosen.append(index)
        used += len(sections[index]['text'])
    return [sections[i] for i in sorted(chosen)]


def retrieved(profile: dict, question: str, sc: dict) -> dict:
    """The profile (agent_profiles.for_asking) with its block cut to this question: each imported skill over WHOLE_UNDER characters gives only the sections
    that bear on it, a smaller one goes in whole. `said` gains `cited`: [{skill, file, heading}] of every section that went in (a skill given whole: each of
    its files, with the heading of its first section). A profile with no imported skill is returned as it was."""
    from ontology_poc_generator import agent_profiles
    skills = profile['content'].get('imported') or []
    if not skills:
        return profile
    query, shown, cited, cut = terms(question, sc), [], [], False
    for skill in skills:
        if sum(len(f['text']) for f in skill['files']) <= WHOLE_UNDER:
            shown.append(skill)
            for f in skill['files']:
                first = split(f['path'], f['text'])
                cited.append({'skill': skill['name'], 'file': f['path'], 'heading': first[0]['heading'] if first else ''})
            continue
        cut = True
        picked = select([s for f in skill['files'] for s in split(f['path'], f['text'])], query)
        cited += cites(skill['name'], picked)
        if picked:
            shown.append({**skill, 'files': [{'path': s['path'], 'text': s['text']} for s in picked]})
    version = f'{profile["prompt_version"]}+{VERSION}' if cut else profile['prompt_version']
    return {**profile, 'block': agent_profiles.prompt_block(profile['content'], profile.get('library') or (), shown), 'prompt_version': version, 'said': {**profile['said'], 'cited': cited}}
