import assert from "node:assert/strict";
import { availableRoleViews, projectWorkbench } from "./workbenchData.ts";

for (const roles of [["admin"],["steward"],["steward","reviewer"]]) {
  assert.deepEqual(availableRoleViews(new Set(roles)), ["governance","reviewer","analyst"]);
}
assert.deepEqual(availableRoleViews(new Set(["reviewer"])), ["reviewer","analyst"]);
assert.deepEqual(availableRoleViews(new Set()), ["analyst"]);
const data = {cadence:[{runs:2,changed:true},{runs:3}],datasources:[],stages:[],my_metrics:[]};
for (const statuses of [["published","pending_review","affected","rejected","archived","new_state"],["unknown"],[]]) {
  const snapshot = {...data,my_metrics:statuses.map(status => ({name:"same",status}))};
  const d = projectWorkbench(snapshot, 2);
  assert.equal(d.metricCount,statuses.length);
  assert.deepEqual(d.visibleMetrics.map(m => m.status),statuses.slice(0,2));
  assert.equal(d.metricNameCounts.get("same") ?? 0,Math.min(2,statuses.length));
  assert.equal(d.todayRuns,5);
  assert.equal(d.changedHours,1);
}
console.log("workbenchData: ok");
