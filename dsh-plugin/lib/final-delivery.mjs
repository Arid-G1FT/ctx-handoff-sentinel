// Read-only final delivery assessment. Both host commands call this same comparator.
import { createHash } from 'node:crypto'
import { constants } from 'node:fs'
import { lstat, open, realpath } from 'node:fs/promises'
import { join, relative, resolve, sep, isAbsolute } from 'node:path'
import { pathToFileURL } from 'node:url'
import { localAbsolute, privateDirectory, readRecord } from './card-host.js'
import { reconcile } from './task-card.js'

const channels = ['commit', 'merge', 'test', 'acceptance', 'release']
const stage = {commit:'commit-created',merge:'merge-complete',test:'tests-executed',acceptance:'independent-acceptance',release:'deployment-verified'}
const scopeKeys = ['project', 'task', 'branch']
const targetKeys = ['version', 'snapshot', 'config', 'range']
const text = v => typeof v === 'string' && v.trim() !== ''
const obj = v => v !== null && typeof v === 'object' && !Array.isArray(v)
const complete = (x, keys) => obj(x) && keys.every(k => text(x[k]))
const same = (a, b, keys) => complete(a, keys) && complete(b, keys) && keys.every(k => a[k] === b[k])
const digest = v => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v)
const segment = v => typeof v === 'string' && /^[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,126}$/.test(v) &&
  !v.endsWith('.') && !/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(v)
const filePart = v => typeof v === 'string' && v.length > 0 && v.length <= 127 &&
  !/[\x00-\x1f\x7f<>:"/\\|?*]/u.test(v) && !/^[. ]|[. ]$/u.test(v) &&
  !/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/iu.test(v)
const inside = (root, path) => { const p = relative(root, path); return p === '' || (!p.startsWith('..' + sep) && p !== '..' && !isAbsolute(p)) }
const unavailable = () => ({
  status: 'unverified', evidence: Object.fromEntries(channels.map(k => [k, 'unverified'])),
  items: [], steps: [], next: '核对绑定的私有会话、当前目标、任务卡和实际观察。',
})

// Bounded non-link originals. Do not scan the workspace, execute commands from a card,
// disclose file contents, or follow a path supplied by observed/model text.
async function original(root, name, max, budget) {
  const parts = typeof name === 'string' ? name.split('/') : []
  if (!parts.length || parts.length > 20 || !parts.every(filePart)) throw Error('invalid original')
  const path = join(root, ...parts)
  if (relative(path, await realpath(path)) !== '') throw Error('linked original')
  const before = await lstat(path)
  const valid = s => s.isFile() && s.nlink === 1 && s.size <= max
  if (!valid(before) || before.size > budget.left) throw Error('unavailable')
  budget.left -= before.size
  const file = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0))
  try {
    const after = await file.stat()
    if (!valid(after) || before.dev !== after.dev || before.ino !== after.ino || before.size !== after.size)
      throw Error('changed during open')
    const bytes = Buffer.alloc(after.size + 1)
    let n = 0
    while (n < bytes.length) {
      const {bytesRead} = await file.read(bytes, n, bytes.length - n, n)
      if (!bytesRead) break
      n += bytesRead
    }
    const end = await file.stat(), atPath = await lstat(path)
    if (!valid(atPath) || atPath.dev !== end.dev || atPath.ino !== end.ino || atPath.size !== end.size ||
        atPath.mtimeMs !== end.mtimeMs) throw Error('changed during read')
    if (n !== after.size || after.mtimeMs !== end.mtimeMs || after.ctimeMs !== end.ctimeMs ||
        relative(path, await realpath(path)) !== '') throw Error('changed during read')
    const data = bytes.subarray(0, n)
    return {data, hash: createHash('sha256').update(data).digest('hex')}
  } finally { await file.close() }
}

function ruleImage(row) {
  const out = {}
  for (const k of ['id','kind','value','source','revision','confirmed','expiresAt','replaces','blocks','shared'])
    if (Object.hasOwn(row, k)) out[k] = row[k]
  return out
}
function equal(a,b) {
  if (Array.isArray(a)) return Array.isArray(b) && a.length === b.length && a.every((v,i)=>equal(v,b[i]))
  if (obj(a)) return obj(b) && Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every(k=>Object.hasOwn(b,k) && equal(a[k],b[k]))
  return a === b
}

export async function finalDelivery(cards, session) {
  const fallback = unavailable()
  const id = session?.id, cwd = session?.header?.cwd
  if (!segment(id) || !localAbsolute(cards) || !localAbsolute(cwd)) return fallback
  try {
    const root = resolve(cwd), store = resolve(cards), dir = join(store,id)
    if (inside(root,store) || inside(store,root) || relative(root,await realpath(root)) !== '' ||
        !await privateDirectory(store) || !await privateDirectory(dir)) return fallback
    const load = name => readRecord(join(dir,name+'.json'), 262144).catch(()=>null)
    const [current,card,observed] = await Promise.all(['current','card','observed'].map(load))
    if (!localAbsolute(current?.workspace) || relative(root,current.workspace) !== '' || current.session !== id ||
        !complete(current.scope,scopeKeys) || !complete(current.target,['version']) ||
        current.delivery?.schema !== 1 || !text(current.delivery.author) || !obj(current.delivery.issuers) ||
        !Array.isArray(card?.items) || card.items.length > 128 || !Array.isArray(card.steps) ||
        card.steps.length > 128) return fallback
    const now = Date.now()
    const context = reconcile(current,card,observed,{},now,channels)
    if (context.status !== 'checked') return fallback
    const basis = [...card.items,...(current.globalBans ?? []).map(b=>({...b,kind:'ban'}))]
    const rows = new Map(context.items.map(r=>[r.id,r]))
    const match = r => r && (r.status === 'restored' || r.resolved === true)
    const budget = {left: 48 * 1024 * 1024}
    const originals = new Map()
    const problems = new Map()
    const proofs = new Map()
    const put = (item, state, next) => {
      if (state !== 'PASS') problems.set(item.id,{state,next})
      return state
    }
    for (const item of card.items.filter(i=>['material','result'].includes(i.kind))) {
      let state = 'unverified'
      if (match(rows.get(item.id)) && digest(item.artifact?.sha256)) try {
        const got = await original(root,item.artifact.path,8*1024*1024,budget)
        state = got.hash === item.artifact.sha256 ? 'PASS' : 'conflict'
        if (state === 'PASS') originals.set(item.id,{
          kind:item.kind,source:item.source,value:item.value,path:item.artifact.path,sha256:got.hash,
          ...(item.revision !== undefined ? {revision:item.revision} : {}),
        })
      } catch { /* don't print paths or OS errors */ }
      put(item,state,'重新读取当前产物，核对已固定的内容摘要。')
    }
    const receiptRows = card.items.filter(i=>i.kind==='evidence')
    for (const item of receiptRows) {
      const p = item.proof, channel = item.channel
      let state = 'unverified', receiptState
      let next = '补齐对应结论的独立原始回执及产物绑定。'
      const chk = async () => {
        if (!complete(current.target,targetKeys)) { next='补齐目标版本、快照、配置或范围。'; return }
        if (!obj(p) || !digest(p.sha256) || !segment(p.file) || !/^proof-.+\.json$/i.test(p.file) ||
            !Array.isArray(p.artifacts) || !p.artifacts.length || new Set(p.artifacts).size !== p.artifacts.length ||
            !p.artifacts.every(k=>originals.has(k)) || !text(item.value) ||
            receiptRows.filter(i=>i.value === item.value).length !== 1) return
        // A receipt is produced by one named step. Other steps may require it
        // as input but do not define what that original verified.
        const producer=card.steps.find(s=>s.id===p.step && s.requires.includes(item.id))
        if (!producer) { next='请标明哪一个步骤实际产出并核对这项回执。'; return }
        const bytes = await original(dir,p.file,262144,budget)
        if (bytes.hash !== p.sha256) { state='conflict'; next='回执原件已变更，请重新核对其来源。'; return }
        const r = JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes.data))
        if (!obj(r) || r.channel !== channel || r.stage !== stage[channel] || r.step !== producer.id || r.id !== item.value || r.source !== item.source ||
            !text(r.issuer) || !Object.hasOwn(current.delivery.issuers,channel) ||
            current.delivery.issuers[channel] !== r.issuer ||
            (channel === 'acceptance' && r.issuer === current.delivery.author) ||
            !['PASS','FAIL'].includes(r.status) || !complete(r.scope,scopeKeys) ||
            !complete(r.target,targetKeys) || !Array.isArray(r.basis) || !obj(r.artifacts)) return
        if (basis.some(b => ['material','result'].includes(b.kind) && producer.requires.includes(b.id) && !p.artifacts.includes(b.id))) {
          next='回执未包含本步骤所依赖的全部产物。'; return
        }
        const applies = b => b.kind === 'goal' || (
          ['decision','constraint','ban','permission'].includes(b.kind) &&
          (producer.requires.includes(b.id) || (b.kind==='ban' && (b.blocks.includes(producer.id)||b.blocks.includes('*')))))
        const relevant = basis.filter(applies)
        if (!relevant.every(b=>match(rows.get(b.id)))) { next='回到原始目标和本步骤的有效约束核对。'; return }
        const artefacts = Object.fromEntries(p.artifacts.map(k=>[k,originals.get(k)]))
        if (!Object.keys(r.artifacts).length || !Object.values(r.artifacts).every(a=>complete(a,['kind','source','value','path','sha256']) && digest(a.sha256))) {
          next='回执只标记内容或材料编号，没有固定被核对的原件身份。'; return
        }
        if (!same(r.scope,current.scope,scopeKeys) || !same(r.target,current.target,targetKeys) ||
            !equal(r.basis,relevant.map(ruleImage))) {
          state = r.status === 'PASS' ? 'historical' : 'unverified'
          next='取得与当前目标、约束、版本和产物内容相符的新回执。'; return
        }
        if (!equal(r.artifacts,artefacts)) {
          state='conflict'; receiptState=r.status==='PASS'?'historical':'unverified'
          next='产物身份或内容与原始回执不同，请取得绑定当前来源、相对路径及版本的新回执。'; return
        }
        state = r.status
        next = '修复未通过的检查，再取得同版回执。'
      }
      try { await chk() } catch { /* missing, unreadable, or malformed original */ }
      proofs.set(item.id,{state,next,producerStep:text(p?.step)?p.step:null,receiptState:receiptState ?? state})
    }
    // The ordinary reconciler independently checks that the current observation
    // contains this evidence claim and source. A valid original alone is not enough.
    const verifiedReceipts = Object.create(null)
    for (const i of receiptRows) {
      const state = proofs.get(i.id).state
      if (state === 'PASS' || state === 'FAIL') verifiedReceipts[i.value] = {
        scope:current.scope,target:current.target,channel:i.channel,status:state,
      }
    }
    const checked = reconcile(current,card,observed,verifiedReceipts,now,channels)
    const items = checked.items.map(r=>{
      const item = basis.find(i=>i.id===r.id), proof = proofs.get(r.id)
      if (proof) {
        const state = proof.state === 'PASS' && r.state !== 'PASS' ? 'unverified' : proof.state
        put(item,state,proof.state==='PASS'?'在当前会话实际恢复的事实中核对这项回执引用。':proof.next)
      } else if (!match(r) && !problems.has(r.id)) put(item,'unverified','对照来源核实当前有效的任务事实。')
      return {id:r.id,kind:item.kind,source:r.source,context:r.status,steps:r.steps,
        ...(r.effective?{revision:r.effective}:{}), ...(r.channel?{channel:r.channel,producerStep:proof.producerStep,receiptState:proof.receiptState}:{}),
        state:problems.get(r.id)?.state ?? 'PASS', ...(problems.has(r.id)?{next:problems.get(r.id).next}:{})}
    })
    const steps = checked.steps.map(s=>{
      const refs = items.filter(r=>r.steps.includes(s.id) && r.state!=='PASS').map(r=>r.id)
      const issues = [...new Set([...s.issues,...refs])]
      return {...s,state:s.state==='blocked'?'blocked':issues.length?'pending':s.state,issues}
    })
    // Receipt truth and the current claim are different: a valid original does
    // not discharge a separate unmet checklist item. Propagate only along the
    // affected step/claim edges, once per pending step.
    const byId = new Map(steps.map(s=>[s.id,s]))
    const pending = steps.filter(s=>s.state!=='ready')
    const need = s => `先核对步骤 ${s.id} 的前提：${s.issues.join('、') || s.id}。`
    for (let ix=0;ix<pending.length;ix++) {
      const step=pending[ix]
      for (const claim of items) {
        if (!claim.channel || claim.state!=='PASS' || claim.producerStep!==step.id) continue
        claim.state='unverified'
        claim.next=need(step)
        for (const id of claim.steps) {
          const linked=byId.get(id)
          if (linked.state==='ready') { linked.state='pending'; pending.push(linked) }
          if (id!==step.id && !linked.issues.includes(claim.id)) linked.issues.push(claim.id)
        }
      }
    }
    const aggregate = key => Object.fromEntries(channels.map(c=>[c,['FAIL','conflict','unverified','historical','PASS']
      .find(s=>items.some(i=>i.channel===c && i[key]===s)) ?? 'unverified']))
    const evidence=aggregate('state'), receiptEvidence=aggregate('receiptState')
    const attention = pending.find(s=>s.issues.some(id=>!rows.has(id))) ?? pending.find(s=>s.issues.length)
    const detail = attention && items.find(i=>attention.issues.includes(i.id) && i.next && !i.next.startsWith('先核对步骤'))
    return {status:'checked',scope:checked.scope,target:checked.target,items,steps,evidence,receiptEvidence,
      next:(attention ? need(attention)+(detail?.next ?? '') : null) ?? items.find(i=>i.next)?.next ?? (evidence.acceptance!=='PASS'?'如需验收，补独立验收回执。':evidence.release!=='PASS'?'单独核对部署实况，验收不代表已部署。':'已列核对项完成，是否结案另行决定。')}
  } catch { return fallback }
}

export function describe(report) {
  const e=report.evidence
  const prior=channels.filter(k=>report.receiptEvidence?.[k]==='PASS' && e[k]!=='PASS')
  const caveat=prior.length ? ` 另有通过回执，但当前前提未齐：${prior.join('、')}。` : ''
  const blocked=report.steps.filter(s=>s.state!=='ready').map(s=>s.id).slice(0,8)
  return `提交 ${e.commit}；合并 ${e.merge}；测试 ${e.test}；独立验收 ${e.acceptance}；部署 ${e.release}。${caveat}\n待核步骤：${blocked.join('、')||'无已列项'}。下一步：${report.next} 不自动结案或授权。`
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const [root,cards,id,format] = process.argv.slice(2)
  const report = await finalDelivery(cards,{id,header:{cwd:root}})
  console.log(format==='json'?JSON.stringify(report):describe(report))
}
