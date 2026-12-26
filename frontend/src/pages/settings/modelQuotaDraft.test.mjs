import assert from "node:assert/strict";
import { quotaRequest, pricingRequest } from "./modelQuotaDraft.ts";

const q = {scope_type:"global",scope_id:"*",enabled:true,daily_token_limit:"0",monthly_token_limit:" ",
  daily_cost_limit:"0.05",monthly_cost_limit:"",rpm_limit:"3"};
assert.deepEqual(quotaRequest(q), {...q,daily_token_limit:0,monthly_token_limit:null,daily_cost_limit:0.05,
  monthly_cost_limit:null,rpm_limit:3});
for (const rpm of ["-1","1.8","NaN","Infinity","9007199254740992"]) {
  assert.equal(quotaRequest({...q,rpm_limit:rpm}),null);
}
assert.equal(quotaRequest({...q,scope_type:"domain",scope_id:"*"}),null);
const price = {provider_code:"",model_id:" test-model ",input_per_1m:"0",output_per_1m:"0.05",cache_hit_per_1m:"",currency:"USD"};
assert.deepEqual(pricingRequest(price), {provider_code:"*",model_id:"test-model",input_per_1m:0,output_per_1m:0.05,
  cache_hit_per_1m:null,currency:"USD"});
for (const invalid of ["-3","","NaN","1e10000"]) assert.equal(pricingRequest({...price,input_per_1m:invalid}),null);
console.log("modelQuotaDraft: ok");
