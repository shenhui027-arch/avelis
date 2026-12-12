import { expect, test, type Page } from "@playwright/test";
import { fastLogin, setThemeAndLang } from "./m2-helpers";

async function setup(page: Page) {
  await setThemeAndLang(page);
  await fastLogin(page);
  const created = await page.request.post("/api/dashboards/from-template", { data: {
    title: "日期与地区联动", layout: "ranking", metric_code: "a2ui_sales", dimension: "region",
    start_date: "2026-12-01", end_date: "2026-12-03",
  } });
  expect(created.status()).toBe(201);
  const board = await created.json();
  const [kpi, source, trend, table] = board.cards;
  const path = `/api/dashboards/${board.id}`;
  const saved = await page.request.put(path, { data: {
    title: board.title, base_version: board.current_version,
    cards: board.cards.map(({ id, title, x, y, width, height, presentation }: typeof source) => ({
      id, title, x, y, width, height, presentation, date_linked: true,
      ...(id === source.id ? { presentation: { components: ["ranking"] },
        link_dimension: "region", link_targets: [trend.id, table.id] } : {}),
    })),
  } });
  expect(saved.status()).toBe(200);
  const surface = (id: string) => page.locator(`[data-a2ui-surface="dashboard-${id}"]`);
  const toolbar = page.getByTestId("board-filters");
  const setDate = async (name: string, date: string) => {
    await toolbar.getByRole("button", { name, exact: true }).click();
    const input = page.getByRole("dialog", { name, exact: true }).getByRole("textbox");
    await input.fill(date);
    await input.press("Enter");
    await expect(input).toHaveCount(0);
  };
  const day = async (date: string) => {
    await setDate("开始日期", date);
    await setDate("结束日期", date);
    await toolbar.getByTestId("board-apply-date").click();
  };
  await page.goto(`/dashboards/${board.id}`);
  await surface(source.id).getByRole("button", { name: "华南", exact: true }).click();
  await expect(surface(table.id)).toContainText("华南");
  await expect(surface(table.id)).not.toContainText("华东");
  return { day, sourcePath: `${path}/cards/${source.id}/data`, member: toolbar.getByTestId("board-member-filter"),
    table: surface(table.id), kpi: surface(kpi.id), source: surface(source.id) };
}

test("date-linked targets wait for a visible member, preserve a valid selection and clear independently", async ({ page }) => {
  test.setTimeout(60_000);
  const invalid: string[] = [];
  page.on("response", r => { if (r.status() === 422) invalid.push(r.url()); });
  const { day, member, table, kpi } = await setup(page);
  await day("2026-12-02");
  await expect(kpi).toContainText("160");
  await expect(member).toContainText("华南");
  await expect(table).toContainText("华南");
  await day("2026-12-01");
  await expect(kpi).toContainText("120");
  await expect(page.getByText("华南在当前日期范围内无数据", { exact: true })).toHaveCount(2);
  await expect(member).toContainText("华南");
  await expect(table).toHaveCount(0);
  await member.getByRole("button", { name: "清除选择" }).click();
  await expect(table).toContainText("华东");
  await expect(table).not.toContainText("华南");
  await expect(kpi).toContainText("120");
  expect(invalid).toEqual([]);
});

test("a late response for a previous date cannot hide the current member", async ({ page }) => {
  const { day, sourcePath, member, table, source } = await setup(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let waiting = false;
  let finished = false;
  await page.route("**" + sourcePath, async route => {
    if (route.request().postDataJSON()?.start_date !== "2026-12-01") return route.continue();
    const response = await route.fetch();
    waiting = true;
    await held;
    await route.fulfill({ response }).catch(() => {}); // 已取消的旧请求可能无法再回包。
    finished = true;
  });
  try {
    await day("2026-12-01");
    await expect.poll(() => waiting).toBe(true);
    await expect(table).toHaveCount(0);
    await day("2026-12-02");
    await expect(source).toContainText("华南");
    await expect(table).toContainText("160");
  } finally {
    release();
  }
  await expect.poll(() => finished).toBe(true);
  await expect(member).toContainText("华南");
  await expect(table).toContainText("华南");
  await expect(table).not.toContainText("华东");
});

test("a source failure hides linked results until retry, revoked access clears the selection", async ({ page }) => {
  const { day, sourcePath, member, table } = await setup(page);
  await page.route("**" + sourcePath, route => route.fulfill({ status: 503, json: { detail: "unavailable" } }), { times: 1 });
  await day("2026-12-02");
  await expect(page.getByText("暂时无法核对所选成员，请检查来源卡片")).toHaveCount(2);
  await expect(member).toContainText("华南");
  await expect(table).toHaveCount(0);
  await page.getByRole("button", { name: "重试", exact: true }).click();
  await expect(table).toContainText("160");
  await page.route("**" + sourcePath, route => route.fulfill({ json: { status: "forbidden" } }), { times: 1 });
  await day("2026-12-01");
  await expect(member).toHaveCount(0);
  await expect(page.getByText("你没有这张卡片所用口径的查看权限")).toBeVisible();
  await expect(table).toContainText("华东");
  await expect(table).not.toContainText("华南");
});
