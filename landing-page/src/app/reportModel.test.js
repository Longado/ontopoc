import assert from "node:assert/strict";
import test from "node:test";
import { setLocale } from "./i18n/index.js";
import { citedLines, emptyForm, readLine, statusText, templateForm, templatePayload, templateProblem } from "./reportModel.js";

setLocale("en");

test("a new template is a private draft with one question section, and says what is missing", () => {
  const f = emptyForm();
  assert.equal(f.scope, "private");
  assert.equal(templateProblem(f), "Give the template a name.");
  f.name = "Weekly";
  assert.equal(templateProblem(f), "Every section needs a heading.");
  f.sections[0].heading = "Sales";
  assert.equal(templateProblem(f), "Every section needs a question or a query.");
  f.sections[0].text = "How many orders?";
  assert.equal(templateProblem(f), "");
});

test("a question section sends its dimensions, a query section none", () => {
  const f = { name: " Weekly ", scope: "everyone", sections: [
    { heading: "By city", kind: "question", text: "Orders?", groupBy: "city", periodField: "day", periodFrom: "2026-01-01", periodTo: "2026-03-31", filters: [{ field: "tier", value: "A" }, { field: "", value: "" }] },
    { heading: "Count", kind: "query", text: "SELECT count(o) FROM (o:Order)", groupBy: "ignored", periodField: "", periodFrom: "", periodTo: "", filters: [] },
  ] };
  assert.deepEqual(templatePayload(f), { name: "Weekly", scope: "everyone", sections: [
    { heading: "By city", question: "Orders?", dimensions: { group_by: "city", period: { field: "day", from: "2026-01-01", to: "2026-03-31" }, filters: [{ field: "tier", value: "A" }] } },
    { heading: "Count", query: "SELECT count(o) FROM (o:Order)" },
  ] });
});

test("an edit starts from the template and sends its id and version", () => {
  const shown = { id: 3, version: 2, name: "W", scope: "named", sections: [{ id: "s1", heading: "H", question: "Q?", dimensions: { group_by: "g" } }, { id: "s2", heading: "K", query: "SELECT 1" }] };
  const f = templateForm(shown);
  assert.equal(f.scope, "named");   // a named audience stays named in the form, and is not sent back as private
  assert.equal("scope" in templatePayload(f), false);   // the service keeps the audience it has
  assert.deepEqual(templatePayload(f).sections[1], { heading: "K", query: "SELECT 1" });
  assert.equal(templatePayload(f).id, 3);
  assert.equal(templatePayload(f).version, 2);
});

test("a section's status and what it read are put in words, and a closed section names nothing", () => {
  assert.equal(statusText("closed"), "Not open to you");
  assert.equal(readLine({ types: ["Order"], properties: ["amount"] }), "Read: Order (amount)");
  assert.equal(readLine({ types: ["Order"], properties: [] }), "Read: Order");
  assert.equal(readLine({ types: [], properties: [], query_text: null }), "");
});

test("the convention sections an answer cited are listed by file and heading", () => {
  assert.deepEqual(citedLines({ cited: [{ skill: "s", file: "SKILL.md", heading: "Motor products" }, { skill: "s", file: "ref.md", heading: "" }] }), ["SKILL.md: Motor products", "ref.md"]);
  assert.deepEqual(citedLines(undefined), []);
});
