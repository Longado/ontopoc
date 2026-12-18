"""The names already stored that read alike: a read-only count for an admin before names are held to one key. Stored rows are never rewritten or renamed (the name
rule: tests/test_name_normalization.py), so a workspace may hold two types called Café and Cafe + U+0301; this lists them, kind by kind, with the number of rows of
that kind (the denominator). Two names are in one group when they have one key (name_text.key). It reads in one transaction and writes nothing."""
from __future__ import annotations

import json

from ontology_poc_generator.name_text import key

QUERIES = {
    'type': "SELECT content_json FROM element_state WHERE element_id LIKE 'objtype:%'",
    'view': "SELECT substr(element_id, length('objview:') + 1) FROM element_state WHERE element_id LIKE 'objview:%'",
    'relation': "SELECT content_json FROM element_state WHERE element_id LIKE 'relation:%'",
    'dataset': 'SELECT name FROM current_dataset',
    'source': 'SELECT name FROM data_source',
    'watch': 'SELECT name FROM watch',
    'group': 'SELECT name FROM type_group',
    'role': 'SELECT name FROM role_def',
    'user': 'SELECT display_name FROM user',
}


def _exists(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?", (table,)).fetchone() is not None


def _names(conn, kind: str) -> list[str]:
    out = []
    for (value,) in conn.execute(QUERIES[kind]):
        if kind in ('type', 'relation'):
            value = (json.loads(value) if value else {}).get('name')
        if isinstance(value, str):
            out.append(value)
    return out


def name_collisions(conn) -> dict[str, dict]:
    """{kind: {'rows': how many rows of that kind, 'groups': [the stored names that share one key, sorted] for each key held by more than one row}}. A kind whose
    table this workspace has not made yet has no rows."""
    own = not conn.in_transaction
    if own:
        conn.execute('BEGIN')
    try:
        found = {}
        for kind, query in QUERIES.items():
            table = {'type': 'element_state', 'view': 'element_state', 'relation': 'element_state', 'dataset': 'current_dataset', 'source': 'data_source', 'watch': 'watch',
                     'group': 'type_group', 'role': 'role_def', 'user': 'user'}[kind]
            names = _names(conn, kind) if _exists(conn, table) else []
            by_key: dict[str, list[str]] = {}
            for name in names:
                by_key.setdefault(key(name), []).append(name)
            found[kind] = {'rows': len(names), 'groups': sorted(sorted(group) for group in by_key.values() if len(group) > 1)}
        return found
    finally:
        if own:
            conn.execute('COMMIT')
