import { expect, test, type Locator } from "@playwright/test";
import { assertCleanRuntime, fastLogin, jsonOk, setThemeAndLang, trackPageErrors } from "./m2-helpers";

async function expectUnclipped(locator: Locator) {
  await expect(locator).toBeVisible();
  await expect.poll(() => locator.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
}

for (const [lang, theme, title, more, lineage, sections, calendar, examples, attribution] of [
  ["zh-CN", "light", "工作台", "更多操作", "导入血缘", "设置分区", "业务日历", "问题示例", "归因"],
  ["zh-TW", "dark", "工作臺", "更多操作", "匯入血緣", "設定分區", "業務日曆", "問題示例", "歸因"],
  ["en", "dark", "Home", "More actions", "Import lineage", "Settings sections", "Business calendar", "Example questions", "Attribution"],
] as const) {
  test("Mobile workspace, question and settings navigation · " + lang, async ({ page }) => {
    const errors = trackPageErrors(page);
    await page.setViewportSize({ width: 320, height: 640 });
    await setThemeAndLang(page, theme, lang);
    await fastLogin(page);
    await page.goto("/");
    const main = page.getByRole("main");
    const heading = main.getByRole("heading", { name: title, level: 1 });
    const stages = main.locator("nav").filter({ has: page.locator(".text-figure") });
    await expect(stages.locator("a")).toHaveCount(5);
    await page.evaluate(() => document.fonts.ready);
    for (const width of [320, 390, 430]) {
      await page.setViewportSize({ width, height: 760 });
      await expectUnclipped(heading);
      await expectUnclipped(main);
      await expectUnclipped(stages.locator(".text-figure").nth(3));
      await expectUnclipped(main.getByRole("heading", { level: 2 }).first());
      await expect.poll(() => stages.evaluate(el => el.clientWidth - el.lastElementChild!.clientWidth)).toBeLessThanOrEqual(2);
    }
    const menu = main.getByRole("button", { name: more, exact: true });
    await menu.focus();
    await menu.press("Enter");
    await expect(page.getByRole("menuitem", { name: lineage })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(menu).toBeFocused();
    const roles = main.getByRole("radiogroup").first();
    await roles.getByRole("radio").last().click();
    await expect(roles.getByRole("radio").last()).toHaveAttribute("aria-checked", "true");
    await roles.getByRole("radio").first().click();

    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto("/chat");
    const suggestions = main.getByRole("group", { name: examples });
    const question = suggestions.getByRole("button").filter({ hasText: attribution }).first();
    await expect(question).toBeVisible();
    const original = await question.getAttribute("aria-label");
    expect(original).toMatch(/\d{4}-\d{2}-\d{2}/);
    await question.click();
    await expect(main.locator("textarea").first()).toHaveValue(original!);
    await page.goto("/settings/models");
    await expectUnclipped(main.getByRole("tablist").first());
    const nav = main.getByRole("navigation", { name: sections });
    await nav.getByRole("button").click();
    await expect(page.getByRole("menuitem").filter({ has: page.locator("svg") }).first()).toHaveAttribute("aria-current", "page");
    await page.getByRole("menuitem", { name: calendar, exact: true }).click();
    await expect(page).toHaveURL(/\/settings\/calendar/);
    await expect(main.getByRole("heading", { name: calendar, level: 1 })).toBeVisible();
    await assertCleanRuntime(page, errors);
  });
}

for (const [lang, catalog, domains] of [
  ["zh-CN", "目录分类", "业务域"],
  ["zh-TW", "目錄分類", "業務域"],
  ["en", "Catalog sections", "Domains"],
] as const) {
  test("Narrow catalog exposes all eight categories by keyboard · " + lang, async ({ page }) => {
    const errors = trackPageErrors(page);
    await page.setViewportSize({ width: 320, height: 640 });
    await setThemeAndLang(page, "light", lang);
    await fastLogin(page);
    await page.goto("/catalog/metrics");
    const navigation = page.getByRole("navigation", { name: catalog });
    const trigger = navigation.getByRole("button");
    await expectUnclipped(navigation);
    await trigger.focus();
    await trigger.press("Enter");
    const items = page.getByRole("menuitem");
    await expect(items).toHaveCount(8);
    await expect(items.nth(3)).toHaveAttribute("aria-current", "page");
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
    await trigger.press("Enter");
    await expect(items.first()).toBeVisible();
    await page.keyboard.press("End");
    const last = page.getByRole("menuitem", { name: new RegExp(domains) });
    await expect(last).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/catalog\/domains$/);
    await expect(trigger).toContainText(domains);
    await page.setViewportSize({ width: 1366, height: 768 });
    await expect(navigation.getByRole("link")).toHaveCount(8);
    await expect(navigation.getByRole("link", { name: new RegExp(domains) })).toHaveAttribute("aria-current", "page");
    await assertCleanRuntime(page, errors);
  });
}

test("Collapsed conversations leave the tab order and return focus to the trigger", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  await setThemeAndLang(page, "dark", "en");
  await fastLogin(page);
  await page.goto("/chat");
  const main = page.getByRole("main");
  const pane = main.locator("aside[data-folded]");
  const opener = main.getByRole("button", { name: "Conversations", exact: true });
  await expect(pane).toHaveAttribute("inert", "");
  await opener.focus();
  await opener.press("Enter");
  const visible = main.getByRole("complementary", { name: "Conversations" });
  await expect(visible.getByPlaceholder("Search conversations…")).toBeFocused();
  await expectUnclipped(visible.locator(".chat-conv-pane"));
  const collapse = visible.getByRole("button", { name: "Collapse conversations" });
  await collapse.press("Enter");
  await expect(opener).toBeFocused();
  await expect(pane).toHaveAttribute("inert", "");
  await expect(visible).toHaveCount(0);
  await assertCleanRuntime(page, errors);
});

async function expectInsideViewport(control: Locator) {
  await expect(control).toBeVisible();
  await expect.poll(() => control.evaluate(el => {
    const rect = el.getBoundingClientRect();
    return rect.left >= -1 && rect.right <= document.documentElement.clientWidth + 1;
  })).toBe(true);
}

test("Narrow dashboards keep creation, templates and generation within reach", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 320, height: 740 });
  await setThemeAndLang(page, "dark", "en");
  await fastLogin(page);
  await page.goto("/dashboards");
  const list = page.locator(".av-dash-list");
  await expect(list.locator(".av-dash-list__grid")).toBeVisible();
  for (const width of [320, 390, 430]) {
    await page.setViewportSize({ width, height: 740 });
    await expectUnclipped(list);
    await expectUnclipped(list.locator(".av-dash-list__grid"));
    await expectInsideViewport(list.getByRole("button", { name: "New dashboard" }));
  }
  const options = list.getByRole("button", { name: "More actions" });
  await options.press("Enter");
  await expectInsideViewport(page.getByRole("menuitem", { name: "Generate with AI" }));
  await page.getByRole("menuitem", { name: "Create from template" }).click();
  await expect(page.getByRole("dialog", { name: "Create from template" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.setViewportSize({ width: 1366, height: 768 });
  await expectInsideViewport(list.getByRole("button", { name: "Generate with AI" }));
  await expectInsideViewport(list.getByRole("button", { name: "Create from template" }));
  await assertCleanRuntime(page, errors);
});

test("The lineage toolbar can wrap while filters, density and import remain operable", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 768, height: 780 });
  await setThemeAndLang(page, "light", "en");
  await fastLogin(page);
  await page.goto("/lineage");
  const toolbar = page.locator(".av-lineage__toolbar");
  await expect(toolbar.getByRole("searchbox")).toBeVisible();
  for (const width of [768, 1024, 320, 390]) {
    await page.setViewportSize({ width, height: 780 });
    await expectUnclipped(toolbar);
    await expectInsideViewport(toolbar.getByRole("link", { name: "Import", exact: true }));
    await expectInsideViewport(toolbar.getByText("Global health", { exact: true }));
    const empty = page.locator(".av-lineage-empty-card__inner");
    await expectUnclipped(empty);
    await expectInsideViewport(empty.getByRole("link", { name: /Import SQL/ }));
    await expect(page.locator(".av-lineage__zoom")).toHaveCount(0);
  }
  const domain = toolbar.getByRole("button", { name: "Domain · All" });
  await domain.press("Enter");
  const filter = page.getByRole("dialog", { name: "Filter domains" });
  await expectInsideViewport(filter);
  const first = filter.getByRole("checkbox").first();
  await expect(first).not.toBeChecked();
  await first.click();
  await expect(first).toBeChecked();
  await expect(page).toHaveURL(/[?&]domains=[^&]+/);
  await page.keyboard.press("Escape");
  await expect(toolbar.getByRole("button", { name: "Domain · 1" })).toBeFocused();
  const settings = toolbar.getByRole("button", { name: "Display options" });
  await settings.click();
  const columns = page.getByRole("radio", { name: "Show columns" });
  await columns.click();
  await expect(columns).toBeChecked();
  await page.keyboard.press("Escape");
  await expect(settings).toBeFocused();
  await assertCleanRuntime(page, errors);
});

test("The lineage legend does not cover zoom controls on a phone", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 320, height: 640 });
  await setThemeAndLang(page, "dark", "en");
  await fastLogin(page);
  await page.route("**/api/lineage/graph*", route => jsonOk(route, {
    nodes: ["a", "b", "c"].map(id => ({
      id, qualified: "qa." + id, kind: "design_time", status: "active", grains: [], in_scope: true,
    })),
    edges: [{ source: "a", target: "b", source_ref: "a", columns: [], relations: ["table"], origins: ["parsed"] }],
    identity_links: [], joins: [],
  }));
  await page.goto("/lineage");
  const legend = page.locator(".av-lineage__legend");
  const zoom = page.locator(".av-lineage__zoom");
  await expectInsideViewport(legend);
  await expectInsideViewport(zoom);
  for (const expanded of [false, true]) {
    if (expanded) await legend.locator("summary").click();
    await expect.poll(async () => {
      const top = await legend.boundingBox();
      const bottom = await zoom.boundingBox();
      return Boolean(top && bottom && top.y >= 0 && top.y + top.height <= bottom.y);
    }).toBe(true);
  }
  await assertCleanRuntime(page, errors);
});
