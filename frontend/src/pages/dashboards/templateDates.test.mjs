import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(new URL("./templateDates.ts", import.meta.url), "utf8")
  .replace('import { t } from "../../i18n";', "const t = key => key;");
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { templateDateError } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

const today = "2026-12-12";
const ago = days => new Date(Date.parse(today) - days * 86400000).toISOString().slice(0, 10);
const check = (start, end, mode = "rolling") => templateDateError(start, end, mode, today);
assert.equal(check(ago(3660), ago(3660)), "");
assert.equal(check(ago(3661), ago(3661)), "滚动窗口的结束日期距今天不能超过 3660 天");
assert.equal(check(ago(3661), ago(3661), "fixed"), "");
assert.equal(check(ago(3659), today), "");
assert.equal(check(ago(3660), today), "时间窗口最多为 3660 天");
assert.equal(check(today, ago(-1)), "滚动窗口的结束日期不能晚于今天");
assert.equal(check(today, ago(-1), "fixed"), "");
assert.equal(check(today, ago(1)), "开始日期不能晚于结束日期");
assert.equal(check("", today), "");
