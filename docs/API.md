# The OntoPoc API, version 1

[中文](API.zh.md)

`/api/v1` is the door for a team's own code: scripts, notebooks and services that read the ontology the team confirmed. It answers what the explorer,
published functions and agent requests already answer, with the same access: a person sees through it exactly what they see on the page, and a token
reads as its owner. The OpenAPI 3.1 document is [api/openapi-v1.json](api/openapi-v1.json) and the service serves it at `/api/v1/openapi.json`. Version 1
grows by additions only: [api/openapi-v1.0.0.json](api/openapi-v1.0.0.json) is the first version, and a test checks that every later one still holds it.

## Signing in

Send a token an admin made for you (Users, then Tokens) as `Authorization: Bearer <token>`. A read token may load, aggregate and call functions; an
action request with a read token is refused, and the call is kept. A signed-in page session works too. Nothing here confirms or approves: an action
request is a pending record a person approves. A personal or agent token cannot change permissions, row rules, column access, users or settings; those need a signed-in person.

## Operations

| Method | Path | What it does |
|---|---|---|
| GET | `/api/v1/ontology` | The definitions you may see, their versions, the published functions; for a builder also what is not confirmed and the actions |
| GET | `/api/v1/types/{type}` | One object type: properties, views, links each way, objects and dataset version |
| POST | `/api/v1/objects/load` | A page of an object set, with a token for the next |
| POST | `/api/v1/objects/aggregate` | A count, sum, average, minimum or maximum, overall or per group |
| POST | `/api/v1/functions/call` | Run the published version of a function; kept as a run record |
| GET | `/api/v1/functions/runs/{id}` | One of your run records |
| POST | `/api/v1/actions/request` | An action request, waiting for a person |
| GET | `/api/v1/actions/requests`, `/api/v1/actions/requests/{id}` | The agent requests you may read |
| GET | `/api/v1/openapi.json` | The OpenAPI document |

An object set is `{object_type, view, where, search, linked}`: up to 8 conditions (`{property, op, value}`, op one of `eq ne contains name_is gt ge lt le
empty filled`), a view by name, a search word, and one hop along a relation: `linked: {link, side, object_set}` gives the objects the inner set links to.
`side` is needed only for a relation of a type to itself.

## Every answer

```json
{"api_version": "1.0", "data": {...}, "rows_limited": false,
 "standing": {"confirmed": true, "why": null, "definitions": [{"id": "objtype:order", "state": "confirmed", "version": 2, ...}]},
 "datasets": {"orders": 3}}
```

`standing` names the definitions the answer read and their versions; `datasets` the dataset versions. `rows_limited` says a row rule kept rows from you.
For a published function, the flag describes its inputs at run time. An older run with a type or view input that lacks this information is marked as potentially limited (`true`).
A function may have a model block: it asks the model about each distinct row and writes the answer to a column marked `model_written`. A person at the page may run it; a token never can (403, `model_token`). Its answer says `standing.confirmed: false`: the model's text is never read as confirmed.
A refusal is `{"api_version": "1.0", "error": {"code": "...", "message": "..."}}`: the code is English and stable, the message in your language
(`Accept-Language`).

## Unconfirmed definitions

An answer that reads a definition not confirmed (a type, a view, a relation, a derived property, a value meaning) is refused with 409 `unconfirmed`, and
`standing` names it. A builder may send `confirmed_only: false` (or `?confirmed_only=false` on `/types/{type}`) for the grey answer; its `standing` says
it is not confirmed. A search reads only confirmed fields unless `confirmed_only` is false. A viewer gets the same 404 for a type not confirmed as for one that does not exist.

## Pages

`page_size` is 1 to 1,000 (default 100). `next_page_token` continues exactly where the page ended; it is sealed with the service's key, is only yours and
only for that set, and is refused with 400 `bad_page_token` otherwise. If anything the set stands on moved between two pages (a new version of any dataset it reads, a derived property's included; a
definition edited or sent back, a row rule, a hidden column), the next page is refused with 409 `set_moved`: read again from the first page.

## Limits

10 requests a second per token (or per person without one), bursts of 20; past it, 429 `rate_limited` with `Retry-After`. An operator changes them with
`ONTOPOC_API_RATE` and `ONTOPOC_API_BURST`. Aggregates, pages of more than 50 objects, and any other read of a whole table, also wait for the service's heavy-work slots; when all are taken, 503 `busy`
with `Retry-After`.

## Action requests and retries

`POST /api/v1/actions/request` takes `{action, key, params, reason?, profile?, idempotency_key?}` and answers `{request, record, state: "waiting"}`: a pending record a person approves. It writes nothing before that.

`idempotency_key` is optional, one line of 1 to 64 characters, and it names one **attempt**, not the object and not a run id. Send the same key with the same request again (after a timeout, say) and you get the first request as it stands, with `replayed: true`: no second pending record, nothing counted against your waiting limit, and `state` is the first record's state now (`waiting`, `approved`, `rejected`, `withdrawn`, `expired`, `needs_look`). The same key with another request is 409 `idempotency_conflict`. A key belongs to the caller: it is scoped by token and action, so another token or another action may use the same text, and nobody can read another caller's request through it. A call that is refused does not hold its key, so you may correct it and send it again under the same key.

Because a rejected request answers `rejected` under its key for ever, a rerun of the same object is a new attempt with a new key, for example `CUBE-0412#2`; do not send the object's own id as the key. A replay is looked up after the checks of who asks, the action and the columns you may name: a caller who may not see the action, or may no longer read the object, is answered exactly as if the key had never been used.

An action that takes a result from an outside tool should write only the measured values: leave its stage (reported, reviewed) to a derived property or to the person who approves, so the tool cannot choose its own stage.

## The Python client

`sdk/python` holds a small client with no dependencies (Python 3.11 or later): `pip install ./sdk/python`. See
[sdk/python/README.md](../sdk/python/README.md) and [examples/sdk/quickstart.py](../examples/sdk/quickstart.py).

```python
from ontopoc_client import Client
c = Client("https://ontopoc.example.com", token=token)
for order in c.objects("order").where("status", "eq", "shipped").iterate(page_size=1000):
    ...
```
