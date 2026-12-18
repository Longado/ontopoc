# OntoPoc API 第 1 版

[English](API.md)

`/api/v1` 是给团队自己的代码用的入口：脚本、笔记本和服务，读团队已确认的本体。它回答的是对象浏览、已发布函数和智能体请求本来就回答的内容，权限也一样：一个人通过它看到的，就是他在页面上看到的；令牌以主人的身份读。OpenAPI 3.1 文档是 [api/openapi-v1.json](api/openapi-v1.json)，服务在 `/api/v1/openapi.json` 提供。第 1 版只增不改：[api/openapi-v1.0.0.json](api/openapi-v1.0.0.json) 是第一版，测试检查之后的每一版都仍然包含它。

## 登录

把管理员为你建的令牌（用户页，令牌）放在 `Authorization: Bearer <令牌>`。只读令牌可以读取、汇总和调用函数；用只读令牌提交动作请求会被拒绝，这次调用会被记下。已登录的页面会话也可以用。这里什么都不确认、不批准：动作请求是一条等人批准的待办记录。个人令牌和智能体令牌不能改权限、行规则、列权限、用户或设置，这些要登录的人来做。

## 接口

| 方法 | 路径 | 做什么 |
|---|---|---|
| GET | `/api/v1/ontology` | 你能看到的定义、它们的版本、已发布的函数；建设者还能看到没确认的和动作 |
| GET | `/api/v1/types/{type}` | 一个对象类型：属性、视图、两个方向的关系、对象数和数据集版本 |
| POST | `/api/v1/objects/load` | 对象集的一页，带下一页的令牌 |
| POST | `/api/v1/objects/aggregate` | 计数、求和、平均、最小或最大，整体或按组 |
| POST | `/api/v1/functions/call` | 运行函数的已发布版本，记为一条运行记录 |
| GET | `/api/v1/functions/runs/{id}` | 你自己的一条运行记录 |
| POST | `/api/v1/actions/request` | 一条动作请求，等人批准 |
| GET | `/api/v1/actions/requests`、`/api/v1/actions/requests/{id}` | 你能看的智能体请求 |
| GET | `/api/v1/openapi.json` | OpenAPI 文档 |

对象集写成 `{object_type, view, where, search, linked}`：最多 8 个条件（`{property, op, value}`，op 是 `eq ne contains name_is gt ge lt le empty filled` 之一），一个视图名，一个搜索词，以及沿关系走一步：`linked: {link, side, object_set}` 给出里面那个对象集连到的对象。只有类型连到自己的关系才需要写 `side`。

## 每个回答

```json
{"api_version": "1.0", "data": {...}, "rows_limited": false,
 "standing": {"confirmed": true, "why": null, "definitions": [{"id": "objtype:order", "state": "confirmed", "version": 2, ...}]},
 "datasets": {"orders": 3}}
```

`standing` 列出回答读到的定义和它们的版本；`datasets` 列出数据集版本。`rows_limited` 表示行规则让你看不到一部分行。对于已发布函数，这个标记记录运行时输入所受的行限制。旧运行记录的类型或视图输入如果缺少这项信息，就按可能受限标记为 `true`。

拒绝写成 `{"api_version": "1.0", "error": {"code": "...", "message": "..."}}`：code 是英文、不会变，message 用你的语言（`Accept-Language`）。

## 没确认的定义

回答读到没确认的定义（类型、视图、关系、派生属性、取值含义）时，返回 409 `unconfirmed`，`standing` 写明是哪一个。建设者可以写 `confirmed_only: false`（在 `/types/{type}` 上写 `?confirmed_only=false`）拿到灰色的回答，它的 `standing` 写明没确认。搜索只在已确认的字段里找，除非写了 `confirmed_only: false`。查看者问一个没确认的类型，和问一个不存在的类型，得到同样的 404。

## 分页

`page_size` 是 1 到 1000（默认 100）。`next_page_token` 从这一页结束的地方接着读；它用服务的密钥封好，只属于你、只对这个对象集有效，否则返回 400 `bad_page_token`。两页之间对象集依据的东西变了（它读到的数据集有了新版本，派生属性读的也算、定义被改或被退回、行规则、不让看的列），下一页返回 409 `set_moved`：请从第一页重新读。

## 限制

每个令牌（没有令牌时每个人）每秒 10 个请求，一次最多 20 个；超过返回 429 `rate_limited`，带 `Retry-After`。运维用 `ONTOPOC_API_RATE` 和 `ONTOPOC_API_BURST` 调整。汇总、超过 50 个对象的一页，以及其他要读整张表的请求，还要等服务的重活名额；名额都占满时返回 503 `busy`，带 `Retry-After`。

## 行为请求和重试

`POST /api/v1/actions/request` 收 `{action, key, params, reason?, profile?, idempotency_key?}`，回答 `{request, record, state: "waiting"}`：一条等人批准的待批准记录；批准之前什么都不写。

`idempotency_key` 可不写，一行，1 到 64 个字，它标的是一次**尝试**，不是对象，也不是运行编号。同一个键、同一个请求再发一次（比如超时之后），得到第一次的请求现在的样子，带 `replayed: true`：不会多出一条待批准，也不占你的等待上限，`state` 是第一条记录现在的状态（`waiting`、`approved`、`rejected`、`withdrawn`、`expired`、`needs_look`）。同一个键换了请求是 409 `idempotency_conflict`。键是调用方自己的：按令牌和行为分开，别的令牌或别的行为可以用同样的字，谁也不能经它读到别人的请求。被拒绝的调用不占键，改好后可以用同一个键再发。

被驳回的请求用原来的键只会一直得到 `rejected`，所以同一个对象要重做，就是一次新的尝试、一个新键，例如 `CUBE-0412#2`；不要拿对象自己的编号当键。重放在检查调用的人、行为和你能写的列之后才查：看不到这个行为、或者已经看不到这个对象的调用方，得到的回答和这个键从没用过时完全一样。

收外部工具结果的行为，只写测得的值：把阶段（已报告、已审核）留给派生属性或批准的人，不让工具自己选阶段。

## Python 客户端

`sdk/python` 里是一个不依赖其他包的小客户端（Python 3.11 及以上）：`pip install ./sdk/python`。见 [sdk/python/README.md](../sdk/python/README.md) 和 [examples/sdk/quickstart.py](../examples/sdk/quickstart.py)。

```python
from ontopoc_client import Client
c = Client("https://ontopoc.example.com", token=token)
for order in c.objects("order").where("status", "eq", "shipped").iterate(page_size=1000):
    ...
```
