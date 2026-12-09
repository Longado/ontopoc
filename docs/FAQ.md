# Ontology FAQ

[中文](FAQ.zh.md) · The full answers, moved from the [README](../README.md).

## What is ontology engineering here?

Writing checkable definitions for business objects: how each is identified, what its codes mean, which rows count (a view) and which relations hold. In OntoPoc a person or a model puts a definition forward, code checks it against the data, and a different person confirms it.

## How is an ontology different from a knowledge graph?

An ontology first states which objects exist, how they are identified, and which relations are allowed. A knowledge graph usually also contains the specific instances and their links. OntoPoc keeps to the former, on data copied into its own workspace; it is not a knowledge-graph platform and does not provide a durable instance store.

## How is this different from generating an ontology automatically?

Recent work has a language model do most of the building of an ontology or a graph from text: AutoOntic ([arXiv 2611.15467](https://arxiv.org/abs/2611.15467)) induces types, a hierarchy and relation constraints, and Causals ([arXiv 2611.16267](https://arxiv.org/abs/2611.16267)) is a graph built from news. Both say what they leave unmeasured: AutoOntic's evaluation "does not directly measure extraction precision", and the Causals release "has no representative estimate of semantic accuracy". OntoPoc works on the step after drafting, and mainly on tables: code checks each definition against the data, a named person confirms it, and it goes back for another look when the data changes. A model may draft a definition, but Q&A and agents do not use it before those checks and a confirmation; until then a board shows a number that rests on it only to builders and admins, in grey with the reason, and not to viewers.

## How does this relate to a semantic layer?

A semantic layer defines metrics. It does not record who confirmed a definition, or notice when the data under it changes. OntoPoc does that part: each definition carries the person who confirmed it and the data version, goes back for another look when the data moves, and the AI refuses to use it until someone confirms it again. It keeps its own copy of the data. If you use dbt, upload `manifest.json` on the object types page: OntoPoc reads its model tests (unique, not_null, relationships, accepted_values) and proposes object types and relations, at most 50 per import and shown as a preview before anything is written; another builder still confirms each against the data. It does not read composite keys, dbt constraints, metrics, the semantic layer or dbt Cloud, it does not follow later changes to the manifest, and the import confirms nothing. It does not export to a specific semantic layer yet.

## Does OntoPoc use OWL or RDF?

Not inside. The team app keeps its own object model and does not run an OWL reasoner: OWL reads data under an open world, so two objects with the same key become one object, where OntoPoc refuses the repeated key. Anyone signed in, viewers included, can download the confirmed definitions they may see as two Turtle files from `GET /api/workspace/agent/schema` (builders and admins also find a link on the AI tool access page): OWL for object types, keys, properties and relations, SKOS for code meanings, and SHACL shapes for the key, code and cardinality checks and for the confirmed value rules that SHACL Core can say (conditional rules, month order and a code rule whose code list is not in the file are counted, not written). Views and derived properties are in them as text, not as OWL axioms, and no row of data is. rdflib and pyshacl read them in OntoPoc's tests; ROBOT with the HermiT reasoner was run once, by hand, on a sample, and no OWL profile is claimed for a downloaded file. What maps where, and what does not fit, is in [docs/STANDARDS.md](STANDARDS.md). The earlier screen has a separate Turtle export of its own.

## What is an ontology MCP, and how do I use it here?

Here, ontology MCP means an agent reading a team's confirmed ontology through MCP tools. With `ONTOPOC_TOOLSET=read` or a read-only personal token, OntoPoc's MCP server gives an agent eleven read tools (read definitions, ask, list and read the team threads the token started, run an OntoPoc Query, list unconfirmed items, read a derived property, see whether each definition is confirmed now, check a live skill pack, list and call the published functions an agent profile grants) for clients such as Claude Code, Claude Desktop and Cursor, over local stdio. Setup is under [MCP / Claude](../README.md#mcp--claude); the list is in [docs/MCP.md](MCP.md).

## Who is OntoPoc for today?

A small data team (three to eight people, ops, finance, data) that wants an AI to answer questions about its own tables, and wants it to refuse rather than answer quietly wrong. Builders write definitions and confirm each other's; viewers ask questions and read boards. Nobody outside the author has used it independently yet; the page has only been used on macOS.
