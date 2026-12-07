import assert from "node:assert/strict";
import { test } from "node:test";
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || "playwright");

// Run against an isolated local app started with --no-auth. Preview responses are held to exercise out-of-order delivery.
test("edits invalidate an in-flight upload preview and confirmation writes its reviewed body exactly once", async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.BROWSER_EXECUTABLE });
  try {
    const page = await browser.newPage({ locale: "en-US" });
    page.setDefaultTimeout(5000);
    const datasets = "/api/workspace/datasets";
    const names = ["Orders", "Archive"];
    await page.route("**" + datasets, route => route.fulfill({ json: { datasets: names.map(name => ({ name, rows: 2 })) } }));
    await page.route("**" + datasets + "/Archive", route => route.fulfill({ json: { columns: [{ name: "id" }, { name: "group" }] } }));
    const writes = [];
    await page.route("**" + datasets + "/upload", async route => {
      writes.push(route.request().postDataJSON());
      await route.fulfill({ json: { results: [{ name: "Archive", mode: "update_by_key", created_version: true,
        changes: { added: 1, changed: 0, unchanged: 0 }, rows: 3, version: 2 }] } });
    });
    const previewPattern = "**" + datasets + "/upload/preview";
    const submitForPreview = async () => {
      const { promise, resolve } = Promise.withResolvers();
      await page.route(previewPattern, route => resolve(route), { times: 1 });
      await submit.click();
      return promise;
    };
    const showImpact = route => route.fulfill({ json: { moved: [{ element: "objtype:orders", kind: "type", title: "Orders", reason: "New rows" }] } });

    await page.goto(process.env.ONTOPOC_UPLOAD_TEST_URL + "/?lang=en#/datasets");
    await page.getByRole("button", { name: "Upload", exact: true }).click();
    const dialog = page.getByRole("dialog");
    const submit = dialog.getByRole("button", { name: "Upload", exact: true });
    const confirm = dialog.getByRole("button", { name: "Continue upload" });
    const file = name => dialog.locator("input[type=file]").setInputFiles({
      name, mimeType: "text/csv", buffer: Buffer.from("id,group\n" + name + ",east\n"),
    });
    await dialog.getByRole("button", { name: "Choose files", disabled: false }).waitFor();
    await file("Orders.csv");
    await dialog.getByRole("radio", { name: /Overwrite/ }).check();
    const obsolete = await submitForPreview();

    await dialog.getByLabel("Target dataset").selectOption("Archive");
    assert.equal(await submit.count(), 1, "the changed target requires a fresh preview");
    await dialog.getByRole("button", { name: "Remove" }).click();
    await file("Archive.csv");
    await dialog.getByRole("radio", { name: /Update by key/ }).check();
    await dialog.getByRole("checkbox", { name: "id", exact: true }).check();
    const beforeKeyEdit = await submitForPreview();
    await dialog.getByRole("checkbox", { name: "group", exact: true }).check();
    assert.equal(await submit.count(), 1, "the changed key requires a fresh preview");
    const reviewed = await submitForPreview();
    const body = reviewed.request().postDataJSON();
    assert.deepEqual(body.files[0], { target: "Archive", filename: "Archive.csv", mode: "update_by_key",
      key_columns: ["id", "group"], content_base64: Buffer.from("id,group\nArchive.csv,east\n").toString("base64") });
    await showImpact(reviewed);
    await confirm.waitFor();
    await showImpact(beforeKeyEdit);
    // A superseded no-impact response normally takes the automatic write path.
    await obsolete.fulfill({ json: { moved: [] } });
    await confirm.click();
    await dialog.getByRole("button", { name: "Done" }).waitFor();
    assert.deepEqual(writes, [body]);
  } finally {
    await browser.close();
  }
});
