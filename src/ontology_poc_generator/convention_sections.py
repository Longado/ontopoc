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
_FENCE = re.compile(r'^\s*(```|~~~)')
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

    fenced = False
    for line in _body(text).split('\n'):
        if _FENCE.match(line):
            fenced = not fenced
        found = None if fenced else _HEADING.match(line)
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


def terms(question: str, sc: dict) -> list[str]:
    """The query's words: the question's, and for each type or property of the scope the question mentions (by either name) the words of both its names."""
    folded = question.lower()
    names = []
    for key, entry in (sc.get('types') or {}).items():
        content = entry['content']
        for pair in [(content.get('name'), key)] + [(p.get('name') or p.get('column'), p.get('column')) for p in content.get('properties') or []]:
            pair = [n for n in dict.fromkeys(pair) if isinstance(n, str) and n]
            if any(n.lower() in folded for n in pair):
                names += pair
    return [*_words(question), *(w for n in names for w in _words(n.replace('_', ' ')))]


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
        cited += [{'skill': skill['name'], 'file': s['path'], 'heading': s['heading']} for s in picked]
        if picked:
            shown.append({**skill, 'files': [{'path': s['path'], 'text': s['text']} for s in picked]})
    version = f'{profile["prompt_version"]}+{VERSION}' if cut else profile['prompt_version']
    return {**profile, 'block': agent_profiles.prompt_block(profile['content'], shown), 'prompt_version': version, 'said': {**profile['said'], 'cited': cited}}
