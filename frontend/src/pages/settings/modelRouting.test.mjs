import assert from "node:assert/strict";
import { effortResolver, parseTargetValue, routingRequest, targetKey } from "./modelRouting.ts";

const options = [{value:"p|one",efforts:[{value:"low"},{value:"medium"}]},
  {value:"p|two",efforts:[{value:"high"}]}, {value:"q|plain",efforts:[]}];
const resolve = effortResolver(options);
const backup = {provider_id:"p",model_id:"two",reasoning_effort:"low"};
const plain = {provider_id:"q",model_id:"plain",reasoning_effort:null};
const settings = {assignments:{ask:{default_effort:"medium"}}};
const draft = {choice:{ask:"p|one",explain:""},effort:{ask:"unavailable"},policy:{send_sql:false},
  backups:{ask:[backup,plain]},routing:{enabled:true,simple_target:plain,complex_target:backup}};
const result = routingRequest(settings,resolve,draft);
assert.equal(result.assignments.ask.reasoning_effort,"medium");
assert.equal(result.assignments.explain,null);
assert.deepEqual(result.assignments.ask.backups,[{...backup,reasoning_effort:"high"},plain]);
assert.deepEqual(result.routing.complex_target,result.assignments.ask.backups[0]);
assert.deepEqual(result.policy,draft.policy);
assert.equal(backup.reasoning_effort,"low");
assert.equal(parseTargetValue("p|"),null);
assert.equal(targetKey(parseTargetValue("p|a|b")),"p|a|b");
console.log("modelRouting: ok");
