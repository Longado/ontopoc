"""A requirement document's new version, clause by clause (Definition A, P0.5): which numbered clauses changed and how, what that reaches, and who must look.

No model is asked anywhere here: clauses are found, matched and classed by code, from the document's own text.

- Every new version of a cited document sends back every rule item and cited rule that cites it (D24, which replaces D22.6: whether a citation still stands
  is not decided from the text, since a clause's meaning depends on context with no clear boundary). Re-confirming stays a person's act, through the confirm
  path. The walk does not decide; it says where to look first.
- A numbered clause runs from its own number to the next number read at the start of a paragraph ("R4.1", "4.1.2", "DS-1", "REQ-001", "1.", "1)", "(a)",
  "§4.2", with an optional ":"; _LABEL): every sentence, paragraph, list line and heading after it is part of it (clauses). A rule item points at the sentence
  it quotes (its anchor, rule_items.anchor); found in the old version, that sentence gives the clause it belongs to. Each sent-back item is labelled "clause
  changed" (its clause's words changed, or it is gone or cannot be found) or "clause unchanged" (the same words, renumbered or not: the document changed around
  it), with also_at when its old words are now also under another number (_label). Every version's text is kept for this (document_answers.version_passages);
  only the current one is indexed for answers.
- The diff of two versions pairs their clauses: the same number (when it is once in each: value only when nothing but numbers differ, structural otherwise),
  then the same words (renumbered), then the same words but for numbers; what is left was removed or added. Text outside numbered clauses (a title, an
  introduction) is reported apart.
- The walk lists, for the reader: the changed clauses; the sent-back rule items (all those citing an earlier version of the document), clause changed first;
  the siblings of each condition of a clause-changed item in its all/any group, all of them for a structural change, each flagged "its negative may flip" (an any-group: a negative that held
  every branch false may now meet the new or changed one; an all-group: a negative's positive may no longer hold); the items that refer or link to a clause-changed one,
  and to those, to the end however deep (each once, at its smallest depth; an item already listed is not followed again, and the walk stops when a level adds nothing; no cap, so nothing is
  left unlisted: referrers), with their depth;
  the conflict pairs added and removed among state rules (two rules that set one output to two values when their conditions can hold together), the touched ones read as if only the number changed where that is certain (a value change whose old number is in exactly one field), left out
  otherwise. Then the items that may copy an old value with no reference (copies): a rule item, in this document or another, whose conditions hold a threshold
  on the same vocabulary and term with the old number of a changed threshold, under any comparison, that does not cite the changed clause and is not reached
  by reference; listed in tiers with its state, never sent back (D24), and "copy check not run" with why when the old number cannot be placed for certain.
  It ends with one packet per confirmer (notices.packets): the part of the walk on the items that person may confirm, or confirmed last.
- History: approving a version records each changed clause, old and new, with who approved which version (doc_clause_change), read back after it is written.

Who sees what (D-2): the walk of a document is for whoever may read it (a viewer: a confirmed one, not kept for builders); its items, siblings, referrers,
conflict pairs, copies, counts and packets hold only rule items the reader may see (rule_items.visible), and a viewer is shown no packet."""
from __future__ import annotations

import json
import re
import sys
import unicodedata

from ontology_poc_generator import document_answers, rule_items
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import _content, element_row

CHANGE_KINDS = ('renumber', 'value', 'structural', 'removed', 'added')
_NUMBER = re.compile(r'\d+(?:\.\d+)?')
# A clause's own number, as the walk reads it: wider than the one item ids are made with (rule_items._CLAUSE_LABEL, left as it is so ids do not change):
# "R4.1", "4.1.2", "DS-1", "REQ-001", "1." "4.2)", "(a)", "§4.2", "§ 4.2", each with an optional letter after it ("R1.1a") and an optional ":".
_LABEL = re.compile(r'((?:[A-Z]{1,5}-\d+(?:\.\d+)*|[A-Z]{1,3}\d+(?:\.\d+)*|\d+(?:\.\d+)+|\d+(?:\.\d+)*[.)]|\([a-z0-9]+\)|§\s?\d+(?:\.\d+)*)[a-z]?):?\s+')
_CHANGES = '''CREATE TABLE IF NOT EXISTS doc_clause_change (
    id INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL, version INTEGER NOT NULL, from_n INTEGER, to_n INTEGER, kind TEXT NOT NULL,
    old_label TEXT, old_text TEXT, new_label TEXT, new_text TEXT, approved_by TEXT, approved_by_user_id INTEGER, approved_at TEXT NOT NULL)'''
_RECORD_FIELDS = ('document', 'version', 'from_n', 'to_n', 'kind', 'old_label', 'old_text', 'new_label', 'new_text', 'approved_by', 'approved_by_user_id', 'approved_at')


class WalkRefused(ValueError):
    """A change-walk request that cannot be served: str() says why, in the asker's language; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- clauses -----------------------------------------------------------------------------------------------------------------------------------------

def _clause_at(text: str, at: int, end: int) -> str:
    """The clause of `text` that holds text[at:end] (rule_items.clause_of, for any occurrence and not only the first)."""
    ends = [m.end() for m in rule_items._CLAUSE_END.finditer(text)]
    start = max([e for e in ends if e <= at], default=0)
    stop = min([e for e in ends if e >= end], default=len(text))
    return text[start:stop].strip()


def _parts(clause: str) -> tuple[str | None, str]:
    """(the clause's own number or None, its words as the anchor reads them: no number, NFKC, spacing collapsed, case folded)."""
    text = unicodedata.normalize('NFKC', clause).strip()
    found = _LABEL.match(text)
    return (found.group(1) if found else None), re.sub(r'\s+', ' ', text[found.end():] if found else text).casefold().strip()


def _skeleton(body: str) -> str:
    return _NUMBER.sub('#', body)


def _starts_paragraph(passage: dict) -> bool:
    """Whether a passage is the start of a paragraph: a long paragraph is kept in parts, and only its first part starts it."""
    where = passage.get('where') or ''
    if 'part' not in where and '部分' not in where:
        return True
    found = re.search(r'(\d+)\s*(?:部分)?$', where)
    return found is None or found.group(1) == '1'


def _marks(passages: list[dict]) -> list[tuple[int, int, str]]:
    """(passage index, offset, number) of every clause number the walk can read: only at the start of a paragraph. Nothing else ends a clause: not a sentence
    that starts like a number ("IP67 pumps ...", "R1.3 overrides ..."), a line without a full stop, a list line or a guessed heading."""
    out = []
    for n, p in enumerate(passages):
        if not _starts_paragraph(p):
            continue
        at = len(p['text']) - len(p['text'].lstrip())
        found = _LABEL.match(p['text'], at)
        if found:
            out.append((n, at, found.group(1)))
    return out


def _cut(passages: list[dict], start: tuple[int, int], end: tuple[int, int] | None, label: str | None) -> dict | None:
    """The text from `start` to `end` (passage index, offset; None: the end of the document) as one clause."""
    pieces, texts = [], []
    last = end[0] if end is not None else len(passages) - 1
    for n in range(start[0], last + 1):
        text = passages[n]['text']
        a = start[1] if n == start[0] else 0
        b = end[1] if end is not None and n == end[0] else len(text)
        raw = text[a:b]
        piece = raw.strip()
        if piece:
            at = a + len(raw) - len(raw.lstrip())
            pieces.append((passages[n]['id'], at, at + len(piece)))
            texts.append(piece)
    joined = '\n\n'.join(texts)
    if not any(ch.isalnum() for ch in joined):
        return None
    where = next(p['where'] for p in passages if p['id'] == pieces[0][0])
    return {'passage': pieces[0][0], 'where': where, 'label': label, 'start': start, 'text': joined, 'body': _parts(joined)[1], 'pieces': pieces}


def clauses(passages: list[dict]) -> list[dict]:
    """The clauses of these passages, in order. A numbered clause runs from its number to the next number the walk can read (_marks), taking in every sentence,
    paragraph, list line and heading after it; the text before the first number is one clause without a number. Each: {'passage' (where it starts), 'where',
    'label', 'start', 'text' (a paragraph break between paragraphs), 'body' (_parts), 'pieces': [(passage, start, end)]}."""
    marks = _marks(passages)
    out = []
    if passages and (not marks or marks[0][:2] != (0, 0)):
        lead = _cut(passages, (0, 0), marks[0][:2] if marks else None, None)
        if lead is not None:
            out.append(lead)
    for k, (n, at, label) in enumerate(marks):
        found = _cut(passages, (n, at), marks[k + 1][:2] if k + 1 < len(marks) else None, label)
        if found is not None:
            out.append(found)
    return out


def span_of(passages: list[dict], document: str, anchor: str, quote) -> dict | None:
    """The clause (clauses()) that holds the cited sentence: the sentence with this anchor with the quote word for word in it, when exactly one place has it;
    None when none does or more than one (then which one is meant cannot be told)."""
    if not isinstance(quote, str) or not quote or not anchor:
        return None
    hits = []
    for n, p in enumerate(passages):
        at = p['text'].find(quote)
        while at >= 0:
            if rule_items.anchor(document, _clause_at(p['text'], at, at + len(quote))) == anchor:
                hits.append((n, at))
            at = p['text'].find(quote, at + 1)
    if len(hits) != 1:
        return None
    owner = max((m[:2] for m in _marks(passages) if m[:2] <= hits[0]), default=(0, 0))
    return next((c for c in clauses(passages) if c['start'] == owner), None)


def _label(changed: list[dict], old: list[dict] | None, document: str, anchor, quote) -> dict:
    """How the walk labels a sent-back item (D24: every item citing a new version goes back; this only says why to look):
    {'label': 'clause_changed' (its own clause's words changed, or it is gone, or it cannot be found in the old text) or 'clause_unchanged' (its words are the
    same, renumbered or not: the document changed around it), 'change': the kind of its clause's change (renumber, value, structural, removed, unmatched,
    unanchored) or None, and 'also_at' when its old words are now also under another number}."""
    own = span_of(old, document, anchor, quote) if old is not None else None
    if own is None:
        return {'label': 'clause_changed', 'change': 'unmatched' if old is not None else 'unanchored'}
    change = next((d for d in changed if d['old'] is not None and d['old']['pieces'] == own['pieces']), None)
    if change is None or change['kind'] == 'renumber':
        return {'label': 'clause_unchanged', 'change': change and change['kind']}
    return {'label': 'clause_changed', 'change': change['kind'], **({'also_at': change['also_at']} if change.get('also_at') else {})}


def clause_label(old: list[dict], new: list[dict], document: str, anchor, quote) -> dict:
    """_label for one item between two versions' passages (the walk works out the diff once for all items)."""
    return _label(diff(clauses(old), clauses(new)), old, document, anchor, quote)


def kind_of(old: str | None, new: str | None) -> str:
    """How one clause changed between two versions: renumber, value, structural, removed or added ('same' when it did not)."""
    if old is None:
        return 'added'
    if new is None:
        return 'removed'
    (a_label, a_body), (b_label, b_body) = _parts(old), _parts(new)
    if a_body == b_body:
        return 'same' if a_label == b_label else 'renumber'
    return 'value' if _skeleton(a_body) == _skeleton(b_body) else 'structural'


def diff(old: list[dict], new: list[dict]) -> list[dict]:
    """The changes between two versions' clauses (clauses()), in the order of the old text (an added clause after the one before it): {'kind', 'old', 'new'}, each
    side the clause or None, and 'also_at' on a changed clause whose old words are now also under another number. Paired first by the same number (when it is
    once in each), then by the same words (renumbered when the number differs), then by the same words but for numbers."""
    left_old, left_new = list(range(len(old))), list(range(len(new)))
    paired: list[tuple[int, int]] = []

    def pair(key):
        index: dict = {}
        for j in left_new:
            k = key(new[j])
            if k is not None:
                index.setdefault(k, []).append(j)
        for i in list(left_old):
            k = key(old[i])
            if k is not None and index.get(k):
                j = index[k].pop(0)
                paired.append((i, j))
                left_old.remove(i)
                left_new.remove(j)

    def once(spans):
        labels = [c['label'] for c in spans if c['label'] is not None]
        return {label for label in labels if labels.count(label) == 1}
    unique = once(old) & once(new)
    pair(lambda c: c['label'] if c['label'] in unique else None)
    pair(lambda c: c['body'])
    pair(lambda c: _skeleton(c['body']))
    out = []
    for i, j in paired:
        kind = kind_of(old[i]['text'], new[j]['text'])
        if kind != 'same':
            change = {'kind': kind, 'old': old[i], 'new': new[j]}
            also = [c['label'] for c in new if c is not new[j] and c['body'] == old[i]['body']] if kind in ('value', 'structural') else []
            if also:
                change['also_at'] = also
            out.append((i, j, change))
    out += [(i, -1, {'kind': 'removed', 'old': old[i], 'new': None}) for i in left_old]
    after = {j: max([i for i, jj in paired if jj < j], default=-1) for j in left_new}
    out += [(after[j] + 0.5, j, {'kind': 'added', 'old': None, 'new': new[j]}) for j in left_new]
    return [c for _, _, c in sorted(out, key=lambda t: (t[0], t[1]))]


def _side(c: dict | None) -> dict | None:
    return None if c is None else {'label': c['label'], 'text': c['text'], 'where': c['where']}


def _shown_change(c: dict) -> dict:
    return {'kind': c['kind'], 'old': _side(c['old']), 'new': _side(c['new']), **({'also_at': c['also_at']} if c.get('also_at') else {})}


# --- versions ---------------------------------------------------------------------------------------------------------------------------------------

def _sha(content_json: str | None) -> str | None:
    try:
        return json.loads(content_json).get('sha256') if content_json else None
    except (ValueError, AttributeError):
        return None


def confirmed_sha(conn, document: str) -> str | None:
    """The file fingerprint of the document as it was last confirmed (None when it never was)."""
    found = conn.execute('SELECT content_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (document,)).fetchone()
    return _sha(found[0]) if found else None


def _text(conn, document: str, sha256, cache: dict | None = None) -> list[dict] | None:
    """The passages of the document's version with this fingerprint: the current ones when it is the current file, else the kept ones (None when not kept).
    `cache`: kept for one request, which may ask for the same text once per item."""
    key = (document, sha256)
    if cache is not None and key in cache:
        return cache[key]
    row = element_row(conn, document)
    if row is not None and sha256 is not None and _content(row).get('sha256') == sha256:
        found = document_answers._passages(conn, document)
    else:
        found = document_answers.version_passages(conn, document, sha256)
    if cache is not None:
        cache[key] = found
    return found


# --- what a change reaches ------------------------------------------------------------------------------------------------------------------------------

def _leaves(node, path: str):
    """(path, container, key, value) of every number, and every text that is a number, in a condition or a result."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _leaves(v, f'{path}.{k}') if isinstance(v, (dict, list)) else ([(f'{path}.{k}', node, k, v)] if _numeric(v) is not None else [])
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _leaves(v, f'{path}[{i}]') if isinstance(v, (dict, list)) else ([(f'{path}[{i}]', node, i, v)] if _numeric(v) is not None else [])


def _numeric(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        return float(value)
    return None


def _written(old, number: str):
    """`number` written the way the field held its old value: text stays text, a number stays a number."""
    if isinstance(old, str):
        return number
    value = float(number)
    return int(value) if value.is_integer() else value


def projected(content: dict, old: str, new: str) -> tuple[dict | None, list[str]]:
    """(the item as it would read if only the numbers of its clause changed, the paths of the fields changed) for a value change; (None, []) when that is not
    certain: an old number found in no field or in more than one."""
    a, b = _NUMBER.findall(_parts(old)[1]), _NUMBER.findall(_parts(new)[1])
    if len(a) != len(b):
        return None, []
    copy = json.loads(json.dumps({k: content.get(k) for k in ('when', 'then')}))
    leaves = list(_leaves(copy['when'], 'when')) + list(_leaves(copy['then'], 'then'))
    changed = []
    for was, now in {(x, y) for x, y in zip(a, b) if float(x) != float(y)}:
        hits = [leaf for leaf in leaves if _numeric(leaf[3]) == float(was)]
        if len(hits) != 1:
            return None, []
        path, container, key, value = hits[0]
        container[key] = _written(value, now)
        changed.append(path)
    return {**content, **copy}, sorted(changed)


def _groups(node, path: str):
    """(path of the group, all or any, its members' paths, its members) of every group in a condition."""
    if isinstance(node, dict) and len(node) == 1 and next(iter(node)) in ('all', 'any'):
        how, members = next(iter(node.items()))
        paths = [f'{path}.{how}[{i}]' for i in range(len(members))]
        yield path, how, paths, members
        for p, m in zip(paths, members):
            yield from _groups(m, p)


def siblings(item_id: str, content: dict, kind: str, changed: list[str] | None, states) -> list[dict]:
    """The members of the item's all/any groups whose negative may flip: beside each changed member for a value change read for certain (`changed`: the
    changed fields' paths), every member for any other change but a removal (the item then has no clause left to read)."""
    if kind == 'removed' or not content.get('when'):
        return []
    out = []
    for _, how, paths, members in _groups(content['when'], 'when'):
        if changed is not None:
            hit = [p for p in paths if any(c == p or c.startswith(p + '.') or c.startswith(p + '[') for c in changed)]
            if not hit:
                continue
            flagged = [(p, m) for p, m in zip(paths, members) if p not in hit]
        else:
            flagged = list(zip(paths, members))
        for p, m in flagged:
            said = rule_items._says_group(m, states, True) if 'all' in m or 'any' in m else rule_items._says_condition(m, states)
            out.append({'item': item_id, 'clause': content.get('clause'), 'path': p, 'group': how, 'says': said, 'may_flip': 'negative'})
    return out


def _targets(content: dict) -> list[tuple[str, str]]:
    """(target, how) of what an item refers to (refers_to, released) or links to (the link's kind)."""
    found: list[tuple[str, str]] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get('form') in rule_items.REFERENCES:
                found.append((node['item'], node['form']))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk([content.get('when'), content.get('then')])
    found += [(link['to'], link['kind']) for link in content.get('links') or []]
    return list(dict.fromkeys(found))


def referrers(touched: list[str], items: dict[str, dict], order) -> list[dict]:
    """The items that refer or link to a touched one, and to those, breadth first and to the end, however deep: {'id', 'clause', 'via', 'of', 'depth'}. Each
    item once, at its smallest depth, by the first path found at that depth: the level before is read in the order its items were listed (the touched ones as
    given), and each one's referrers in `order`. An item already listed is not followed again, and the walk stops when a level adds nothing (so a cycle ends
    it); a touched item is never its own referrer.
    No bound: measured on invented workspaces (5,000 items in a chain, or 5,000 referring to one item) it takes milliseconds; it holds one entry per reference."""
    by_target: dict[str, list[tuple[str, str]]] = {}
    pairs: set[tuple[str, str]] = set()
    for source in sorted(items, key=order):
        for target, via in _targets(items[source]):
            if (target, source) not in pairs:   # one path per item and target: the first way it refers or links
                pairs.add((target, source))
                by_target.setdefault(target, []).append((source, via))
    out, seen, level, depth = [], set(touched), list(touched), 0
    while level:
        depth += 1
        nxt = []
        for target in level:
            for source, via in by_target.get(target, []):
                if source not in seen:
                    seen.add(source)
                    nxt.append(source)
                    out.append({'id': source, 'clause': items[source].get('clause'), 'via': via, 'of': target, 'depth': depth})
        level = nxt
    return out


# --- copies of a changed value ------------------------------------------------------------------------------------------------------------------------------

COPY_NOT_RUN = ('no_item', 'not_certain', 'not_a_threshold', 'not_numbered')
COPIES_LISTED = 200   # copies listed in a walk and in each packet; the rest are counted (copies_more)
COPY_SOURCES_LISTED = 5   # changed items named on one copy; the rest are counted (of_more)
# What _NUMBER cannot read for certain: a sign before a number ("-5" reads as 5; also a dash or hyphen used as the minus, U+2010 to U+2015, U+FE63, U+FF0D), a
# thousands separator or a decimal comma ("1,012", "32,5", and "1 012" with a space, a no-break, figure, thin or narrow no-break space, also at the end of a
# sentence or with decimals: "1 012.", "1 012.5") and a clock time ("17:00"), each read as two numbers. A hyphen or dash inside a clause number ("DS-1",
# "DS–1") or a range ("5–10") follows a letter or digit and is no sign.
_UNSURE_NUMBER = re.compile(r'(?<!\w)[-+\u2010-\u2015\u2212\ufe63\uff0d]\s?\d|\d[,:]\d|(?<![\d.])\d{1,3}(?:[ \u00a0\u2007\u2009\u202f]\d{3})+(?!\d)')
_QUOTED_NUMBER = re.compile(r'(?<![\w.])([-\u2212]?)(\d+(?:\.\d+)?)')   # a number a quote states, with its sign; not the digits of a clause number ("D1.1")


def _thresholds(node, path: str):
    """(path of its value, the threshold) of every threshold in a condition: inside all/any groups, a negation and what a duration lasts."""
    if isinstance(node, dict):
        if len(node) == 1 and next(iter(node)) in ('all', 'any'):
            how, members = next(iter(node.items()))
            for i, member in enumerate(members or []):
                yield from _thresholds(member, f'{path}.{how}[{i}]')
        elif node.get('form') == 'threshold':
            yield f'{path}.value', node
        elif node.get('form') in ('not', 'duration'):
            yield from _thresholds(node.get('of'), f'{path}.of')


def _readable(node: dict) -> bool:
    """Whether a threshold can be compared: a term, a comparison and a number (validation makes them so; anything else is skipped, never raised)."""
    op = node.get('op')
    return isinstance(node.get('term'), str) and isinstance(op, str) and op in rule_items.OPS and _numeric(node.get('value')) is not None


def copy_count(found: list[dict]) -> int:
    """How many items may copy: one item copying two numbers is one (the screen says items)."""
    return len({c['id'] for c in found})


def copy_sources(pairs: list, unit_of) -> tuple[list[dict], list[dict]]:
    """(sources, not_run) of the copy check. `pairs`: (item id, its content, the numbered value change of the clause it cites), or (None, None, change) for a
    value change no item reads. Each changed field that is a threshold's value in the item's conditions is one source: {item, clause, label, vocabulary, term,
    unit (the vocabulary's: unit_of(content, term)), op, old, new, path}. A clause that gives no source is not run, once, with why: no_item (no item reads it,
    so its term is unknown), not_certain (the old number is in no field of the item or in more than one: projected; or the clause holds a number the walk
    cannot read for certain, _UNSURE_NUMBER; or the threshold cannot be compared), not_a_threshold (what changed is not a threshold's value, e.g. a code),
    not_numbered (the change is outside numbered clauses: named by where it is, as its clause has no number). Nothing is guessed from the number alone."""
    sources, why_not, order = [], {}, []
    for element_id, content, change in pairs:
        label = change['old']['label'] if change['old']['label'] is not None else change['new']['label']
        if label is None:   # text outside numbered clauses: named by where it is
            label = (change['old'] or change['new']).get('where') or ''
            why_not[label] = 'not_numbered'
        if label not in order:
            order.append(label)
        if why_not.get(label) == 'not_numbered':
            continue
        if element_id is None:
            why_not.setdefault(label, 'no_item')
            continue
        if any(_UNSURE_NUMBER.search(_parts(change[side]['text'])[1]) for side in ('old', 'new')):
            why_not.setdefault(label, 'not_certain')
            continue
        reading, paths = projected(content, change['old']['text'], change['new']['text'])
        if reading is None:
            why_not.setdefault(label, 'not_certain')
            continue
        before = dict(_thresholds(content.get('when'), 'when'))
        after = dict(_thresholds(reading.get('when'), 'when'))
        found = [p for p in paths if p in before]
        if len(found) < len(paths):
            why_not.setdefault(label, 'not_a_threshold')
        if any(not _readable(before[p]) for p in found):
            why_not.setdefault(label, 'not_certain')
            found = [p for p in found if _readable(before[p])]
        for path in found:
            node = before[path]
            sources.append({'item': element_id, 'clause': content.get('clause'), 'label': label, 'vocabulary': content.get('vocabulary'), 'term': node['term'],
                            'unit': unit_of(content, node['term']), 'op': node['op'], 'old': node['value'], 'new': after[path]['value'], 'path': path})
    given = {s['label'] for s in sources}
    return sources, [{'clause': label, 'why': why_not[label]} for label in order if label not in given and label in why_not]


def _names(quote, label) -> bool:
    """Whether the quote names the clause's number as a whole token ("per D1.1", not "D1.10" or "D1.1.2")."""
    if not isinstance(quote, str) or not label:
        return False
    return re.search(rf'(?<![A-Za-z0-9.]){re.escape(label)}(?![A-Za-z0-9]|\.\d)', quote) is not None


def copies(sources: list[dict], items: dict[str, dict], skip: set, order) -> list[dict]:
    """The items outside `skip` (and never a source itself) whose conditions hold a threshold, anywhere, on a source's vocabulary and term with its old number,
    compared as a number, under any comparison: they may copy the old value, with no reference between them. One entry per item and old number of a term,
    naming every source with that number (`of`, in `order`; so the list grows with the items, not with items times sources): {id, clause, document, term, unit,
    op, old, path, tier, names_clause, states_number, of}. Tier 1: the item's quote names a changed clause; 2: a source has the same comparison; 3: none does.
    names_clause, and states_number (its quote holds the old number), are kept as flags. Sorted (tier, order(id), path). copy_listing says them."""
    if not sources:
        return []
    left_out = set(skip) | {s['item'] for s in sources}
    by_number: dict[tuple, list] = {}
    for s in sorted(sources, key=lambda s: order(s['item'])):
        by_number.setdefault((s['vocabulary'], s['term'], float(s['old'])), []).append(s)
    out = []
    for element_id, content in items.items():
        if element_id in left_out or not content.get('when'):
            continue
        quote = content.get('quote') if isinstance(content.get('quote'), str) else ''
        done = set()
        for path, node in _thresholds(content['when'], 'when'):
            key = (content.get('vocabulary'), node.get('term'), _numeric(node.get('value')))
            if not _readable(node) or key in done or key not in by_number:
                continue
            done.add(key)   # its first threshold with this number; another number is its own entry
            of = by_number[key]
            named = {s['item'] for s in of if s['label'] and s['label'] in quote and _names(quote, s['label'])}
            tier = 1 if named else 2 if any(s['op'] == node['op'] for s in of) else 3
            out.append({'id': element_id, 'clause': content.get('clause'), 'document': content.get('document'), 'term': node['term'], 'unit': of[0]['unit'],
                        'op': node['op'], 'old': of[0]['old'], 'path': path, 'tier': tier, 'names_clause': bool(named),
                        'states_number': any(float(n) * (-1 if sign else 1) == float(of[0]['old']) for sign, n in _QUOTED_NUMBER.findall(quote)),
                        'of': of, '_named': named, '_rank': order(element_id)})
    return sorted(out, key=lambda c: (c['tier'], c['_rank'], c['path']))


def copy_listing(entries: list[dict], order=None, mine=None, seen=None) -> tuple[list[dict], int, int]:
    """(listed, more, items): the copies (copies()) as a reader is shown them. `mine`: only these copies (a packet: the person's own); `seen`: only the sources
    in it (what the person may see), a copy with none of them left is dropped and not counted, and its tier is read again from the sources left. At most
    COPIES_LISTED are listed, each naming at most COPY_SOURCES_LISTED sources ({item, clause, op, new, tier}, of_more: the rest); `more` counts the copies not
    listed, `items` the different items among all of them."""
    kept = []
    for n, e in enumerate(entries):
        if mine is not None and e['id'] not in mine:
            continue
        of = e['of'] if seen is None else [s for s in e['of'] if s['item'] in seen]
        if not of:
            continue
        tiers = [1 if s['item'] in e['_named'] else 2 if s['op'] == e['op'] else 3 for s in of]
        kept.append((min(tiers), order(e['id']) if order else e['_rank'], e['path'], n, e, of, tiers))
    kept.sort(key=lambda k: k[:4])
    listed = []
    for tier, _, _, _, e, of, tiers in kept[:COPIES_LISTED]:
        ranked = sorted(zip(tiers, range(len(of)), of))[:COPY_SOURCES_LISTED]
        shown = {k: v for k, v in e.items() if not k.startswith('_') and k not in ('of', 'state')}
        shown.update(tier=tier, names_clause=tier == 1, of=[{'item': s['item'], 'clause': s['label'], 'op': s['op'], 'new': s['new'], 'tier': t} for t, _, s in ranked],
                     of_more=len(of) - len(ranked), **({'state': e['state']} if 'state' in e else {}))
        listed.append(shown)
    return listed, max(len(kept) - COPIES_LISTED, 0), len({k[4]['id'] for k in kept})


# --- conflicts among state rules ----------------------------------------------------------------------------------------------------------------------

def _constraints(content: dict) -> dict | None:
    """{term: {'in': values or None, 'out': values, 'lo': (value, open) or None, 'hi': ...}} that the item's conditions put on each term: from an all-group of
    values, value sets, scopes, thresholds and negated values only. None when its conditions hold anything else (they are not compared)."""
    when = content.get('when')
    if when is None:
        return {}
    if 'all' not in when:
        return None
    out: dict[str, dict] = {}
    for c in when['all']:
        form = c.get('form')
        term = c.get('term') or (c.get('of') or {}).get('term')
        slot = out.setdefault(term, {'in': None, 'out': set(), 'lo': None, 'hi': None}) if term else None
        if form == 'value':
            slot['in'] = {c['equals']} if slot['in'] is None else slot['in'] & {c['equals']}
        elif form in ('value_set', 'scope'):
            slot['in'] = set(c['one_of']) if slot['in'] is None else slot['in'] & set(c['one_of'])
        elif form == 'not' and c['of'].get('form') == 'value':
            slot['out'].add(c['of']['equals'])
        elif form == 'threshold':
            _bound(slot, c['op'], float(c['value']))
        else:
            return None
    return out


def _bound(slot: dict, op: str, value: float) -> None:
    if op in ('gt', 'ge'):
        new = (value, op == 'gt')
        if slot['lo'] is None or new[0] > slot['lo'][0] or (new[0] == slot['lo'][0] and new[1]):
            slot['lo'] = new
    else:
        new = (value, op == 'lt')
        if slot['hi'] is None or new[0] < slot['hi'][0] or (new[0] == slot['hi'][0] and new[1]):
            slot['hi'] = new


def _together(a: dict, b: dict) -> bool:
    """Whether two items' constraints can hold at once."""
    for term in set(a) & set(b):
        slot = {'in': None, 'out': set(), 'lo': None, 'hi': None}
        for side in (a[term], b[term]):
            if side['in'] is not None:
                slot['in'] = set(side['in']) if slot['in'] is None else slot['in'] & side['in']
            slot['out'] |= side['out']
            for key, op in (('lo', 'gt'), ('hi', 'lt')):
                if side[key] is not None:
                    _bound(slot, op if side[key][1] else ('ge' if key == 'lo' else 'le'), side[key][0])
        if slot['in'] is not None:
            left = [v for v in slot['in'] - slot['out'] if _fits(v, slot)]
            if not left:
                return False
        elif slot['lo'] is not None and slot['hi'] is not None:
            (lo, lo_open), (hi, hi_open) = slot['lo'], slot['hi']
            if lo > hi or (lo == hi and (lo_open or hi_open)):
                return False
    return True


def _fits(value, slot: dict) -> bool:
    number = _numeric(value)
    if number is None:
        return slot['lo'] is None and slot['hi'] is None
    if slot['lo'] is not None and (number < slot['lo'][0] or (number == slot['lo'][0] and slot['lo'][1])):
        return False
    return not (slot['hi'] is not None and (number > slot['hi'][0] or (number == slot['hi'][0] and slot['hi'][1])))


def _sets(content: dict) -> dict[str, str]:
    return {r['term']: r['to'] for r in ((content.get('then') or {}).get('results') or []) if r.get('form') == 'set'}


def conflicts(items: dict[str, dict], order) -> dict[tuple[str, str], dict]:
    """{(a, b): {'term', 'values'}}: two state rules that set one output to two different values, from compatible start states, when their conditions can hold
    together (as far as _constraints can tell; rules it cannot read are not compared)."""
    found = {}
    readable = {i: (c, _constraints(c), _sets(c)) for i, c in items.items() if c.get('kind') == 'state' and c.get('then')}
    rank = {i: n for n, i in enumerate(sorted((i for i, (_, cons, sets) in readable.items() if cons is not None and sets), key=order))}
    by_term: dict[str, list[str]] = {}
    for i in rank:
        for term in readable[i][2]:
            by_term.setdefault(term, []).append(i)
    candidates = {tuple(sorted((a, b), key=rank.get)) for ids in by_term.values() for a in ids for b in ids if a != b}   # only rules that set one output
    for a, b in sorted(candidates, key=lambda p: (rank[p[0]], rank[p[1]])):
        (ca, cons_a, sets_a), (cb, cons_b, sets_b) = readable[a], readable[b]
        if ca.get('start') and cb.get('start') and ca['start'] != cb['start']:
            continue
        term = next((t for t in sorted(set(sets_a) & set(sets_b)) if sets_a[t] != sets_b[t]), None)
        if term is not None and _together(cons_a, cons_b):
            found[(a, b)] = {'term': term, 'values': [sets_a[term], sets_b[term]]}
    return found


# --- the walk ---------------------------------------------------------------------------------------------------------------------------------------------

def _previous(conn, row: dict) -> str | None:
    """The fingerprint of the version this one is compared with: the one last confirmed before it (for a confirmed document, the confirmation before the one it
    stands on), when that is another file; None when there is none."""
    now = _content(row).get('sha256')
    shas = [_sha(c) for (c,) in conn.execute('SELECT content_json FROM confirmation WHERE element_id = ? ORDER BY id', (row['element_id'],)).fetchall()]
    if row['state'] == 'confirmed' and shas and shas[-1] == now:
        shas = shas[:-1]
    return next((s for s in reversed(shas) if s is not None and s != now), None)


def _order_of(items: dict[str, dict]):
    def order(element_id: str) -> tuple:
        content = items.get(element_id) or {}
        number = (content.get('passage') or '')[1:]
        return content.get('document') or '', int(number) if number.isdigit() else 0, element_id
    return order


def _document_of(conn, user: dict | None, document) -> dict:
    row = element_row(conn, document) if isinstance(document, str) and document.startswith(document_answers.DOCUMENT_PREFIX) else None
    if not document_answers.may_read(conn, user, row):
        raise WalkRefused(tr('没有这份文档', 'There is no such document'), 404)
    return row


def _empty(head: dict) -> dict:
    return {**head, 'anchored': True, 'changes': [], 'other_text': [], 'touched': [], 'siblings': [], 'referrers': [], 'conflicts': {'added': [], 'removed': []},
            'counts': {'changes': 0, 'other_text': 0, 'touched': 0, 'clause_changed': 0, 'siblings': 0, 'referrers': 0, 'conflicts_added': 0, 'conflicts_removed': 0,
                       'copies': 0, 'copy_check_not_run': 0}, 'packets': [], 'copies': [], 'copy_check_not_run': [], 'copies_more': 0}


def walk(conn, user: dict | None, document, packets: bool = True, ids: bool = False) -> dict:
    """GET /api/workspace/change-walk?document=<id>: the document's latest change, its current text against the one confirmed before it, as this person may see
    it (see the module's docstring). A document with one version only has nothing to walk."""
    from ontology_poc_generator import notices   # it reads modules this one reads
    row = _document_of(conn, user, document)
    content = _content(row)
    now_sha = content.get('sha256')
    head = {'document': {'id': row['element_id'], 'name': content['name'], 'state': row['state'], 'version': row['version']},
            'to': {'n': document_answers.version_number(conn, row['element_id'], now_sha)}}
    old_sha = _previous(conn, row)
    if old_sha is None:
        return _empty({**head, 'from': None})
    head['from'] = {'n': document_answers.version_number(conn, row['element_id'], old_sha)}
    old = _text(conn, row['element_id'], old_sha)
    anchored = old is not None
    now_passages = document_answers._passages(conn, row['element_id'])
    changed = diff(clauses(old), clauses(now_passages)) if anchored else []
    rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall()]
    rows = {r['element_id']: r for r in rows if r is not None and rule_items.visible(conn, r, user)}
    items = {e: _content(r) for e, r in rows.items()}
    order = _order_of(items)
    cache: dict = {}
    touched, flagged, after = [], [], dict(items)
    projected_ids = set()
    cited: dict[int, list] = {}   # id of a value change: the items citing it in the old version
    citing = [e for e, c in items.items() if c['document'] == row['element_id'] and c.get('sha256') != now_sha]   # cited from an earlier version: all sent back (D24)
    for element_id in sorted(citing, key=order):
        c = items[element_id]
        said = _label(changed, old, row['element_id'], c.get('anchor'), c.get('quote'))
        touched.append({'id': element_id, 'clause': c.get('clause'), **said, 'state': rows[element_id]['state']})
        if said['label'] != 'clause_changed':
            continue
        kind = said['change']
        change = next((d for d in changed if kind == 'value' and d['old'] is not None and d['old']['pieces'] == span_of(old, row['element_id'], c['anchor'], c['quote'])['pieces']), None)
        if change is not None:
            cited.setdefault(id(change), []).append((element_id, c, change))   # the copy check reads the item's conditions only: it needs no `then`
        reading, paths = projected(c, change['old']['text'], change['new']['text']) if change is not None and c.get('then') else (None, [])
        if reading is not None:
            after[element_id] = reading
            projected_ids.add(element_id)
        else:
            after.pop(element_id, None)
        _, states, _ = rule_items._basis(conn, c, cache)
        flagged += siblings(element_id, c, kind, paths if reading is not None else None, states)
    touched.sort(key=lambda t: t['label'] != 'clause_changed')   # clause changed first (a stable sort keeps the document's order within each)
    reached = referrers([t['id'] for t in touched if t['label'] == 'clause_changed'], items, order)
    for r in reached:
        r['state'] = rows[r['id']]['state']
    before_pairs, after_pairs = conflicts(items, order), conflicts(after, order)

    def pair(key, found):
        a, b = key
        return {'items': [a, b], 'clauses': [items[a].get('clause'), items[b].get('clause')], **found, 'projected': bool({a, b} & projected_ids)}
    added = [pair(k, f) for k, f in after_pairs.items() if k not in before_pairs]
    removed = [pair(k, f) for k, f in before_pairs.items() if k not in after_pairs]
    numbered = [c for c in changed if (c['old'] or {}).get('label') is not None or (c['new'] or {}).get('label') is not None]
    other = [c for c in changed if c not in numbered]
    out = {**head, 'anchored': anchored,
           'changes': [_shown_change(c) for c in numbered], 'other_text': [_shown_change(c) for c in other],
           'touched': touched, 'siblings': flagged, 'referrers': reached, 'conflicts': {'added': added, 'removed': removed}}
    out['counts'] = {'changes': len(numbered), 'other_text': len(other), 'touched': len(touched),
                     'clause_changed': sum(t['label'] == 'clause_changed' for t in touched), 'siblings': len(flagged), 'referrers': len(reached),
                     'conflicts_added': len(added), 'conflicts_removed': len(removed)}
    out['packets'] = []   # its place among the keys there were; the copies come after them
    pairs = []
    for c in changed:
        if c['kind'] == 'value':
            pairs += cited.get(id(c)) or ([(None, None, c)] if c in numbered else [])
    found, not_run = _copy_check(conn, row, pairs, items, rows, {r['id'] for r in reached}, now_passages, now_sha, order, cache)
    out['copies'], out['copy_check_not_run'] = found, not_run   # every copy, for the packets; then only the listed ones
    out['counts'].update(copies=copy_count(found), copy_check_not_run=len(not_run))
    out['packets'] = notices.packets(conn, out, rows, ids) if packets and rule_items._builder(user) else []   # `ids`: with each person's account, to tell them
    out['copies'], out['copies_more'], _ = copy_listing(found)
    return out


def _copy_check(conn, row: dict, pairs: list, items: dict, rows: dict, reached: set, now_passages: list, now_sha, order, cache: dict) -> tuple[list[dict], list[dict]]:
    """(copies, copy_check_not_run) of the walk: copy_sources over the value changes, copies() over every rule item the reader may see in every document, leaving
    out the sources, every item citing a changed clause in the old or the new version and every item reached by reference. Each entry with the item's state and
    its document's {id, name}. Nothing is written: a copy is pointed at, never sent back (D24)."""
    sources, not_run = copy_sources(pairs, lambda content, term: (((rule_items._basis(conn, content, cache)[0] or {}).get(term)) or {}).get('unit'))
    if not sources:
        return [], not_run
    document = row['element_id']
    skip = {e for e, _, _ in pairs if e is not None} | reached
    new_sides = [p[2]['new']['pieces'] for p in pairs]
    for e, c in items.items():
        if c.get('document') == document and c.get('sha256') == now_sha:   # cited again on the new version: cited, not copied
            span = span_of(now_passages, document, c.get('anchor'), c.get('quote'))
            if span is not None and span['pieces'] in new_sides:
                skip.add(e)
    names: dict = {}
    found = copies(sources, items, skip, order)
    for entry in found:
        d = entry['document']
        if d not in names:
            doc = element_row(conn, d) if isinstance(d, str) else None
            names[d] = _content(doc)['name'] if doc is not None else None
        entry['document'] = {'id': d, 'name': names[d]}
        entry['state'] = rows[entry['id']]['state']
    return found, not_run


def tell(conn, document: str) -> int:
    """Inside the upload of a new version: each confirmer is told once, with their packet of the walk (notices.deliver_packets). Telling never stops the upload:
    written under a savepoint, dropped when it fails, and the service's log says so. Returns how many were told."""
    from ontology_poc_generator import notices
    conn.execute('SAVEPOINT tell_packets')
    try:
        told = notices.deliver_packets(conn, element_row(conn, document), walk(conn, None, document, ids=True))
    except Exception as exc:
        conn.execute('ROLLBACK TO tell_packets')
        conn.execute('RELEASE tell_packets')
        print(f'change-walk packets were not written: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        return 0
    conn.execute('RELEASE tell_packets')
    return told


def preview(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/change-walk {filename, content_base64, builders_only?}: the walk this file would make as the next version of the document of that
    name, worked out on a copy of the workspace that is thrown away (change_preview.workspace_copy): the upload is run there for real, nothing here is written."""
    from ontology_poc_generator.change_preview import workspace_copy
    if not rule_items._builder(user):
        raise WalkRefused(tr('预演新版本要搭建者', 'Previewing a new version needs a builder'), 403)
    with workspace_copy(conn) as copy:
        try:
            shown = document_answers.upload(copy, user, payload, who)
        except document_answers.DocumentRefused as exc:
            raise WalkRefused(str(exc), exc.status) from None
        return {**walk(copy, user, shown['id']), 'preview': True}


# --- history ------------------------------------------------------------------------------------------------------------------------------------------------

def _records_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'doc_clause_change'").fetchone() is not None


def record(conn, document: str, before: str | None) -> list[dict]:
    """Inside the confirmation of a document (the caller's transaction): one record per clause this version changes against the one confirmed before it
    (`before`, its fingerprint), with who approved which version; nothing when it is the first version or the same text. Read back after it is written (D-3):
    a record that does not read back as written refuses the confirmation."""
    row = element_row(conn, document)
    now = _content(row).get('sha256')
    if before is None or before == now:
        return []
    old = _text(conn, document, before)
    changes = diff(clauses(old), clauses(document_answers._passages(conn, document))) if old is not None else [{'kind': 'unanchored', 'old': None, 'new': None}]
    head = (document, row['version'], document_answers.version_number(conn, document, before), document_answers.version_number(conn, document, now))
    who = (row['confirmed_by'], row['confirmed_by_user_id'], row['confirmed_at'])
    written = [(*head, c['kind'], (c['old'] or {}).get('label'), (c['old'] or {}).get('text'), (c['new'] or {}).get('label'), (c['new'] or {}).get('text'), *who) for c in changes]
    conn.execute(_CHANGES)
    conn.executemany(f'INSERT INTO doc_clause_change({", ".join(_RECORD_FIELDS)}) VALUES ({", ".join("?" * len(_RECORD_FIELDS))})', written)
    back = conn.execute(f'SELECT {", ".join(_RECORD_FIELDS)} FROM doc_clause_change WHERE document = ? AND version = ? ORDER BY id', (document, row['version'])).fetchall()
    if [tuple(r) for r in back] != written or any(r[4] not in (*CHANGE_KINDS, 'unanchored') or (r[6] is not None and r[8] is not None and kind_of(r[6], r[8]) != r[4]) for r in back):
        raise WalkRefused(tr('条款变更记录读回来和写进去的不一样，没有确认', 'The record of the changed clauses did not read back as written, so nothing was confirmed'), 500)
    return [dict(zip(_RECORD_FIELDS, r)) for r in back]


def history(conn, user: dict | None, document) -> dict:
    """GET /api/workspace/change-walk/history?document=<id>: every recorded change of the document's clauses, newest version first, for whoever may read it."""
    row = _document_of(conn, user, document)
    records = []
    if _records_table(conn):
        cursor = conn.execute(f'SELECT {", ".join(_RECORD_FIELDS)} FROM doc_clause_change WHERE document = ? ORDER BY version DESC, id', (row['element_id'],))
        for r in cursor.fetchall():
            r = dict(zip(_RECORD_FIELDS, r))
            records.append({'version': r['version'], 'from_n': r['from_n'], 'to_n': r['to_n'], 'kind': r['kind'],
                            'old': None if r['old_text'] is None else {'label': r['old_label'], 'text': r['old_text']},
                            'new': None if r['new_text'] is None else {'label': r['new_label'], 'text': r['new_text']},
                            'approved_by': r['approved_by'], 'approved_at': r['approved_at']})
    return {'document': {'id': row['element_id'], 'name': _content(row)['name'], 'state': row['state'], 'version': row['version']}, 'records': records}
