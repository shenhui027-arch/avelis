"""Browser interactions for the production bundle. Wait for observable application state."""

from __future__ import annotations

import re


def login(page, server, role="admin", path="/"):
    from playwright.sync_api import expect

    user = server.seeded_users[role]
    if page.url.startswith(server.base_url + "/"):
        page.context.clear_cookies()
        page.evaluate("sessionStorage.clear()")
    with page.expect_response(f"{server.base_url}/api/auth/config") as config:
        page.goto(f"{server.base_url}/login")
    assert config.value.status == 200
    page.locator('input[autocomplete="username"]').fill(user["username"])
    page.locator('input[autocomplete="current-password"]').fill(user["password"])
    with page.expect_response(f"{server.base_url}/api/auth/token") as auth:
        page.locator('input[autocomplete="current-password"]').press("Enter")
    assert auth.value.status == 200
    page.locator("#av-main").wait_for()
    if server.mode != "external":
        expect(page.locator(".av-sb__who b")).to_have_text(f"E2E {role.title()}")
    if path != "/":
        page.goto(server.base_url + path)
        page.locator("#av-main").wait_for()
    return page


def palette(page):
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="命令面板")
    palette.get_by_role("combobox").wait_for()
    return palette


def close(page, overlay, *, restore=None):
    from playwright.sync_api import expect

    page.keyboard.press("Escape")
    expect(overlay).to_have_count(0)
    if restore is not None:
        expect(restore).to_be_focused()


def nested_select(page, drawer, select):
    from playwright.sync_api import expect

    select.click()
    options = page.get_by_role("listbox")
    expect(options).to_be_visible()
    expect(select).to_have_attribute("aria-expanded", "true")
    close(page, options, restore=select)
    expect(select).to_have_attribute("aria-expanded", "false")
    expect(drawer).to_be_visible()
    close(page, drawer)


def reset_opener(page, server):
    analyst = server.seeded_users["analyst"]["username"]
    row = page.get_by_role("row").filter(has_text=analyst)
    trigger = row.get_by_role("button", name="重置密码")
    trigger.click()
    dialog = page.get_by_role("alertdialog", name=re.compile("重置.*的密码"))
    dialog.wait_for()
    return trigger, dialog


def metric_context(page, source, *, legacy=False):
    from playwright.sync_api import expect

    params = f"metric_id={source.metric}&version_id={source.version}"
    if legacy:
        login(page, source.server, "analyst", f"/ask?{params}")
    else:
        login(page, source.server, "analyst", f"/catalog/metrics/{source.metric}")
        page.locator(".av-metric-detail").get_by_role("link", name="去分析").click()
    expect(page).to_have_url(f"{source.server.base_url}/analysis?{params}")
    pill = page.locator(".av-compose__metric")
    expect(pill).to_contain_text(source.name)
    expect(pill).to_contain_text(source.code)
    expect(pill).to_contain_text("V1")
    return pill


def submit_run(page, server, button, *, endpoint="/api/analysis/runs"):
    from playwright.sync_api import expect

    with page.expect_response(
        lambda r: r.url.split("?")[0] == server.base_url + endpoint and r.request.method == "POST"
    ) as response:
        button.click()
    assert response.value.status == 201
    run = response.value.json()
    assert run["status"] == "queued"
    expect(page).to_have_url(f"{server.base_url}/analysis/runs/{run['id']}")
    return run


def send_metric_question(page, source, question):
    page.locator("#aq").fill(question)
    run = submit_run(page, source.server, page.get_by_role("button", name="发送", exact=True))
    assert all(text in run["question"] for text in (source.name, source.code, "V1", question))
    return run


def download(page, actions, label, filename):
    from pathlib import Path

    actions.get_by_role("button", name="导出").click()
    with page.expect_download() as pending:
        page.get_by_role("menuitem", name=label, exact=True).click()
    download = pending.value
    assert download.suggested_filename == filename
    assert download.failure() is None
    return Path(download.path()).read_text(encoding="utf-8-sig")


def open_lookup(page, source, run):
    from playwright.sync_api import expect

    assert run["report"]["kind"] == "lookup" and run["answer"]["status"] == "answered"
    login(page, source.server, "analyst", f"/analysis/runs/{run['id']}")
    actions = page.locator(".av-lookup__actions")
    expect(actions).to_be_visible()
    expect(actions.get_by_role("button", name="深入分析")).to_be_enabled()
    return actions
