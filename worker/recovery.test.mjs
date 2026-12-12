import test from 'node:test';
import assert from 'node:assert/strict';
import { checkRecovery, CRON, signature } from './recovery.mjs';

const slot=Date.parse('2026-12-13T04:17:00Z');
const ctrl={cron:CRON,scheduledTime:slot};
const env={LAB_ACTIONS_TOKEN:'isolated-test-credential-never-real',LAB_RECOVERY_HMAC:'dec0de'.repeat(10)+'dec0'};
const json=(value,status=200)=>new Response(status===204?null:JSON.stringify(value),{status});
const day='2026-12-13', hash='a'.repeat(64);
const event=(run=[])=>({workflow_runs:run});
function sequence(...steps){
 let attempted=0;
 return async(url,opts)=>{assert.ok(steps[attempted],'unexpected extra network call');return steps[attempted++](url,opts);};
}
test('when today has no verified completion the Worker dispatches only the isolated workflow',async()=>{
 const response=await checkRecovery(env,ctrl,sequence(
  u=>{assert.match(u,/neighknow-cloud-news-lab-20261212\/contents\/checks/);return json(null,404);},
  u=>{assert.match(u,/manifest\.json/);return json({day:'2026-12-12'});},
  (u,o)=>{assert.match(u,/\/daily.yml\/runs/);assert.ok(o.headers.Authorization);return json(event());},
  async(u,o)=>{
    assert.match(u,/neighknow-cloud-news-lab-20261212\/actions\/workflows\/daily.yml\/dispatches$/);
    assert.equal(o.method,'POST');
    const {inputs,ref}=JSON.parse(o.body);
    assert.equal(ref,'main');assert.equal(inputs.mode,'cloudflare-cron');
    assert.equal(inputs.planned_date,day);
    assert.equal(inputs.ticket,await signature(env.LAB_RECOVERY_HMAC,day,Math.floor(slot/1000)));
    return json(null,204);
  }
 ),slot+5000);
 assert.equal(response,'dispatched');
});
test('matching dated receipt and live manifest suppress the fallback',async()=>{
 const proof={receipt:{day,hash,verifiedRunId:'123',event:'schedule'}};
 assert.equal(await checkRecovery(env,ctrl,sequence(
  ()=>json({content:btoa(JSON.stringify(proof))}),()=>json({day,sha256:hash,mode:'daily'})
 ),slot+1000),'already-verified');
});
test('an ongoing daily job or two prior backup attempts stop dispatch',async()=>{
 for(const run of [
   {event:'schedule',status:'queued'}, {event:'workflow_dispatch',status:'completed',display_title:'Cloud lab · cloudflare-cron / '+day}
 ]){
  assert.match(await checkRecovery(env,ctrl,sequence(
   ()=>json(null,404),()=>json(null,404),()=>json(event(run.status==='queued' ? [run] : [run,run]))
  ),slot+1000),/daily-in-progress|recovery-attempt-limit/);
 }
});
test('unknown account access, a stale trigger or charge-sensitive missing credentials fail closed',async()=>{
 await assert.rejects(checkRecovery(env,ctrl,sequence(()=>json(null,404),()=>json(null,404),()=>json(null,403)),slot+1000),/403/);
 assert.equal(await checkRecovery({},ctrl,sequence(),slot+1000),'missing-isolated-credentials');
 assert.equal(await checkRecovery(env,ctrl,sequence(),slot+86_400_000),'outside-window');
});

test('a mismatching live manifest permits bounded recovery of the verified ledger',async()=>{
 const proof={receipt:{day,hash,verifiedRunId:'123',event:'schedule'}};
 const previous={event:'workflow_dispatch',status:'completed',conclusion:'failure',display_title:'Cloud lab · cloudflare-cron / '+day};
 assert.equal(await checkRecovery(env,ctrl,sequence(
  ()=>json({content:btoa(JSON.stringify(proof))}),()=>json({day,sha256:'b'.repeat(64),mode:'daily'}),
  ()=>json(event([previous])),()=>json(null,204)
 ),slot+1000),'dispatched');
});
