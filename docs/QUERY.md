# OntoPoc Query

[中文](QUERY.zh.md)

If you know a little SQL, you can write it. You write about business objects, not tables. Every result says which confirmed definitions it used, and every query is computed with the asker's permissions.

```sql
SELECT c.name, sum(o.amount) AS total
FROM (o:order)-[:order_customer]->(c:customer)
WHERE o.status_code <> 'Cancelled'
GROUP BY c.name
ORDER BY total DESC
LIMIT 3
```

The code blocks use the names of the pilot sample (`docs/pilot/sample`). The comparison and the inline examples below come from the planted test workspace that `scripts/query_value_report.py` builds, so they keep its Chinese names: 订单 is order, 客户 is customer, 订单属于客户 is "order belongs to customer", 客户名称 is customer name, 金额 is amount, 状态码 is status code, 已取消 is cancelled, 下单日期 is order date, 承诺日期 is promised date.

## Why not just write SQL

If there is only one business database, isn't a general-purpose agent with a database connection enough? Below are the same questions on the same demo data: on one side SQL written by hand by someone with access to the database, on the other OntoPoc Query. The numbers come from `scripts/query_value_report.py`, which uses no model and can be rerun.

**On ordinary questions, both give the same numbers.** Five questions (a count, a sum with a condition, a top three, a grouping by customer tier, and a two-step path from after-sales tickets through orders to product category) give exactly the same results. OntoPoc Query is not a new way to get things wrong.

**Five traps. SQL gives a number every time, with no warning:**

| Situation | Hand-written SQL | OntoPoc Query |
|---|---|---|
| Row rule: Vera may see only the orders of customer KH001 | `count(*)` = **160**, whoever asks | **5**, and it says "by the row rule, only your rows were read (customer ID = KH001)" |
| A code changed meaning: in the newly uploaded orders table, every status code went up by 1 | `状态码 = '2'` = **48**, and it is really counting orders in production | Refused, pointing out that the values of the status code changed: 3 is new, 0 no longer appears, and who needs to confirm again |
| A join counts rows twice: KH012 has two rows in the customer table | After the `JOIN` the total is **2,737,200**; the real order total is 2,726,470 | Refused, saying KH012 appears 2 times, the 2 rows joined to it become 2 more rows, and a total by customer would count them twice |
| A hidden column: only Ann may see the amount, and Carl asks | `sum(金额)` reads it anyway | For Carl the property does not exist; the answer is the same as for a misspelt property, and does not reveal that it exists |
| A column stored as text (some platforms store every column of a dataset except the key as text): orders with an amount over 20000 | `金额 > 20000` = **160**, because text is always "greater than" a number | **57**, compared as numbers. Values that cannot be read as numbers are counted separately, never quietly counted in or dropped |

Writing OntoPoc Query instead of JSON cuts the characters needed for the same 5 questions from 902 to 423, about the same as SQL (424). Whether a model gets it wrong less often when writing it still has to be measured with a real model (see [Letting the Q&A model write the query](#letting-the-qa-model-write-the-query)); no conclusion yet.

## How to write it

- `FROM` is a path: `(o:订单)-[:订单属于客户]->(c:客户)`. The arrow can go the other way, `<-[:关系]-`, and if you are unsure of the direction write `-[:关系]-`. Separate several paths with commas; the same alias means the same object: `(o:订单)-[:订单属于客户]->(c:客户), (o)-[:订单买的产品]->(p:产品)`.
- Object types and relations can be written by their Chinese name or their English name (`order`, `order_customer`). Other names are only for questions; in a query, write the name or the English name.
- `SELECT` computes one number only: `count(o)`, `count(*)`, `sum(o.金额)`, `avg(o.金额)`, `share(o.状态码 = '已取消')` (a share). Any other column goes in `GROUP BY`, as in SQL.
- `WHERE` goes on the object being counted or computed. You can use `=`, `<>`, `NOT IN (…)`, and join several conditions with `AND`. For a code column, write the meaning directly, for example `'已取消'`; the query swaps in its code and notes in the result that this meaning was used.
- A confirmed view: `WHERE o IN VIEW 有效订单` takes o's rows by the view before anything is counted, as a view named in Q&A does, and the answer's definitions name it with who confirmed it. Like a condition, it goes on the object being counted or computed, and only a confirmed view of its type that you may use can be named; another name is refused, listing the views of that type. `NOT IN VIEW` and a view in `SELECT GRAPH` are refused.
- Ranges: `o.金额 > 20000`, `>=`, `<`, `<=`, `o.下单日期 BETWEEN '2026-01-01' AND '2026-03-31'` (both ends included).
  - When both sides read as numbers, they are compared as numbers; when both read as dates, as dates.
  - Dates are read as `2026-01-02`, `2026/1/2`, `2026.01.02` or `2026年1月2日`, with or without a time, and count as that whole day. One date may use only one separator; `2026.5` and `2026-01/02` are not dates. Dates must be quoted.
  - A month on its own (`'2026-02'`, `'2026年2月'`) means the whole month: `<= '2026-01'` includes all of January, `> '2026-02'` starts from March, and `BETWEEN '2026-01' AND '2026-02'` is January and February.
  - A lower bound above the upper bound (for example `BETWEEN 9 AND 1`) is refused outright, never a silent 0.
  - A bound that is neither a number nor a date is refused outright. Values in the data that cannot be read as numbers or dates do not match, and are counted separately in the result, with a few examples.
- Comparing with today: `o.承诺日期 < today`, `BETWEEN '2026-01-01' AND today`. `today` takes no quotes and can be compared only with a date property. When the query runs, it becomes that day in the time zone of the service, and `today` in the answer says which day and which time zone were used. Only this unquoted word counts: `'today'` in quotes, `'today'` given as a parameter, and `today` compared with a number are all plain text and are refused as before. In Q&A, the structured query the model writes also counts only a value written exactly as `"today"` on the bound of a date-property range (`"Today "` does not count). Board queries do not accept `today`. There is no other relative time: `yesterday`, this week and last month are not understood and are refused.
- By month or year: `SELECT month(o.下单日期), sum(o.金额) … GROUP BY month(o.下单日期)`, and `year()` the same way. Objects with no date, or a date that cannot be read, go under "no value to group by".
- `ORDER BY` sorts by the computed number (`DESC` high to low, `ASC` low to high), and `LIMIT n` keeps only the first n groups.
- Start objects with no linked object (a query that walks a relation): write `LINKS INNER` as the last clause to keep only the start objects that have one, or `LINKS KEPT` to keep them all and have the answer count those with none (`answer.links`: `mode`, `kept_without_link`, `left_out`). A link to an object the asker may not read is no link. Writing neither changes nothing: the answer is what it always was and has no `links`. It is refused on a query that walks no relation. In the structured query it is `links: "inner" | "kept"`; asked in steps with `links: "question"` the model may write it in a step (prompt version `+link_choice.v1`); the explorer's chart takes `links` in the chart for a group through a relation.
- A relation may store a default (`link_default`: `inner` or `kept`), set by a builder on the relation page and confirmed by another person like any other change to it. When a query chooses nothing, each walk takes the default of the relations on it (relations that disagree on one walk: the stricter, `inner`, wins; walks on different relations are treated each its own way, `mode: "mixed"` when they differ), and the answer says `from: "relation"` and which relations (`by`). A choice made in the query, in a `LINKS` clause or on the explorer toggle wins. A saved answer keeps the treatment it was worked out with. The default applies to every query that walks the relation, from either end of it, and that includes confirmed measures, cases, rules and checks: their numbers can change once a default is confirmed.
- `$name` is a parameter, given a value with `params` when called. A parameter is only ever a value, never read as query text: type `KH001' OR '1'='1` on a board and it looks for a customer whose ID is that string, and the result is no data. A template that pastes the value straight into an SQL string would count all 160 orders.
- `SELECT count(c) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE o.状态码 = '已取消'` counts the customers who have cancelled orders.

## Drawing a graph: SELECT GRAPH

Instead of computing a number, this draws the objects themselves and the relations between them:

```sql
SELECT GRAPH
FROM (o:order)-[:order_customer]->(c:customer)
WHERE o.status_code = 'Cancelled'
LIMIT 10
```

- The first node in FROM is the start. `WHERE` can go only on the start, as when computing a number. The first `LIMIT` start objects that meet the conditions, in the order of the data, are taken: 20 if you write none, 100 at most.
- Each path goes out from these start objects, and every object and link reached is drawn. One graph draws at most 400 objects; past that it stops and says "only part was drawn".
- The answer says how many start objects meet the conditions in all, and how many of them were drawn.
- It draws by the rows and properties the asker may read: with a row rule, only their rows; hidden columns do not appear on the nodes. For example, if customer name is hidden from them, customer nodes show only the ID.
- The meanings and relations used must be confirmed, as when computing a number. An order whose customer ID is not found in the customer table does not connect to a customer.
- A viewer sees only numbers, never objects one by one, so a viewer is refused (403). Board widgets and the Q&A model also use only number queries; `SELECT GRAPH` is used only under "Write a query" on the Q&A page.
- On the page, the start objects are in the left column, and each column to the right is one more step. Click an object and its links light up.

## Listing objects, finding one by key: SELECT LIST, SELECT ONE

Instead of computing a number, these give the objects themselves:

```sql
SELECT LIST o
FROM (o:order)
WHERE o.urgency = 'Rush' AND o.promised_date < today
```

```sql
SELECT ONE m FROM (m:measure) WHERE m.measure_id = 'M-17'
```

(`urgency`, `promised_date`, `measure` and `measure_id` are illustrative names; the pilot sample has no such columns.)

- The objects `SELECT LIST` lists are exactly those `count(o)` would count under the same conditions: the same conditions, worked out on the same rows and properties the asker may read. When the model in Q&A names a view (`views`, or `definitions_used` in the structured query), code takes the rows by the view first, as when computing a number. The line under the answer says by which view and which conditions the objects were picked, and conditions the model added by itself are marked as usual.
- Writing only `o` gives the key and the first 8 properties; `SELECT LIST o.金额, o.状态码` gives the key and these properties. Values of code columns come with their confirmed meanings (`meanings` in `columns`).
- It can only be the objects of one object type: one node in `FROM`, not following relations, with no `GROUP BY` or `ORDER BY`.
- Objects are sorted by key, at most 50 to a page. `LIMIT n` is the page size, 1 to 50; more than 50 is refused outright, never silently cut. `answer.total` is how many match in all (that the asker may see), and `answer.objects` holds this page: `columns`, `rows`, `page`, `pages`, `page_size`, `order_by`. To turn pages, give `page` in the API; a page number past the last page gives the last page.
- When the model in Q&A writes a sum, an average, a share, a grouping, a ranking or a path along relations as well as the list, the list is ignored and the number is answered as it would be anyway (as if no list had been written). When it is only a count, the count comes first as before, followed by these objects in `answer.objects`, with the numbers beside it (`beside`) as before. Looking up by key is a condition and is never dropped: written beside a number, the whole answer is refused (`query_limit`, as before), and an answer that looks up by key is never a number.
- `SELECT ONE` must spell out the whole key, one `=` per key column, and no other conditions. Key values are compared as stored (numbers in the ordinary way, so `1.0` equals `1`), and the value is a bound parameter, never read as query text. It gives the properties of this object the asker may see (columns they cannot see are not there), the meanings of code columns, and the confirmed row-by-row derived properties (functions) on this type; counts along relations are not included.
- A key the asker's row rule hides gets exactly the same answer as a key that does not exist (`no_data`, "there is no 订单 with 订单号 = …"), without revealing that it exists.
- When the question names a confirmed view (the model in Q&A writes it in `definitions_used` or `views`), only the rows that view keeps are searched, and the line under the answer gives the view's name. A key outside the view gets exactly the same answer as a key that does not exist. When the question names a view and the model did not use it, it is refused, as when computing a number. Picking rows by meaning (for example "rush ones") is not a condition looking up by key can take, and is refused.
- Viewers can use it too: a viewer can already see the objects of confirmed types on a type's Objects page (by the row rule, without the columns they cannot see), and this gives no more than that. `SELECT GRAPH` is still not given to viewers.
- Board query widgets give only numbers and do not accept `SELECT LIST` or `SELECT ONE`.

## Many-to-many relations and keys on several columns

A relation may join on 2 to 4 column pairs (`site + slot = site + slot`): a row finds the other side when every pair holds. A many-to-many relation goes through a link dataset (each row names one object at each end; its columns must hold each type's whole key for a query to walk it) or joins the two types on a key they share (`variable + value`). The relation check counts each side: rows matched and not, keys that would match only once letter case and spaces are ignored (near misses, never joined), and for a link the rows that find neither end. `via`, `GROUP BY` across it and `SELECT GRAPH` walk it like any relation; `SELECT LIST` follows no relation of any kind.

A sum or count grouped across a many-to-many relation can put one object in several groups. Each group is right on its own, but the groups together add up to more than the total, so the answer says so in `evidence.overlap` (how many objects, a few of them, the relation), and the page shows it under the answer. The total in `answer.measure` counts each object once. Counting the objects reached (`count(g)`) counts each once. The explorer's pivot, a derived property's path and a notice condition over a relation follow these relations too, and relations on several column pairs. A derived sum or average across a many-to-many relation carries the doubled-sum flag (`doubled`: the relations, how many far objects went into more than one value, how many objects counted one far object more than once): each value is right on its own, but adding the values up counts those objects twice. The flag travels into the explorer's charts and the boards that add the values up, counted over the rows charted (each bar over its own rows); a notice condition reads one object's value, which is flagged only when it counted one far object twice. A count of distinct far objects is not flagged. A path that fans out twice, once through a many-to-many relation, can reach one far object several times for one object: a sum, an average, a median or a count over it is refused, and a distinct count of the far objects offered.

## What is not supported yet

These are refused outright, with the reason, and never read as meaning something else:

- `OR`, `IN` with several values, `LIKE`, `IS NULL`, `HAVING`, `JOIN`;
- grouping by week or quarter (there are only `month()` and `year()` for now);
- conditions on another object (for example filtering orders by customer tier);
- computing two numbers at once;
- a node in `FROM` that is not used. Joining one table too many in SQL quietly drops the rows that do not connect; this does not, so it asks you to remove it.

## Grammar (the part that has nothing to do with OntoPoc)

`src/ontology_poc_generator/ontopoc_query.py` depends only on the Python standard library. Its input is a catalog (type → properties, relation → its two ends) and its output is a structured query. A test makes sure it imports no other OntoPoc module, so if it is lifted out later, copying this one file is enough.

```
query     := SELECT item {, item} FROM chain {, chain} [WHERE cond {AND cond}] [GROUP BY group {, group}] [ORDER BY target [ASC|DESC]] [LIMIT n] [LINKS INNER|KEPT]
           | SELECT GRAPH FROM chain {, chain} [WHERE cond {AND cond}] [LIMIT n]
           | SELECT LIST var [{, var.property}] FROM node [WHERE cond {AND cond}] [LIMIT n]
           | SELECT ONE var FROM node WHERE ref = value {AND ref = value}
item      := group | agg [AS name]
group     := ref | month(ref) | year(ref)
agg       := count(var) | count(*) | sum(ref) | avg(ref) | share(ref = value)
chain     := node {edge node}
node      := (var[:type])
edge      := -[:relation]-> | <-[:relation]- | -[:relation]-
cond      := ref = value | ref <> value | ref != value | ref [NOT] IN (value {, value})
           | ref (> | >= | < | <=) value | ref BETWEEN value AND value
           | var IN VIEW name
ref       := var.property
value     := 'text' | number | $param            (a range bound can also be today)
target    := name | agg
```

Names can be in Chinese, or wrapped in backticks. Keywords are case-insensitive, and anything after `--` is a comment.

## API

- `POST /api/workspace/query {text, params?, page?}`: runs with the asker's permissions (`page` is the page of a `SELECT LIST`). Returns `status`, `answer`, `definitions` (the confirmed definitions used, with who confirmed them), `limited_by_rule`, `query` (the compiled structured query) and `text` (the canonical form). A mistake returns 400 and says what can be written, for example which relations and which properties this type has.
- `POST /api/workspace/query/text {query}`: writes a structured query (the kind the model writes in Q&A) back as OntoPoc Query text. A `'today'` in it is written as quoted text, unchanged; only an answer that really was computed against today has a `query_text` with an unquoted `today`.
- Viewers and read-only tokens can both use it. It calls no model and is not recorded in the Q&A history.
- MCP: outside agents use the `ontopoc_query` tool; see [MCP.md](MCP.md).
- When an answer to "which ones" is saved, only the columns and paging are kept, not the rows. `GET /api/workspace/ask/<id>?page=N` works it out again on opening, from the rows, columns and definitions the person opening it may see now (the answer carries `again: true`), and turning pages works the same way.
- Every Q&A answer carries `query_text`: the question written as an OntoPoc Query. Code writes it from the query that actually ran, never from text the model wrote (when a number is written beside a list, it is that number's query). Code columns are written as their confirmed meaning (`'已取消'`), not the code itself. When the answer's rows were chosen by a confirmed view, the text names it first in `WHERE` (`o IN VIEW 有效订单`), so pasted back into "Write a query" it runs to the same answer. The same writing is used wherever OntoPoc shows a query: a step of a plan, a needed question's answer, a drafted board's component. It is included only when this text runs as the same query.

## On the page

The Q&A page has two ways in: "Ask" and "Write a query". "Write a query" computes on the rows you may see and shows the result on the same card as an answer, including the definitions used, who confirmed them, and which rows a row rule limited. Under every answer are "Written as query" and "Edit as query": "Edit as query" puts this question's query in the query box, and you can run it again after editing.

## On a board

A board widget can be an OntoPoc Query (choose the kind "Ontology query"), that is, a saved query. Every time someone opens the board, it is computed again on the rows and properties that person may see, with no model call.

- **Parameters.** A board can have up to 4 parameters (name, display name, default value), and the board shows an input box for each at the top. Every `$name` in a query must be a parameter of the board and must have a default value, so there is always a number when the board opens, and the query can be computed once on saving to check it is written correctly. When a viewer types another value in the box and presses Enter or leaves the box, every query that uses it is computed again with that value; clearing the box goes back to the default.
- **Everyone sees their own rows.** On the same board with the same parameter, Vera, who may see only KH026, sees her 9 orders, with "Only rows you can see" under the card; if she changes the parameter to KH001, she sees "no data", not someone else's number. An SQL board on one shared database connection shows everyone the same number.
- **What you cannot see is not mentioned.** When a viewer cannot compute a query widget, they are told only which kind of reason it is: they cannot see a type or property it uses; a definition it uses is not confirmed right now; or the parameter value they typed cannot be used here (the same widget computes with the default). They are not told what the query read, and are not shown the query text, because the reason might contain a column name hidden from them. The exact reason is told only to the board's owner and admins. Query widgets do not keep a "last confirmed number".
- The filter bar (picking a field's values) applies only to other kinds of widget; a query widget's conditions are in the query, changed through parameters.
- API: `POST /api/workspace/dashboards/data {id, bar, params}`. The `params` returned are each parameter and the value used this time. A query widget's result has the same shape as a Q&A answer (`status`, `answer`, `text`, `definitions`, `limited_by_rule`), plus `standing`.

"Write a query" on the Q&A page also takes parameters: when the query has a `$name`, a matching input box appears under the query box.

## Letting the Q&A model write the query

`POST /api/workspace/ask {question, writes: "query"}` has the model write OntoPoc Query instead of JSON. The default is still `"json"`.

- The model sees the same as when writing JSON: types, properties, relations, confirmed meanings and views, with `also_called` for those that have other names, and no data rows. A question that uses a definition's other name is checked the same as one that uses its name.
- The text it writes is compiled and run the same way as "Write a query", with the asker's permissions. Which meanings were used is read from the text (`=` wants these rows; `<>` and `NOT IN` exclude them), not taken from what the model says about itself. A question that mentions a meaning the query does not use is refused, rather than given a wrong number.
- When the question needs a view (for example "valid orders"), the model writes its name in `views`, and code takes the rows by the view before computing.
- If the text does not compile, the answer is "this way of asking is not supported", saying what could not be read, with the model's original text kept in `written`. No retry, no number.
- The answer also carries `writes: "query"` and `written`; `query_text` is the canonical form.
- Which of the two forms goes wrong less often is measured with `scripts/real_model_check.py --writes both --repeat 3`: the same questions, asked in each form in turn, counted separately.

## A question in steps

`POST /api/workspace/ask {question, writes: "steps", conversation?}` has the model write a plan of at most 5 OntoPoc Queries in one call (prompt `workspace_query_text.v3`, `src/ontology_poc_generator/ask_steps.py`). Code runs them in order; the model sees nothing between steps.

- A later step uses an earlier step's objects only as a list condition: `WHERE p IN (STEP 1)`. `p` can be any node in `FROM`, so the condition crosses confirmed relations, many-to-many included: `SELECT count(c) FROM (c:customer)<-[:order_customer]-(o:order)-[:order_product]->(p:product) WHERE p IN (STEP 1)` counts the customers with an order of a product step 1 found. A step's objects are those a `SELECT LIST` lists, or those a `count(x)` with no `GROUP BY` counts; a sum, a share or a grouping gives numbers, and a later step cannot use them. A step whose objects a later step uses cannot be cut (`LIMIT`, or `ORDER BY` with `LIMIT`): `LIMIT` only sets the page a list shows. The plan goes back to the model once with that reason; ask for the top N as its own question.
- `p IN (STEP k)` holds `p` itself to step k's objects wherever `p` stands, as `WHERE p.id IN (...)` does in a SQL join: at the start, at a node the walk or a `GROUP BY` passes through, or at the end of the walk. `SELECT count(p) FROM (c:customer)<-…-(o:order)-…->(p:product) WHERE c.city = 'Ningbo' AND p IN (STEP 1)` counts only the step-1 products those customers bought, not every product of the customers who bought one. When `p`'s type also stands at another node of the walk (an order to its customer to the customer's other orders), holding one node alone cannot be done, and the step goes back to the model once with the reason.
- With more than one step, a meaning or view the question names has to be applied by some step. When none applies it ("how many cancelled orders do the motor customers have" with no step on the status), the answer is refused with the words a single query is refused with, and nothing runs.
- Every step is checked before any runs. A step that names a definition that is not confirmed refuses the whole answer, naming the step; a 6th step is refused and nothing runs (a 4th before W5). A plan that cannot be read gets one more call with the reason, and no more (at most 2 model calls; a question counts once in the hourly allowance).
- Before a step runs, each value its `WHERE` writes is looked up among the stored values of its column, in the rows the asker may read: `exact`, `partial` or `absent`. An absent value stops the plan, "not in the data", with the closest values the asker may read. A step in the middle that finds nothing stops it too. Neither is passed on as 0.
- Each step runs with the asker's row rules and hidden columns. The answer is the last step's, with `trace` (each step: the query code compiled as `query_text`, the model's `written` text and `purpose`, `status`, `count`, the definitions it stood on and who confirmed them, `datasets`, `limited_by_rule`, `anchors`, `ms`; steps that failed or did not run are there too) and `numbers` (each number of the answer with its step and query). The trace keeps counts, not the rows a step found. A list at the end of a plan is not worked out again when the answer is reopened (`rows_not_kept`).
- `conversation` (the page's thread id) carries this person's last 3 kept turns in it into the call as `earlier`: each question, its plan, how many each step found, and the numbers the answer showed (`figures`: the total, the measure and the group values, as numbers; a group's label is not carried). Never a row; a measure or group value over a column marked not to be sent is not carried. A turn that read a type the asker can no longer see, or that was worked out before their row rules or hidden columns changed, is dropped whole, and the answer's `carried.dropped` names each dropped turn and why (the reason names nothing kept; how many turns went in is not said, since that depends on what is kept from the asker). Another person's turns, and other conversations, are not read. On the page "In steps" starts ticked, and the test chat and the agent link chat carry a conversation of their own (W5).

## Team threads

`POST /api/workspace/ask {question, thread: "new" | <id>, profile?}` asks in steps (above) inside a thread the workspace shares (`src/ontology_poc_generator/ask_threads.py`). `"new"` starts one; an id continues it. A thread holds at most 20 turns (409 after that). `writes` other than `steps`, `conversation`, an agent link and a test chat are refused with a thread, and so is a profile that does not answer in steps.

- **Who sees what.** `GET /api/workspace/ask/threads` lists the threads (latest turn first, at most 100) to every member who may read the workspace; `GET /api/workspace/ask/threads/<id>` reads one, every turn with its asker, time, profile, query, trace and basis. A token lists and reads only the threads it started; a demo guest only their own.
- **Each answer as the reader may see it now (`shown`).** The asker gets their turn as a reopened answer: row rules, hidden columns, definitions and data are checked again (`kept`). An admin gets the kept answer of anyone, marked `kept_for`. Anyone else gets the turn worked out again from its kept plan under their own row rules and hidden columns, with no model call (`again`); the model's reasoning and step purposes are not shown. A turn whose plan reads a type, a definition or a column the reader may not see is `hidden`: "Not visible to you", with no number.
- **The question itself.** Its asker and an admin always read a turn's question. Another member reads it (in the list, as the thread's title, in the turn, over MCP, and carried into their follow-up as `earlier`) only when both hold: nothing in the whole workspace is kept from them (no object type they may not open, including one not yet confirmed for a viewer, and no column kept from them), whatever the asker could or can see; row rules hide no names, so they do not count; and the kept record passes: they may see every type, relation, definition and column the turn names or reads, and the turn holds an answer worked out on types (a refused or failed turn's question is its asker's alone). Otherwise it reads "Question not visible to you" and is not carried at all. The words are never scanned to decide this: a name has synonyms, paraphrases and other languages. So a member kept from any type or column reads only their own questions in threads, never another member's.
- **Why worked out again, not kept numbers.** The other way was to keep an access fingerprint with each answer (row rules, hidden columns, types, definitions, ...) and show kept numbers to a reader with the same fingerprint. Every input to what a person may see would have to be in it; one that is left out, now or later, shows numbers silently to someone who may not see them. Working the plan out again goes through the same code as a fresh ask, so a new access rule covers threads with no change here. What it costs: a reader other than the asker sees today's numbers, not the asker's, and a list's rows are not kept (`rows_not_kept`).
- **Continuing.** Anyone who may ask may continue any thread they can read. The thread's last 3 turns go to the model as `earlier`, the same way as `conversation`: the continuer's own turn, when their access is unchanged, with its plan and counts; another person's turn with its plan only when the continuer may see everything it reads, and otherwise its question alone. Never a row or a number. The new turn runs under the continuer's access and today's definitions.
- **Stale.** A turn whose definition changed or went back for another look carries `changed` (each with its `cause_word`), shown as "Stale: X changed (cause)". Continuing runs under the current definitions.
- **Deleting.** `POST /api/workspace/ask/threads/delete {id}`, by the person who started it or an admin (403 for a token). The thread, its turns and their kept answers are deleted; the audit log keeps one line, `qa_thread_deleted` with the number of turns, and no question or answer. The delete runs with SQLite's `secure_delete` on, so the freed pages are overwritten.

## Compared with other approaches

- **Cypher / ISO GQL / SQL:2023's `GRAPH_TABLE … MATCH`**: the path form `(a:类型)-[:关系]->(b)` comes from here; it is not a syntax we invented.
- **Ontop (virtual knowledge graphs)**: it does not copy the data, and rewrites queries on the ontology into SQL on the source database. We do not copy the data either: a query compiles into the same query Q&A uses, computed on the rows the asker may read. Once data grows, this step could be pushed down to the source database the way Ontop does it.
- **Semantic layers such as Malloy, LookML, dbt MetricFlow and Cube**: what is most useful about them is that a relation is defined once, and joins do not count twice. Our relations are defined once too, and when the data would make rows multiply, the relation cannot be confirmed and the query says why.
- **Copying the data into a platform first, and letting an agent judge on the spot**: the data is first copied into the platform's own database, and each time, the agent guesses what a status code means from the distribution of the data. Our code meanings are confirmed once and shared by every query; when the data changes, the answer is refused instead of being guessed again.
