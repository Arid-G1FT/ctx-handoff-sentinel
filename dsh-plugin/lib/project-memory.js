import { projectScope } from './project-scope.js'
import { lstat, mkdir, open, realpath, unlink } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, join, relative, resolve } from 'node:path'
import { localAbsolute, privateDirectory, readRecord, writeResult } from './card-host.js'
import { failure, privateOrAuthority, success } from './session-card.js'

export const defaultMemoryDir = join(homedir(), '.ctx-guard-dsh-memory')
const fileLimit = 256 * 1024
const validKey = /^[a-z0-9][a-z0-9_.-]{0,63}$/u
const maxEntries = 128
const maxRevisions = 8

async function statOf(path) {
  try {
    return await lstat(path)
  } catch (error) {
    if (error.code !== 'ENOENT') throw error
    return null
  }
}

async function findRepository(start) {
  for (let dir = start; ; dir = dirname(dir)) {
    const marker = join(dir, '.git')
    const stat = await statOf(marker)
    if (stat !== null) return { dir, marker, stat }
    if (dir === dirname(dir)) return null
  }
}


function parseRequest(input) {
  const [, verb, argument = ''] = /^(\S+)(?:\s+([\s\S]+))?$/u.exec(input) ?? []
  if (verb === 'list' && argument === '') return { verb }
  if (verb === 'find' && argument.length > 0 && argument.length <= 200) return { verb, term: argument.toLowerCase() }
  if (verb === 'save') {
    const [, key, raw] = /^(\S+)\s+([\s\S]+)$/u.exec(argument) ?? []
    const fact = raw?.trim()
    if (validKey.test(key ?? '') && fact && Buffer.byteLength(fact) <= 4096) return { verb, key, fact }
  }
  if (['read', 'revoke', 'delete'].includes(verb) && validKey.test(argument)) return { verb, key: argument }
  return null
}

function loadEntries(record, scope) {
  if (record === null) return []
  if (record.version !== 1 || record.scope !== scope || !Array.isArray(record.entries) || record.entries.length > maxEntries) {
    throw new Error('Invalid project memory file')
  }
  const keys = new Set()
  for (const entry of record.entries) {
    if (!validKey.test(entry?.key ?? '') || keys.has(entry.key) || typeof entry.revoked !== 'boolean' ||
        !Array.isArray(entry.revisions) || entry.revisions.length > maxRevisions ||
        (entry.revoked ? entry.revisions.length !== 0 : entry.revisions.length === 0) ||
        entry.revisions.some((rev) => typeof rev?.fact !== 'string' || !rev.fact || Buffer.byteLength(rev.fact) > 4096 ||
          typeof rev.source?.session !== 'string' || typeof rev.source.command !== 'string' || !Number.isSafeInteger(rev.source.seq))) {
      throw new Error('Invalid project memory entry')
    }
    keys.add(entry.key)
  }
  return record.entries
}

function describeEntry(entry) {
  return `${entry.key} · ${entry.revoked ? '已撤销' : `${entry.revisions.length} 版${entry.revisions.length > 1 ? ' · 冲突待确认' : ''}`}`
}

function query(entries, request) {
  if (request.verb === 'read') {
    const entry = entries.find((row) => row.key === request.key)
    if (entry === undefined || entry.revoked) return failure('此项目分支无可用的该条记忆。')
    const lines = entry.revisions.map(({ fact, source }, index) => `- 第 ${index + 1} 版 · ${source.session}/${source.command} #${source.seq}\n  ${JSON.stringify(fact)}`)
    return success(`项目事实 · ${describeEntry(entry)}（只供查阅，由当前授权决定操作）\n${lines.join('\n')}`)
  }
  const rows = request.verb === 'list' ? entries : entries.filter((entry) => !entry.revoked &&
    (entry.key.includes(request.term) || entry.revisions.some((rev) => rev.fact.toLowerCase().includes(request.term))))
  return success(rows.length === 0 ? '此项目分支没有匹配的项目记忆。' : rows.map(describeEntry).join('\n'))
}

function mutate(entries, request, source) {
  const { key, fact, verb } = request
  const entry = entries.find((row) => row.key === key)
  if (verb === 'save') {
    if (entry?.revoked) return failure('此键已撤销。若用户明确决定另记新事实，请使用新键或先删除旧条目。')
    if (entry?.revisions.some((rev) => rev.fact === fact)) return success('已存在相同项目事实。')
    if (entry === undefined && entries.length >= maxEntries || entry?.revisions.length >= maxRevisions) {
      return failure('项目记忆达到条目或修订上限。')
    }
    if (entry === undefined) entries.push({ key, revoked: false, revisions: [{ fact, source }] })
    else entry.revisions.push({ fact, source })
    return success(entry === undefined ? '已记入本地项目事实。' : '已保存新修订，前后内容有冲突待确认。')
  }
  if (entry === undefined) return failure('此项目分支无此项目记忆。')
  if (verb === 'delete') {
    entries.splice(entries.indexOf(entry), 1)
    return success('已从 Guard 本地项目记忆移除该条目。')
  }
  entry.revoked = true
  entry.revisions = []
  return success('已撤销；此键保留撤销状态。')
}

export async function executeMemory(directory, session, invocation, input, source) {
  const request = parseRequest(input)
  if (request === null) return failure('用法：`/guard memory save <key> <事实> | list | find <词> | read <key> | revoke <key> | delete <key>`')
  if (request.verb === 'save' && (privateOrAuthority(request.key) || privateOrAuthority(request.fact))) {
    return failure('项目记忆只收项目事实。请移除敏感信息和授权内容。')
  }
  if (source === null || invocation.signal?.aborted === true || !localAbsolute(directory)) {
    return failure('项目记忆需要主会话的真实用户命令和本地数据目录。')
  }
  try {
    const scope = projectScope(session)
    if (scope === null) return failure('项目记忆需要可核实的本地 Git 项目和活动分支。')
    const root = resolve(directory)
    const parent = dirname(root)
    if (parent === root || relative(parent, await realpath(parent)) !== '' || await findRepository(parent) !== null) {
      return failure('项目记忆目录必须在仓库之外，且路径须为本地真实目录。')
    }
    const filename = `${scope}.json`
    const path = join(root, filename)
    const mutating = ['save', 'revoke', 'delete'].includes(request.verb)
    if (await statOf(root) === null) {
      if (request.verb !== 'save') return mutating ? failure('此项目分支无此项目记忆。') : query([], request)
      await mkdir(root, { mode: 0o700 }).catch((error) => { if (error.code !== 'EEXIST') throw error })
    }
    if (!await privateDirectory(root) || await findRepository(root) !== null) throw new Error('Invalid project memory path')
    if (!mutating) {
      const entries = loadEntries(await readRecord(path, fileLimit), scope)
      return projectScope(session) === scope ? query(entries, request) : failure('查询期间项目或分支已改变。')
    }
    const lockPath = join(root, `.${scope}.lock`)
    const lock = await open(lockPath, 'wx', 0o600)
    try {
      const prior = await readRecord(path, fileLimit)
      const entries = loadEntries(prior, scope)
      const before = JSON.stringify(entries)
      const result = mutate(entries, request, source)
      if (invocation.signal?.aborted === true || projectScope(session) !== scope) return failure('命令取消或项目分支已改变。')
      if (result.kind === 'success' && JSON.stringify(entries) !== before) {
        const record = { version: 1, scope, entries }
        if (Buffer.byteLength(JSON.stringify(record)) > fileLimit) return failure('本地项目记忆达到文件大小上限。')
        await writeResult(root, filename, record)
      }
      return result
    } finally {
      await lock.close().catch(() => {})
      await unlink(lockPath).catch(() => {})
    }
  } catch {
    return failure('Guard 本地项目记忆不可用或正被另一条命令使用。')
  }
}
