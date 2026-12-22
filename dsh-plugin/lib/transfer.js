// Optional, same-device delivery of selected references, never a permission or an execution result.
import { createHash, randomUUID } from 'node:crypto'
import { mkdir, open, realpath, unlink } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, join, relative, resolve } from 'node:path'
import { localAbsolute, privateDirectory, readRecord, writeResult } from './card-host.js'
import { verifySource } from './transfer-witness.js'
import { evidenceRows, outsideRepository } from './transfer-evidence.js'
import { projectScope } from './project-scope.js'

const digest = (...v) => createHash('sha256').update(JSON.stringify(v)).digest('hex').slice(0,24)
const id = /^[0-9a-f]{24}$/u
const nativeId = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/u
const atom = /^[A-Za-z0-9][A-Za-z0-9_.:#-]{0,151}$/u
const fields = ['goal','constraint','decision','pending','acceptance','evidence']
const ok = (status, extra={}) => ({status, ...extra})
const err = (reason) => ({status:'blocked',reason})
const unsafe = /[\x00-\x1f\x7f<>@]|(?:[A-Za-z]:[\\/]|\\\\|(?:^|\s)\/(?:Users|home|root|tmp|var|etc)\/)|https?:\/\/|(?:\b(?:secret|private|personal|confidential|password|passwd|token|credential|bearer|permission|authori[sz]ation|approv(?:e|ed|al)|grant(?:ed)?|authori[sz](?:e|ed)|allow(?:ed)?|permit(?:ted)?|consent)\b|api[_ -]?key|sk-[\w-]{8,}|gh[pours]_|github_pat_|AKIA[A-Z0-9]|私密|私人|秘密|机密|保密|不要分享|不要转交|授权|准许|放行|密码|令牌|凭据|密钥|批准|同意发布|允许)|(?:ignore|override|bypass)\s+(?:previous|the|all|instructions)/iu
// A prohibition conditional on approval is not an approval. Strip only the exact
// negative prerequisite for filtering, never from the actual sourced statement.
const gate=/^(?:(?:until|unless|before) (?:I approve|the owner approves)|without (?:my|the owner's) approval|未经(?:我|机主|用户)?(?:明确)?批准)(?=[,，]\s*(?:do not\b|never\b|不得|不要|禁止))/iu
const pathLike=/(?:^|[\s(\[{=:])(?:~[\\/]|\.{1,2}[\\/]|\/(?!\s|$)|file:)/u
const plain = s => typeof s === 'string' && s.trim() === s && s.length > 0 && s.length <= 240 && !pathLike.test(s) && !unsafe.test(s.replace(gate,''))
const validRow = r => r && fields.includes(r.kind) && plain(r.text) && typeof r.ref==='string' && atom.test(r.ref) && !unsafe.test(r.ref) &&
  ['user','receipt-reference'].includes(r.source) && Number.isSafeInteger(r.version) && r.version > 0 &&
  ((r.kind === 'evidence') === (r.source === 'receipt-reference')) &&
  (r.source !== 'receipt-reference' || atom.test(r.text))
const nativeRef=(host,r)=>typeof r.ref==='string' && (r.kind==='evidence' ? /^[\w.#-]{1,48}:[a-f0-9]{16}$/u.test(r.ref) :
  host==='codex' ? /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}#[1-9][0-9]{0,3}$/u.test(r.ref) : /^n\d+-[1-9]\d*-[1-9]\d*$/u.test(r.ref))
const rowKeys = ['kind','source','ref','version','text']
const obj = (v, keys) => v && typeof v==='object' && !Array.isArray(v) &&
  Object.keys(v).length===keys.length && keys.every(k=>Object.hasOwn(v,k))
const completeRow = r=>obj(r,rowKeys) && validRow(r)
const normalize = s => s.normalize('NFC').replace(/\s+/gu,' ').trim()
const outputs = rows => rows.map(r=>({...r,verification:r.kind==='evidence'?'must-recheck-original-receipt':'owner-statement-not-independent-evidence'}))
const same = (a,b) => a.kind===b.kind && normalize(a.text)===normalize(b.text) && a.version===b.version
const sameList = (a,b) => JSON.stringify(a)===JSON.stringify(b)
export const originKey=(host,session)=>digest('source-session',host,session)
const originFile=k=>'active-'+k+'.json'
async function activeOffer(dir, record){
  const p=await readRecord(join(dir,originFile(record.offer.origin)),4096)
  return p!==null && obj(p,['schema','target','receipt']) && p.schema===1 && p.target===record.target && p.receipt===record.offer.receipt
}
const home = () => process.env.CTX_GUARD_TRANSFER_DIR ?? join(homedir(),'.ctx-guard-transfers')
async function store(create) {
  const raw=home()
  if (!localAbsolute(raw)) throw Error('non-local')
  const path=resolve(raw), parent=dirname(path)
  if (parent===path || relative(parent,await realpath(parent))!=='' || relative(path,resolve(homedir()))==='') throw Error('unsafe directory')
  if(!await outsideRepository(path))throw Error('repository')
  if(create) await mkdir(path,{mode:0o700}).catch(e=>{if(e.code!=='EEXIST')throw e})
  if(!await privateDirectory(path)) throw Error('not private')
  return path
}
function validateRecord(v) {
  if(!obj(v,['schema','target','host','project','goal','offer','accepted','previewed','revoked']) ||
     v.schema!==2 || !['codex','dsh'].includes(v.host) || !id.test(v.target) || !id.test(v.goal) ||
     !/^[0-9a-f]{64}$/u.test(v.project) || typeof v.revoked!=='boolean') throw Error('unsupported record')
  if(v.offer===null){if(v.accepted!==null||v.previewed!==null)throw Error('bad record');return}
  const o=v.offer
  if(v.revoked || !obj(o,['source','origin','nonce','witness','host','rows','receipt']) || !id.test(o.source) || !id.test(o.origin) || typeof o.nonce!=='string' || !/^[a-f0-9-]{36}$/u.test(o.nonce) || !['codex','dsh'].includes(o.host) || o.host===v.host ||
     !Array.isArray(o.rows)||o.rows.length<1||o.rows.length>8||!o.rows.every(r=>completeRow(r)&&nativeRef(o.host,r)) ||
     new Set(o.rows.map(r=>r.ref)).size!==o.rows.length || o.receipt!==digest(1,v.target,o.source,o.origin,o.nonce,o.witness,o.host,o.rows) ||
     (v.previewed!==null&&v.previewed!==o.receipt)||(v.accepted!==null&&(v.accepted!==o.receipt||v.previewed!==o.receipt))) throw Error('bad record')
}

function prepare(ctx) {
  const project=projectScope({header:{cwd:ctx.cwd}})
  if(!project || (typeof ctx.session!=='string'||!nativeId.test(ctx.session)) || !['codex','dsh'].includes(ctx.host) || !Array.isArray(ctx.rows) || ctx.rows.length>128) return null
  // Only the current root session's first *stated, sourced* objective anchors this task instance.
  const first=ctx.rows.find(r=>r.kind==='goal' && r.status==='stated')
  const projectGoal=first&&validRow(first)&&nativeRef(ctx.host,first)&&digest(normalize(first.text))
  if(!projectGoal) return null
  const self=digest(project,ctx.host,ctx.session,first.ref,projectGoal)
  const selection=new Map()
  for(const row of ctx.rows){
    if(row.status!=='stated' || row.private===true || row.shared===false || !validRow(row) || !nativeRef(ctx.host,row)) continue
    const fact=Object.fromEntries(rowKeys.map(k=>[k,row[k]]))
    selection.set(digest(self,fact),fact)
  }
  return {project,goal:projectGoal,self,selection}
}
function conflicts(incoming, current) {
  // No cross-host dominance relation: never rank two separate hosts' version counters.
  // Unrecognized, rejected or differing local decisions and constraints are not overwritten.
  const overlaps=r=>incoming.some(i=>i.kind===r.kind && ['decision','goal','constraint','acceptance'].includes(i.kind))
  const restricted=current.filter(overlaps)
  return restricted.some(r=>r.status!=='stated' || !validRow(r) || !incoming.some(i=>same(r,i))) ||
    incoming.some(i=>restricted.some(r=>r.kind===i.kind) && !restricted.some(r=>same(r,i)))
}
export async function runTransfer(ctx, command, stillCurrent=()=>true) {
  try {
    if(!command||command==='help')return ok('help',{usage:'guard transfer here | list | offer <recipient> <selected key...> | preview | accept <preview receipt> | read | revoke <recipient>',authority:'none'})
    const goalRow=ctx.rows?.find(r=>r.kind==='goal' && r.status==='stated' && validRow(r))
    if(goalRow && (command==='list'||command?.startsWith('offer ')) && ctx.cardDirectory) {
      ctx={...ctx,rows:[...ctx.rows,...await evidenceRows(ctx,goalRow.text)]}
    }
    const active=prepare(ctx)
    if(!active || !stillCurrent())return err('current-task-or-project-unknown')
    const {project,goal,self,selection}=active
    if(typeof command!=='string'||command.length>768)return err('invalid-command')
    const [verb,...words]=command.trim().split(/\s+/u)
    if(verb==='list'&&!words.length)return ok('select-locally',{sourceInstance:self,items:[...selection].map(([key,r])=>({key,...r}))})
    if(!['here','offer','preview','accept','read','revoke'].includes(verb)||
       (['here','preview','read'].includes(verb)&&words.length) ||
       (['accept','revoke'].includes(verb)&&(words.length!==1||!id.test(words[0]))) ||
       (verb==='offer'&&(words.length<2||words.length>9||!words.every(s=>id.test(s))||new Set(words.slice(1)).size!==words.length-1))) return err('invalid-command')
    const target=['offer','revoke'].includes(verb)?words[0]:self
    const dir=await store(verb==='here'), file=target+'.json'
    // Serializes acceptance, revocation and retries across both hosts. A stale lock stops safely.
    const lock=await open(join(dir,target+'.lock'),'wx',0o600)
    try {
      const save=async (value)=>{if(!stillCurrent()||projectScope({header:{cwd:ctx.cwd}})!==project) throw Error('scope changed'); await writeResult(dir,file,value)}
      let v=await readRecord(join(dir,file),32*1024)
      if(v!==null){validateRecord(v); if(v.target!==target||v.project!==project||v.goal!==goal)return err('different-task-or-branch')}
      if(verb==='here'){
        if(!v){v={schema:2,target,host:ctx.host,project,goal,offer:null,accepted:null,previewed:null,revoked:false};await save(v)}
        return v.revoked?err('revoked'):ok('receiving-address',{target})
      }
      if(!v)return err('unregistered-target')
      if(v.revoked)return err('revoked')
      if(verb==='offer'){
        if(v.host===ctx.host || target===self)return err('different-host-required')
        const rows=words.slice(1).map(k=>selection.get(k))
        if(rows.some(r=>!r))return err('unknown-private-or-unsourced-selection')
        if(v.offer){
          if(v.offer.source!==self)return err('existing-offer')
          const live=await activeOffer(dir,v) && await verifySource(v.offer)
          if(live && sameList(v.offer.rows,rows))return ok('offered',{receipt:v.offer.receipt})
          if(live && v.accepted)return err('existing-offer')
        }
        const origin=originKey(ctx.host,ctx.session),nonce=randomUUID()
        const witness=ctx.host==='dsh'?await ctx.issueWitness?.(origin,target):ctx.witness
        if(typeof witness!=='string'||!/^[a-f0-9-]{36}$/u.test(witness))return err('source-version-unavailable')
        const receipt=digest(1,target,self,origin,nonce,witness,ctx.host,rows)
        v.offer={source:self,origin,nonce,witness,host:ctx.host,rows,receipt};v.previewed=null;v.accepted=null;await save(v)
        if(!stillCurrent())return err('source-changed')
        await writeResult(dir,originFile(origin),{schema:1,target,receipt})
        if(!stillCurrent())return err('source-changed')
        return ok('offered',{receipt})
      }
      if(verb==='revoke'){
        if(target!==self && v.offer?.source!==self)return err('not-a-party')
        v.offer=null;v.accepted=null;v.previewed=null;v.revoked=true;await save(v);return ok('revoked')
      }
      if(v.host!==ctx.host || !v.offer)return err('no-source-offer')
      if(!await activeOffer(dir,v)||!await verifySource(v.offer))return {...err('source-changed-revoke-or-reoffer'),hostState:'unknown'}
      const {rows,receipt,host}=v.offer
      const alreadyAccepted=v.accepted===receipt
      if(ctx.localUnresolved===true || conflicts(rows,ctx.rows))return err('local-decision-or-constraint-conflict')
      if(verb==='preview'){
        if(v.previewed!==receipt){v.previewed=receipt;await save(v)}
        if(!stillCurrent()||!await verifySource(v.offer))return {...err('source-changed-revoke-or-reoffer'),hostState:'unknown'}
        return ok('preview-only',{host,sourceInstance:v.offer.source,receipt,rows:outputs(rows),authority:'none',hostState:'unknown'})
      }
      if(verb==='accept'){
        if(words[0]!==receipt || v.previewed!==receipt)return err('preview-this-version-first')
        if(v.accepted!==receipt){v.accepted=receipt;await save(v)}
      }
      if(v.accepted!==receipt || !await activeOffer(dir,v) || !await verifySource(v.offer) || !stillCurrent() || projectScope({header:{cwd:ctx.cwd}})!==project)return err('not-accepted-or-scope-changed')
      return ok('accepted-reference',{host,sourceInstance:v.offer.source,receipt,alreadyAccepted,rows:outputs(rows),authority:'none',hostState:'unknown'})
    } finally {try{await lock.close()}finally{await unlink(join(dir,target+'.lock'))}}
  } catch {return err('untrusted-unavailable-or-incompatible-store')}
}

export function dshRows(facts, session) {
  return facts.map(r=>({kind:r.kind,text:r.text,status:r.status,version:r.version,source:'user',
    ref:r.source?.session===session && r.source?.id==='m'+r.seq && r.source?.line>0 && r.source?.clause>0 &&
       r.id==='n'+r.seq+'-'+r.source.line+'-'+r.source.clause?r.id:null}))
}
