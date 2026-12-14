import assert from "node:assert/strict";
import test from "node:test";
import { deliveryText, linkHref, placeholderChoices, resendable, templateForm, templatePayload, templateProblem, tryText, unknownPlaceholders, withPlaceholder } from "./noticeTemplateModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const PLACEHOLDERS = { properties: [{ column: "amount", name: "Amount" }, { column: "order_id", name: "Order" }], fixed: ["recipient", "operator"] };
const FORM = { on: true, subject: "Order {{order_id}}", body: "Hello {{recipient}}, {{Amount}}", link: true, label: "Open" };

test("the form starts from the saved text, and a text this person may not read is no text to edit", () => {
  assert.deepEqual(templateForm({ subject: "S", body: "B", link: { label: "Open" } }), { on: true, subject: "S", body: "B", link: true, label: "Open" });
  assert.deepEqual(templateForm(null), { on: false, subject: "", body: "", link: false, label: "" });
  assert.equal(templateForm({ hidden: true }).on, false);
});

test("what is saved is the text, or null to take it away", () => {
  assert.deepEqual(templatePayload(FORM), { subject: "Order {{order_id}}", body: "Hello {{recipient}}, {{Amount}}", link: { label: "Open" } });
  assert.deepEqual(templatePayload({ ...FORM, link: false }).link, null);
  assert.equal(templatePayload({ ...FORM, on: false }), null);
});

test("an unknown or unfinished placeholder, an empty subject and a link with no words are caught before saving", () => {
  assert.equal(templateProblem(FORM, PLACEHOLDERS), "");
  assert.equal(templateProblem({ ...FORM, on: false, subject: "" }, PLACEHOLDERS), "");
  assert.match(templateProblem({ ...FORM, subject: " " }, PLACEHOLDERS), /subject/i);
  assert.match(templateProblem({ ...FORM, body: "{{nobody}} {{Price}}" }, PLACEHOLDERS), /\{\{nobody\}\}; \{\{Price\}\}/);
  assert.match(templateProblem({ ...FORM, body: "price {{amount" }, PLACEHOLDERS), /\{\{/);
  assert.match(templateProblem({ ...FORM, label: "" }, PLACEHOLDERS), /button/i);
  assert.deepEqual(unknownPlaceholders("{{ Amount }} {{recipient}} {{x}}", PLACEHOLDERS), ["x"]);
});

test("the placeholders on offer are the properties this person may read and the two fixed ones, and one is added at the end of a text", () => {
  assert.deepEqual(placeholderChoices(PLACEHOLDERS).map((c) => [c.token, c.label]), [["{{amount}}", "Amount"], ["{{order_id}}", "Order"], ["{{recipient}}", "The person told"], ["{{operator}}", "The person who approved"]]);
  assert.equal(withPlaceholder("Hello", "{{amount}}"), "Hello {{amount}}");
  assert.equal(withPlaceholder("", "{{amount}}"), "{{amount}}");
  assert.equal(withPlaceholder("Hello\n", "{{amount}}"), "Hello\n{{amount}}");
});

test("the link button goes to the object on its type's objects tab", () => {
  assert.equal(linkHref({ label: "Open", type: "order", q: "DD1 x" }), "#/types/order/objects?q=DD1%20x");
  assert.equal(linkHref(null), "");
});

test("each try and each e-mail has a line, and only the e-mails that can be sent again are offered", () => {
  assert.equal(tryText({ attempt: 2, outcome: "failed", reason: "timeout", status: null }), "Try 2 · Failed · The server took too long");
  assert.equal(tryText({ attempt: 3, outcome: "sent", reason: null, status: null }), "Try 3 · Sent");
  assert.equal(tryText({ attempt: 1, outcome: "failed", reason: "rejected_recipient", status: 451 }), "Try 1 · Failed · The server refused the recipient (451)");
  assert.equal(deliveryText({ user: "Vera", outcome: "failed", tries: [{}, {}, {}], resend_of: null }), "Vera · Failed · 3 tries");
  assert.equal(deliveryText({ user: "Vera", outcome: "queued", tries: [{}], resend_of: 4 }), "Vera · Waiting to be sent · 1 try · Sent again");
  assert.deepEqual(resendable({ deliveries: [{ id: 1, can_resend: true }, { id: 2, can_resend: false }] }).map((d) => d.id), [1]);
});

test("a placeholder left open in the subject is not closed by the body", () => {
  assert.match(templateProblem({ ...FORM, subject: "Order {{order_id", body: "x}} done" }, PLACEHOLDERS), /\{\{/);
  assert.match(templateProblem({ ...FORM, subject: "Order }}", body: "{{recipient" }, PLACEHOLDERS), /\{\{/);
  assert.equal(templateProblem(FORM, PLACEHOLDERS), "");
});
