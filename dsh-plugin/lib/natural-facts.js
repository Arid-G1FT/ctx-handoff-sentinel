import { readFileSync } from 'node:fs'
const schema = JSON.parse(readFileSync(new URL('./task-reference-grammar.json',import.meta.url),'utf8'))
const nextLabel = new RegExp(schema.next,'iu'), deferred = new RegExp(schema.defer,'iu')
export function currentPrefix(text) {
  if (!nextLabel.test(text)) return text
  if (text.length > 8192) return ''
  let cursor=0
  for (const {segment} of sourceSpans(text)) {
    const start = text.indexOf(segment,cursor)
    cursor = start + segment.length
    if (nextLabel.test(segment) && deferred.test(segment)) return text.slice(0,start).trimEnd()
  }
  return text
}
const referenceName = new RegExp(Object.values(schema.slots).flat().join('|'),'iu')
export const mentionsReference = text => referenceName.test(text)
const rejectId = new RegExp(schema.reject,'iu')
const refPatterns = Object.entries(schema.slots).flatMap(([slot,[en,zh]]) =>
  ['status','set','update','replace','instead','retire','tentative'].flatMap(op => schema[op].map(spec => {
    const pending='('+schema.unresolved.slice(1,-1)+'|'+schema.pendingValue+')'
    const body=spec.replaceAll('{D}',schema.destination).replaceAll('{U}',pending).replaceAll('{SEN}',schema.subjectEn).replaceAll('{SZH}',schema.subjectZh)
      .replaceAll('{EN}',en).replaceAll('{ZH}',zh).replaceAll('{V}',schema.value)
    const tail=(op==='update' || op==='replace' || op==='instead' || op==='retire' || op==='status') && spec.includes('{SEN}') ? '(?:'+schema.qualifier+')?' : ''
    return [slot,op,new RegExp('^(?:'+body+tail+')$','iu')]
  })))
const heads=specs=>Object.entries(schema.slots).flatMap(([slot,[en,zh]]) => specs.map(spec =>
  [slot,new RegExp(spec.replaceAll('{SEN}',schema.subjectEn).replaceAll('{SZH}',schema.subjectZh)
    .replaceAll('{EN}',en).replaceAll('{ZH}',zh),'iu')]))
const revHeads=heads(schema.revisionHead), fieldHeads=heads(schema.fieldHead)
const timePrefix=new RegExp(schema.fieldTimePrefix,'iu'), timeSuffix=new RegExp(schema.fieldTimeSuffix,'iu')
const ambiguousTail=new RegExp(schema.ambiguousRevisionTail,'iu'), placeholder=new RegExp('^(?:'+schema.unresolved+'|'+schema.pendingValue+')$','iu'),
  excluded=new RegExp(schema.excluded,'iu')
const valueShape=new RegExp('^(?:'+schema.value+')$','iu')
const concreteRef = v => v.length>=2 && v.length<=24 && valueShape.test(v) && !rejectId.test(v) && !placeholder.test(v)
const replacementStatus=new RegExp(schema.replacementStatus,'iu')
function referenceEdit(text) {
  // Classification of the source event is independent from value parsing.
  const owned=text.replace(timePrefix,''), frame=fieldHeads.find(([,rx])=>rx.test(owned))?.[0]
  if (frame && (owned!==text || timeSuffix.test(text))) return {slot:frame,op:'deferred'}
  for (const [slot,op,rx] of refPatterns) {
    const m=rx.exec(text)
    if (!m) continue
    const replacement=op==='replace'||op==='instead', value=op==='replace'?m[2]:m[1]
    const before=op==='instead'?m[2]:replacement||op==='retire'?m[1]:undefined
    const qualifier=m[replacement?3:2]
    const intent=schema.eventKind[op]
    if (before!==undefined && !concreteRef(before)) return {slot,op:'unmatched'}
    if (intent==='revoke' || intent==='pending') return {slot,op:'unresolved',before,qualifier}
    if (concreteRef(value)) return {slot,op:replacement?'replace':op,value,before,qualifier}
    if (rejectId.test(value) || ambiguousTail.test(value)) return {slot,op:'untrusted'}
    if (intent==='change') return {slot,op:'unresolved',before,qualifier}
  }
  for (const [slot,head] of revHeads) {
    const revision=head.exec(text)
    if (revision) {
      const tail=text.slice(revision[0].length).trim()
      if (!tail || ambiguousTail.test(tail) || rejectId.test(tail)) return {slot,op:'unmatched'}
      return {slot,op:'unresolved'}
    }
  }
  return frame?{slot:frame,op:'unmatched'}:null
}
function targetMatches(qualifier,goals) {
  if (!qualifier || /^(?:this task|the current task)$/iu.test(qualifier)) return true
  const item=qualifier.replace(/^(?:the|this) /iu,'').toLowerCase()
  const includes=s=>(' '+s.toLowerCase().replace(/[^a-z-]+/gu,' ').trim()+' ').includes(' '+item+' ')
  let positive=false
  for (const goal of goals) {
    const cut=excluded.exec(goal)
    if (cut && includes(goal.slice(cut.index+cut[0].length))) return false
    positive ||= includes(cut?goal.slice(0,cut.index):goal)
  }
  return positive
}
// Local, deliberately conservative grammar. Facts describe what the owner said;
// they never confer an execution permission. Keep conditions and order verbatim.
const marker = /(?:^\s*(?:>|~~~|\x60{3}|["“「『])|\b(?:example|quoted?|quotation|hypothetical|said|says|told|writes|wrote|instructed|according to|for reference|replied|suppose|for instance)\b|(?:例如|比如|举例|假如|引用|转述|示例|有人说|他说|她说|文档写着|文档写道|引述|据称|原话|范例)|[“「『”」』]|")/imu
export const reportedText = text => marker.test(text)
export const uncertain = /\b(?:perhaps|maybe|might|possibly|could we|not sure|consider(?:ing)?)\b|或许|可能|也许|不确定|要不|考虑|[?？]/iu
export const foldedCondition = text => /\r?\n/u.test(text) && /(?:[,，;；][ \t]*$|^[ \t]*(?:until\b|unless\b|if\b|except\b|but\b|only (?:if|when)\b|如果|只有|除非|直到|但是|仅在|在.+之[前后]))/imu.test(text)
const givenPermission = /\b(?:i|we)\s+(?:approve|authori[sz]e|permit|allow)\b|(?:我已?|我们)(?:批准|授权|允许)/iu
const switchGoal = /^(?:(?:新任务|换个任务|切换任务|new task|next task|下一(?:个|项)?任务|switch (?:the )?tasks?)\s*[:：]\s*|(?:switch (?:the )?tasks? to|切换[到为](?:新)?任务)\s*(?:[:：]\s*|\s+))\S/iu
const goal = /^(?:(?:please|help me|i(?: would like| want| need) (?:you )?to|our (?:goal|task) is to)\s+\S|(?:帮我|请帮我|我想(?:让你)?|我需要你|请你|请(?:将|把|整理|完成|制作|准备|写|总结|生成)|本次任务是|这次(?:要|请))\S)/iu
const ban = /(?:\b(?:do not|don't|must not|never|only after|only if|only use|must be|must remain|must stay|cannot|must keep|must first)\b|不要|必须|不得|不能|禁止|不许|不准|不允许|严禁|只能|务必|切勿)/iu
const accept = /\b(?:the task is complete when|done when|(?:acceptance|success) criteri(?:a|on)|consider .{1,70} complete (?:when|only if)|only counts as (?:done|complete) (?:when|if))\b|才算(?:完成|通过)|验收(?:条件|标准)(?:是|为|[:：])|完成标准(?:是|为|[:：])/iu
const pending = /^(?:(?:we|i) (?:still )?need\b|(?:we are |we're )?still (?:waiting for|missing)\b|still missing\b|to be (?:confirmed|determined)\b|还(?:缺|差|待|需(?:要)?确认)|尚(?:缺|待)|待(?:确认|决定|补充))/iu
const decision = /^(?:we(?:'ve| have)? decided\b|i(?:'ve| have)? decided\b|let's (?:use|choose|go with)\b|(?:我们|我)(?:已)?决定|就(?:用|定)|决定(?:用|选择|采用))/iu
const format = /^[a-z0-9][a-z0-9._+-]{0,31}$/iu
const norm = s => s?.toLowerCase()
function fmt(text) {
  const change = /^(?:change|switch) (?:the )?output format from (\S+) to (\S+)$/iu.exec(text) ??
    /^(?:把|将)?输出格式从\s*(\S+?)\s*(?:改为|改成|换成)\s*(\S+)$/u.exec(text)
  if (change && format.test(change[1]) && format.test(change[2])) return { op:'replace', before:norm(change[1]), value:norm(change[2]) }
  const drop = /^(?:withdraw|remove|cancel) (?:the )?(\S+) output format requirement$/iu.exec(text) ??
    /^(?:撤销|取消)\s*(\S+?)\s*(?:的)?输出格式要求$/u.exec(text)
  if (drop && format.test(drop[1])) return { op:'withdraw', before:norm(drop[1]) }
  const set = /^use (\S+) as (?:the )?output format$/iu.exec(text) ??
    /^(?:the )?output format (?:is|should be) (\S+)$/iu.exec(text) ??
    /^输出格式(?:为|用|采用|是)\s*(\S+)$/u.exec(text)
  if (set && format.test(set[1])) return { op:'set', value:norm(set[1]) }
  if (/\boutput format\b|输出格式/iu.test(text)) return { op:'unspecified' }
  return null
}

function classify(text) {
  // An approval prerequisite is not a positive grant. Mask only that exact
  // conditional phrase for the grant test; preserve the complete original clause.
  const grantTest=text.replace(/^(?:(?:until|unless|before) (?:I approve|the owner approves)|未经(?:我|机主|用户)?(?:明确)?批准)(?=[,，]\s*(?:do not\b|never\b|不得|不要|禁止))/iu,'')
  if (text.length > 750 || givenPermission.test(grantTest)) return null
  const reference = referenceEdit(text)
  if (reference && ['future','nonchange','untrusted'].includes(schema.eventKind[reference.op])) return {scopeOnly:true}
  if (reference) return {kind:'identifier',status:'stated',reference}
  if (mentionsReference(text) && !ban.test(text)) return null
  const edit = fmt(text)
  const kind = edit ? 'decision' : accept.test(text) ? 'acceptance' :
    (switchGoal.test(text) ? 'goal' : pending.test(text) && !goal.test(text) ? 'pending' : ban.test(text) ? 'constraint' :
      decision.test(text) ? 'decision' : goal.test(text) ? 'goal' : null)
  if (kind === null) return null
  return { kind, status: uncertain.test(text) || edit?.op === 'unspecified' ? 'candidate' : 'stated',
    ...(edit ? { edit } : {}), ...(switchGoal.test(text) ? { startsTask:true } : {}) }
}

// Do not split on decimals, commas, semicolons or a line break inside a
// conditional. Unsupported continuations remain a single candidate, not a ban.
export function naturalRows(text) {
  text=currentPrefix(text)
  if (!text || text.length > 8192 || reportedText(text)) return []
  if (foldedCondition(text)) {
    const parsed = classify(text)
    return [{ line:0, clause:0, text, ...(parsed ? { ...parsed, status:'candidate' } : {}) }]
  }
  const rows = []
  for (const {line,clause,segment} of sourceSpans(text)) {
    const sentence = segment.trim().replace(/[。.!！?？;；]+$/u,'')
    if (!sentence) continue
    const parsed = classify(sentence)
    // A bounded status suffix after an owned field revision adds no fact or authority.
    const scopeOnly=!parsed && rows.at(-1)?.reference?.op==='unresolved' && replacementStatus.test(sentence)
    rows.push({line,clause,...(scopeOnly?{scopeOnly:true}:{}),text:sentence,...(parsed ?? {}), ...(/[?？]$/u.test(segment.trim()) && parsed ? {status:'candidate'} : {})})
  }
  return rows
}

function* sourceSpans(text) {
  for (const [line,raw] of text.split(/\r?\n/u).entries()) {
    const segments = []
    let start = 0
    // Slice the source, never reconstruct it: punctuation/spacing inside a
    // condition belongs to that condition. A capital letter is not a boundary.
    for (const match of raw.matchAll(/[。！？;；]|[.!?](?=\s|$)/gu)) {
      const end = match.index + match[0].length
      const next = raw.slice(end).trimStart()
      const prefix = raw.slice(start, match.index).trimEnd()
      const qualifier = /^(?:unless|except|but|only if|provided that|subject to)\b|^(?:除非|但(?:是)?|不过|前提是|例外|除外)/iu
      const head = /^(?:for reference|for instance|according to|here is|please|help|i|we|our|the|it|new|switch|only|before|after|until|unless|once|when|if|never|do|don't|must|change|use|withdraw|remove|cancel|still|acceptance)\b/iu
      const abbrev = /(?:\b(?:dr|mr|mrs|ms|prof|sr|jr|st|vs|etc|fig|no)|\b[a-z]|(?:\b[a-z]\.)+[a-z])$/iu
      const attached = ban.test(prefix) && !accept.test(next) && /^(?:until|if|when|after|before|without)\b|^(?:直到|如果|只有|待|未获|要是)/iu.test(next)
      if (attached || qualifier.test(next) || match[0] === '.' && next && (abbrev.test(prefix) || !(head.test(next) || switchGoal.test(next) || replacementStatus.test(next.split(/[。！？;；.!?\n]/u,1)[0].trim()) || referenceEdit(next.split(/[。！？;；.!?\n]/u,1)[0].trim())))) continue
      segments.push(raw.slice(start, end))
      start = end
    }
    if (start < raw.length) segments.push(raw.slice(start))
    for (const [clause,segment] of segments.entries()) {
      yield {line,clause,segment}
    }
  }
}

// On attributed input, the only safe scope transition is an explicit owner
// switch before the reference starts. Both scope observation and card reading
// must see exactly that prefix, never the later quoted task or its facts.
export function beforeReference(text) {
  if (!reportedText(text) || text.length > 8192) return ''
  let cursor = 0, switched = false
  for (const {segment} of sourceSpans(text)) {
    const start = text.indexOf(segment,cursor)
    cursor = start + segment.length
    if (reportedText(segment)) return switched ? text.slice(0,start).trimEnd() : ''
    if (switchGoal.test(segment.trim()) && !uncertain.test(segment)) switched = true
  }
  return ''
}

// Only match a replacement when the owner names the active value. An unmatched
// change is evidence of a possible conflict, never permission to erase a decision.
export function addNatural(facts, row, seq, session, legacyGoal) {
  if (!row.kind) return
  const id = 'n'+seq+'-'+(row.line+1)+'-'+(row.clause+1)
  const source = { id:'m'+seq, session, seq, line:row.line+1, clause:row.clause+1 }
  const fact = { id, seq, kind:row.kind, text:row.text, status:row.status, source }
  if (row.reference && fact.status === 'stated') {
    const {slot,op,value,before,qualifier} = row.reference, key = 'ref:'+slot
    const old = facts.findLast(f => f.key === key && (f.status === 'stated' || f.status === 'disputed'))
    const goals = facts.filter(f=>f.kind==='goal' && f.status==='stated').map(f=>f.text)
    if (legacyGoal) goals.push(legacyGoal.text)
    fact.key = key
    if (op === 'unresolved') {
      if (old && (before===undefined || old.value===before) && targetMatches(qualifier,goals)) old.status='disputed'
      fact.status='candidate'
      fact.text='Current identifier revision needs verification'
      fact.redacted=true
    } else if (op === 'tentative' || op === 'update' && !targetMatches(qualifier,goals) || op === 'replace' && (!old || old.value!==before || !targetMatches(qualifier,goals))
        || op === 'set' && old && (old.value!==value || old.status!=='stated')) fact.status='candidate'
    else {
      if (op === 'update' || op === 'replace') for (let i=facts.length-1; i>=0; i--)
        if (facts[i].key === key && facts[i].status === 'candidate') facts.splice(i,1)
      if (old?.value === value) {
        if (old.status==='disputed') { old.status='stated'; old.confirmedAt=id }
        return
      }
      fact.value = value
      fact.version = old ? old.version+1 : 1
      if (old) {
        fact.supersedes = old.id
        facts.splice(facts.indexOf(old),1)
      }
    }
  }
  if (row.edit && fact.status === 'stated') {
    const old = facts.findLast(f=>f.key === 'output-format' && f.status !== 'candidate')
    const active = old?.status === 'stated' ? old.value : undefined
    const { op,before,value } = row.edit
    // The original source/revision already witnesses a repeated choice.
    if (active !== undefined && value === active && (op === 'set' || op === 'replace' && before === active)) return
    if (op === 'set' && active !== undefined && value !== active || op !== 'set' && before !== active) {
      fact.status = 'candidate'
    } else {
      fact.key = 'output-format'
      fact.value = value
      fact.version = old ? old.version + 1 : 1
      if (old) {
        facts.splice(facts.indexOf(old),1)
        fact.supersedes = old.id
      }
      if (op === 'withdraw') fact.status = 'withdrawn'
    }
  }
  if (fact.status === 'stated' && fact.version === undefined) fact.version = 1
  facts.push(fact)
}
