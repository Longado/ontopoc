<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="landing-page/public/assets/ontopoc-logo.png">
    <img src="landing-page/public/assets/ontopoc-logo-light.png" alt="OntoPoc" width="360">
  </picture>
</p>

<h1 align="center">OntoPoc</h1>
<p align="center"><strong>An ontology backbone: your tables and documents in one versioned model, each item tied to its source and the person who confirmed it. Answers come only from confirmed items.</strong></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue" alt="AGPL-3.0"></a>
  <img src="https://img.shields.io/badge/tested%20on-macOS-black" alt="tested on macOS">
  <img src="https://img.shields.io/badge/Python-3.11%2B-green" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/Node-22%2B-green" alt="Node 22+">
  <img src="https://img.shields.io/badge/status-Alpha-orange" alt="Alpha">
</p>

<p align="center">
  <a href="README.zh.md">中文</a> ·
  <a href="https://longado.github.io/ontopoc/">Website</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#mcp--claude">MCP / Claude</a> ·
  <a href="#more-docs">Docs</a> ·
  <a href="https://x.com/linyutai120479">X</a>
</p>

<p align="center">
  <img src="docs/media/ontopoc-hero.gif" alt="OntoPoc: business tables become definitions that wait for a person to confirm them" width="960">
</p>

## What it is

OntoPoc is an ontology backbone platform. It holds an organisation's tables and documents in one versioned model: terms and rules defined on the tables, and the document passages those rules cite. Every item is tied to its source, the person who confirmed it and the data version it was confirmed on. From that model it lists conflicting rules (two conditional rules on one column that no value can meet together), gaps (codes with no meaning, questions it has no definition for) and what a change sends back for review. It answers only from confirmed items and records what is missing instead of guessing.

The model has layers: sources, datasets, pipelines, then object types, relations, rules and actions, and on top of them Q&A and AI agents over MCP. Three properties hold across all of them:

- **Evidence and a named confirmer on every item.** Code checks each definition against every row, and each quote against its document; a second person confirms it. When only one person can confirm, two-person confirmation turns itself off and each self-confirmation is labelled. A value rule can cite a quote from a confirmed document.
- **Change reach.** When a dataset gets a new version, each confirmed definition that reads it is checked again; those that fail go back for another look, with what reads them. When a cited document is sent back or replaced, every rule citing it goes back. Before a change is confirmed, OntoPoc shows which board numbers it would move.
- **No guessing.** A question that rests on an unconfirmed definition is refused, never answered from an old or guessed meaning. The refusal says what it waits on and is kept like an answer.

It is alpha. So far the author is the only user, and it has only been run on macOS.

## Example

This example shows the three properties on tables.

The repo ships made-up sample data in [docs/pilot/sample](docs/pilot/sample/): 150 orders, 40 customers, and a `status_code` column from 0 to 5.

The `amount` column adds up to 162,960. The sum is correct, but it is not revenue: cancelled (4) and refunded (5) orders still carry an amount. Nothing in the table says so.

So builder Ann writes a view, *Valid orders*: status is Paid, Shipped or Delivered. Code runs it and reports that it keeps 107 of 150 rows. Builder Bob confirms it. Ask "What is the total amount of valid orders?" and the answer is **119,810**, with the view it used, who confirmed it, and the data version (orders v1).

Now Ann proposes an object type *Customer*, and nobody has confirmed it yet. Bob asks about customers:

```text
Q: How many customers are in Shenzhen?

Not answered: a definition the question uses is not confirmed. Object type "Customer":
Proposed, waiting for a second person to confirm; who can confirm: Admin, Bob
```

The language model was not called. This text comes from the code. (Admin is the admin account's display name.)

Then `orders_update.csv` arrives with a status code 6 that nobody has given a meaning. The code meanings, the Order type and the Valid orders view go back to "needs another look", and the valid-orders question is refused until someone writes a meaning for 6 and another builder confirms it.

Try it with two people in about 40 minutes: [docs/pilot/FIRST_DEFINITION.md](docs/pilot/FIRST_DEFINITION.md). The expected numbers are in [expected_numbers.txt](docs/pilot/sample/expected_numbers.txt). More on refusals: [docs/REFUSALS.md](docs/REFUSALS.md).

## Quick start

You need Python 3.11+ and Node 22+. A model key (DeepSeek or OpenRouter) is optional. Without one, Q&A and suggestions say the key is missing and everything else works.

### One command (Mac / Linux)

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc && ./scripts/ontopoc-start.sh
```

It installs the dependencies, builds the page, creates the first admin on the first run, and serves everything at `http://127.0.0.1:8767/`. Data lives in `~/.ontopoc/data` (change it with `ONTOPOC_DATA_DIR`, the port with `ONTOPOC_PORT`). For a team behind HTTPS, see [docs/DEPLOY.md](docs/DEPLOY.md). For a two-week trial with your team, use the [pilot kit](docs/pilot/README.md).

### Let your AI install it

Paste this into Claude Code or Codex:

```text
Install and run OntoPoc (https://github.com/Longado/ontopoc) on this machine:
1. Read the repository's README.md and follow "Quick start".
2. Check python3 --version ≥ 3.11 and node --version ≥ 22; if not, tell me how to install them and stop.
3. Clone the repository, run python3 -m pip install -e '.[sources]' in the repository root ([sources] adds the PostgreSQL, MySQL and SQL Server drivers; if the system Python does not allow a direct install, create a virtual environment first), and run npm ci in landing-page.
4. Ask me for a model key (DeepSeek or OpenRouter) and put it only in this terminal's DEEPSEEK_API_KEY or OPENROUTER_API_KEY; do not write it to any file.
5. From the repository root, first make the admin: PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin (I type the name and password myself).
6. Then start the service: PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server --origin http://127.0.0.1:5178
7. In another terminal, start the page: cd landing-page && npm run dev -- --host 127.0.0.1 --port 5178 --strictPort
8. Open http://127.0.0.1:5178/, sign in, upload docs/pilot/sample/orders.csv and customers.csv, and tell me how many rows each dataset shows.
```

### By hand

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc
python3 -m pip install -e '.[sources]'   # if the system Python refuses: python3 -m venv .venv && . .venv/bin/activate first
# optional, Python steps in pipelines (off until an admin turns them on): see docs/DEPLOY.md, "Python steps in pipelines"
(cd landing-page && npm ci)

# first time: create the admin (asks for a name and a password of at least 12 characters)
PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin

# terminal 1: the service (port 8767, data in output/ontology-runs/; --data-dir for another folder)
export OPENROUTER_API_KEY=your-key          # or DEEPSEEK_API_KEY; optional
PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server --origin http://127.0.0.1:5178

# terminal 2: the page
cd landing-page && npm run dev -- --host 127.0.0.1 --port 5178 --strictPort
```

The admin adds other people on the Users page. Roles and tokens: [docs/ACCOUNTS.md](docs/ACCOUNTS.md).

## MCP / Claude

An agent connects as a named person, with a personal token an admin makes on the AI tool access page. Start the service first, then run this from the repository root:

```bash
claude mcp add ontopoc -- env ONTOPOC_TOKEN=<your token> ONTOPOC_TOOLSET=read PYTHONPATH=$PWD/src python3 -m ontology_poc_generator.mcp_server
```

With `ONTOPOC_TOOLSET=read` the agent gets eleven read tools, limited to what that person may see (`ask` and `call_function` also keep a record of the call):

| Tool | What it does |
|---|---|
| `describe_definitions` | Lists the confirmed definitions |
| `ontopoc_query` | Computes a number from an [OntoPoc Query](docs/QUERY.md), with no model |
| `ask` | Asks a question in one sentence; `thread` starts or continues a team thread |
| `list_threads` | Lists the team threads this token started |
| `read_thread` | Reads one of them, each answer as the person may see it now |
| `list_unconfirmed` | Lists what cannot be used yet, and why |
| `read_derived_property` | Reads a confirmed derived property |
| `definition_standing` | Shows whether each definition is confirmed now, by whom, on which data version |
| `use_live_skill` | Checks a live skill pack before an answer; refuses when a definition it rests on moved |
| `list_functions` | Lists the published functions this person may call |
| `call_function` | Runs a published function (builder-written Python, in the sandbox, no model) through an agent profile that grants it, and returns its run record |

Anything that rests on an unconfirmed definition is refused, and the refusal is passed on with its reason. Keep `ONTOPOC_TOOLSET=read` set: without it, a token with the scope "all" also exposes the older screen's write tools. Claude Desktop, Cursor and other clients: the AI tool access page gives a JSON block. Full list: [docs/MCP.md](docs/MCP.md).

Your own code reads the same confirmed ontology through `/api/v1` (OpenAPI 3.1, a small Python client in `sdk/python`): [docs/API.md](docs/API.md).

## What it does

- Accounts with three roles: admin, builder, viewer.
- Data from CSV, Excel, or read-only PostgreSQL, MySQL and SQL Server. Tables are copied in, at most 500,000 rows and about 200 MB per pull. Every upload is a new version.
- Definitions: object types and keys, code meanings, relations, views, derived properties, value rules.
- Value rules that cite a passage of a confirmed document, and a check that lists pairs of rules no value can meet together.
- Actions: a person proposes a change to one object, another approves it, and it is written as a new data version.
- Two-person confirmation, stored with the data version.
- Q&A, boards and MCP tools that answer only from confirmed definitions.
- Answers quoted word for word from confirmed documents (contracts, manuals).
- Light pipelines and lineage.
- A download of the confirmed definitions as OWL, SKOS and SHACL (Turtle).

The language model sees table structure, confirmed meanings and the values of columns with few distinct values. It never sees your rows. Files and results stay on the machine that runs the service.

## What it does not do

- Handle large data.
- Run live queries against your database; it works on its own copy.
- Act as a knowledge-graph platform: instances stay rows in its copied datasets.
- Export to a specific semantic layer.

Known issues: [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).

## Where it is going

OntoPoc is growing into a full ontology platform: everything a team gets from a commercial ontology platform, plus its trust layer. The trust layer has five parts: every rule tied to its source sentence and a named confirmer; conflicts, gaps and change reach computed from the model; refusal before the model on anything unconfirmed; every AI draft checked by code (citations, vocabulary, defaults counted); and rulings recorded with their owner (in full: [docs/PRODUCT.md](docs/PRODUCT.md) §1, in Chinese). The platform means data from files and connected sources (copied in, never queried live), pipelines, an ontology of types, properties and relations (many-to-many included), questions answered by an agent (multi-step included), AI drafts of rule items and test cases, agents and skills, dashboards, low-code pages, notifications, and actions that write back. Each part grows within a boundary that keeps the trust layer ([docs/PRODUCT.md](docs/PRODUCT.md) §2, in Chinese):

- A new source pulls read-only; each pull is a new version, and what reads it is sent back when it changes.
- Pipeline operators report their counts; none drops or changes rows silently. A sandboxed Python step comes only after a security review.
- An action writes back only to hosts an admin allows, after approval and after the data is written; the body sent is recorded.
- An agent plans at most 3 read-only queries per user action; code runs them and keeps a trace of each step. It never writes or confirms.
- A dashboard or low-code page component keeps its definitions' status; one that rests on an unconfirmed definition is drawn grey.

Built: rule items in a closed catalogue of condition forms, each citing one clause of a confirmed document; clause-level diffs between two versions of a requirement document, with what the change reaches; a case check that holds an existing case set against the rule items; a question queue of the judgement calls left open, each ruled on by a named person; which cases a new document version affects; splitting rows in a pipeline (`split_rows`); page forms for rule items; and Excel import fidelity.

In progress: many-to-many relations, a pipeline canvas, a rule drafter and a case drafter. Every AI draft is checked by code (citations, vocabulary, defaults counted) and waits for a named person.

## FAQ

**How is this different from a semantic layer?** A semantic layer defines metrics. OntoPoc records who confirmed each definition and on which data version, and stops the AI from using it once the data moves. It can import the tests in a dbt `manifest.json` as proposals.

**Does it use OWL or RDF?** Not inside. You can download the confirmed definitions as Turtle files. The SHACL file, `shapes.ttl`, also holds the confirmed value rules, except three kinds, which it counts but does not write: conditional rules, the order of two months, and a code rule whose code list is not in the file. See [docs/STANDARDS.md](docs/STANDARDS.md).

**What if my team has only one builder?** Then that builder can confirm their own proposals, and the log marks each such confirmation.

More questions: [docs/FAQ.md](docs/FAQ.md).

## More docs

| Document | About |
|---|---|
| [docs/REFUSALS.md](docs/REFUSALS.md) | Every kind of refusal, and the confirmation steps in full |
| [docs/DETAILS.md](docs/DETAILS.md) | Each part in detail, privacy, how to contribute |
| [docs/FAQ.md](docs/FAQ.md) | Ontology FAQ |
| [docs/MCP.md](docs/MCP.md) | The MCP tools |
| [docs/QUERY.md](docs/QUERY.md) | OntoPoc Query |
| [docs/pilot/README.md](docs/pilot/README.md) | The two-week pilot kit |
| [docs/LEGACY_SCREEN.md](docs/LEGACY_SCREEN.md) | The earlier run-based screen (`legacy.html`); the Claude Code plugin that drives it is in [DETAILS](docs/DETAILS.md#setup-notes) |

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -q   # backend; install ".[check,sources]" first
npm --prefix landing-page run test:unit                    # page
```

Read the [development guardrails](docs/DEVELOPMENT_GUARDRAILS.md) before a pull request. Issues and pull requests are welcome; ways to help are in [docs/DETAILS.md](docs/DETAILS.md#contributing).

## License

[AGPL-3.0](LICENSE) © Yutai Lin. v0.2.0 and earlier stay under MIT. For a commercial license, see [NOTICE.md](NOTICE.md).

<!-- mcp-name: io.github.Longado/ontopoc -->
