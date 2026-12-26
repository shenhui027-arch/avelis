import assert from "node:assert/strict";
import { filterMetrics, targets, visibleSelection } from "./metricSelection.ts";
const entries = Array.from({length:101},(_,i)=>({id:String(i),name:"Metric "+i,aliases:["alias"+i],code:"m"+i,
  domain_id:i ? "b" : "a",versions:i ? [] :
    [{id:"draft",version_no:2,status:"draft"},{id:"live",version_no:1,status:"published"}]}));
const all = new Set(entries.map(m=>m.id));
const visible = filterMetrics(entries," Alias0 ","a","unit_missing");
const {current,hidden} = visibleSelection(visible,all);
assert.equal(hidden,100);
assert.equal(all.size,101);
assert.equal(targets(current,"archive")[0].targetId,"live");
assert.equal(targets(current,"submit")[0].targetId,"draft");
assert.equal(targets(entries,"assign_domain").filter(t=>t.targetId).length,101);
assert.equal(targets(entries,"archive").filter(t=>t.targetId).length,1);
assert.equal(filterMetrics(entries,"","a","published").length,0);
console.log("metricSelection: ok");
