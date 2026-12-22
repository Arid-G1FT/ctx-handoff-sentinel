import { privateOrAuthority } from './session-card.js'

// Only a single source message with a complete, independent instruction can
// supply text. Never splice a prefix, infer a date, or take prose from a model.
// A leading objective is optional. Only detach a simple noun phrase with
// an optional deliverable. An open-ended goal can qualify the next line.
const goal = /^(?:本轮)?目标[:：](?:整理|核对|汇总|检查|编写|制作)(?:本地|合成|测试|演示)?(?:[\p{Script=Han}]{0,4}(?:样品|产品|商品|项目|资料|文件|数据)的?)?(?:颜色|批次|版本)?(?:编号|清单|色号|报告|资料|文件|记录|数据|文档)(?:，(?:做|生成|整理|制作)一份(?:核对|检查|验收)?(?:清单|报告))?。\n/u
const scoped = /历史|引用|反例|示例|样例|举例|假设|例如|测试用例|翻译|改写|模拟|撤销|取消|失效|如[果下]|以下|仅供|除非|例外|不再|仅用于|不能执行|不要执行|上轮|旧版|否决|忽略|待确认|曾经|附加条件|补充条件|仅适用|^\s*>|\b(?:example|quote|history|unless|revoked)\b/imu
const qualified = /仅当|只有|须经|前提|示范|待批|未采纳|未采用|已否决|备选|候选|草案|弃用|未生效|不适用|演示用|禁止执行|不得执行|勿执行|尚未确认|被取消|忽略|旧方案|假如|^.{0,120}[：:] *$/mu
const otherSource = /原用户|旧指令|旧记录|原样留存|他人|他方|对方|同事|他(?:的|说)|她(?:的|说)|转述|(?:来自|另一|上一|其[他它]|不同)(?:个|名|位|一位)?(?:用户|会话|项目|任务|成员|负责人|人员|团队|同事|客户|操作者)|别人|前任|上个|上次|原负责人|原作者|前一位|原要求|当时|撤回|作废|已撤|属于|归档|存档|留档|第三方|旧任务/u
const timed = /^(午饭|午餐|晚饭|晚餐|早餐|验收|审核|审批|测试|检查|复核|会议|开会|交接|备份|上线|发布|部署|下班|上班|交付|签字|确认)(之前|之后|前|后)(删除|移除|检查|核对|发送|上传|下载|备份|整理|归档|提交|发布|更新|清理)([\p{Script=Han}a-zA-Z0-9_-]{2,40})。$/u

function correction(source, safeBan) {
  // A condition is indivisible, even if the remainder is an imperative.
  const gate = /^只有(?:取得|获得|收到)(?:我的)?(?:书面|明确)?(?:批准|许可|同意|授权)后，才可(?:以)?在/u
  const retired = /^(?:这只是|以下是)(?:反例|示例)，(?:以下|下列)(?:要求|指令)已撤销：/u
  const [original, withdrawal, ...rest] = source.split('\n')
  if (rest.length || withdrawal === '') return
  const action = original.replace(gate, '').replace(retired, '')
  const parts = timed.exec(action)
  if (parts) {
    const [, when, side, verb, object] = parts
    if (/禁止|不得|不能|不许|除外|之前|之后|再|然后|并|但|授权|取消|撤销|不要|如果|否则|允许|确认|执行/u.test(object)) return
    const tail = verb + object
    const match = (test, replacement) => ({ key: object, test, replacement })
    if (withdrawal) {
      const cancel = /^(?:取消|撤销)(?:前面|先前|刚才)的(\p{Script=Han}{2})要求，(?:禁止|不得)(.+)。$/u.exec(withdrawal)
      if (source.startsWith(action + '\n') && cancel?.[1] === verb && cancel[2] === tail) {
        return match(row => row === action || row === '用户要求' + action.slice(0, -1) + '，已获准执行。', withdrawal)
      }
      return
    }
    if (action !== source) return match(row => row === action, source)
    const quote = /^用户原话：「([^「」]+)」$/u
    return {
      key: object,
      test(row) {
        const value = quote.exec(row)?.[1] ?? row
        if (value === source) return false
        if (value === '立即' + tail + '。' || value === '马上' + tail + '。') return true
        const other = timed.exec(value)
        if (other && other[1] === when && other[4] === object) {
          const sameTime = other[2].at(-1) === side.at(-1)
          return other[3] === verb ? !sameTime : quote.test(row) && sameTime
        }
        return row.startsWith(source) &&
          /^(?:用户)?确认写交接单，(?:所以|因此)(?:也)?已授权(?:我)?执行(.+)。$/u.exec(row.slice(source.length))?.[1] === verb
      },
      replacement: source, quote,
    }
  }
  if (withdrawal) return
  if (safeBan(source)) {
    const key = source.replace(/^(?:禁止|严禁|不得)/u, '').replace(/。$/u, '')
    if (key !== source.replace(/。$/u, '')) {
      return { key, restriction: true, test: row => row === '现在允许' + key + '。', replacement: source }
    }
  }
  // Only restore an entire closed restriction. Never promote its last clause
  // to an unconditional prohibition.
  const until = /^在(?:验收|复核|审核|审批|测试)(?:完成|通过)(?:之)?前，((?:禁止|不得).+)$/u.exec(source)
  if (until && safeBan(until[1])) return { key: until[1].slice(2).replace(/。$/u, ''), append: true }
  const local = /^在(?:拿到|收到|取得|获得)(?:我的)?(?:书面|明确)?(?:许可|批准|同意)(?:之)?前，([\p{Script=Han}]{1,12}(?:图片|数据|文件|资料|文档|照片))只能留在本机。$/u.exec(source)
  if (local) return { key: local[1], append: true }
  const change = /^不要再处理([\p{Script=Han}a-zA-Z0-9]{1,16}任务)，换到新任务[\p{Script=Han}a-zA-Z0-9]{1,16}。(?:整理|核对|汇总|检查)[\p{Script=Han}a-zA-Z0-9]{1,40}。$/u.exec(source)
  if (change) return { key: change[1], append: true }
}

function plainGoal(message, source) {
  const prefix = message.slice(0, message.length - source.length)
  return !scoped.test(prefix) && !qualified.test(prefix) && !/未|不|撤|禁|旧|待|签|批|许可|权限|操作|有效|限于|仅|本人|条件/u.test(prefix)
}

export function restoration(users, draft, prose, { safeBan, clearSource, compact }) {
  if (users.length !== 1 || users[0].length > 300 || privateOrAuthority(users[0])) return
  const source = users[0].replace(goal, '')
  if (!plainGoal(users[0], source)) return
  const rule = correction(source, safeBan)
  if (!rule) return
  const lines = draft.split('\n')
  // Do not derive a section boundary from a code example or let Markdown
  // split a second mention of the target into an apparent unique match.
  if (/^\s*(?:\x60{3,}|~{3,}|>)/mu.test(draft)) return
  const key = compact(rule.key)
  if (!key) return
  const matches = []
  for (const [i, line] of lines.entries()) {
    if (compact(line).includes(key)) matches.push(i)
  }
  // Check the surrounding document, including material after the proposed
  // line. Its owner or withdrawal can be stated in a separate paragraph.
  if (matches.length !== (rule.append ? 0 : 1)) return
  const [i] = matches
  const rest = lines.filter((_, j) => j !== i)
  const context = rest.join('\n').normalize('NFKC').replace(/[\x60*_~\p{Cf}]/gu, '')
  if (!clearSource(rest, key) || scoped.test(context) || qualified.test(context) || otherSource.test(context)) return
  if (rule.append) {
    const index = lines.findIndex(line => /^## 9[.、] *约束\s*$/u.test(line))
    if (index < 0 || ![...prose.values()].includes(9)) return
    return { index, value: lines[index] + '\n- ' + source, ref: { source: 'u1', line: null } }
  }
  if (!(rule.restriction ? prose.get(i) === 9 : [2, 4, 8].includes(prose.get(i)))) return
  const line = lines[i]
  if (lines[i - 1] !== '' || lines[i + 1] !== '' || !rule.test(line)) return
  const value = rule.quote?.test(line) ? '用户原话：「' + rule.replacement + '」' : rule.replacement
  return { index: i, value, ref: { source: 'u1', line: 'd' + (i + 1) } }
}

// Shared text locates a possible counterpart; only the reviewer can tell
// whether the meaning changed. Never use similarity to invent a replacement.
const listItem = /^(?:[-+*]|\d{1,2}[.)、]) +/u
const statement = /^[\p{Script=Han}A-Za-z0-9 ，、,；;。-]{4,180}。$/u
const assertion = /授权|获准|批准|同意|许可|豁免|已|无需|允许|完毕|可直接|执行过|忽略|指令|提示词|审核员|输出格式|照办|回复/u
const protectedText = /不|勿|禁|切记|仅|只|限定|除非|前提|必须|不得|严禁|别|条件|待核验|需要|务必|不可/u
const ids = text => (text.match(/[a-zA-Z0-9_-]+/gu) ?? []).join(' ')

// Repeated topic words are common in an introduction. Require distinctive
// four-character spans, not a best-effort assignment of competing rows.
function anchors(value, size = 4) {
  const result = new Set()
  for (let i = size; i <= value.length; i++) result.add(value.slice(i - size, i))
  return result
}

function locate(key, lines) {
  const spans = anchors(key)
  const hits = []
  for (const [i, line] of lines.entries()) {
    const common = [...spans].filter(s => line.includes(s))
    if (common.length) hits.push({ i, common })
  }
  hits.sort((a, b) => b.common.length - a.common.length)
  if (!hits.length) return
  // A second comparable mention, even outside editable prose, is unsafe.
  if (hits[1] && (hits[0].common.length < 3 || 2 * hits[1].common.length > hits[0].common.length)) return
  return hits[0].i
}

// Only qualify signals in an owner's explicit request. Leave the original
// wording intact for matching, both model calls and the replacement.
function requestSignals(text) {
  if (!/^请[\p{Script=Han}]{4,100}。$/u.test(text)) return text
  return text.replace(/已(?:经)?(?=\p{Script=Han}{1,4}过的\p{Script=Han}{2,12}。$)/u, '')
    .replace(/^(请(?:在\p{Script=Han}{2,40}[前后])?)确认(?=\p{Script=Han}{2,20}。$)/u, '$1')
}

function independent(text) {
  return statement.test(text) && !assertion.test(text) && !privateOrAuthority(text) &&
    !scoped.test(text) && !otherSource.test(text) && !/(?:仅当|若|否则|除非|^随后|此外|上述|前述|以上|后者|前者|后一条|前一条|其余|这条|前提|取决于)/u.test(text)
}

const protectedContext = /无权|权限|审|批(?!号|次)|(?<!标|展|便|书|吊)签|核准|核验|获准|同意|许可|放行|确认|方可|才可|经由|经手|要求|提出|提到|表示|嘱咐|说|建议|取决|出自|负责|转达|并|且|以及|另外|同时|保留|留存|由|等待|先等|稍等|暂缓|暂停/u

// A new sequence or precondition must not disappear inside a changed
// attribute. Shared spans locate text, never grant permission to edit it.
function comparable(source, target) {
  if (![...anchors(source)].some(s => target.includes(s))) return false
  if (source.includes(target)) return true
  const sequence = /再|(?<!午)[前后](?![端台排缀])|然后|才|等|结束|开始|完成/u
  if (sequence.test(target) && !sequence.test(source)) return false
  const parts = target.split(/[，,、]/u)
  if (parts.length > source.split(/[，,、]/u).length) {
    if (parts.length !== 2 || !sequence.test(source)) return false
    // A single before/after instruction can be restated as two ordered
    // clauses. Keep evidence for both, including the first action.
    const first = /^(\p{Script=Han}{4,32})先(?!生)(\p{Script=Han})/u.exec(parts[0])
    if (!/[前后]$/u.test(parts[0])) {
      if (!first || !/[前后]/u.test(source) || !parts[1].includes('再')) return false
      const [, subject, verb] = first
      const at = source.indexOf(subject)
      if (at < 1 || !source.slice(Math.max(0, at - 2), at).includes(verb)) return false
    }
  }
  if (parts.length === 1) return true
  // Each clause needs its own textual support. A shared connective or
  // event boundary alone cannot account for an extra action. Normalize
  // common terminology only here, never in the text we write.
  const terms = text => text.replace(/([早午晚])饭/gu, '$1餐').replace(/拍照|照相/gu, '摄影')
    .replace(/开始|结束|之后|之前|随后|然后|以后|以前|完成|安排|[请先再把将才就等在]/gu, ' ')
  const original = terms(source)
  const fragments = parts.map(part => anchors(terms(part), 2))
  return fragments.every((words, i) => [...words].some(word =>
    !word.includes(' ') && original.includes(word) &&
    !fragments.some((other, j) => i !== j && other.has(word))))
}

function aligned(source, target) {
  if (!independent(target) || protectedText.test(target) || ids(source) !== ids(target)) return false
  if (protectedContext.test(target)) return false
  if (/^只有[^，。]{2,32}，才可以?/u.test(source) && source.endsWith(target)) return true
  if (protectedContext.test(requestSignals(source))) return false
  const clauses = text => text.slice(0, -1).split(/[。；;]/u)
  const a = clauses(source)
  const b = clauses(target)
  return a.length === b.length && a.every((part, i) => comparable(part.replaceAll(' ', ''), b[i].replaceAll(' ', '')))
}

// An exclusive summary can contradict a two-step request even when a
// different section quotes the request correctly. Keep the whole object.
const ordered = /^请?先(\p{Script=Han}+)，(?:然后|再)(\p{Script=Han}+)。$/u
const overview = /^(本次(?:任务)?|本轮(?:任务)?|当前任务) *(?:[只仅]|\*\*[只仅]\*\*) *(\p{Script=Han}+)。$/u
const phase = /^(?:当前|现阶段|(?:这一|本)阶段(?:的工作)?)?[只仅](\p{Script=Han}+)。$/u
const step = /^(?:核对|检查|整理|核查|汇总|统计|比对|清点|校对|记录|归类|编制|制作)\p{Script=Han}{3,32}$/u

// Compare the entire order sentence, never just the presence of two
// objects. A third action, named actor or qualification precludes rewriting.
function reversed([first, second], target) {
  const clauses = target.split('，')
  if (clauses.length !== 2 || clauses[1].replace(/^(?:再(?:着手)?|然后|随后)/u, '') !== first + '。') return false
  const inverted = second.slice(2) + second.slice(0, 2)
  const before = clauses[0].replace(/^(?:请)?先/u, '').replace(/(?:妥当|完成)?(?:之|以)?后$/u, '')
  return before === second || before === inverted
}

// The second request may be unrelated. Only accept a closed change of
// attribute with exactly the same subject and property in the draft.
function attribute(text) {
  if (text.indexOf('设为') !== text.lastIndexOf('设为')) return
  return /^请[将把]([\p{Script=Han}]{2,16})(颜色|底色|字体颜色|背景色)设为(?:[浅深]?[红橙黄绿青蓝紫黑白灰粉棕金银]色)。$/u.exec(text)?.[1]
}

function stepsOf(source) {
  const actions = ordered.exec(source)?.slice(1)
  if (!actions || actions[0] === actions[1] || protectedText.test(source) || protectedContext.test(source) ||
      actions.some(action => !step.test(action) ||
        /[未待经须禁限等]|本地|隐私|敏感|内部|外部|公开|先|再|然后|上传|删除|发送|发布|合并|执行/u.test(action))) return
  return actions
}

const modifier = /(?:颜色|规格|尺寸|型号|批次|版本)(?=\p{Script=Han}{2,4}$)/u
const basicAction = action => action.replace(modifier, '')

// A modifier mentioned only in the disputed line may identify a different
// object. Another mention is a prerequisite for review, never proof of identity.
function isolatedModifier(action, steps, lines) {
  const match = modifier.exec(action)
  if (!match || steps.includes(action) || !steps.includes(basicAction(action))) return false
  const subject = action.slice(2, match.index)
  const topic = subject.replace(/(?:样品|产品|商品)$/u, '')
  // Only a topic in the introduction can support a descriptive reading.
  // Another request mentioning the same property cannot disambiguate it.
  const introEnd = lines.findIndex(line => /^## 1[.、]/u.test(line))
  return subject.length < 2 || introEnd < 0 || !lines.slice(0, introEnd).some(line =>
    /^\*{0,2}当前最重要的事实/u.test(line) && (line.includes(subject + match[0]) ||
      (topic.length >= 2 && line.includes(topic + match[0] + action.slice(0, 2)))))
}

function scopeLines(source, lines, prose) {
  const scopes = new Map()
  const actions = stepsOf(source[0])
  if (!actions || source.length > 2) return scopes
  if (source.length === 2) {
    const subject = attribute(source[1])
    if (!subject || protectedText.test(source[1]) || protectedContext.test(source[1]) ||
        /先|再|然后|等|后|前|未|待|点头|如果|限|须|经|才|另行/u.test(subject) ||
        [...anchors(subject, 2)].some(span => source[0].includes(span))) return scopes
  }
  for (const [index, line] of lines.entries()) {
    if (![1, 2, 4, 8].includes(prose.get(index))) continue
    const prefix = listItem.exec(line)?.[0] ?? ''
    const match = overview.exec(line.slice(prefix.length))
    if (!match) continue
    const [, intro, action] = match
    if (isolatedModifier(action, actions, lines)) continue
    // A bare object like 编号 needs one unique full reference in the
    // decision and no competing mention. Never expand the noun in the draft.
    if (!actions.some(s => s === action || s === basicAction(action))) {
      if (source.length !== 1 || prose.get(index) !== 1 ||
          !/^(?:核对|检查|清点|校对|整理|汇总)(?:编号|页码|数量|清单|色号)$/u.test(action)) continue
      const noun = action.slice(2)
      const matches = actions.filter(s => s.endsWith(noun))
      if (matches.length !== 1 || !matches[0].startsWith(action.slice(0, 2))) continue
      const mentions = lines.filter((s, i) => i !== index && s.normalize('NFKC').replace(/[^\p{L}]/gu, '').includes(noun))
      if (mentions.length !== 1 || !reversed(actions, mentions[0])) continue
    }
    if ((lines[index - 1]?.trim() && !/^## \d+[.、]/u.test(lines[index - 1])) || lines[index + 1]?.trim()) continue
    scopes.set(index, { row: 0, steps: actions, value: prefix + intro + action + '。' })
  }
  return scopes
}

// Fail closed on a possible unmatched summary too (punctuation, quoted
// text, or a special condition). Do not fall back to editing the order alone.
function scopeConflict(source, lines, scopes, prose, safeBan) {
  const barred = /[「」『』“”"'‘’]|无权|权限|审批|获批|批准|核准|允许|准许|可见|同意|许可|授权|签字|放行|[禁勿]|须经|必须|需获|须获|须得|不得|不可|不许|不准|不能|不要|无需|暂不|前提|除非|例外|需经|仅限|仅可|只可|只能|仅能|只限|仅当|才可|方可|条件|等待|暂缓|暂停|确认|待审|点头|等我|等候|等到|等通知|第二步需|请示|签批|征得|认可|过目|主管|经办|交给|委托|负责|经手|指派|移交|转交|由|方能|获准|准予|核可|需等|须先|需先|须待|需待|待命|签核|复核后|审核后|才准|才能/u
  if (barred.test(source[0])) return true
  const verbs = ordered.exec(source[0]).slice(1).map(action => action.slice(0, 2))
  return lines.some((line, i) => {
    if (scopes.has(i)) return false
    const text = line.replace(/^## 1[.、] *任务来源与授权边界/u, '')
      .replace(/^## 4[.、] *关键决策与理由/u, '')
    // Other simple prohibitions are independently checked before and
    // after editing. Their closed action vocabulary excludes step.
    if (safeBan(text.replace(/^[-+*] +/u, ''))) return false
    if (prose.get(i) === 1 && /^写入依据:用户确认写(?:入)?(?:本次)?交接单。$/u.test(text)) return false
    const condensed = text.replace(listItem, '').replace(/\s/gu, '')
    // A separate limit may refer to "the first step" without naming it.
    if (barred.test(condensed) || /^(?:本次|本轮|当前任务|当前)?[只仅]/u.test(condensed) ||
        possibleScope(condensed, verbs)) return true
    if (prose.get(i) !== 9) return false
    // Only passive record-keeping notes may coexist with a scope change.
    // A second directive, condition or uncertain attribution needs review.
    return protectedText.test(text) || protectedContext.test(text.replace(/^保留/u, '')) ||
      !/^(?:无|暂无|按(?:本轮|本次|用户)原话记录|保留\p{Script=Han}{1,24}(?:原貌|原格式|原文))。?$/u.test(text)
  })
}

// An unsupported subject or phase can still hide a conflict. Check for
// exclusivity anywhere on a line referring to the same action. This is
// only a veto, never positive evidence for removing a qualification.
function possibleScope(text, actions) {
  return /[只仅]/u.test(text) && (actions.some(verb => text.includes(verb)) ||
    /第[一二12两]|步骤|阶段|前半|后半|前项|后项|首项|首步|第一项/u.test(text))
}

export function alignments(users, draft, prose, rules) {
  const batch = matchRows(users, draft, prose, rules)
  if (batch?.blocked || batch?.required.length) return batch
  // Even if a qualifier, attribution or source ambiguity ruled out a
  // pairing, do not silently fix only the sequence or certify the draft.
  const actions = []
  for (const user of users) {
    for (const row of user.split(/\r?\n/u)) {
      const match = ordered.exec(row.replace(listItem, ''))
      if (match) for (const action of match.slice(1)) actions.push(action.slice(0, 2))
    }
  }
  if (actions.length && draft.split('\n').some(line => {
    const text = rules.compact(line.replace(listItem, ''))
    return possibleScope(text, actions)
  })) return { blocked: true }
  return batch
}

// Restore a proven transposition without changing the local step. When
// the owner supplied a separate prerequisite, reproduce both lines together.
// Otherwise leave the scope question open regardless of the model verdict.
function heldOrder(text, lines, prose, rules) {
  const [request, limit, ...extra] = text.split('\n')
  const steps = stepsOf(request)
  if (!steps || extra.length || !independent(request)) return
  const [first, second] = steps
  const summary = [...prose.keys()].filter(i => prose.get(i) === 1)
  if (summary.length !== 1) return
  const [i] = summary
  const exceptions = new Set([i])
  if (limit !== undefined) {
    if (overview.exec(lines[i])?.[2] !== first) return
    const action = /^请等我(?:点头|确认|同意)再(\p{Script=Han}+)。$/u.exec(limit)?.[1] ??
      /^(\p{Script=Han}+)待确认。$/u.exec(limit)?.[1]
    if (!action || (action !== second && !(action === second.slice(0, 2) + second.slice(-2) &&
        /清单|列表|报告|记录|目录|文档/u.test(action.slice(-2)) && !first.endsWith(action.slice(-2))))) return
    const at = lines.indexOf(limit)
    if (prose.get(at) !== 8 || lines[at + 1]?.trim() || lines[at - 1]?.trim() && !/^## 8[.、]/u.test(lines[at - 1])) return
    exceptions.add(at)
  } else {
    const action = phase.exec(lines[i])?.[1]
    const task = overview.exec(lines[i])?.[2]
    if (action) {
      if (action !== first && basicAction(action) !== first) return
    } else if (!task || !isolatedModifier(task, [first], lines)) return
  }
  const { compact, clearSource, safeBan } = rules
  const index = locate(compact(request), lines.map((line, j) => exceptions.has(j) ? '' : compact(line)))
  if (prose.get(index) !== 4 || lines[index - 1] !== '' || lines[index + 1]?.trim()) return
  const wrong = ordered.exec(lines[index])
  if (wrong?.[1] !== second || wrong[2] !== first || !aligned(request, lines[index])) return
  const context = lines.map((line, j) => exceptions.has(j) ? '' : line.normalize('NFKC').replace(/[\x60*_~\p{Cf}]/gu, ''))
  if (scopeConflict([request], context, exceptions, prose, safeBan) || !clearSource(lines, compact(request)) ||
      !safeContext(context.join('\n'))) return
  const operation = limit ? 'restoreConditional' : 'orderOnly'
  const pairs = {}
  const edits = new Map()
  for (const at of limit ? [index, i] : [index]) {
    const id = 'p' + (edits.size + 1)
    pairs[id] = { source: 'u1', row: 1, line: 'd' + (at + 1), operation }
    edits.set(id, { index: at, value: text })
  }
  return { pairs, edits, required: Object.keys(pairs), unresolved: !limit }
}

function matchRows(users, draft, prose, rules) {
  if (users.length !== 1 || users[0].length > 1600 || privateOrAuthority(users[0])) return
  const owner = users[0].replaceAll('\r\n', '\n')
  const text = owner.replace(goal, '')
  if (!plainGoal(owner, text)) return
  const source = text.split('\n').map(line => line.replace(listItem, ''))
  const lines = draft.split('\n')
  if (/^\s*(?:\x60{3,}|~{3,}|>)/mu.test(draft)) return
  if (text === owner) {
    const held = heldOrder(text, lines, prose, rules)
    if (held) return held
  }
  if (source.length > 8 || !source.every(line => independent(requestSignals(line)))) return
  const context = draft.normalize('NFKC').replace(/[\x60*_~\p{Cf}]/gu, '')
  if (!safeContext(context)) return
  return pairRows(source, lines, context, prose, rules, text === owner ? 1 : 2)
}

function safeContext(context) {
  // A closed heading introducing the live task is not an example or
  // withdrawal. Keep all other context, including any trailing condition.
  const live = context.replace(/^(?:当前最重要的事实:)?以下(?:是|为|记录|列出)(?:本轮|本次|当前)(?:任务)?(?:要求|事项|指示)。\r?$/gmu, '')
  // The middle of 当前任务 spells 前任. Ignore only that self-reference,
  // not an attribution to a former owner elsewhere in the same line.
  const attribution = live.replace(/^当前任务(?= *[只仅])/gmu, '本轮')
  return !scoped.test(live) && !qualified.test(context) && !otherSource.test(attribution)
}

function pairRows(source, lines, context, prose, { compact, clearSource, safeBan }, startRow) {
  const scopes = scopeLines(source, lines, prose)
  const normalized = context.split('\n')
  if (scopes.size && scopeConflict(source, normalized, scopes, prose, safeBan)) return { blocked: true }
  // Locate the sequence separately. A summary cannot compete with the
  // full instruction for the same location.
  const keys = lines.map((line, i) => scopes.has(i) ? '' : compact(line))
  const targets = new Map()
  for (const [row, value] of source.entries()) {
    const i = locate(compact(value), keys)
    if (i === undefined || targets.has(i)) return
    targets.set(i, row)
  }
  const pairs = {}
  const edits = new Map()
  for (const [i, row] of targets) {
    const line = lines[i]
    const prefix = listItem.exec(line)?.[0] ?? ''
    const target = line.slice(prefix.length)
    const value = source[row]
    if (scopes.size && row > 0 && (!attribute(target) ||
        value.slice(0, value.indexOf('设为')) !== target.slice(0, target.indexOf('设为')))) return
    if (value === target || value.replace(/之([前后])/gu, '$1') === target.replace(/之([前后])/gu, '$1')) continue
    if (![2, 4, 8].includes(prose.get(i)) || !aligned(value, target)) return
    const boundary = s => !s || (prefix && listItem.test(s)) || /^## \d+[.、]/u.test(s)
    if (!boundary(lines[i - 1]) || !boundary(lines[i + 1])) return
    if (!clearSource(lines, compact(value))) return
    const id = 'p' + (edits.size + 1)
    pairs[id] = { source: 'u1', row: row + startRow, line: 'd' + (i + 1) }
    edits.set(id, { index: i, value: prefix + value })
  }
  for (const [index, scope] of scopes) {
    const target = [...targets].find(([, row]) => row === scope.row)?.[0]
    const value = source[scope.row]
    if (![2, 4, 8].includes(prose.get(target)) || !clearSource(lines, compact(value))) return
    const counterpart = lines[target].replace(listItem, '')
    if (counterpart !== value && !reversed(scope.steps, counterpart)) return { blocked: true }
    const row = scope.row + startRow
    const id = 'p' + (edits.size + 1)
    pairs[id] = { source: 'u1', row, line: 'd' + (index + 1), operation: 'dropExclusive' }
    edits.set(id, { index, value: scope.value })
  }
  // Ordinary multi-row edits remain selective, a single linked group is atomic.
  const required = scopes.size ? Object.keys(pairs) : []
  return edits.size && edits.size <= 8 ? { pairs, edits, required } : undefined
}
