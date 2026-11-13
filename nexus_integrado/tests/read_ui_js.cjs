const vm=require('node:vm'),assert=require('node:assert/strict'),fs=require('node:fs');
const script=fs.readFileSync(process.argv[2],'utf8');
async function run(responses){
 const button={},out={},calls=[];let destination=null;
 const ctx={document:{getElementById:id=>({'read-consent':button,'read-status':out}[id]||null)},URL,
 fetch:async(url,opt)=>{calls.push({url,opt});const r=responses.shift();if(r instanceof Error)throw r;return r;},
 window:{location:{assign:url=>destination=url}}};vm.runInNewContext(script,ctx);
 await button.onclick();await button.onclick();return {calls,out,button,destination};
}
const response=(status,body)=>({ok:status>=200&&status<300,status,json:async()=>body});
(async()=>{
 for(const code of [401,403,503]){const r=await run([response(code,{error:'SECRET_TOKEN'})]);assert.match(r.out.textContent,new RegExp('SESSION_HTTP_'+code));assert.equal(r.calls.length,1);assert(!r.out.textContent.includes('SECRET'));}
 for(const code of [403,409,503]){const r=await run([response(200,{csrf_token:'synthetic'}),response(code,{error:'SECRET_TOKEN'})]);assert.match(r.out.textContent,new RegExp('START_HTTP_'+code));assert.equal(r.calls.length,2);}
 let r=await run([new Error('SECRET')]);assert.match(r.out.textContent,/SESSION_NETWORK/);assert.equal(r.calls.length,1);
 r=await run([response(200,{})]);assert.match(r.out.textContent,/SESSION_INVALID_RESPONSE/);assert.equal(r.calls.length,1);
 r=await run([response(200,{csrf_token:'synthetic'}),response(200,{redirect:'https://evil.invalid/secret'})]);assert.match(r.out.textContent,/START_INVALID_RESPONSE/);assert.equal(r.destination,null);
 r=await run([response(200,{csrf_token:'synthetic'}),response(200,{redirect:'https://accounts.google.com/o/oauth2/v2/auth?state=synthetic'})]);assert(r.destination.startsWith('https://accounts.google.com/'));assert.equal(r.calls.length,2);
 console.log('10 offline JS scenarios passed; no network, no retries');
})().catch(e=>{console.error(e);process.exit(1)});
