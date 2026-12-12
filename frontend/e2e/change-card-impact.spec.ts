import { expect, test, type Page } from "@playwright/test";

import type { Schemas } from "../src/api/client";
import { assertCleanRuntime, jsonOk, setThemeAndLang, stubShellDefaults, trackPageErrors } from "./m2-helpers";

const changeId = "change-sales";
const dashboardId = "dashboard-sales";
const taskId = "review-sales";
const datasourceId = "datasource-sales";
const metricCode = "sales_amount";
const metricVersionId = "sales-amount-v2";
const dashboardTitle = "销售经营看板";
const createdAt = "2026-12-10T10:00:00Z";
const resolvedAt = "2026-12-10T10:10:00Z";
const owner = { id: "sales-owner", display_name: "销售负责人" };
const salesCards = [
  { id: "sales-total", title: "销售额合计" },
  { id: "sales-trend", title: "销售额趋势" },
  { id: "sales-region", title: "各地区销售额" },
];
const targetCard = salesCards[2];
const changeUrl = `/changes/${changeId}`;
const dashboardUrl = `/dashboards/${dashboardId}?card=${targetCard.id}`;
const cardChangesPath = `/api/dashboards/${dashboardId}/cards/${targetCard.id}/changes`;

async function stubSalesChange(page: Page, access: "owner" | "change-only" | "dashboard-only") {
  await setThemeAndLang(page);
  await stubShellDefaults(page);
  const canReview = access === "owner";
  const viewer = {
    ...(canReview ? owner : { id: "sales-viewer", display_name: "销售读者" }),
    username: canReview ? "sales-owner" : "sales-viewer",
    is_active: true,
    roles: [canReview ? "reviewer" : "analyst"],
    domains: [],
  } satisfies Schemas["UserOut"];
  await page.route("**/api/me", (route) => jsonOk(route, viewer));
  await page.route("**/api/users", (route) => jsonOk(route, [viewer]));
  await page.route("**/api/datasources", (route) =>
    jsonOk(route, [{
      id: datasourceId,
      name: "销售数据源",
      kind: "starrocks",
      engine: { capabilities: ["query"] },
    }]),
  );

  let reviewed = false;
  const state = () => reviewed ? "pending_refresh" : "blocked";
  const task = (): Schemas["TaskOut"] => ({
    id: taskId,
    change_set_id: changeId,
    assignee_id: owner.id,
    target: { metric_name: "销售额", version_no: 2, status: reviewed ? "published" : "affected" },
    status: reviewed ? "resolved" : "open",
    resolution: reviewed ? "restored" : null,
    note: reviewed ? "已恢复销售额定义并重新采集" : "销售额来源字段发生变化",
    resolved_by: reviewed ? owner.id : null,
    created_at: createdAt,
    resolved_at: reviewed ? resolvedAt : null,
  });
  const change = (): Schemas["ChangeSetOut"] => ({
    id: changeId,
    run_id: "sales-collection-run",
    datasource_id: datasourceId,
    created_at: createdAt,
    status: reviewed ? "resolved" : "open",
    effective_window: { after: "2026-12-10T09:00:00Z", before: createdAt },
    summary: { impacts: 1 },
  });
  await page.route("**/api/change-sets", (route) =>
    jsonOk(route, access === "dashboard-only" ? [] : [change()]),
  );
  await page.route(`**/api/change-sets/${changeId}`, (route) => {
    if (access === "dashboard-only") return jsonOk(route, { detail: "变更集不存在" }, 404);
    return jsonOk(route, {
      ...change(),
      events: [],
      impacts: [{
        id: "impact-sales",
        change_set_id: changeId,
        object_type: "metric_version",
        object_id: metricVersionId,
        level: "affected",
        reason: "销售额来源字段发生变化",
        path: [],
        created_at: createdAt,
      }],
      tasks: [task()],
      cards: canReview ? salesCards.map((card) => ({
        dashboard_id: dashboardId,
        dashboard_title: dashboardTitle,
        card_id: card.id,
        card_title: card.title,
        owner_name: owner.display_name,
        metric_code: metricCode,
        metric_name: "销售额",
        metric_version_id: metricVersionId,
        version_no: 2,
        pinned_no: 2,
        task_id: taskId,
        state: state(),
        paths: [{ role: "value", steps: ["dw.fact_sales.net_amount", "dw.sales_summary.net_amount"] }],
        level: "affected",
      })) : [],
    });
  });
  await page.route(`**/api/review-tasks/${taskId}/resolve`, (route) => {
    expect(route.request().method()).toBe("POST");
    reviewed = true;
    return jsonOk(route, task());
  });

  const dashboard: Schemas["DashboardOut"] = {
    id: dashboardId,
    title: dashboardTitle,
    owner,
    role: canReview ? "owner" : "viewer",
    shared: true,
    current_version: 1,
    card_count: salesCards.length,
    cards: salesCards.map((card, index) => ({
      ...card,
      access: "ok",
      presentation: { components: ["table"] },
      metric_codes: [metricCode],
      pinned_versions: { [metricCode]: metricVersionId },
      width: 12,
      height: 7,
      x: 0,
      y: 7 * index,
    })),
  };
  await page.route(`**/api/dashboards/${dashboardId}`, (route) => access === "change-only"
    ? jsonOk(route, { detail: "看板不存在，或没有分享给你" }, 404)
    : jsonOk(route, dashboard),
  );
  for (const card of salesCards) {
    await page.route(`**/api/dashboards/${dashboardId}/cards/${card.id}/data`, (route) => jsonOk(route, {
      card_id: card.id,
      status: "error",
      error_code: "metric_affected",
      message: "销售额已受影响，请等待负责人复核",
    } satisfies Schemas["DashboardCardDataOut"]));
    await page.route(`**/api/dashboards/${dashboardId}/cards/${card.id}/changes`, (route) =>
      jsonOk(route, canReview ? [{ change_set_id: changeId, state: state() }] : []),
    );
  }
}

test("销售变更的三张卡片共用一次复核，并支持从看板卡片返回变更详情", async ({ page }) => {
  const errors = trackPageErrors(page);
  await stubSalesChange(page, "owner");
  await page.goto(changeUrl);

  const impacts = page.getByRole("region", { name: /^受影响的看板卡片/ });
  await expect(impacts.getByRole("heading", { name: dashboardTitle, exact: true })).toBeVisible();
  for (const card of salesCards) {
    await expect(impacts.getByRole("link", { name: card.title, exact: true }))
      .toHaveAttribute("href", `/dashboards/${dashboardId}?card=${card.id}`);
  }
  await expect(impacts.getByText("待复核", { exact: true })).toHaveCount(3);
  const sourcePath = impacts.getByText("dw.fact_sales.net_amount → dw.sales_summary.net_amount").first();
  await expect(sourcePath).toBeHidden();
  await impacts.getByText("影响路径", { exact: true }).first().press("Enter");
  await expect(sourcePath).toBeVisible();
  await impacts.getByRole("link", { name: targetCard.title, exact: true }).click();

  await expect(page).toHaveURL(dashboardUrl);
  await expect(page.getByRole("heading", { name: dashboardTitle, exact: true })).toBeVisible();
  const card = page.getByRole("region", { name: targetCard.title, exact: true });
  await expect(card).toBeFocused();
  await expect(card.getByRole("heading", { name: targetCard.title, exact: true })).toBeInViewport();
  await expect(card.getByText("待复核", { exact: true })).toBeVisible();
  const relatedChange = card.getByRole("link", { name: "查看相关变更", exact: true });
  await expect(relatedChange).toHaveAttribute("href", changeUrl);
  await relatedChange.click();

  await expect(page).toHaveURL(changeUrl);
  const cardImpact = impacts.getByRole("listitem").filter({
    has: page.getByRole("link", { name: targetCard.title, exact: true }),
  });
  await cardImpact.getByRole("button", { name: "处理复核", exact: true }).click();
  const review = page.getByRole("dialog", { name: "复核", exact: true });
  await review.getByLabel("理由（必填）").fill("已恢复销售额定义并重新采集");
  await review.getByRole("button", { name: "提交结论", exact: true }).click();
  await expect(review.getByText("已恢复销售额定义并重新采集", { exact: true })).toBeVisible();
  await review.getByRole("button", { name: "关闭", exact: true }).click();
  await expect(impacts.getByText("待重新取数", { exact: true })).toHaveCount(3);
  await expect(impacts.getByText("待复核", { exact: true })).toHaveCount(0);
  await expect(cardImpact.getByRole("button", { name: "复核结论", exact: true })).toBeVisible();
  await assertCleanRuntime(page, errors);
});

test("窄屏下从取数依据反查已经复核的变更", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await stubSalesChange(page, "owner");
  const answerId = "sales-reader-answer";
  await page.route(`**/api/dashboards/${dashboardId}/cards/${targetCard.id}/data`, (route) => jsonOk(route, {
    card_id: targetCard.id, status: "ok", answer_id: answerId, rows: [], row_count: 0,
  } satisfies Schemas["DashboardCardDataOut"]));
  await page.route(`**${cardChangesPath}`, (route) => jsonOk(route, [{ change_set_id: changeId, state: "refreshed" }]));
  await page.route(`**/api/answers/${answerId}`, (route) => jsonOk(route, {
    id: answerId, status: "answered", evidence: {}, steps: [], created_at: resolvedAt,
  }));
  await page.goto(dashboardUrl);
  const card = page.getByRole("region", { name: targetCard.title, exact: true });
  await card.getByRole("button", { name: "查看取数依据" }).click();
  const drawer = page.getByRole("dialog", { name: /取数依据/ });
  await expect(drawer.getByText("已重新取数", { exact: true })).toBeVisible();
  await drawer.getByRole("link", { name: "查看相关变更" }).click();
  await expect(page).toHaveURL(changeUrl);
  const impacts = page.getByRole("region", { name: /^受影响的看板卡片/ });
  await expect(impacts.getByRole("link", { name: targetCard.title })).toBeVisible();
  expect(await impacts.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await assertCleanRuntime(page, errors);
});

test("变更详情在权限过滤掉全部卡片时显示空态", async ({ page }) => {
  const errors = trackPageErrors(page);
  await stubSalesChange(page, "change-only");
  await page.goto(changeUrl);

  const impacts = page.getByRole("region", { name: /^受影响的看板卡片/ });
  await expect(impacts.getByText("没有可见的受影响卡片", { exact: true })).toBeVisible();
  await expect(impacts.getByRole("link")).toHaveCount(0);
  await expect(impacts.getByText(dashboardTitle, { exact: true })).toHaveCount(0);
  for (const card of salesCards) await expect(impacts.getByText(card.title, { exact: true })).toHaveCount(0);
  await assertCleanRuntime(page, errors);
});

test("看板读者在权限过滤掉全部变更时看不到返回变更的入口", async ({ page }) => {
  const errors = trackPageErrors(page);
  await stubSalesChange(page, "dashboard-only");
  const changes = page.waitForResponse((response) => new URL(response.url()).pathname === cardChangesPath);
  await page.goto(dashboardUrl);

  const card = page.getByRole("region", { name: targetCard.title, exact: true });
  await expect(card.getByText("销售额已受影响，请等待负责人复核", { exact: true })).toBeVisible();
  expect(await (await changes).json()).toEqual([]);
  await expect(card.getByRole("link", { name: "查看相关变更", exact: true })).toHaveCount(0);
  await assertCleanRuntime(page, errors);
});
