import assert from "node:assert/strict";
import test from "node:test";
import { KINDS, estimateText, keyColumnsFrom, kindChoices, newRestForm, restBody, restProblem, runSummary, scheduleBody, scheduleProblem, sourceBody, sourceOrigin, sourceProblem, tlsDefault } from "./sourceModel.js";
import { originText } from "./format.js";
import { parseRoute, hrefFor, NAV } from "./routeModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones are in english.test.js

test("a source origin names the source and the table; an upload does not", () => {
  assert.deepEqual(sourceOrigin("source:订单库/public.orders"), { source: "订单库", table: "public.orders" });
  assert.equal(sourceOrigin("upload"), null);
  assert.equal(originText("source:订单库/orders"), "数据源“订单库”的表 orders");
  assert.equal(originText("upload"), "上传");
});

test("the source and schedule addresses open their pages and the sidebar item is built", () => {
  assert.deepEqual(parseRoute("#/sources"), { page: "sources" });
  assert.deepEqual(parseRoute("#/sources/%E8%AE%A2%E5%8D%95%E5%BA%93"), { page: "source", name: "订单库" });
  assert.equal(hrefFor({ page: "source", name: "订单库" }), "#/sources/%E8%AE%A2%E5%8D%95%E5%BA%93");
  assert.deepEqual(parseRoute("#/schedules"), { page: "schedules" });
  const items = NAV.flatMap((g) => g.items);
  assert.equal(items.find((i) => i.key === "sources").built, true);
});

test("a source form says what is missing; editing may leave the password blank", () => {
  const ok = { name: "库", host: "db.example.com", port: "5432", database: "d", username: "u", password: "p" };
  assert.equal(sourceProblem(ok, false), "");
  assert.equal(sourceProblem({ ...ok, password: "" }, false), "要填密码");
  assert.equal(sourceProblem({ ...ok, password: "" }, true), "");
  assert.match(sourceProblem({ ...ok, host: "postgres://u:p@h/d" }, false), /不要带协议/);
  assert.match(sourceProblem({ ...ok, port: "70000" }, false), /端口/);
});

test("a host with a port or a CA that is not PEM, or a CA without encryption, is named before the form is sent", () => {
  const ok = { name: "库", host: "db.example.com", port: "5432", database: "d", username: "u", password: "p", tls: "required", ca: "" };
  assert.match(sourceProblem({ ...ok, host: "db.example.com:5432" }, false), /端口/);
  assert.equal(sourceProblem({ ...ok, host: "::1" }, false), "");   // an IPv6 address has colons of its own
  assert.match(sourceProblem({ ...ok, ca: "hello" }, false), /PEM/);
  assert.equal(sourceProblem({ ...ok, ca: "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----" }, false), "");
  assert.match(sourceProblem({ ...ok, tls: "none", ca: "-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----" }, false), /加密/);
});

test("the request carries a CA only when one was pasted, an empty one when it is taken away, and none with encryption off", () => {
  const form = { name: "库", kind: "postgresql", host: "db", port: "5432", database: "d", username: "u", password: "", tls: "required", ca: "", dropCa: false };
  assert.equal("ca_pem" in sourceBody(form, "required"), false);   // left alone: the saved one stays
  assert.equal(sourceBody({ ...form, ca: "PEM" }, "required").ca_pem, "PEM");
  assert.equal(sourceBody({ ...form, dropCa: true }, "required").ca_pem, "");
  assert.equal("ca_pem" in sourceBody({ ...form, ca: "PEM" }, "none"), false);
  const body = sourceBody(form, "required");
  assert.equal(body.port, 5432);
  assert.equal("password" in body, false);   // blank keeps the saved password
  assert.equal("ca" in body || "dropCa" in body, false);
});

test("a schedule form becomes the request the service takes", () => {
  const sources = [{ name: "库", tables: [{ table: "orders", dataset: "订单" }] }];
  const form = { name: "每天", kind: "source", target: "库", cadence: "weekly", minute: "0", time: "08:30", weekday: "4", tz: "Asia/Taipei", scope: [] };
  assert.equal(scheduleProblem(form, sources, []), "");
  assert.deepEqual(scheduleBody(form), { name: "每天", kind: "source", target: "库", cadence: "weekly", tz: "Asia/Taipei", time: "08:30", weekday: 4 });
  assert.match(scheduleProblem({ ...form, time: "8:30" }, sources, []), /08:30/);
  assert.match(scheduleProblem({ ...form, target: "库", kind: "source" }, [{ name: "库", tables: [] }], []), /还没有读成数据集/);
  assert.deepEqual(scheduleBody({ ...form, cadence: "hourly", minute: "15", scope: ["orders"] }).minute, 15);
});

test("a run in one line: what it did, or why it did not", () => {
  assert.equal(runSummary({ status: "success", rows: 12, version: 2, changed: true, detail: { flagged: ["a", "b"], left_out: [] } }), "12 行，第 2 版，2 项已确认的内容进了“需要再看”");
  assert.equal(runSummary({ status: "success", rows: 12, version: 1, changed: false }), "12 行，第 1 版，和上一版一样，没有写新版本");
  assert.equal(runSummary({ status: "failed", error: "连不上" }), "连不上");
  assert.deepEqual(keyColumnsFrom("订单号, 行号、版本"), ["订单号", "行号", "版本"]);
});

test("changing where the password goes needs it typed again; encryption starts on except for this machine; row counts say they are estimates", () => {
  const saved = { host: "db.example.com", port: 5432, database: "d", username: "u" };
  const form = { name: "库", host: "db.example.com", port: "5432", database: "d", username: "u", password: "" };
  assert.equal(sourceProblem(form, true, saved), "");
  assert.match(sourceProblem({ ...form, host: "other.example.com" }, true, saved), /改了主机，要重新填密码/);
  assert.match(sourceProblem({ ...form, port: "5433", username: "v" }, true, saved), /端口、账号/);
  assert.equal(sourceProblem({ ...form, host: "other.example.com", password: "p" }, true, saved), "");
  assert.equal(tlsDefault("localhost"), "none");
  assert.equal(tlsDefault("db.example.com"), "required");
  assert.equal(estimateText(1200), "约 1,200（估计）");
  assert.equal(estimateText(null), "没有估计");
});

test("a run is counted, not named, for a person who may not see the definitions it sent back; a hidden one says only that", () => {
  assert.equal(runSummary({ status: "success", rows: 3, version: 2, changed: true, detail: { flagged_count: 2, left_out: [] } }), "3 行，第 2 版，2 项已确认的内容进了“需要再看”");
  assert.equal(runSummary({ status: "success", hidden: true }), "写进了一个你看不到的数据集");
});

test("a REST source form says what is missing, keeps a saved token only while the host and the authentication stay, and sends numbers as numbers", () => {
  const form = { ...newRestForm(), name: "订单接口", url: "https://api.example.com/v1/orders", secret: "tok-12345678", records_path: "data.items", size: "50" };
  assert.equal(restProblem(form, false), "");
  assert.equal(restProblem({ ...form, url: "api.example.com/orders" }, false), "填完整的地址，以 http:// 或 https:// 开头");
  assert.equal(restProblem({ ...form, secret: "" }, false), "要填令牌或密钥");
  assert.equal(restProblem({ ...form, secret: "short" }, false), "令牌或密钥至少 8 个字符");
  assert.equal(restProblem({ ...form, auth: "none", secret: "" }, false), "");
  assert.equal(restProblem({ ...form, mode: "next", next_field: "" }, false), "要填下一页链接所在的字段");
  assert.equal(restProblem({ ...form, max_pages: "0" }, false), "一次最多读几页要写成 1 到 1000 的整数");
  const saved = { name: "订单接口", url: "https://api.example.com/v1/orders", auth: "bearer", header_name: null };
  assert.equal(restProblem({ ...form, secret: "", url: "https://api.example.com/v2/orders" }, true, saved), "");   // same host: the saved token stays
  assert.equal(restProblem({ ...form, secret: "", url: "https://other.example.com/v1/orders" }, true, saved), "改了主机或认证方式，要重新填令牌：保存的令牌不会自己送到新的地方去");
  assert.deepEqual(restBody(form), { name: "订单接口", kind: "rest", url: "https://api.example.com/v1/orders", auth: "bearer", secret: "tok-12345678", records_path: "data.items",
    paging: { mode: "page", page_param: "page", start: 1, size_param: "per_page", size: 50 }, on_cap: "error", timeout_seconds: 20, deadline_seconds: 120, max_bytes: 10485760, max_pages: 100,
    max_total_bytes: 52428800 });
  assert.equal(restProblem({ ...form, url: "https://api.example.com/v1/orders?Access_Token=x&page=1" }, false), "地址里有像密钥的参数（Access_Token）：把它从地址里拿掉，认证选“查询参数里的密钥”，密钥会加密保存");
  assert.equal(restProblem({ ...form, url: "https://api.example.com/v1/orders?sort=id" }, false), "");
  for (const name of ["appkey", "App_Key", "sessionid", "jwt", "auth", "signature", "clientSecret"]) assert.notEqual(restProblem({ ...form, url: `https://api.example.com/x?${name}=1` }, false), "", name);
  assert.deepEqual(restBody({ ...form, auth: "query", query_param: "api_key" }).query_param, "api_key");
  assert.equal(restProblem({ ...form, secret: "", auth: "query", query_param: "k2" }, true, saved), "改了主机或认证方式，要重新填令牌：保存的令牌不会自己送到新的地方去");
  assert.equal("secret" in restBody({ ...form, secret: "" }), false);
  assert.deepEqual(restBody({ ...form, mode: "offset", limit: "25" }).paging, { mode: "offset", offset_param: "offset", limit_param: "limit", limit: 25 });
});

test("a REST pull says how many pages it read, when the cap stopped it, which fields are lists and how many echoed tokens were replaced", () => {
  const run = { status: "success", rows: 8, version: 2, changed: true, detail: { flagged_count: 0, fetch: { pages: 2, max_pages: 2, page_cap_reached: true, size_cap_reached: true, max_total_bytes: 2048, arrays: { 标签: 8 }, redacted: 3 } } };
  const text = runSummary(run);
  assert.match(text, /读了 2 页/);
  assert.match(text, /到了最多页数（2 页）就停了/);
  assert.match(text, /标签 \(8\)/);
  assert.match(text, /到了大小上限（所有页共 2,048 字节）就停了/);
  assert.match(text, /3 个值里，已换成 \*\*\*/);
  assert.equal(runSummary({ status: "failed", error: "第 3 页：服务器回答的不是成功状态（HTTP 500）（http_status）" }), "第 3 页：服务器回答的不是成功状态（HTTP 500）（http_status）");
});

test("SQL Server is a database type of its own, and a type this server has no driver for is offered as unavailable, with what to install", () => {
  assert.deepEqual(KINDS.map((k) => [k.key, k.label, k.port]), [["postgresql", "PostgreSQL", 5432], ["mysql", "MySQL", 3306], ["sqlserver", "SQL Server", 1433]]);
  const note = "这台服务器还连不了 SQL Server：少了连接它用的程序包 python-tds";
  const choices = kindChoices([{ kind: "postgresql", available: true, note: null }, { kind: "sqlserver", available: false, note }]);
  assert.deepEqual(choices.map((c) => [c.key, c.available]), [["postgresql", true], ["mysql", true], ["sqlserver", false]]);   // a type the service did not mention is offered
  assert.equal(choices[0].hint, "常见端口 5432");
  assert.equal(choices[2].hint, `这台服务器还不能用：${note}`);
  assert.ok(kindChoices(undefined).every((c) => c.available));   // a builder, or an older service, gets no list: nothing is held back
});
