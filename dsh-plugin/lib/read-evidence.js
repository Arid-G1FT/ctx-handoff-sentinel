// DSH native read receipts, scoped to the live owner task. No file body is re-read,
// stored or injected: only the tool's committed model-facing window can count.
import { isAbsolute, relative, resolve, sep } from 'node:path'

const LIMIT = 256
const positive = n => Number.isSafeInteger(n) && n > 0
const short = s => typeof s === 'string' && s.length > 0 && s.length <= 4096
const eligible = (cwd, path) => {
  if (!short(cwd) || !short(path) || /[\x00-\x1f]/u.test(path) || !isAbsolute(cwd) || !isAbsolute(path)) return false
  const rel = relative(cwd, path)
  return rel !== '' && rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel)
}

// A custom backend can ignore abort. A missing/timed-out stat must never hang
// the owner command or justify a read claim.
async function fileVersion(fs,target,signal) {
  let timer
  try {
    const timeout = new Promise(resolve => { timer = setTimeout(()=>resolve(null),1500); timer.unref?.() })
    const info = await Promise.race([fs.stat(target,signal), timeout])
    return info?.type === 'file' && short(info.version) ? info.version : null
  } catch { return null }
  finally { clearTimeout(timer) }
}

function span(record, data) {
  const msg = data.message, m = data.meta, blocks = msg?.content
  if (msg?.role !== 'tool' || msg.isError || data.error != null || !Array.isArray(blocks) ||
      blocks.length !== 1 || blocks[0]?.type !== 'text' || typeof blocks[0].text !== 'string' ||
      blocks[0].text.length > 131072 || m?.path !== record.path || m.offset !== record.offset ||
      !positive(m.totalLines) || !Array.isArray(m.lines) || !m.lines.length || m.lines.length > 4096 ||
      m.lines.length > record.limit) return null
  const end = m.offset + m.lines.length - 1
  if (!positive(end) || end > m.totalLines || !m.lines.every((v,i) => v?.number === m.offset + i &&
      typeof v.text === 'string' && !/[\r\n]/u.test(v.text) && !/\.\.\. \(line truncated to \d+ chars\)$/u.test(v.text))) return null
  const text = m.lines.map(v => v.number + ': ' + v.text).join('\n')
  const prefix = '<path>' + m.path + '</path>\n<type>file</type>\n<content>\n' + text + '\n\n'
  const suffix = '\n</content>'
  const eof = '(End of file - total ' + m.totalLines + ' lines)'
  const next = '. Use offset=' + (end+1) + ' to continue.)'
  const footers = end === m.totalLines ? [eof] : [
    '(Showing lines ' + m.offset + '-' + end + ' of ' + m.totalLines + next,
    '(Output capped. Showing lines ' + m.offset + '-' + end + next,
  ]
  return footers.some(f => blocks[0].text === prefix + f + suffix)
    ? {first: m.offset, last:end, total:m.totalLines} : null
}

function addRange(row, first, last) {
  const ranges = [...row.ranges,[first,last]].sort((a,b)=>a[0]-b[0])
  row.ranges = []
  for (const r of ranges) {
    const prior=row.ranges.at(-1)
    if (prior && r[0] <= prior[1]+1) prior[1]=Math.max(prior[1],r[1])
    else row.ranges.push(r)
  }
}

export function summarizeReads(events) {
  const rows = new Map()
  for (const e of events) {
    if (e.checked) {
      for (const [path,row] of rows) {
        if (!row.version || e.checked.get(path) !== row.version) { row.status='unknown'; row.ranges=[] }
      }
      continue
    }
    if (e.all) { for (const row of rows.values()) { row.status = 'unknown'; row.ranges = [] }; continue }
    const row = rows.get(e.path) ?? {status:'unknown', ranges:[], crossVersion:false}
    rows.set(e.path,row)
    if (!e.version || !e.span) {
      // An independent, still-identical native revision can retain a previous valid
      // receipt, but malformed output can never add a line to that receipt.
      if (!e.version || row.version !== e.version) { row.status='unknown'; row.ranges=[] }
      continue
    }
    const {first,last,total}=e.span
    if (row.version !== e.version || row.total !== total) {
      row.crossVersion ||= Boolean(row.version && row.version !== e.version)
      row.ranges=[]; row.status='unknown'
    }
    row.version=e.version; row.total=total
    if (first===1 && last===total) { row.status='full'; row.ranges=[[1,total]]; continue }
    if (row.status === 'full') continue
    addRange(row,first,last)
    row.status=row.ranges.length===1 && row.ranges[0][0]===1 && row.ranges[0][1]===total ? 'cumulative':'partial'
  }
  const counts={full:0,cumulative:0,partial:0,unknown:0,crossVersion:0}
  for(const row of rows.values()) {counts[row.status]++; if(row.crossVersion) counts.crossVersion++}
  return counts
}

export function createReadLedger() {
  const tasks = new WeakMap()
  const inspect = data => {
    if (data.name === 'glob' || data.name === 'grep') return true
    if (!['bash','pwsh','shell','exec_command'].includes(data.name)) return false
    try {
      const a = JSON.parse(data.arguments)
      return ['git ls-files','git ls-files --'].includes(a?.command ?? a?.cmd)
    } catch { return false }
  }
  const ledger = scope => {
    if (!tasks.has(scope)) tasks.set(scope,{calls:new Map(),inspections:new Set(),targets:new Map(),events:[],overflow:0})
    return tasks.get(scope)
  }
  const push=(l,e)=>{ l.events.push(e); if(l.events.length>LIMIT) {l.events.shift();l.overflow++} }
  return {
    event(scope, cwd, e) {
      if (!scope || !e || !['tool/call','tool/result'].includes(e.type)) return
      const l=ledger(scope), d=e.data
      if (e.type==='tool/call') {
        if (!short(d?.callId)) return
        if (inspect(d)) {
          if (l.inspections.size < 32 && !l.inspections.has(d.callId)) {
            l.inspections.add(d.callId)
            return
          }
        }
        if (d.name !== 'read') {
          // We cannot infer which paths an opaque shell/edit/other tool changed.
          // Conservatively retire the previous tally before a new read can certify it.
          if (l.events.length || l.calls.size) { push(l,{all:true}); l.calls.clear(); l.targets.clear(); l.inspections.clear() }
          return
        }
        if(l.calls.has(d.callId)) { l.calls.set(d.callId,null); return }
        let a
        try {a=JSON.parse(d.arguments)} catch {return}
        if (!short(a?.file_path) || !short(cwd)) return
        const path=resolve(cwd,a.file_path), offset=a.offset??1, limit=a.limit??Number.MAX_SAFE_INTEGER
        if (!eligible(cwd,path) || !positive(offset) || !positive(limit)) return
        if(l.calls.size>=64) l.calls.delete(l.calls.keys().next().value)
        l.calls.set(d.callId,{path,offset,limit})
        return
      }
      const id=d?.message?.toolCallId
      if (l.inspections.delete(id)) {
        // A tool name or a git command string is not proof of read-only effects.
        // Only a matching, independently rechecked native target version can
        // carry older coverage across that inspection. No content is fetched.
        const verified = [...l.targets].slice(-32).map(async ([path,{fs,target}]) => {
          return [path,await fileVersion(fs,target,AbortSignal.timeout(1500))]
        })
        push(l,{check:Promise.all(verified).then(a=>new Map(a))})
        return
      }
      const r=l.calls.get(id)
      l.calls.delete(id)
      if(!r) return
      const part=span(r,d)
      push(l,{path:r.path,span:part,proof:r.proof})
    },
    observed(scope, fs, target, observation, actor) {
      if (!scope || actor?.name!=='read' || actor.parent !== undefined ||
          actor.rootCallId !== actor.callId || observation?.kind!=='present') return
      const r=tasks.get(scope)?.calls.get(actor.callId)
      if(!r) return
      if(r.proof) {r.proof=Promise.resolve(null);return}
      try {
        const v=observation.version
        if(!short(v) || fs.processPath(target)!==r.path) return
        // The native read captured the token before reading; restat the identical
        // opaque target at observation time (after its read), never open the file.
        const records=tasks.get(scope)
        if (!records.targets.has(r.path) && records.targets.size>=32) records.targets.delete(records.targets.keys().next().value)
        records.targets.set(r.path,{fs,target})
        r.proof=fileVersion(fs,target,actor.signal).then(actual=>actual===v?v:null)
      } catch { r.proof=Promise.resolve(null) }
    },
    async snapshot(scope) {
      const l=scope && tasks.get(scope)
      if(!l) return null
      const events=[...l.events], overflow=l.overflow
      // Until the inspection settles we cannot attest to the prior versions.
      if (l.inspections.size) events.push({all:true})
      const resolved=await Promise.all(events.map(async e=>e.all?e:e.check?{checked:await e.check}:{path:e.path,span:e.span,version:e.proof?await e.proof:null}))
      return {counts:summarizeReads(resolved),overflow}
    },
  }
}
