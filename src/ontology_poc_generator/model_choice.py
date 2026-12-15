"""More than one model on the provider the service is already set up with, and an admin's choice of which one answers at each place of the product.

The list: EIP_MODELS, a JSON list of {name, group, tags} (a bare string is a name) or a comma list of names. The service's own model (the default) is always in it,
first, and is what a place uses when nothing else is chosen. Only the name, group and tags of an entry are kept, cut to a sensible length; any other field
(a key, an address) is dropped, and no key is added, changed or shown anywhere here: a choice changes the model name sent to the same provider with the same key.

The choice: one place (an agent of agent_harness.AGENTS) and one model of the list, kept in the workspace (`setting`, key model:<place>) and applied to the next call
at that place (agent_harness.LoggedGateway). A model that has left the list is not used: the place falls back to the default. Every change is a line of the log:
who, which place, and the model before and after."""
from __future__ import annotations

import json
import math

from ontology_poc_generator.accounts import transaction
from ontology_poc_generator.agent_harness import AGENTS, MODEL_NAME_MAX
from ontology_poc_generator.lang import tr
from ontology_poc_generator.workspace_store import log_line

GROUP_MAX, TAG_MAX, TAGS_MAX, MODELS_MAX = 50, 30, 10, 50
PREFIX = 'model:'


class ChoiceRefused(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _text(value, most: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = ''.join(c for c in value if c.isprintable()).strip()
    return value[:most] or None


def _price(value) -> float | None:
    """A price per million tokens: a finite number of 0 or more (a number or its text), as the env prices are; anything else is none."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        price = float(value)
    except ValueError:
        return None
    return price if math.isfinite(price) and price >= 0 else None


def _entry(raw) -> dict | None:
    if isinstance(raw, str):
        raw = {'name': raw}
    if not isinstance(raw, dict):
        return None
    name = _text(raw.get('name'), MODEL_NAME_MAX)
    if name is None:
        return None
    tags = raw.get('tags') if isinstance(raw.get('tags'), list) else []
    return {'name': name, 'group': _text(raw.get('group'), GROUP_MAX) or '', 'tags': [t for t in (_text(t, TAG_MAX) for t in tags) if t][:TAGS_MAX],
            'price_in': _price(raw.get('price_in')), 'price_out': _price(raw.get('price_out')), 'images': raw.get('images') if isinstance(raw.get('images'), bool) else None}


def parse_models(raw: str | None, default: str | None) -> list[dict]:
    """The model list for the page and the choice: [{name, group, tags, default, price_in, price_out, images}], the default first. `raw` is the setting; bad JSON or a bad entry is left out."""
    text = (raw or '').strip()
    entries: list = []
    if text.startswith('['):
        try:
            found = json.loads(text)
        except ValueError:
            found = []
        entries = found if isinstance(found, list) else []
    elif text:
        entries = text.split(',')
    kept: dict[str, dict] = {}
    for item in entries:
        entry = _entry(item)
        if entry and entry['name'] not in kept:
            kept[entry['name']] = entry
    default = _text(default, MODEL_NAME_MAX)
    listed = ([kept.pop(default, None) or {'name': default, 'group': '', 'tags': [], 'price_in': None, 'price_out': None, 'images': None}] if default else [])
    return [{**m, 'default': i == 0 and bool(default)} for i, m in enumerate((listed + list(kept.values()))[:MODELS_MAX])]


def load(conn) -> dict[str, str]:
    """The choices kept: {place: model}."""
    try:
        return {k[len(PREFIX):]: v for k, v in conn.execute("SELECT key, value FROM setting WHERE key LIKE 'model:%'") if k[len(PREFIX):] in AGENTS}
    except Exception:   # a workspace that has no settings yet
        return {}


def choose(conn, gateway, user: dict, payload: dict) -> dict:
    """POST /api/workspace/model/choose {place, model}: the active model of a place, from the list; model null or '' (or the default's name) goes back to the
    default. One transaction: the setting and the log line. Nothing is written when the choice is the one already kept. Anything else in the request is ignored."""
    place, model = payload.get('place'), payload.get('model')
    if not isinstance(place, str) or place not in AGENTS:
        raise ChoiceRefused(tr('要写明是哪一处（place）：' + '、'.join(AGENTS), 'Say which place (place): ' + ', '.join(AGENTS)))
    if gateway is None:
        raise ChoiceRefused(tr('服务没有配置模型，没有可选的', 'The service has no model set up, so there is nothing to choose from'), 409)
    if model is not None and not isinstance(model, str):
        raise ChoiceRefused(tr('模型（model）要写名字，或写 null 用默认的', 'The model (model) is a name, or null for the default'))
    names = [m['name'] for m in gateway.models]
    wanted = (model or '').strip() or None
    if wanted is not None and wanted not in names:
        raise ChoiceRefused(tr(f'{wanted} 不在模型清单里（EIP_MODELS）', f'{wanted[:MODEL_NAME_MAX]} is not in the list of models (EIP_MODELS)'))
    if wanted == gateway.model:
        wanted = None
    with transaction(conn):
        row = conn.execute('SELECT value FROM setting WHERE key = ?', (PREFIX + place,)).fetchone()
        before = row[0] if row else None
        if before != wanted:
            if wanted is None:
                conn.execute('DELETE FROM setting WHERE key = ?', (PREFIX + place,))
            else:
                conn.execute('INSERT OR REPLACE INTO setting(key, value) VALUES (?, ?)', (PREFIX + place, wanted))
            log_line(conn, user['username'], f'setting:{PREFIX}{place}', 'setting_changed', {'model': before}, {'model': wanted}, user.get('id'))
    gateway.set_choice(place, wanted)
    return {'place': place, 'choice': wanted, 'model': wanted or gateway.model}
