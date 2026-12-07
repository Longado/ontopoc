import assert from "node:assert/strict";
import test from "node:test";

import { attemptText, emptyWriteback, referenceList, sendStateText, unknownReferences, writebackForm, writebackPayload, writebackProblem } from "./writebackModel.js";
import { setLocale } from "./i18n/index.js";

const REFS = { row: ["order_id", "days"], action: ["name", "record"], run: ["id"], person: ["name", "username"] };

test("saved settings come back as a form with secrets empty, and go out with a kept secret as true and a new one as its value", () => {
  const saved = { method: "POST", url: "https://hooks.example.test/orders", body: "{\"id\": \"${row.order_id}\"}", query: [{ name: "o", value: "${row.order_id}" }],
    headers: [{ name: "X-Api-Key", secret: true, set: true }, { name: "X-Source", value: "ontopoc" }], timeout_seconds: 5, deadline_seconds: 30, tries: 3, backoff_seconds: 1 };
  const form = writebackForm(saved);
  assert.deepEqual(form.headers, [{ name: "X-Api-Key", secret: true, value: "", set: true }, { name: "X-Source", secret: false, value: "ontopoc" }]);
  assert.deepEqual(writebackPayload(form).headers, [{ name: "X-Api-Key", secret: true }, { name: "X-Source", value: "ontopoc" }]);
  const changed = { ...form, headers: [{ ...form.headers[0], value: "a-new-value-123" }, { name: " ", secret: false, value: "" }] };
  assert.deepEqual(writebackPayload(changed).headers, [{ name: "X-Api-Key", secret: "a-new-value-123" }]);   // an empty row is dropped
  assert.equal(writebackPayload(form).tries, 3);
  assert.equal(writebackPayload(form).send_on_undo, false);   // off unless set
  assert.equal(writebackPayload(writebackForm({ ...saved, send_on_undo: true })).send_on_undo, true);
  assert.equal(writebackPayload({ ...form, method: "GET" }).body, "");   // GET sends no body
  assert.deepEqual(writebackForm(null), emptyWriteback());
});

test("the form names the first thing to fix: the address, a new secret's value, the JSON, an unknown reference", () => {
  setLocale("en");
  const form = { ...emptyWriteback(), url: "https://hooks.example.test/x", body: "{\"id\": \"${row.order_id}\"}" };
  assert.equal(writebackProblem(form, REFS), "");
  assert.match(writebackProblem({ ...form, url: "hooks.example.test" }, REFS), /http/);
  assert.match(writebackProblem({ ...form, headers: [{ name: "X-Api-Key", secret: true, value: "", set: false }] }, REFS), /secret/);
  assert.match(writebackProblem({ ...form, body: "{\"id\": " }, REFS), /JSON/);
  assert.match(writebackProblem({ ...form, body: "{\"id\": \"${row.colour}\"}" }, REFS), /\$\{row\.colour\}/);
  assert.match(writebackProblem({ ...form, query: [{ name: "q", value: "${weather.today}" }] }, REFS), /weather/);
  assert.deepEqual(unknownReferences("${row.days} ${run.id} ${run.when}", REFS), ["${run.when}"]);
  assert.equal(referenceList(REFS).length, 7);
});

test("a send reads as its state with its reason, and marks a test and a resend; an attempt in one line", () => {
  setLocale("en");
  assert.equal(sendStateText({ state: "sent" }), "Sent");
  assert.equal(sendStateText({ state: "failed", reason_text: "The server did not answer 2xx" }), "Failed: The server did not answer 2xx");
  assert.equal(sendStateText({ state: "sent", test: true }), "Sent (test)");
  assert.equal(sendStateText({ state: "queued", resend_of: 4 }), "Waiting to send (resend of #4)");
  assert.equal(sendStateText({ state: "skipped", reason_text: "This was an undo" }), "Not sent: This was an undo");
  assert.equal(attemptText({ attempt: 2, status: 503, duration_ms: 41, reason: "http_status" }), "#2 · HTTP 503 · 41 ms · http_status");
  assert.equal(attemptText({ attempt: 1, status: null, duration_ms: 1000, reason: "timeout" }), "#1 · no answer · 1000 ms · timeout");
  setLocale("zh");
  assert.equal(sendStateText({ state: "failed", reason_text: "这一次尝试超时" }), "失败：这一次尝试超时");
  setLocale("en");
});
