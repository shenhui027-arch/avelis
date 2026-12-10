import { expect, test } from "@playwright/test";

import { fastLogin, jsonOk, setThemeAndLang, stubShellDefaults } from "./m2-helpers";

test("Lineage inspector resizes with the keyboard and recovers after a cancelled touch drag", async ({ page, browserName }) => {
  test.skip(browserName !== "chromium", "Touch cancellation uses Chromium's input protocol");
  await page.setViewportSize({ width: 1440, height: 900 });
  await setThemeAndLang(page);
  await stubShellDefaults(page);
  await page.route("**/api/lineage/graph*", (route) => jsonOk(route, {
    nodes: [{ id: "draft", qualified: "demo.draft", kind: "design_time", status: "active", grains: [], in_scope: true }],
    edges: [], identity_links: [], joins: [],
  }));
  await fastLogin(page);
  await page.goto("/lineage?asset=draft");

  const handle = page.getByRole("separator", { name: "调整检查器宽度" });
  const width = async () => Number(await handle.getAttribute("aria-valuenow"));
  const initial = await width();
  await handle.focus();
  await page.keyboard.press("ArrowLeft");
  await expect.poll(width).toBe(initial + 16);
  await page.keyboard.press("ArrowRight");
  await expect.poll(width).toBe(initial);

  const box = await handle.boundingBox();
  const touch = { x: box!.x + 2, y: box!.y + 50, id: 42 };
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [touch] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ ...touch, x: touch.x - 32 }] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchCancel", touchPoints: [] });
  await cdp.detach();

  const afterCancel = await width();
  const nextBox = await handle.boundingBox();
  await page.mouse.move(nextBox!.x + 2, touch.y);
  await page.mouse.down();
  await page.mouse.move(nextBox!.x - 30, touch.y);
  await page.mouse.up();
  await expect.poll(width).toBeGreaterThan(afterCancel + 16);
  const saved = await width();
  await page.reload();
  await expect.poll(width).toBe(saved);
  await handle.dblclick();
  await expect.poll(width).toBe(initial);
});
