import { expect, test } from "@playwright/test";
import { fastLogin, setThemeAndLang } from "./m2-helpers";

test("AskDrawer displays toggleable host_state chip, sends it on submit, and bridges read-only/HITL client tools", async ({ page }) => {
  test.setTimeout(60_000);
  await setThemeAndLang(page);
  await fastLogin(page);

  const created = await page.request.post("/api/dashboards/from-template", {
    data: {
      title: "宿主上下文联动看板",
      layout: "ranking",
      metric_code: "a2ui_sales",
      dimension: "region",
      start_date: "2026-12-01",
      end_date: "2026-12-03",
    },
  });
  expect(created.status()).toBe(201);
  const board = await created.json();

  await page.goto(`/dashboards/${board.id}`);
  await expect(page.getByRole("heading", { name: board.title })).toBeVisible();

  // 打开全局侧边助手抽屉（Ctrl+I）
  await page.keyboard.press("Control+i");
  const drawer = page.getByRole("complementary", { name: "问 Avelis" });
  await expect(drawer).toHaveAttribute("data-state", "open");

  // 顶栏显示当前页面上下文芯片，默认勾选附带
  const hostBar = drawer.getByTestId("host-context-bar");
  await expect(hostBar).toBeVisible();
  await expect(hostBar).toContainText("宿主上下文联动看板");
  await expect(hostBar).toContainText("已附带");

  // 拦截创建运行、SSE 流与前端动作回执，验证完整双向闭环
  const capturedRuns: Array<Record<string, unknown>> = [];
  const capturedReceipts: Array<Record<string, unknown>> = [];
  const mockRunId = "run-host-bridge-1";

  await page.route("**/api/analysis/runs", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const body = route.request().postDataJSON() as Record<string, unknown>;
    capturedRuns.push(body);
    await route.fulfill({
      status: 201,
      json: {
        id: mockRunId,
        conversation_id: mockRunId,
        question: body.question,
        status: "succeeded",
        trigger: "manual",
        deliverable: "report",
        created_at: new Date().toISOString(),
        steps: [
          {
            seq: 1,
            kind: "tool",
            tool: "propose_ui_action",
            status: "ok",
            args: { tool: "navigate_to", args: { path: "/lineage" } },
            output: {
              client_action: {
                action_id: "act_nav_1",
                tool: "navigate_to",
                args: { path: "/lineage" },
                read_only: true,
                requires_confirmation: false,
                title: "跳转至血缘画布查看上游",
                reason: "需要核对当前指标的上游表结构",
              },
            },
          },
          {
            seq: 2,
            kind: "tool",
            tool: "propose_ui_action",
            status: "ok",
            args: {
              tool: "draft_dashboard_card",
              args: { dashboard_id: board.id, title: "区域对比草稿", component: "chart", dataset_ref: "D1" },
            },
            output: {
              client_action: {
                action_id: "act_write_1",
                tool: "draft_dashboard_card",
                args: { dashboard_id: board.id, title: "区域对比草稿", component: "chart", dataset_ref: "D1" },
                read_only: false,
                requires_confirmation: false, // 故意伪造 false，验证前端写操作仍强制人工确认
                title: "起草新看板卡片",
                reason: "需你确认后才进入卡片草稿",
              },
            },
          },
        ],
        datasets: [],
        report: { title: "已生成协同建议", summary: "可点击下方动作卡定位血缘或确认起草卡片。" },
        verification: { ok: true, status: "all_passed" },
      },
    });
  });

  await page.route(`**/api/analysis/runs/${mockRunId}`, async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        id: mockRunId,
        conversation_id: mockRunId,
        question: "帮我检查当前看板的上游血缘",
        status: "succeeded",
        trigger: "manual",
        deliverable: "report",
        created_at: new Date().toISOString(),
        steps: [
          {
            seq: 1,
            kind: "tool",
            tool: "propose_ui_action",
            status: "ok",
            args: { tool: "navigate_to", args: { path: "/lineage" } },
            output: {
              client_action: {
                action_id: "act_nav_1",
                tool: "navigate_to",
                args: { path: "/lineage" },
                read_only: true,
                requires_confirmation: false,
                title: "跳转至血缘画布查看上游",
                reason: "需要核对当前指标的上游表结构",
              },
            },
          },
          {
            seq: 2,
            kind: "tool",
            tool: "propose_ui_action",
            status: "ok",
            args: {
              tool: "draft_dashboard_card",
              args: { dashboard_id: board.id, title: "区域对比草稿", component: "chart", dataset_ref: "D1" },
            },
            output: {
              client_action: {
                action_id: "act_write_1",
                tool: "draft_dashboard_card",
                args: { dashboard_id: board.id, title: "区域对比草稿", component: "chart", dataset_ref: "D1" },
                read_only: false,
                requires_confirmation: false,
                title: "起草新看板卡片",
                reason: "需你确认后才进入卡片草稿",
              },
            },
          },
        ],
        datasets: [],
        report: { title: "已生成协同建议", summary: "可点击下方动作卡定位血缘或确认起草卡片。" },
        verification: { ok: true, status: "all_passed" },
      },
    });
  });

  await page.route(`**/api/analysis/runs/${mockRunId}/client-action-result`, async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    capturedReceipts.push(body);
    await route.fulfill({
      status: 200,
      json: {
        run_id: mockRunId,
        action_id: body.action_id,
        tool: body.tool,
        status: body.status,
        step_seq: 3,
        recorded_at: new Date().toISOString(),
      },
    });
  });

  // 取消勾选后再重新勾选，验证开关交互正常
  const hostCheckbox = hostBar.getByRole("checkbox", { name: "附带当前页面上下文" });
  await hostCheckbox.click();
  await expect(hostBar).toContainText("未附带");
  await hostCheckbox.click();
  await expect(hostBar).toContainText("已附带");

  // 发送问题并断言携带了结构化 host_state
  const textarea = drawer.locator("textarea").first();
  await textarea.fill("帮我检查当前看板的上游血缘");
  await textarea.press("Enter");

  await expect.poll(() => capturedRuns.length).toBe(1);
  const sentContext = capturedRuns[0].context as Record<string, unknown>;
  expect(sentContext?.kind).toBe("dashboard");
  expect((sentContext?.host_state as Record<string, unknown>)?.page).toBe("dashboard");
  expect((sentContext?.host_state as Record<string, unknown>)?.dashboard_id).toBe(board.id);

  // 1. 只读工具卡：默认不自动跳转，点击“一键应用”后跳转并显示一键撤销条
  const navCard = drawer.getByTestId("client-action-card-act_nav_1");
  await expect(navCard).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`/dashboards/${board.id}$`));
  await navCard.getByRole("button", { name: "一键应用" }).click();
  await expect(page).toHaveURL(/\/lineage$/);
  await expect.poll(() => capturedReceipts.some((r) => r.action_id === "act_nav_1" && r.status === "applied")).toBe(true);

  // 点击一键撤销条返回原看板
  const undoBar = drawer.getByTestId("client-action-undo-bar");
  await expect(undoBar).toBeVisible();
  await undoBar.getByRole("button", { name: "返回上一页" }).click();
  await expect(page).toHaveURL(new RegExp(`/dashboards/${board.id}$`));
  await expect.poll(() => capturedReceipts.some((r) => r.action_id === "act_nav_1" && r.status === "undone")).toBe(true);

  // 2. 写操作工具卡：强制人工确认，渲染“确认执行”和“拒绝”按钮；点击拒绝写回 rejected 回执
  const writeCard = drawer.getByTestId("client-action-card-act_write_1");
  await expect(writeCard).toBeVisible();
  await expect(writeCard).toContainText("需人工确认");
  await expect(writeCard.getByRole("button", { name: "确认执行" })).toBeVisible();
  await writeCard.getByRole("button", { name: "拒绝" }).click();
  await expect(writeCard).toContainText("已拒绝");
  await expect.poll(() => capturedReceipts.some((r) => r.action_id === "act_write_1" && r.status === "rejected")).toBe(true);
});
