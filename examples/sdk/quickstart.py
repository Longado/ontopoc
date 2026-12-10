"""The OntoPoc API v1 from Python in a few lines: the first object type you may read, how many objects it has, the first three, and a count.

    pip install ./sdk/python
    ONTOPOC_URL=http://127.0.0.1:8765 ONTOPOC_TOKEN=... python examples/sdk/quickstart.py

The token is one an admin made for you (Users, then Tokens); a read token is enough."""
from __future__ import annotations

import json
import os
import sys

from ontopoc_client import Client


def main(base: str, token: str, out=sys.stdout) -> None:
    client = Client(base, token=token, language='en')
    types = client.ontology()['definitions']['types']
    if not types:
        print('No object type you may read yet.', file=out)
        return
    first = sorted(types, key=lambda t: t['id'])[0]['id']
    objects = client.objects(first)
    page = objects.page(page_size=3)
    print(f'{first}: {page.total} objects; dataset versions {json.dumps(page.datasets, ensure_ascii=False, sort_keys=True)}', file=out)
    for row in page.rows:
        print('  ' + json.dumps(row, ensure_ascii=False, sort_keys=True), file=out)
    print(f'count: {objects.aggregate("count").value}', file=out)
    print(f'confirmed: {page.standing["confirmed"]}', file=out)


if __name__ == '__main__':
    main(os.environ.get('ONTOPOC_URL', 'http://127.0.0.1:8765'), os.environ['ONTOPOC_TOKEN'])
