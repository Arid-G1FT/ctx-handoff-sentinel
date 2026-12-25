import {createHash} from 'node:crypto'
import {isDeepStrictEqual} from 'node:util'
// Compare real inlet/outlet evidence for this command; programmatic user source, NOT a human claim.
export function commandProof(root,session,a,text,r,es){
 const runs=es.filter(e=>e.type==='command/run'),dones=es.filter(e=>e.type==='command/done');if(a!==root||a.session!==session||runs.length!==1||dones.length!==1)throw Error('native-dsh-root-command');
 const [run]=runs,[done]=dones;const u=run.data,v=done.data;
 if(!r||typeof r.commandId!=='string'||r.commandId.length===0||run.seq>=done.seq||r.commandId!==u.commandId||u.commandId!==v.commandId||u.name!=='guard'||u.args!==text.slice('/guard'.length)||!u.source||u.source.kind!=='user'||u.source.principal!==undefined||Object.keys(u.source).length!==1||!['success','error'].includes(v.kind)||v.kind!==r.result.kind||typeof v.text!=='string'||v.text!==r.result.text)throw Error('native-dsh-command-evidence');
 const reply=JSON.parse(v.text);if((reply.status==='blocked')!== (v.kind==='error'))throw Error('native-dsh-result-kind');
 return {reply,run:run.seq,done:done.seq,commandId:r.commandId};
}
export function stepProof(o,sid,owner,es,prior=new Map()){
 if(o.sessionId!==sid)throw Error('wrong model request session')
 const has=(x,t)=>x?.length===1&&x[0].type==='text'&&x[0].text===t;
 const q=o.messages.filter(m=>m.role==='user'&&m.id===owner.data.id&&m.source?.kind==='user'&&has(m.content,owner.data.content[0].text));if(q.length!==1)throw Error('wrong owner model input')
 const sent=es.filter(e=>e.type==='user/message'&&e.data.source?.kind==='ctx-guard-transfer-reference');
 const fresh=sent.map(e=>{const t=e.data.content?.[0]?.text;if(!has(e.data.content,t)||typeof t!=='string'||!e.data.id)throw Error('malformed native handoff');
 const hits=o.messages.filter(m=>m.id===e.data.id&&m.role==='user'&&m.source?.kind==='ctx-guard-transfer-reference'&&has(m.content,t));if(hits.length!==1)throw Error('missing exact joined native model input');return t});
 const wire=o.messages.filter(m=>m.source?.kind==='ctx-guard-transfer-reference');const ids=wire.map(m=>m.id);if(ids.some(x=>typeof x!=='string'||!x)||new Set(ids).size!==ids.length)throw Error('unbound/duplicate wire ref');
 for(const m of wire){if(prior.has(m.id)&&prior.get(m.id)!==JSON.stringify(m.content))throw Error('changed historical message');}
 const born=ids.filter(id=>!prior.has(id)),logged=sent.map(e=>e.data.id);if(born.length!==logged.length||born.some(id=>!logged.includes(id)))throw Error('fresh wire ref lacks current event');
 for(const m of wire)prior.set(m.id,JSON.stringify(m.content));
 return fresh;
}

const HEAD='Owner-selected reference data. No actions authorized; original evidence unverified.\n';
// Negative assertions scan every role/content and other serialized option; positives must
// already join the real event, owner and SDK message ID in stepProof, never inferred from text.
const canon=x=>Array.isArray(x)?x.map(canon):x&&typeof x==='object'?Object.fromEntries(Object.keys(x).sort().map(k=>[k,canon(x[k])])):x;
export const packetHash=o=>createHash('sha256').update(JSON.stringify(canon(o))).digest('hex');
export function wireProof(raw,prior,owner,sent,fresh,watch,body){
 if(!watch||!Object.hasOwn(watch,'expectedHash')||!Object.hasOwn(watch,'ref')||!body)throw Error('missing receiver scope');
 const w=JSON.parse(JSON.stringify(raw)), {messages,...other}=w;
 if(!Array.isArray(messages)||!Array.isArray(prior.messages)||messages.length<prior.messages.length||!isDeepStrictEqual(messages.slice(0,prior.messages.length),prior.messages))throw Error('unproven DSH history prefix');
 if(watch.ref!==null&&(typeof watch.ref!=='string'||!watch.ref))throw Error('missing source reference');
 if(prior.ref!==null&&prior.ref!==watch.ref)throw Error('changed synthetic reference watcher');
 const needles=[body,HEAD.trimEnd(),...(watch.ref?[watch.ref]:[])];
 const str=t=>{if(needles.some(n=>t.includes(n)))throw Error('unexpected selected content outside joined current envelope')};
 function scan(x){if(typeof x==='string'){str(x);return}
  if(Array.isArray(x)){let chunks=[];for(const v of x){if(typeof v==='string')chunks.push(v);else if(typeof v?.text==='string')chunks.push(v.text);else{str(chunks.join(''));chunks=[]}scan(v)}str(chunks.join(''));return}
  if(x&&typeof x==='object')for(const [k,v] of Object.entries(x)){str(k);scan(v)}
 }
 if(watch.ref&&prior.ref===null){scan(prior.messages);scan(prior.preindex||[])} // reference first known after initial owner input
 const suffix=messages.slice(prior.messages.length),copy=[...suffix];
 const owned=suffix.filter(m=>m.role==='user'&&m.id===owner.data.id&&m.source?.kind==='user'&&isDeepStrictEqual(m.content,owner.data.content));if(owned.length!==1)throw Error('current owner not in verified suffix');
 if(watch.expectedHash===null){if(fresh.length!==0||sent.length!==0)throw Error('fresh reference after blocked step')}
 else{
  if(!watch.ref||fresh.length!==1||sent.length!==1||typeof fresh[0]!=='string'||!fresh[0].startsWith(HEAD))throw Error('missing exact approved envelope');
  if(packetHash(JSON.parse(fresh[0].slice(HEAD.length)))!==watch.expectedHash)throw Error('wrong approved envelope');
  const e=sent[0];const spots=suffix.flatMap((m,i)=>m.role==='user'&&m.id===e.data.id&&m.source?.kind==='ctx-guard-transfer-reference'&&Array.isArray(m.content)&&m.content.length===1&&m.content[0]?.type==='text'&&m.content[0].text===fresh[0]?[i]:[]);
  if(spots.length!==1)throw Error('approved envelope outside new message');
  const i=spots[0], m=suffix[i];copy[i]={...m,content:[{...m.content[0],text:''}]};
 }
 scan(copy);scan(other);
 if(!watch.ref)(prior.preindex??=[]).push(other);else delete prior.preindex;
 prior.messages=messages;prior.ref=watch.ref;return true;
}
