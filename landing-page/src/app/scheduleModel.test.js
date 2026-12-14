import assert from "node:assert/strict";
import test from "node:test";
import { setLocale } from "./i18n/index.js";
import { countsLine, emptyForm, pushText, runLine, scheduleForm, schedulePayload, scheduleProblem, scheduleThisHref, toggleAction } from "./scheduleModel.js";

setLocale("en");

test("the counts lead the page: all, running and paused", () => {
  assert.equal(countsLine({ all: 3, running: 2, paused: 1 }), "All 3 · Running 2 · Paused 1");
  assert.equal(countsLine(undefined), "All 0 · Running 0 · Paused 0");
});

test("a new form starts daily at 08:00 in the browser's zone, and sends the target with a clock", () => {
  const f = emptyForm({ kind: "question", id: 12 }, "Asia/Shanghai");
  assert.deepEqual(schedulePayload(f), { kind: "question", target: 12, cadence: "daily", time: "08:00", tz: "Asia/Shanghai", channel: "in_app" });
  assert.deepEqual(schedulePayload({ ...f, name: " Weekly sales ", cadence: "weekly", weekday: "2", time: "09:30", channel: "both" }),
    { kind: "question", target: 12, name: "Weekly sales", cadence: "weekly", time: "09:30", weekday: 2, tz: "Asia/Shanghai", channel: "both" });
  assert.deepEqual(schedulePayload({ ...f, cadence: "hourly", minute: "15" }), { kind: "question", target: 12, cadence: "hourly", minute: 15, tz: "Asia/Shanghai", channel: "in_app" });
});

test("an edit starts from the schedule and sends its id and version, not its target", () => {
  const shown = { id: 4, version: 3, kind: "board", target_id: 9, name: "People", cadence: "weekly", minute: 5, hour: 7, weekday: 4, tz: "UTC", channel: "email" };
  const f = scheduleForm(shown);
  assert.equal(f.time, "07:05");
  assert.deepEqual(schedulePayload(f), { id: 4, version: 3, name: "People", cadence: "weekly", time: "07:05", weekday: 4, tz: "UTC", channel: "email" });
});

test("the form says what is missing before it is sent", () => {
  const f = emptyForm({ kind: "board", id: 1 }, "UTC");
  assert.equal(scheduleProblem(f), "");
  assert.notEqual(scheduleProblem({ ...f, time: "25:00" }), "");
  assert.notEqual(scheduleProblem({ ...f, cadence: "hourly", minute: "60" }), "");
  assert.notEqual(scheduleProblem({ ...f, tz: " " }), "");
});

test("only someone who may edit it is offered pause or resume, and which one follows its state", () => {
  assert.equal(toggleAction({ can_edit: true, paused: false }), "pause");
  assert.equal(toggleAction({ can_edit: true, paused: true }), "resume");
  assert.equal(toggleAction({ can_edit: false, paused: false }), null);
});

test("a push says who, by which channel and what became of it; a skip names a reason and nothing kept from the person", () => {
  assert.equal(pushText({ name: "Vera", channel: "in_app", outcome: "sent" }), "Vera · In the app · Sent");
  assert.equal(pushText({ name: "Walt", channel: "email", outcome: "failed" }), "Walt · By e-mail · Failed");
  assert.equal(pushText({ name: "Walt", channel: null, outcome: "skipped", reason: "no_access" }), "Walt · — · Skipped: no access");
  assert.equal(runLine({ pushes: [{ outcome: "sent" }, { outcome: "queued" }, { outcome: "skipped" }, { outcome: "failed" }] }), "2 reached, 1 skipped, 1 failed");
});

test("Schedule this has an address", () => {
  assert.equal(scheduleThisHref("question", 12), "#/scheduled/new/question/12");
  assert.equal(scheduleThisHref("board", 3), "#/scheduled/new/board/3");
});
