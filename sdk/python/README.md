# ontopoc-client

A small Python client for the OntoPoc API v1 (`/api/v1`). Standard library only, Python 3.11 or later.

```
pip install ./sdk/python
# or
pip install "ontopoc-client @ git+https://github.com/Longado/ontopoc#subdirectory=sdk/python"
```

```python
import os
from ontopoc_client import Client

c = Client("https://ontopoc.example.com", token=os.environ["ONTOPOC_TOKEN"])
orders = c.objects("order").where("status", "eq", "shipped").view("valid_orders")
for order in orders.iterate(page_size=1000):   # follows the page tokens; SetMoved if the data moves under it
    ...
total = orders.aggregate("sum", measure="amount", group_by="region")   # .value or .groups, .standing, .datasets
customers = orders.linked("order_customer")   # one hop
run = c.functions.call("order_totals", profile="analyst")   # .table, .record
request = c.actions.request("quarantine", key={"cell_id": "C1"}, reason="...")   # waits for a person's approval
```

A refusal raises `Refused` (`.code`, `.status`, `.standing`); `Unconfirmed`, `SetMoved` and `RateLimited` are its kinds. A busy or rate-limited answer is
retried at most three times, after its Retry-After. No redirect is followed, so the token goes only to the address given. See `docs/API.md` and the
OpenAPI document in `docs/api/openapi-v1.json`.
