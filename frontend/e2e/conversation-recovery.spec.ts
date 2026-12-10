import { expect, test } from "@playwright/test";

import { fastLogin, jsonOk, setThemeAndLang } from "./m2-helpers";

test("unavailable analysis and legacy question links lead to a new question", async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  const id = "00000000-0000-4000-8000-000000000099";
  // The missing analysis uses the real 404 response; cover the retired-link response on the legacy route.
  await page.route(`**/api/ask/threads/${id}`, route => jsonOk(route, { detail: "Gone" }, 410));
  for (const path of [`/analysis/runs/${id}`, `/ask/${id}`]) {
    await page.goto(path);
    const unavailable = page.locator(".av-empty").filter({ hasText: "无法打开这段对话" });
    await expect(unavailable).toBeVisible();
    await expect(page.getByRole("button", { name: "重试" })).toHaveCount(0);
    await unavailable.getByRole("link", { name: "新建提问" }).click();
    await expect(page).toHaveURL(/\/analysis$/);
    await expect(page.getByRole("textbox").first()).toBeVisible();
  }
});

test("a temporary conversation load error can be retried on the same link", async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  let recovered = false;
  await page.route("**/api/ask/threads/interrupted", route => recovered
    ? jsonOk(route, { id: "interrupted", title: "对话", status: "active", answers: [] })
    : jsonOk(route, { detail: "Unavailable" }, 503));
  await page.goto("/ask/interrupted");
  const retry = page.getByRole("button", { name: "重试" });
  await expect(retry).toBeVisible();
  recovered = true;
  await retry.click();
  await expect(page.getByLabel("问题", { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/ask\/interrupted$/);
});
