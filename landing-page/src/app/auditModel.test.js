import assert from "node:assert/strict";
import test from "node:test";

import { auditQuery, elementHref, emptyFilters, exportHref, filterProblem, homesOf, kindsOf, lineView, listPath, needsHomes, scopeText, usedFilters, verifyView } from "./auditModel.js";
import { setLocale } from "./i18n/index.js";
import { mayOpen, navFor, parseRoute, hrefFor } from "./routeModel.js";

// Invented fixtures: a bakery's orders and its ovens.
const LINE = {
  at: "2026-12-09T08:15:00Z", who: "mira", user_id: 4, account_removed: false, token: { id: 7, label: "nightly sync" }, element_id: "objtype:orders",
  change: "confirmed", text: "proposed → confirmed", view: { element: "type" }, ip: "203.0.113.9", n: 41,
};

test("the filter becomes the query: blanks left out, values trimmed and escaped, the cursor last; the export reads the same filter", () => {
  assert.equal(auditQuery(emptyFilters()), "");
  const filters = { ...emptyFilters(), who: " 4 ", element: "objtype:oven & tray", from: "2026-12-01", to: "" };
  assert.deepEqual(usedFilters(filters), { who: "4", element: "objtype:oven & tray", from: "2026-12-01" });
  assert.equal(auditQuery(filters), "?who=4&element=objtype%3Aoven+%26+tray&from=2026-12-01");
  assert.equal(listPath(filters, "abc.def"), "/api/workspace/audit?who=4&element=objtype%3Aoven+%26+tray&from=2026-12-01&after=abc.def");
  assert.equal(exportHref(filters), "/api/workspace/audit/export?who=4&element=objtype%3Aoven+%26+tray&from=2026-12-01");
  assert.equal(listPath(emptyFilters(), "c1"), "/api/workspace/audit?after=c1");
  assert.equal(exportHref({}), "/api/workspace/audit/export");
});

test("a filter the service would refuse is named before it is sent", () => {
  setLocale("en");
  assert.equal(filterProblem(emptyFilters()), "");
  assert.equal(filterProblem({ who: "mira" }), "Person id must be a number.");
  assert.equal(filterProblem({ token: "7x" }), "Token id must be a number.");
  assert.equal(filterProblem({ from: "9 Dec" }), "Dates must look like 2026-12-01.");
  assert.equal(filterProblem({ from: "2026-12-09", to: "2026-12-01" }), "\"From\" is after \"To\".");
  assert.equal(filterProblem({ who: "4", token: "7", from: "2026-12-01", to: "2026-12-01" }), "");
  setLocale("zh");
  assert.equal(filterProblem({ who: "x" }), "人员编号要写成数字。");
  setLocale("en");
});

test("an element links to its own page by its prefix; a view or an action only once its type is known; anything else stays unlinked", () => {
  assert.equal(elementHref("objtype:orders"), "#/types/orders/props");
  assert.equal(elementHref("enum:orders:status"), "#/types/orders/props");
  assert.equal(elementHref("derived:orders:late"), "#/types/orders/derived");
  assert.equal(elementHref("relation:order_oven"), "#/relations/order_oven");
  assert.equal(elementHref("pipeline:daily bake"), "#/pipelines/daily%20bake");
  assert.equal(elementHref("dataset:ovens"), "#/datasets/ovens/fields");
  assert.equal(elementHref("objview:late_orders"), null);
  assert.equal(elementHref("objaction:set_oven"), null);
  const homes = { "objview:late_orders": "orders", "objaction:set_oven": "ovens" };
  assert.equal(elementHref("objview:late_orders", homes), "#/types/orders/views");
  assert.equal(elementHref("objaction:set_oven", homes), "#/types/ovens/actions");
  for (const id of ["deleted:ovens@20261201", "user:4", "setting:two_person", "login", "objtype:", "", null, undefined, 3]) assert.equal(elementHref(id, homes), null, String(id));
  for (const id of ["objtype:orders", "relation:order_oven", "pipeline:daily bake", "dataset:ovens", "objview:late_orders"]) assert.notEqual(parseRoute(elementHref(id, homes)).page, "notfound", id);
});

test("the types views and actions are on come from the relation graph's type nodes; they are looked up only when a line names one", () => {
  const graph = {
    nodes: [
      { kind: "type", key: "orders", views: [{ id: "objview:late_orders" }], actions: [] },
      { kind: "type", key: "ovens", views: [], actions: [{ id: "objaction:set_oven" }] },
      { kind: "relation", key: "order_oven", views: [{ id: "objview:not_a_type" }] },
    ],
  };
  assert.deepEqual(homesOf(graph), { "objview:late_orders": "orders", "objaction:set_oven": "ovens" });
  assert.deepEqual(homesOf(null), {});
  assert.equal(needsHomes([LINE]), false);
  assert.equal(needsHomes([LINE, { element_id: "objaction:set_oven" }]), true);
  assert.equal(needsHomes([]), false);
});

test("a line as the list shows it: the removed-account mark, the token's label, the element's page, the address only when sent", () => {
  setLocale("en");
  const v = lineView(LINE, 0);
  assert.deepEqual([v.key, v.who, v.whoText, v.removed, v.userId, v.token, v.tokenId, v.element, v.href, v.kind, v.text, v.ip, v.n],
    ["n41", "mira", "mira", false, 4, "nightly sync", 7, "objtype:orders", "#/types/orders/props", "confirmed", "proposed → confirmed", "203.0.113.9", 41]);
  assert.ok(v.when && v.when !== LINE.at);
  const gone = lineView({ at: "2026-12-09T08:16:00Z", who: "guest-12", user_id: 12, account_removed: true, token: null, element_id: "login", change: "login", text: "" }, 3);
  assert.deepEqual([gone.key, gone.whoText, gone.removed, gone.token, gone.tokenId, gone.href, gone.ip, gone.n], ["2026-12-09T08:16:00Z#3", "guest-12 (removed account)", true, "", null, null, "", null]);
  assert.equal(lineView({ token: { id: null, label: "shared" } }).tokenId, null);   // another person's token: its label, never its id
  setLocale("zh");
  assert.equal(lineView({ who: "guest-12", account_removed: true }).whoText, "guest-12（账号已删除）");
  setLocale("en");
});

test("the time reads to the second; a text that only repeats the kind is left out; the kind field offers the kinds the list holds", () => {
  setLocale("en");
  assert.match(lineView(LINE).when, /:\d\d:\d\d/);
  const imported = { at: "2026-12-09T08:17:00Z", who: "mira", element_id: "dataset:ovens", change: "import v1: 3 rows in the file, 3 stored, 0 dropped", text: "import v1: 3 rows in the file, 3 stored, 0 dropped" };
  assert.deepEqual([lineView(imported).kind, lineView(imported).text], [imported.change, ""]);
  assert.deepEqual(kindsOf([LINE, imported, LINE, { change: "" }, null]), ["confirmed", imported.change]);
  assert.deepEqual(kindsOf(undefined), []);
});

test("the line under the title says whose lines these are, by role", () => {
  setLocale("en");
  assert.deepEqual(["admin", "builder", "viewer", undefined].map(scopeText), ["Every change in the workspace.", "Changes to what you can open, and your own.", "Your own changes.", "Your own changes."]);
});

test("the chain check in words: lines, the head's first 12 characters, the first break or none, how many breaks, how many sealed at the upgrade", () => {
  setLocale("en");
  const ok = verifyView({ lines: 1234, head: "3fa9c0d1e2b4aa55ff", first_break: null, breaks: 0, sealed_at_upgrade: 12 });
  assert.equal(ok.ok, true);
  assert.equal(ok.title, "Every line follows the one before it.");
  assert.deepEqual(ok.facts, [["Lines checked", "1,234"], ["Head", "3fa9c0d1e2b4"], ["First break", "no break"], ["Lines that don't follow", "0"], ["Sealed at upgrade", "12"]]);
  const broken = verifyView({ lines: 40, head: "abc", first_break: 3, breaks: 2, sealed_at_upgrade: 0 });
  assert.equal(broken.ok, false);
  assert.equal(broken.title, "Line 3 does not follow the one before it.");
  assert.deepEqual(broken.facts.map(([, v]) => v), ["40", "abc", "line 3", "2", "0"]);
  assert.equal(verifyView({ lines: 0, head: "", first_break: null, breaks: 0 }).facts[1][1], "none");
  setLocale("zh");
  assert.equal(verifyView({ lines: 1, head: "x", first_break: 1, breaks: 1 }).title, "第 1 条接不上前一条。");
  setLocale("en");
});

test("every signed-in role finds the audit log in the sidebar and may open it; nobody signed in is not offered it", () => {
  assert.deepEqual(parseRoute("#/audit"), { page: "audit" });
  assert.equal(hrefFor({ page: "audit" }), "#/audit");
  for (const role of ["viewer", "builder", "admin"]) {
    assert.equal(mayOpen("audit", { role }), true, role);
    assert.ok(navFor({ role }).flatMap((g) => g.items).some((i) => i.key === "audit" && i.label === "Audit log"), role);
  }
  assert.ok(!navFor(null).flatMap((g) => g.items).some((i) => i.key === "audit"));
});

test("a line's time is shown in UTC and says so, as the date filters read UTC", () => {
  setLocale("en");
  const v = lineView({ ...LINE, at: "2026-12-09T23:15:00+00:00" });
  assert.match(v.when, /11:15:00\sPM|23:15:00/);
  assert.match(v.when, /UTC/);
});
