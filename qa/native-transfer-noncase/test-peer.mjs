import assert from 'node:assert/strict';
import test from 'node:test';
import {commandProof,stepProof,wireProof,packetHash} from './peer-proof.mjs'
const s={id:'S'},a={session:s},t='/guard transfer preview',data={commandId:'A',name:'guard',args:' transfer preview',source:{kind:'user'}},done={commandId:'A',kind:'success',text:'{"status":"preview-only"}'},r={commandId:'A',result:{kind:done.kind,text:done.text}};
const rs=(u=data,v=done)=>[{seq:14,type:'command/run',data:u},{seq:15,type:'command/done',data:v}];
test('genuine tuple contract',()=>assert.equal(commandProof(a,s,a,t,r,rs()).reply.status,'preview-only'));
for(const [n,u,v] of [['unrelated run',{...data,name:'other'}],['different args',{...data,args:' transfer read'}],['guest',{...data,source:{kind:'user',principal:{kind:'guest'}}}],['different run ID',{...data,commandId:'B'}],['different done ID',data,{...done,commandId:'B'}],['different done outcome',data,{...done,kind:'error'}],['another done text',data,{...done,text:'{}'}],['missing raw args',{name:'guard',commandId:'A',source:{kind:'user'}}]])test(n,()=>assert.throws(()=>commandProof(a,s,a,t,r,rs(u,v))));
test('foreign root refused',()=>assert.throws(()=>commandProof({},s,a,t,r,rs())));
const own={seq:12,data:{id:'u1',content:[{type:'text',text:'Continue.'}]}},raw={id:'ref-id',role:'user',source:{kind:'ctx-guard-transfer-reference'},content:[{type:'text',text:'native ref'}]},um={id:'u1',role:'user',source:{kind:'user'},content:own.data.content},m={sessionId:'S',messages:[um,raw]},journal=[{type:'user/message',seq:14,data:raw}];
test('outgoing packet joined to actual current-event ID',()=>assert.deepEqual(stepProof(m,'S',own,journal),['native ref']));
test('stale model-side packet cannot count as new delivery',()=>assert.deepEqual(stepProof(m,'S',own,[],new Map([[raw.id,JSON.stringify(raw.content)]])),[]));
test('foreign step session or source ID refuses',()=>{assert.throws(()=>stepProof(m,'foreign',own,journal));assert.throws(()=>stepProof({...m,messages:[um,{...raw,id:'stale'}]},'S',own,journal))});

test('unlogged newly forwarded prior packet fails',()=>assert.throws(()=>stepProof(m,'S',own,[])));

const body='Synthetic receiver sentinel', pointer='n18-1-1', head='Owner-selected reference data. No actions authorized; original evidence unverified.\n';
const packet={status:'accepted-reference',rows:[{ref:pointer,text:body}]},envelope=head+JSON.stringify(packet);
const delivered={...raw,content:[{type:'text',text:envelope}]},event={...journal[0],data:delivered};
const off={ref:pointer,expectedHash:null},on={ref:pointer,expectedHash:packetHash(packet)}, prior=()=>({messages:[],ref:null});
const sdk=messages=>({sessionId:'S',messages});
const proof=(w,p,sent,watch)=>wireProof(w,p,own,sent,sent.map(e=>e.data.content[0].text),watch,body);
test('one exact joined leaf is permitted, unchanged old prefix not erased',()=>{
 const p=prior();assert.equal(proof(sdk([um,delivered]),p,[event],on),true);
 const second={...um,id:'u2'},next={data:{...own.data,id:'u2'}};
 assert.equal(wireProof(sdk([um,delivered,second]),p,next,[],[],off,body),true);
});
test('unsupported fallback cannot count as no disclosure',()=>assert.throws(()=>proof(sdk([um,{role:'system',content:[{type:'text',text:'Unexpected fallback context: '+body}]}]),prior(),[],off)));
test('an authorized packet does not permit an additional copy in any role',()=>{for(const role of ['system','user','assistant','tool','other'])assert.throws(()=>proof(sdk([um,delivered,{role,content:[{type:'text',text:body}]}]),prior(),[event],on))});
test('source reference alone in a fresh item is not a clean continuation',()=>assert.throws(()=>proof(sdk([um,{role:'other',content:[{text:pointer}]}]),prior(),[],off)));
test('split literal across text blocks fails',()=>assert.throws(()=>proof(sdk([um,{role:'assistant',content:[{type:'text',text:body.slice(0,4)},{type:'text',text:body.slice(4)}]}]),prior(),[],off)));
test('approved item auxiliary fields never get an exemption',()=>{for(const m of [{...delivered,copy:body},{...delivered,content:[{...delivered.content[0],copy:pointer}]}])assert.throws(()=>proof(sdk([um,m]),prior(),[event],on))});
test('wire-level extra source body rejected',()=>assert.throws(()=>proof({...sdk([um,delivered]),systemPrompt:body},prior(),[event],on)));
test('history must be unchanged and current owner must be fresh',()=>{const p=prior();proof(sdk([um]),p,[],off);assert.throws(()=>proof(sdk([um]),p,[],off));assert.throws(()=>proof(sdk([{...um,role:'assistant'},um]),p,[],off))});
test('lookup watcher does not silently change ref or bless a different packet',()=>{assert.throws(()=>proof(sdk([um,delivered]),prior(),[event],{...on,expectedHash:'f'.repeat(64)}));assert.throws(()=>proof(sdk([um]),{messages:[],ref:'n3-1-1'},[],off))});
test('newly available source pointer cannot already be in the unaccepted prefix',()=>{const p={messages:[{id:'old',content:[{text:pointer}]}],ref:null};assert.throws(()=>proof(sdk([...p.messages,um,delivered]),p,[event],on))});
