# A published function's code (published_functions), run in the python-table sandbox: the values the use check of rule items tries for each variable an
# item reads (rule_levels._Model.candidates), written again from the confirmed rule items of a document, its vocabulary and its state map. Inputs:
#   items: rule_items <document>; vocab: type <the vocabulary type>; states: meanings {type, column} of the state map.
# One row per (item, variable, position): the value as JSON text. The standard library only: no import of the product.
import json
import re

UNIT_MS = {'ms': 1, 's': 1000, 'min': 60000}
OPS = {'gt': '>', 'ge': '>=', 'lt': '<', 'le': '<='}
OTHER = '(another value)'
RANGE = re.compile(r'\s*(-?\d+(?:\.\d+)?)\s*\.\.\s*(-?\d+(?:\.\d+)?)\s*', re.ASCII)
NONE = {'kind': None, 'values': None, 'range': None, 'unit': None}


def num(x):
    if isinstance(x, float):
        x = round(x, 6)
        return int(x) if x.is_integer() else x
    return x


def short(c):
    form = c['form']
    if form == 'value':
        return f'{c["term"]}={c["equals"]}'
    if form in ('value_set', 'scope'):
        return f'{c["term"]} in {"|".join(c["one_of"])}'
    if form == 'threshold':
        return f'{c["term"]}{OPS[c["op"]]}{num(float(c["value"]))}'
    if form == 'relation':
        offset = c.get('offset') or 0
        return f'{c["left"]}{OPS[c["op"]]}{c["right"]}{"" if not offset else f"{offset:+g}"}'
    if form == 'edge':
        return f'{c["term"]} {c.get("from", "*")}->{c["to"]}'
    return json.dumps(c, sort_keys=True)


def vocabulary(rows):
    out = {}
    for row in rows:
        term = (row.get('term') or '').strip()
        if not term:
            continue
        raw = (row.get('values') or '').strip()
        bounds = RANGE.fullmatch(raw)
        out[term] = {'kind': (row.get('kind') or '').strip().lower() or None,
                     'values': None if bounds or not raw else [v.strip() for v in raw.split('|') if v.strip()],
                     'range': (float(bounds[1]), float(bounds[2])) if bounds else None, 'unit': (row.get('unit') or '').strip() or None}
    return out


def ms(t):
    return t['value'] * UNIT_MS[t['unit']]


class Grid:
    def __init__(self, item, vocab, states, referred):
        self.vocab, self.states, self.referred = vocab, states, referred
        terms = states['terms']
        self.state_var = terms[0] if len(terms) == 1 else '@state'
        self.atoms = []
        self.root(item, frozenset())
        self.vars = [list(dict.fromkeys(self.vars_of(c))) for c in self.atoms]
        self.candidates = self.grid()

    def root(self, item, seen):
        if item.get('start'):
            self.atoms.append({'form': 'start', 'state': item['start'], 'code': self.states['codes'].get(item['start'])})
        if item.get('when'):
            self.group(item['when'], seen)

    def group(self, group, seen):
        _, members = next(iter(group.items()))
        for m in members:
            if isinstance(m, dict) and ('all' in m or 'any' in m):
                self.group(m, seen)
            elif m['form'] == 'refers_to':
                self.refer(m['item'], seen)
            elif m['form'] == 'released':
                target = self.referred.get(m['item'])
                if target is None or m['item'] in seen or target.get('then') is None:
                    self.refer(m['item'], seen)
                else:
                    self.atoms.append(m)
            elif m['form'] == 'not' and m['of']['form'] == 'refers_to':
                self.refer(m['of']['item'], seen)
            else:
                self.atoms.append(m)

    def refer(self, item_id, seen):
        target = self.referred.get(item_id)
        if target is None or item_id in seen or target.get('then') is None:
            self.atoms.append({'form': 'unexpanded', 'item': item_id})
        else:
            self.root(target, seen | {item_id})

    def vars_of(self, c):
        form = c['form']
        if form in ('value', 'value_set', 'scope', 'threshold'):
            return [c['term']]
        if form == 'relation':
            return [c['left'], c['right']]
        if form == 'edge':
            return [c['term'], c['term'] + '@before']
        if form == 'duration':
            return [*self.vars_of(c['of']), f'held_ms({short(c["of"])})']
        if form in ('derived', 'timer'):
            return [f'since_ms({short(c["after"])})']
        if form == 'not':
            return self.vars_of(c['of'])
        if form in ('refers_to', 'unexpanded'):
            return [f'holds({c["item"]})']
        if form == 'released':
            return [f'released({c["item"]})']
        if form == 'start':
            return [self.state_var]
        raise ValueError(form)

    def walk(self, c):
        yield c
        for key in ('of', 'after'):
            if isinstance(c.get(key), dict):
                yield from self.walk(c[key])

    def info(self, term):
        return self.vocab.get(term) or NONE

    @staticmethod
    def some(values, named):
        kept = [v for v in values if v in named]
        other = next((v for v in values if v not in named), None)
        return kept + ([other] if other is not None else [])

    def grid(self):
        named, points, times, relations = {}, {}, {}, []

        def name(term, value):
            named.setdefault(term, [])
            if value not in named[term]:
                named[term].append(value)
        for atom in self.atoms:
            for c in self.walk(atom):
                form = c['form']
                if form == 'value':
                    name(c['term'], c['equals'])
                elif form in ('value_set', 'scope'):
                    for v in c['one_of']:
                        name(c['term'], v)
                elif form == 'edge':
                    for v in (c.get('from'), c['to']):
                        if v is not None:
                            name(c['term'], v)
                elif form == 'threshold':
                    points.setdefault(c['term'], set()).add(float(c['value']))
                elif form == 'relation':
                    relations.append(c)
                elif form == 'duration':
                    times.setdefault(f'held_ms({short(c["of"])})', set()).add(ms(c.get('at_least') or c.get('at_most')))
                elif form in ('derived', 'timer'):
                    times.setdefault(f'since_ms({short(c["after"])})', set()).add(ms(c['at_least']))
                elif form == 'start':
                    name(self.state_var, c['code'])
        out, ranged = {}, {}
        for var in dict.fromkeys(v for vs in self.vars for v in vs):
            term = var[:-len('@before')] if var.endswith('@before') else var
            info = self.info(term)
            if var.startswith('held_ms('):
                out[var] = sorted({0.0, *(x for t in times[var] for x in (t / 2, t, t * 2))})
            elif var.startswith('since_ms('):
                out[var] = [None, *sorted({0.0, *(x for t in times[var] for x in (t / 2, t, t * 2))})]
            elif var.startswith(('holds(', 'released(')):
                out[var] = [False, True]
            elif var == '@state':
                out[var] = self.some(list(self.states['labels']), named.get(var, []))
            elif info['range'] is not None:
                ranged.setdefault(term, [])
                out[var] = ranged[term]
            elif info['values'] is not None:
                out[var] = self.some(info['values'], named.get(term, []))
            else:
                out[var] = [*named.get(term, []), OTHER]
        for term, filled in ranged.items():
            low, high = self.info(term)['range']
            delta = (high - low) / 1000 or 1
            found = {low, high, *(float(v) for v in named.get(term, []))}
            for p in points.get(term, ()):
                found |= {p - delta, p, p + delta}
            for r in relations:
                if r['left'] == term:
                    rl, rh = self.info(r['right'])['range']
                    for q in {rl, rh, *points.get(r['right'], ())}:
                        p = q + (r.get('offset') or 0)
                        found |= {p - delta, p, p + delta}
            filled.extend(sorted({round(x, 6) for x in found if low <= x <= high}))
        return out


def process(tables):
    vocab = vocabulary(tables['vocab'])
    labels = {r['value']: r['label'] for r in tables['states']}
    states = {'labels': labels, 'codes': {label: code for code, label in labels.items()},
              'terms': sorted(t for t, info in vocab.items() if info['kind'] == 'state')}
    items = []
    for r in tables['items']:
        item = {k: (json.loads(r[k]) if r[k] is not None else None) for k in ('when', 'then', 'links')}
        item.update(id=r['id'], kind=r['kind'], start=r['start'], vocabulary=r['vocabulary'], states=json.loads(r['states']) if r['states'] else None)
        items.append(item)
    out = []
    for item in items:
        referred = {o['id']: o for o in items if o['then'] is not None and o['vocabulary'] == item['vocabulary'] and o['states'] == item['states']}
        grid = Grid(item, vocab, states if item['states'] else {'labels': {}, 'codes': {}, 'terms': []}, referred).candidates
        for var, values in grid.items():
            for i, value in enumerate(values):
                out.append({'item': item['id'], 'variable': var, 'position': i, 'value': json.dumps(value)})
    return out
