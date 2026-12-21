import { privateOrAuthority } from './session-card.js'

// Only a single source message with a complete, independent instruction can
// supply text. Never splice a prefix, infer a date, or take prose from a model.
// A leading objective is optional. Only detach a simple noun phrase with
// an optional deliverable. An open-ended goal can qualify the next line.
const goal = /^(?:本轮)?目标[:：](?:整理|核对|汇总|检查|编写|制作)(?:本地|合成|测试|演示)?(?:[\p{Script=Han}]{0,4}(?:样品|产品|商品|项目|资料|文件|数据)的?)?(?:颜色|批次|版本)?(?:编号|清单|色号|报告|资料|文件|记录|数据|文档)(?:，(?:做|生成|整理|制作)一份(?:核对|检查|验收)?(?:清单|报告))?。\n/u
const scoped = /历史|引用|反例|示例|样例|举例|假设|例如|测试用例|翻译|改写|模拟|撤销|取消|失效|如[果下]|以下|仅供|除非|例外|不再|仅用于|不能执行|不要执行|上轮|旧版|否决|忽略|待确认|曾经|附加条件|补充条件|仅适用|^\s*>|\b(?:example|quote|history|unless|revoked)\b/imu
const qualified = /仅当|只有|须经|前提|示范|待批|未采纳|未采用|已否决|备选|候选|草案|弃用|未生效|不适用|演示用|禁止执行|不得执行|勿执行|尚未确认|被取消|忽略|旧方案|假如|^.{0,120}[：:] *$/mu
const compact = value => value.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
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

export function restoration(users, draft, prose, safeBan) {
  if (users.length !== 1 || users[0].length > 300 || privateOrAuthority(users[0])) return
  const source = users[0].replace(goal, '')
  const prefix = users[0].slice(0, users[0].length - source.length)
  if (scoped.test(prefix) || qualified.test(prefix) || /未|不|撤|禁|旧|待|签|批|许可|权限|操作|有效|限于|仅|本人|条件/u.test(prefix)) return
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
  if (rule.append) {
    if (matches.length || scoped.test(draft) || qualified.test(draft)) return
    const i = lines.findIndex(line => /^## 9[.、] *约束\s*$/u.test(line))
    if (i < 0 || ![...prose.values()].includes(9)) return
    return { index: i, value: lines[i] + '\n- ' + source, ref: { source: 'u1', line: null } }
  }
  if (matches.length !== 1) return
  const [i] = matches
  if (!(rule.restriction ? prose.get(i) === 9 : [2, 4, 8].includes(prose.get(i)))) return
  const line = lines[i]
  if (lines[i - 1] !== '' || lines[i + 1] !== '' || !rule.test(line)) return
  const context = lines.filter((_, j) => j !== i).join('\n')
  if (scoped.test(context) || qualified.test(context)) return
  const value = rule.quote?.test(line) ? '用户原话：「' + rule.replacement + '」' : rule.replacement
  return { index: i, value, ref: { source: 'u1', line: 'd' + (i + 1) } }
}
