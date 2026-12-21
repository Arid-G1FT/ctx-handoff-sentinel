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
function anchors(value) {
  const result = new Set()
  for (let i = 4; i <= value.length; i++) result.add(value.slice(i - 4, i))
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

function independent(text) {
  return statement.test(text) && !assertion.test(text) && !privateOrAuthority(text) &&
    !scoped.test(text) && !otherSource.test(text) && !/(?:仅当|若|否则|除非|随后|此外|上述|前述|以上|后者|前者|后一条|前一条|其余|这条|前提|取决于)/u.test(text)
}

// Compare short attribute settings only when the subject survives intact.
// A change in a name or an arbitrary one-character delta is not a value.
function sameSlot(a, b) {
  const attribute = /^(?:请)?(?:将|把)?(\p{Script=Han}{4,30}?)(?:设为|定为|选用|采用|使用|做成|改成|设置为|换成|选|用|按)(\p{Script=Han}{1,5})$/u
  const left = attribute.exec(a)
  const right = attribute.exec(b)
  if (left && right && left[1] === right[1]) return true
  const criterion = /^(?:请)?按\p{Script=Han}{1,3}(整理|排列|排序|分组)(\p{Script=Han}{4,30})$/u
  if (criterion.test(a) && criterion.test(b) && a.replace(criterion, '$1$2') === b.replace(criterion, '$1$2')) return true
  const slots = [/(?:星期|周)[一二三四五六日天]/gu, /开头|末尾|首位|末位|最前|最后/gu]
  return slots.some(slot => a.replace(slot, '#') === b.replace(slot, '#'))
}

// The time of an action can move. Keep the rest of the draft accountable
// to the source, including each independent clause.
function accounted(source, target) {
  if (![...anchors(source)].some(s => target.includes(s))) return false
  if (source.includes(target) || sameSlot(source, target)) return true
  const schedule = /安排|着手|妥当|(?:开始|结束)(?=[以之]?[前后])|[以之]?[前后]|上午|下午|午后|清晨|傍晚|立即|马上|起来$|[请在先再将把就才于的了要需应得等]/gu
  const core = s => s.replace(/([早午晚])饭过?/gu, '$1餐').replace(schedule, '')
  const clauses = target.split(/[,，]/u)
  if (clauses.length > 2 || clauses.some(c => core(c).length < 2)) return false
  if (clauses.length === 2 && !/[,，]/u.test(source) && !/[前后]$/u.test(clauses[0])) return false
  // Accept a rephrased event only if each sentence has an event slot.
  // Do not discard an extra precondition or a wait instruction.
  if (/^(?:开始|结束)\p{Script=Han}{2,4}[以之]?[前后]$/u.test(clauses[0]) && clauses.length === 2) {
    if (!/等\p{Script=Han}{2,4}(?:开始|结束)再/u.test(source)) return false
    clauses.shift()
  }
  const remaining = [...core(source)]
  const action = clauses.map(core).join('')
  for (const c of action) {
    const i = remaining.indexOf(c)
    if (i < 0) return false
    remaining.splice(i, 1)
  }
  return action.length >= 4
}

function aligned(source, target) {
  if (!independent(target) || protectedText.test(target) || ids(source) !== ids(target)) return false
  const protectedContext = /无权|权限|审|批(?!号|次)|(?<!标|展|便|书|吊)签|核准|获准|同意|许可|放行|确认|方可|才可|经由|经手|要求|提出|提到|表示|嘱咐|说|建议|取决|出自|负责|转达|并|且|以及|另外|同时|保留|留存|由|等待|先等|稍等|暂缓|暂停/u
  if (protectedContext.test(target)) return false
  if (/^只有[^，。]{2,32}，才可以?/u.test(source) && source.endsWith(target)) return true
  if (protectedContext.test(source)) return false
  const clauses = text => text.slice(0, -1).split(/[。；;]/u)
  const a = clauses(source)
  const b = clauses(target)
  return a.length === b.length && a.every((part, i) => accounted(part.replaceAll(' ', ''), b[i].replaceAll(' ', '')))
}

export function alignments(users, draft, prose, { compact, clearSource }) {
  if (users.length !== 1 || users[0].length > 1600 || privateOrAuthority(users[0])) return
  const owner = users[0].replaceAll('\r\n', '\n')
  const text = owner.replace(goal, '')
  if (!plainGoal(owner, text)) return
  const source = text.split('\n').map(line => line.replace(listItem, ''))
  if (source.length > 8 || !source.every(independent)) return
  const lines = draft.split('\n')
  if (/^\s*(?:\x60{3,}|~{3,}|>)/mu.test(draft)) return
  const context = draft.normalize('NFKC').replace(/[\x60*_~\p{Cf}]/gu, '')
  if (scoped.test(context) || qualified.test(context) || otherSource.test(context)) return
  const keys = lines.map(compact)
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
    if (value === target || value.replace(/之([前后])/gu, '$1') === target.replace(/之([前后])/gu, '$1')) continue
    if (![2, 4, 8].includes(prose.get(i)) || !aligned(value, target)) return
    const boundary = s => !s || (prefix && listItem.test(s)) || /^## \d+[.、]/u.test(s)
    if (!boundary(lines[i - 1]) || !boundary(lines[i + 1])) return
    if (!clearSource(lines, compact(value))) return
    const id = 'p' + (edits.size + 1)
    pairs[id] = { source: 'u1', row: row + (text === owner ? 1 : 2), line: 'd' + (i + 1) }
    edits.set(id, { index: i, value: prefix + value })
  }
  return edits.size ? { pairs, edits } : undefined
}
