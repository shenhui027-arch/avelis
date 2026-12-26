import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import type { MetricVersionDiff } from "../src/pages/catalog/governanceApi";
import { fastLogin, setThemeAndLang } from "./m2-helpers";

test.beforeEach(async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
});

test("A card selection overrides the board and respects the context switch", async ({ page }) => {
  const created = await page.request.post("/api/dashboards/from-template", { data: {
    title: "Scoped questions", layout: "ranking", metric_code: "a2ui_sales", dimension: "region",
    start_date: "2026-12-01", end_date: "2026-12-03",
  } });
  expect(created.status()).toBe(201);
  const board = await created.json();
  await page.goto("/dashboards/" + board.id);
  const card = board.cards[0];
  await page.getByRole("region", { name:card.title, exact:true }).first().getByRole("button", {name:"问 AI", exact:true}).click();
  const dock = page.locator(".chat-ask-dock");
  const bar = dock.getByTestId("host-context-bar");
  await expect(bar).toContainText(card.title);
  await expect(bar.getByText("2026-12-01 ~ 2026-12-03")).toBeVisible();
  const contexts: unknown[] = [];
  await page.route("**/api/analysis/runs", async route => {
    if (route.request().method() !== "POST") return route.continue();
    contexts.push(route.request().postDataJSON().context);
    await route.fulfill({ status:409, json:{detail:"Test request captured"} });
  });
  const input = dock.locator("textarea").last();
  await input.fill("解释这张卡片");
  await input.press("Enter");
  await expect.poll(() => contexts.length).toBe(1);
  expect(contexts[0]).toMatchObject({
    kind: "dashboard_card", id: card.id, from_date: "2026-12-01", to_date: "2026-12-03",
    host_state: { dashboard_id: board.id, selected_card_id: card.id, date_from: "2026-12-01", date_to: "2026-12-03" },
  });
  await dock.getByRole("checkbox", {name:"附带当前页面上下文"}).click();
  await expect(bar).not.toContainText("2026-12-01");
  await input.fill("不附带上下文");
  await input.press("Enter");
  await expect.poll(() => contexts.length).toBe(2);
  expect(contexts[1]).toBeUndefined();
});

test("Archive previews the live revision, excludes filtered rows and retains failed targets", async ({ page }) => {
  const sent: unknown[] = [];
  const [seed] = await (await page.request.get("/api/metrics")).json();
  await page.route("**/api/metrics", async route => {
    await route.fulfill({ json: ["ALPHA","BETA"].map(name => ({
      ...seed, id:name, name, code:name,
      versions:[
        {...seed.versions[0], id:"draft"+name, version_no:2, status:"draft"},
        {...seed.versions[0], id:"live"+name, version_no:1, status:"published"},
      ],
    })) });
  });
  await page.route("**/api/metrics/batch", async route => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({ json:{ total:1, succeeded:0, failed:1, results:[{id:"liveALPHA",ok:false,error:"Blocked"}]} });
  });
  await page.goto("/catalog/metrics");
  await page.getByRole("checkbox",{name:"全选"}).click();
  await page.locator(".av-catalog-page__main input[placeholder]").fill("ALPHA");
  await expect(page.getByText("筛选外 1 项不参与操作")).toBeVisible();
  await expect(page.getByText("可提交草稿 1 · 可归档发布版 1")).toBeVisible();
  await page.getByRole("button",{name:"批量归档"}).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("ALPHA");
  await expect(dialog).toContainText("V1");
  await expect(dialog).not.toContainText("BETA");
  expect(sent).toHaveLength(0);
  await dialog.getByRole("button",{name:"批量归档"}).click();
  await expect(page.getByText("ALPHA · Blocked")).toBeVisible();
  expect(sent).toEqual([{action:"archive",version_ids:["liveALPHA"],reason:"批量归档"}]);
  await expect(page.getByRole("checkbox",{name:"ALPHA",exact:true})).toBeChecked();
});

async function propose(page: Page, tool: string, args: Record<string, unknown>) {
  const receipts: { status: string }[] = [];
  await page.route("**/api/analysis/runs/e2e-a2ui-lookup-cards", async route => {
    const run = await (await route.fetch()).json();
    run.steps.push({ ...run.steps[0], seq:2, tool:"propose_ui_action", args:{}, dataset:null,
      output:{client_action:{action_id:"cross-page", tool, args, title:"Test proposal"}} });
    await route.fulfill({json:run});
  });
  await page.route("**/api/analysis/runs/*/client-action-result", async route => {
    receipts.push(route.request().postDataJSON());
    await route.fulfill({json:{ok:true}});
  });
  await page.goto("/analysis/runs/e2e-a2ui-lookup-cards");
  const proposal = page.getByTestId("client-action-card-cross-page");
  await expect(proposal).toBeVisible();
  return { proposal, receipts };
}

test("A cross-page draft pins only after a separate explicit save to this board", async ({ page }) => {
  const created = await page.request.post("/api/dashboards", {data:{title:"Draft target"}});
  expect(created.ok()).toBe(true);
  const board = await created.json();
  const {proposal,receipts} = await propose(page,"draft_dashboard_card", {
    dashboard_id:board.id, dataset_ref:"D1", title:"Draft report", component:"table",
  });
  const requests: unknown[] = [];
  page.on("request", req => {
    if (req.method() === "POST" && req.url().endsWith("/cards")) requests.push(req.postDataJSON());
  });
  await proposal.getByRole("button",{name:"确认执行"}).click();
  const drawer = page.getByRole("dialog").filter({hasText:"固定到看板"});
  await expect(drawer).toContainText("Draft target");
  await expect(drawer.getByLabel("卡片标题")).toHaveValue("Draft report");
  await expect.poll(() => receipts.map(r => r.status)).toEqual(["applied"]);
  expect(requests).toHaveLength(0);
  const saved = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/"+board.id+"/cards"));
  await drawer.getByRole("button",{name:"固定",exact:true}).click();
  const response = await saved;
  expect(response.ok(), await response.text()).toBe(true);
  await expect(drawer).toBeHidden();
  expect(requests).toEqual([expect.objectContaining({source:{type:"dataset",run_id:"e2e-a2ui-lookup-cards",dataset_seq:1},
    title:"Draft report",presentation:{components:["table"]}})]);
  await expect(page.getByText("Draft report",{exact:true}).first()).toBeVisible();
});

test("Back while a target is loading cancels the proposal without applying it on a later visit", async ({ page }) => {
  const created = await page.request.post("/api/dashboards", { data: { title: "Delayed target" } });
  expect(created.ok()).toBe(true);
  const board = await created.json();
  const path = "/dashboards/" + board.id;
  const { proposal, receipts } = await propose(page, "draft_dashboard_card", {
    dashboard_id: board.id, dataset_ref: "D1", title: "Cancelled draft", component: "table",
  });
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api" + path, async route => {
    await gate;
    await route.continue();
  });
  const requested = page.waitForRequest(r => r.url().endsWith("/api" + path));
  try {
    await proposal.getByRole("button", { name: "确认执行" }).click();
    await requested;
    await page.goBack();
    await expect(proposal).toBeVisible();
    await expect.poll(() => receipts.map(r => r.status), { timeout: 4000 }).toEqual(["failed"]);
  } finally {
    release();
  }
  await page.goForward();
  await expect(page).toHaveURL(path);
  await expect(page.getByText("Delayed target").first()).toBeVisible();
  await expect(page.getByRole("dialog").filter({ hasText: "固定到看板" })).toHaveCount(0);
  expect(receipts.map(r => r.status)).toEqual(["failed"]);
});

test("Rejecting a draft stays on the conversation and never opens the board", async ({page}) => {
  const {proposal,receipts} = await propose(page,"draft_dashboard_card", {dashboard_id:"d1",dataset_ref:"D1",title:"Draft"});
  await proposal.getByRole("button",{name:"拒绝"}).click();
  await expect.poll(() => receipts.map(r => r.status)).toEqual(["rejected"]);
  await expect(page).toHaveURL(/e2e-a2ui-lookup-cards$/);
  await expect(proposal).toHaveAttribute("data-action-status","rejected");
});

test("A version proposal waits for the metric and opens the requested pair", async ({page}) => {
  const [metric] = await (await page.request.get("/api/metrics")).json();
  const versions = [3, 2, 1].map(n => ({
    ...metric.versions[0], id: "v" + n, version_no: n, kind: "base", created_at: null,
    status: n === 3 ? "published" : "archived", unit: n === 3 ? "万元" : "元",
  }));
  let releaseMetrics!: () => void;
  const metricsReady = new Promise<void>(resolve => { releaseMetrics = resolve; });
  await page.route("**/api/metrics", async route => {
    await metricsReady;
    await route.fulfill({json: [{...metric, id: "sample", versions}]});
  });
  const pairs: string[] = [];
  await page.route("**/api/metrics/sample/versions/diff**", async route => {
    pairs.push(new URL(route.request().url()).search);
    const unchanged = { added: [], removed: [], modified: [], changed: false };
    const diff: MetricVersionDiff = {
      metric_id: "sample", metric_code: metric.code, metric_name: metric.name,
      has_previous: true, from_version: versions[2], to_version: versions[0],
      changed_fields: ["unit"],
      fields: [{field: "unit", label: "单位", changed: true, before: "元", after: "万元"}],
      dimensions: unchanged, joins: unchanged, components: unchanged,
    };
    await route.fulfill({json: diff});
  });
  const {proposal,receipts} = await propose(page,"open_version_diff", {
    entity_type:"metric",entity_id:"sample",from_version:1,to_version:"v3",
  });
  try {
    await proposal.getByRole("button",{name:"一键应用"}).click();
    await expect(page).toHaveURL(/\/catalog\/metrics\/sample\?/);
    expect(pairs).toEqual([]);
    expect(receipts).toEqual([]);
  } finally {
    releaseMetrics();
  }
  const dialog = page.getByRole("dialog").filter({hasText:"版本对比"});
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("row", {name: "单位 元 万元"})).toBeVisible();
  await expect.poll(() => pairs).toContain("?from_version_id=v1&to_version_id=v3");
  await expect.poll(() => receipts.map(r => r.status)).toEqual(["applied"]);
});

test("Export a governed surface to HTML or IM files without sending anything", async ({page}) => {
  await page.goto("/analysis/runs/e2e-a2ui-surface");
  const trigger = page.getByRole("button",{name:"转化为报告、看板或定时任务"}).first();
  await trigger.click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("combobox",{name:"导出内容"}).click();
  await expect(page.getByRole("option",{name:/交互视图/})).toBeVisible();
  await page.keyboard.press("End");
  await expect(page.getByRole("option",{name:/交互视图/})).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("combobox",{name:"导出内容"})).toContainText("交互视图");
  const download = page.waitForEvent("download");
  await dialog.getByRole("button",{name:"下载视图"}).click();
  const file = await download;
  const html = await readFile(await file.path(), "utf8");
  expect(file.suggestedFilename()).toMatch(/step-1\.html$/);
  expect(html).toContain("华南");
  expect(html).not.toContain("standard_sql");
  expect(html).not.toContain("<script");
  for (const platform of ["feishu","dingtalk","wecom","slack","teams"]) {
    const reply = await page.request.get("/api/analysis/runs/e2e-a2ui-surface/surfaces/1/export?format="+platform);
    expect(reply.status()).toBe(200);
    expect(reply.headers()["content-disposition"]).toContain(platform+".json");
    const card = JSON.stringify(await reply.json());
    expect(card).toContain("华南");
    expect(card).not.toContain("standard_sql");
  }
  const missing = await page.request.get("/api/analysis/runs/e2e-a2ui-surface/surfaces/9/export");
  expect(missing.status()).toBe(404);
});

test("A failed skill toggle never overwrites a second pending toggle", async ({page}) => {
  const changes = new Map<string,() => void>();
  const enabled = new Set<string>();
  await page.route("**/api/skills?**", async route => {
    await route.fulfill({json:["first","second"].map(id=>({
      id,name:id,description:"Skill",status:"listed",owner:{id:"test",display_name:"Owner"},
      enabled:enabled.has(id),enabled_users:Number(enabled.has(id)),version:1,latest_version:1,
    }))});
  });
  await page.route("**/api/skills/*/enabled", async route => {
    const id = route.request().url().split("/").at(-2)!;
    await new Promise<void>(resolve => changes.set(id,resolve));
    if (id === "second") enabled.add(id);
    await route.fulfill({status:id === "second" ? 200 : 409,json:{detail:"Test refusal"}});
  });
  await page.goto("/skills/market");
  const a = page.getByRole("switch",{name:"为我启用 first"});
  const b = page.getByRole("switch",{name:"为我启用 second"});
  try {
    await a.click();
    await expect(a).toBeChecked();
    await b.click();
    await expect(b).toBeChecked();
    await expect.poll(() => changes.size).toBe(2);
    changes.get("first")!();
    await expect(a).not.toBeChecked();
    await expect(b).toBeChecked();
    changes.get("second")!();
    await expect(b).toBeEnabled();
    await expect(b).toBeChecked();
  } finally {
    for (const release of changes.values()) release();
  }
});

test("Navigation offers receipt retry on the destination without navigating twice", async ({page}) => {
  const {proposal} = await propose(page,"navigate_to",{path:"/lineage"});
  const statuses: string[] = [];
  await page.route("**/api/analysis/runs/*/client-action-result", async route => {
    statuses.push(route.request().postDataJSON().status);
    await route.fulfill({status:statuses.length === 1 ? 503 : 200,json:{ok:statuses.length > 1}});
  });
  await proposal.getByRole("button",{name:"一键应用"}).click();
  await expect(page).toHaveURL(/\/lineage$/);
  const retry = page.getByRole("alert").filter({hasText:"回执未保存"});
  await expect(retry).toBeVisible();
  const historySize = await page.evaluate(() => history.length);
  await retry.getByRole("button",{name:"重试保存"}).click();
  await expect(retry).toBeHidden();
  const bar = page.getByTestId("client-action-undo-bar");
  await expect(bar).toBeVisible();
  expect(await page.evaluate(() => history.length)).toBe(historySize);
  expect(statuses).toEqual(["applied","applied"]);
  await bar.getByRole("button",{name:"返回上一页"}).click();
  await expect(page).toHaveURL(/\/analysis\/runs\/e2e-a2ui-lookup-cards$/);
  await expect.poll(() => statuses).toEqual(["applied","applied","undone"]);
  await expect(proposal).toHaveAttribute("data-action-status","undone");
  await expect(bar).toHaveCount(0);
});

test("A nonexistent settings route cannot be acknowledged as applied", async ({page}) => {
  const {proposal,receipts} = await propose(page,"navigate_to",{path:"/settings/no-such-page"});
  await proposal.getByRole("button",{name:"一键应用"}).click();
  await expect.poll(() => receipts.map(r => r.status)).toEqual(["failed"]);
  await expect(page).toHaveURL(/\/analysis\/runs\/e2e-a2ui-lookup-cards$/);
});

test("Archive navigation uses a scoped count before fetching any archived threads", async ({page}) => {
  const loads: string[] = [];
  await page.route("**/api/analysis/conversations/archived-count", route => route.fulfill({json:17}));
  await page.route("**/api/analysis/conversations?archived=true", route => {
    loads.push(route.request().url());
    return route.fulfill({json:[]});
  });
  await page.goto("/");
  const link = page.locator('a[href="/analysis/archived"]').first();
  await expect(link).toContainText("17");
  expect(loads).toHaveLength(0);
  await link.click();
  await expect.poll(() => loads.length).toBe(1);
});

test("A legacy conversation response cannot break the archive count or transcript", async ({ page }) => {
  const errors: Error[] = [];
  page.on("pageerror", err => errors.push(err));
  await page.route("**/api/analysis/conversations/archived-count", route =>
    route.fulfill({ json: { id: "archived-count", runs: [], title: "Wrong payload" } }));
  const count = page.waitForResponse(r => r.url().endsWith("/conversations/archived-count"));
  await page.goto("/analysis/runs/e2e-a2ui-lookup-cards");
  await count;
  await expect(page.locator("main textarea").first()).toBeVisible();
  await expect(page.getByText("页面渲染异常")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("A pending retry or edited resend can create only one run, including after an error", async ({ page }) => {
  const run = {
    id: "blocked-retry", status: "failed", question: "Try this analysis",
    error: "Timed out", datasets: [], steps: [], created_at: new Date().toISOString(),
  };
  await page.route("**/api/analysis/runs/blocked-retry", route => route.fulfill({ json: run }));
  const submitted: string[] = [];
  let resume!: () => void;
  const gate = new Promise<void>(resolve => { resume = resolve; });
  await page.route("**/api/analysis/runs/blocked-retry/retry", async route => {
    expect(route.request().method()).toBe("POST");
    submitted.push("same-session retry");
    await gate;
    await route.fulfill({ status: 409, json: { detail: "Please retry later" } });
  });
  await page.route("**/api/analysis/runs", async route => {
    if (route.request().method() !== "POST") return route.fulfill({ json: [] });
    submitted.push(route.request().postDataJSON().question);
    await gate;
    await route.fulfill({ status: 409, json: { detail: "Please retry later" } });
  });

  await page.goto("/analysis/runs/blocked-retry");
  const retry = page.getByRole("button", { name: "重试", exact: true });
  await expect(retry).toBeVisible();
  try {
    await retry.evaluate(button => {
      (button as HTMLButtonElement).click();
      (button as HTMLButtonElement).click();
    });
    await expect(retry).toBeDisabled();
    await expect.poll(() => submitted).toEqual(["same-session retry"]);
  } finally {
    resume();
  }
  await expect(page.getByText("Please retry later")).toBeVisible();
  await page.getByRole("button", { name: "编辑重发" }).click();
  const editor = page.getByRole("textbox", { name: "修改问题" });
  await editor.fill("Revised question");
  await editor.evaluate(field => {
    const form = (field as HTMLTextAreaElement).form!;
    form.requestSubmit();
    form.requestSubmit();
  });
  await expect.poll(() => submitted).toEqual(["same-session retry", "Revised question"]);
  await expect(page.getByText("Please retry later")).toBeVisible();
  expect(submitted).toEqual(["same-session retry", "Revised question"]);
});

test("Settings commands use the same role boundaries as the settings tabs", async ({ page }) => {
  const me = await (await page.request.get("/api/me")).json();
  const palette = page.getByRole("dialog", { name: "命令面板" });
  const settings = async () => {
    await page.keyboard.press("Control+k");
    await palette.getByRole("combobox").fill("/settings/");
    await expect(palette.getByRole("option", { name: /MCP 接入/ })).toBeVisible();
  };
  await settings();
  await expect(palette.getByRole("option", { name: /审计与验真/ })).toBeVisible();
  await page.keyboard.press("Escape");

  await page.route("**/api/me", route => route.fulfill({ json: { ...me, roles: ["analyst"] } }));
  await page.goto("/settings/calendar");
  await expect(page.getByRole("heading", { name: "业务日历", exact: true }).first()).toBeVisible();
  const trigger = page.locator("#av-main a[href]:visible").first();
  await trigger.focus();
  await settings();
  await expect(palette.getByRole("option", { name: /审计与验真|模型配置|用户|通知订阅|系统状态|认证与品牌/ })).toHaveCount(0);
  await trigger.evaluate(node => node.remove());
  await page.keyboard.press("Escape");
  await expect(palette).toHaveCount(0);
  await expect(page.locator("#av-main")).toBeFocused();
});
