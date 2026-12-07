# OntoPoc development guardrails

[中文](DEVELOPMENT_GUARDRAILS.zh.md)

This is not an architecture document. It is where you decide "should we build this now".

> Each round of development may do one thing only: move one real pain point forward to one decision a user can make. Code that does not change what the user does next is, by default, not written.

## 1. The product slice now

Since 2026-09-14. One user: an FDE / implementation consultant (or a company's data lead). One question: given a company's business files, can you quickly get that company's ontology, and is the ontology any good?

```text
Upload business files (tables: CSV / Excel; documents: Markdown / text / Word / PDF)
        ↓
The model proposes an ontology (tables: only headers, example values and counts code took over every row; documents: every item quotes the source) → code verifies it, and sends it back to redo on errors
        ↓
Automatic evaluation: does the ontology fit the data (code) / can it answer business questions (the model writes the questions, code runs them) / how does it compare with a reference answer (code)
        ↓
A person looks at the result and decides whether it can be used; company files and results stay on this machine
```

The division of work does not change. Data comes from the source and is never guessed by the front end. The model only judges; loops, retries, stopping and verification are all in code. The page does not compute the business logic a second time. People make the final decision. An action counts as done only with a real external receipt.

## 2. Write five lines before you start

```text
Pain: where is the user stuck right now?
Decision: what does the user need to decide?
Outcome: when this round is done, what new thing can the user do?
Non-goals: what is this round clearly not doing?
Smallest path: which existing pages and functions does it reuse?
```

If you cannot write the `Decision` in one sentence, stop and go back to the scenario.

## 3. When a new mechanism may come in

| Candidate mechanism | Add it only when this is blocking |
|---|---|
| A new abstraction or adapter | This round already has a second real caller, and the duplicated code is blocking delivery |
| Persistence, multi-person collaboration | The user really needs to leave the page and carry on later, to hold someone accountable, or to split the work |
| Fuzzy matching, an entity resolution engine | Name matching (the model proposes, code verifies) has been shown not to be enough, and labelled data says where it falls short |
| General roles, an ontology platform for any question | Since the direction set on 2026-09-14, "an ontology from any company's files" is the main line. Since 2026-12-07 the direction is a full ontology platform: new sources, pipeline operators, dashboards, low-code pages, write-back and the agent's query plan may all grow, each within its boundary in [PRODUCT.md](PRODUCT.md) §2, and each still comes in only when this table's real blocker is there. Still exactly one artefact grammar (D22.2, 2026-12-06), `plain` (`grammars/plain.py`, a column mapping: which columns hold a case's id, purpose, requirement ids, version, steps and expected cells, and an executed record's id, outcome, steps and what was observed), read by the case check. A second grammar, or a grammar people configure beyond naming columns, needs its own ruling |
| A new page or route | No existing page can carry the user through this decision |
| Deployment, cloud services | Someone needs to open it somewhere other than this machine |

"We may need it later", "the architecture would be more complete" and "there is an open-source solution" are not reasons to bring something in.

## 4. Rules for model calls

- Prompts are code: they live in module constants with a version number, and every output records the model name and prompt version.
- Output must be structured, and code checks it field by field. Judgements must come with evidence, and code checks the evidence really is in the source.
- In one user action, model calls are chained at most 3 steps deep. Each parallel call must be able to say which human judgement it serves (upload: the draft, two more runs to compare stability, answering the questions in the purpose). Retries happen only in code, and stop when there is no progress.
- The one exception is running through the "questions to answer". One action makes many calls, but each is one question asked once, not chained to the others (each is still at most one step), and each serves the same judgement: does the AI answer this question correctly? It has its own limits: at most 30 questions on the list, each asked at most 5 times (at most 150 calls in one action), and at most 300 calls across all runs in any 24 hours. The page states the most calls this run can make before it starts. Tokens and demo visitors cannot start it, and it does not count towards a person's hourly question allowance. If the model cannot be reached, it stops, and questions not asked are marked "not asked".
- temperature is fixed at 0. Before changing the model or a prompt, compare on human-labelled samples first.
- Anything a rule or a query can do is not handed to the model.

## 5. When to stop expanding

- A new layer, interface or state does not change this round's user decision;
- the front end and back end hold two sets of business judgement, or two authoritative states;
- a general capability is being designed for a future need with no second caller;
- the tests mainly protect internal structure, not results the user can see;
- a feature's name has turned from a concrete business action into "platform", "engine", "hub" or "framework" (the one allowed exception, D22.2: `grammars/plain.py`, named for the table format it reads, not a "grammar engine");
- this round's files go beyond the `Smallest path` written before starting.

## 6. Definition of done for a round

- What the user sees supports the target decision;
- data gaps and the limits of what it can do are shown to the user directly;
- no duplicated computation, no duplicated source of truth, and no new infrastructure that was not needed;
- only the narrowest checks that prove this user path holds are run, and their exact results reported;
- real data, business actions and customer outcomes that are not done stay clearly marked as not done.

## Directions waiting for a trigger (set 2026-09-16)

After episode 39 of 极客夜话 (Geek Night Talk), a few directions were listed. All wait for a condition to appear; do not open a branch just because one came to mind:

- Checking one business table against one policy: wait until a user has both a policy and a table in hand, and is clearly stuck on how the two correspond.
- Exporting relation cardinality and field types: a structure-only OWL and SHACL download has been made (`GET /api/workspace/agent/schema`, see [STANDARDS.md](STANDARDS.md)), stating cardinality, field types, keys, code meanings and the confirmed value rules SHACL Core can say. It has no named receiver. The tests read it with rdflib and pyshacl, and ROBOT with the HermiT reasoner was run once by hand on a sample. What still waits for a concrete receiver and an import convention: one import run in the receiver's tool, an OWL profile check in the tests or CI, and exporting data rows or mappings (R2RML).
- Multiple modelling votes for documents too: the cost is three times the calls per upload, and about ten minutes for a long document. First someone has to say they will use the result for long documents.
- Synonymous spellings in an attribute column (`Compared to National` in the CMS data: 8 values that mean only 4 things): wait until a second dataset shows the same shape, or someone asks about such a column and gets a wrong conclusion.

The "fixed acceptance questions" already built are the common test for all of the above: first use them to see whether the ontology is good enough, then talk about memory and policies. The cross-version confirmation memory once listed here has been built: an upload marked as a new version carries over the previous version's confirmations, acceptance questions and rules.

## Data sources (principle set 2026-09-17)

There is no customer data we can connect to, and there will not be any soon. So validation always uses public data, and uses it fully:

- Already in use: Chicago city government contracts, the UCI UK online retail transactions, and a listed company's related-party transaction policy PDF (all on this machine in `output/real-files/`, not in the repository).
- Synthetic data is kept for the sample company only, for demos and tests, never as evidence for validation.
- To validate a new capability, first ask "which public dataset would force this problem out"; if none can be found, go and find the data before writing the feature.
- Check the licence before public data goes into the repository. Keep large data on this machine only, and put a fetch script or a pointer in the repository.
