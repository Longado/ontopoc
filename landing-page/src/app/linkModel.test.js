import assert from "node:assert/strict";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import { boundaryNote, expiryText, extendPayload, linkAskPayload, linkIdOf, linkLine, linksOf, linkUrl, publishPayload, revokePayload, sharedEntry, stateText } from "./linkModel.js";

test("a link's address carries its token after the #, so the browser never sends it to the service, and the reader's view finds the link by its number", () => {
  const where = { origin: "https://ontopoc.example.com", pathname: "/app/" };
  assert.equal(linkUrl("12.abc_DEF-9", where), "https://ontopoc.example.com/app/#/agent-link/12.abc_DEF-9");
  assert.equal(linkIdOf("12.abc_DEF-9"), 12);
  for (const bad of ["", "abc", ".abc", "0.abc", "x.abc", "12", null]) assert.equal(linkIdOf(bad), null, bad);
  const listing = { shared_with_me: [{ id: 3, profile: "a" }, { id: 12, profile: "b" }] };
  assert.equal(sharedEntry(listing, "12.abc").profile, "b");
  assert.equal(sharedEntry(listing, "4.abc"), null);
  assert.equal(sharedEntry(null, "12.abc"), null);
});

test("publishing names the profile, the people and the days; extending and revoking name the link; asking through it sends the token, never a profile", () => {
  assert.deepEqual(publishPayload({ id: "sales_desk" }, [3, "5", 3], "14"), { profile: "sales_desk", readers: [3, 5], days: 14 });
  assert.deepEqual(extendPayload({ id: 7 }, "30"), { link: 7, days: 30 });
  assert.deepEqual(revokePayload({ id: 7 }), { link: 7 });
  assert.deepEqual(linkAskPayload("how many?", "12.abc"), { question: "how many?", link: "12.abc" });
  assert.deepEqual(linkAskPayload("and of those?", "12.abc", "l1"), { question: "and of those?", link: "12.abc", conversation: "l1" });   // the link chat carries its conversation (W5)
});

test("a profile's links: its own, live ones first, newest first", () => {
  const listing = { links: [{ id: 1, profile: "a", state: "revoked" }, { id: 2, profile: "b", state: "active" }, { id: 3, profile: "a", state: "active" }, { id: 4, profile: "a", state: "expired" }] };
  assert.deepEqual(linksOf(listing, "a").map((l) => l.id), [3, 4, 1]);
  assert.deepEqual(linksOf({}, "a"), []);
});

test("a link's state and the line an answer through it carries are said in the page's language", () => {
  setLocale("en");
  assert.equal(stateText("active"), "Active");
  assert.equal(stateText("waiting"), "Waiting: the agent was changed and waits to be confirmed again");
  assert.equal(linkLine(null), "");
  assert.equal(linkLine({ id: 4 }), "Asked through shared link #4");
  assert.equal(expiryText({ state: "active", expires_at: "2026-12-14T10:00:00+00:00" }), "until 2026-12-14");
  setLocale("zh");
  assert.equal(stateText("revoked"), "已撤回");
  assert.equal(linkLine({ id: 4 }), "通过分享链接 #4 提问");
  assert.equal(expiryText({ state: "expired", expires_at: "2026-12-14T10:00:00+00:00" }), "2026-12-14 已过期");
  setLocale("en");
});

test("the Share section says a link is not an access boundary, and a link to a deleted agent says so", () => {
  setLocale("en");
  assert.equal(boundaryNote(), "A link is not an access boundary: anyone who may ask can still pick this confirmed agent by name. Revoking or letting a link expire stops that link only.");
  assert.equal(stateText("deleted"), "Agent deleted");
  setLocale("zh");
  assert.equal(boundaryNote(), "链接不是访问边界：能提问的人仍可以按名字选这个已确认的智能体。撤回链接或让它过期，只停掉这一个链接。");
  assert.equal(stateText("deleted"), "智能体已删除");
  setLocale("en");
});
