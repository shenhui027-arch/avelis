import assert from "node:assert/strict";
import {
  evaluateSafeExpr,
  MAX_EXPR_LENGTH,
  validateSafeExpr,
} from "./safeExpr.ts";

const vars = { price: 100, qty: 20, rate: 0.15, cost: 60 };
const allowed = new Set(Object.keys(vars));

// 1. Basic arithmetic, precedence, unary operators, parentheses
assert.equal(evaluateSafeExpr("price * qty", vars), 2000);
assert.equal(evaluateSafeExpr("(price - cost) * qty", vars), 800);
assert.ok(Math.abs((evaluateSafeExpr("-cost + price * (1 + rate)", vars) ?? 0) - 55) < 1e-9);
assert.equal(evaluateSafeExpr("price - price", vars), 0);

// 2. Whitelisted functions
assert.equal(evaluateSafeExpr("min(price, cost, 80)", vars), 60);
assert.equal(evaluateSafeExpr("max(price, cost, 120)", vars), 120);
assert.equal(evaluateSafeExpr("clamp(price * 2, 50, 150)", vars), 150);
assert.equal(evaluateSafeExpr("abs(cost - price)", vars), 40);
assert.equal(evaluateSafeExpr("round(price * rate, 1)", vars), 15);
assert.equal(evaluateSafeExpr("floor(19.9)", vars), 19);
assert.equal(evaluateSafeExpr("ceil(19.1)", vars), 20);
assert.equal(evaluateSafeExpr("pow(2, 3)", vars), 8);

// 3. Validation checks
assert.equal(validateSafeExpr("(price - cost) * qty", allowed), true);
assert.equal(validateSafeExpr("unknown_var + 1", allowed), false);

// 4. Division by zero, NaN, Infinity, overflow -> null
assert.equal(evaluateSafeExpr("price / 0", vars), null);
assert.equal(evaluateSafeExpr("price / (qty - 20)", vars), null);
assert.equal(evaluateSafeExpr("pow(10, 400)", vars), null);
assert.equal(evaluateSafeExpr("pow(-2, 0.5)", vars), null);
assert.equal(evaluateSafeExpr("round(1.23, 12)", vars), null);

// 5. Security: zero eval / Function / prototype / arbitrary code
for (const bad of [
  "__proto__",
  "constructor",
  "prototype",
  "eval(1)",
  "Function('return 1')()",
  "price; qty",
  "price[0]",
  "min()",
  "clamp(1, 2)",
  "abs(1, 2)",
  "1.",
  ".",
  "1.2.3",
  "",
  "   ",
]) {
  assert.equal(validateSafeExpr(bad, allowed), false, `should reject validation: ${bad}`);
  assert.equal(evaluateSafeExpr(bad, vars), null, `should reject eval: ${bad}`);
}

// 6. Length & depth bombs rejected
const tooLong = "1+".repeat(Math.ceil(MAX_EXPR_LENGTH / 2)) + "1";
assert.equal(validateSafeExpr(tooLong, allowed), false);
assert.equal(evaluateSafeExpr(tooLong, vars), null);

const tooDeep = "(".repeat(40) + "1" + ")".repeat(40);
assert.equal(validateSafeExpr(tooDeep, allowed), false);
assert.equal(evaluateSafeExpr(tooDeep, vars), null);

console.log("safeExpr: ok");
