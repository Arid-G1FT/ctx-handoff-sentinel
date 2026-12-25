// Synthetic UI/controller. Source/consent classification comes from stock commands;
// no mock command invocation payload or forged hook. No transport text goes to the peer.
import fs from 'node:fs'
import {commandProof,stepProof,wireProof} from './peer-proof.mjs'
import {randomUUID,createHash} from 'node:crypto'
import {setTimeout as delay} from 'node:timers/promises'
export const name='ctx51-native-peer', inject=['agents','commands','sessions','llm']
export function apply(ctx){
 const box=process.env.CTX51_BOX; if(!box || !process.cwd().endsWith('/synthetic-ctx51'))throw Error('fixture-only')
 const ack='Local fixture acknowledgement.';const prior=new Map(), prefix={messages:[],ref:null},role=process.env.CTX51_DSH_ROLE;if(!['source','receiver'].includes(role))throw Error('missing canary role');let calls=0,requests=[];
 ctx.on('llm/stream',async function*(o){calls++;requests.push(JSON.parse(JSON.stringify(o)));
 yield{type:'block-start',blockType:'text',index:0};yield{type:'text-delta',index:0,text:ack};yield{type:'block-end',index:0,block:{type:'text',text:ack}};yield{type:'finish',reason:{kind:'stop'}}},{prepend:true})
 async function run(){await ctx.get('loader')?.await();const a=(await ctx.agents.create({sessionId:'ctx51-'+randomUUID(),meta:{cwd:process.cwd()},agentOptions:{...ctx.get('agentDefaultModel').currentSelection()}})).agent,s=a.session;
 if(!s.header||s.header.origin==='subagent'||(s.header.delegationDepth??0)!==0||s.header.cwd!==process.cwd())throw Error('not current fixture root');
 const send=(key,r)=>{let n=box+'/'+key+'.out';fs.writeFileSync(n+'.tmp',JSON.stringify(r),{mode:0o600});fs.renameSync(n+'.tmp',n)};
 send(0,{ready:true,session:s.id});for(let i=1;i<=36;i++){const f=box+'/'+i+'.in';for(let j=0;!fs.existsSync(f);j++){if(j>2000)throw Error('input timeout');await delay(50)}
 const {kind,text,wireCheck}=JSON.parse(fs.readFileSync(f));const start=s.seq,num=calls;requests=[];
 if(kind==='end'){send(i,{end:true});return}
 if(kind==='say'){
 const id=randomUUID();a.followup({id,role:'user',source:{kind:'user'},content:[{type:'text',text}]});await a.whenIdle();
 const es=Array.from({length:s.seq-start},(_,n)=>s.eventAt(start+n));
 const own=es.find(e=>e.type==='user/message'&&e.data.id===id&&e.data.source?.kind==='user'&&e.data.content?.[0]?.text===text);
 const ans=es.find(e=>e.type==='assistant/message'&&e.data.message?.source?.kind==='model'); if(!own||!ans||calls-num!==1)throw Error('native-DSH-input-unconfirmed');
 const modelPackets=stepProof(requests[0],s.id,own,es,prior),receiver=role==='receiver';if(!!wireCheck!==receiver)throw Error('missing receiver expectation');
 const sent=es.filter(e=>e.type==='user/message'&&e.data.source?.kind==='ctx-guard-transfer-reference');
 const wireChecked=receiver?wireProof(requests[0],prefix,own,sent,modelPackets,wireCheck,'未经我批准，不得发布'):false;
 send(i,{seq:own.seq,session:s.id,calls:calls-num,modelPackets,wireChecked,wireHash:createHash('sha256').update(JSON.stringify(requests[0])).digest('hex'),selectedLiteralInRaw:JSON.stringify(requests[0]).includes('未经我批准，不得发布')});continue}
 if(kind!=='command'||!/^\/guard transfer (here|list|offer [a-f0-9]{24} [a-f0-9]{24}|preview|accept [a-f0-9]{24}|read|revoke [a-f0-9]{24})$/.test(text))throw Error('unexpected fixture operation');
 const r=await ctx.commands.execute(a,text,[],AbortSignal.timeout(8000));const es=Array.from({length:s.seq-start},(_,n)=>s.eventAt(start+n));
 const active=ctx.agents.get(s.id);if(active!==a)throw Error('native root agent no longer current');const proof=commandProof(active,s,a,text,r,es);if(calls!==num)throw Error('unexpected command provider request');
 send(i,{session:s.id,...proof});
 }throw Error('fixture step cap')}
 run().then(()=>ctx.get('appExit')(0),()=>ctx.get('appExit')(3))
}
