import assert from "node:assert/strict";
import { lineageDirections } from "./lineageDirection.ts";

const nodes = [..."ABCDEFGH"].map(id => ({id, qualified:id}));
const edges = [..."ABCDE"].map((id,i) => ({ id, source_asset_id:id, target_asset_id:nodes[i+1].id }));
const classify = () => lineageDirections({nodes,edges}, "F");
const graph = classify();
for (const id of "ABCDE") assert.equal(graph.get(id), "upstream");
assert.equal(graph.get("G"), "unrelated");
assert.equal(graph.get("F"), "root");
edges.push({source_asset_id:"F",target_asset_id:"G"}, {source_asset_id:"G",target_asset_id:"C"});
assert.equal(classify().get("G"), "cycle");
assert.equal(classify().get("B"), "upstream");
edges.push({source_asset_id:"F",target_asset_id:"H"});
assert.equal(classify().get("H"), "downstream");
console.log("lineageDirection: ok");
