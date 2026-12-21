import { createHash, randomUUID } from 'node:crypto'
import { constants } from 'node:fs'
import { lstat, open, realpath, rename, unlink } from 'node:fs/promises'
import { isAbsolute, join, relative, resolve } from 'node:path'
import { reconcile } from './task-card.js'

const INPUT_LIMIT = 256 * 1024
const RESULT_LIMIT = 1024 * 1024
const SCOPE_KEYS = ['project', 'task', 'branch']
const TARGET_KEYS = ['version', 'snapshot', 'config', 'range']
const present = (value) => typeof value === 'string' && value.trim().length > 0
const windows = process.platform === 'win32'

export function localAbsolute(path) {
  return present(path) && isAbsolute(path) && (!windows || /^[a-z]:[\\/]/i.test(path))
}

export async function privateDirectory(path) {
  const stat = await lstat(path)
  return stat.isDirectory() && relative(path, await realpath(path)) === '' &&
    // Windows directory ACLs are set by the trusted profile operator.
    (windows || (stat.uid === process.getuid() && (stat.mode & 0o077) === 0))
}

function regularFile(stat, limit) {
  return stat.isFile() && stat.nlink === 1 && stat.size <= limit
}

async function fileStat(path) {
  try {
    return await lstat(path)
  } catch (error) {
    if (error.code === 'ENOENT') return null
    throw error
  }
}

export async function readRecord(path, limit) {
  const before = await fileStat(path)
  if (before === null) return null
  if (!regularFile(before, limit)) throw new Error('Invalid task card file')
  const file = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0))
  try {
    const after = await file.stat()
    if (!regularFile(after, limit) || before.dev !== after.dev || before.ino !== after.ino) {
      throw new Error('Invalid task card file')
    }
    const buffer = Buffer.alloc(limit + 1)
    let size = 0
    while (size < buffer.length) {
      const { bytesRead } = await file.read(buffer, size, buffer.length - size, size)
      if (bytesRead === 0) break
      size += bytesRead
    }
    if (size > limit) throw new Error('Task card file too large')
    const value = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, size)))
    if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid record')
    return value
  } finally {
    await file.close()
  }
}

export async function writeResult(dir, filename, report) {
  const path = join(dir, filename)
  const existing = await fileStat(path)
  if (existing !== null && !regularFile(existing, RESULT_LIMIT)) throw new Error('Invalid task card result')
  const value = JSON.stringify(report)
  if (Buffer.byteLength(value) > RESULT_LIMIT) throw new Error('Task card result too large')
  const tmp = join(dir, `.task-card-${randomUUID()}.tmp`)
  const file = await open(tmp, 'wx', 0o600)
  try {
    try {
      await file.writeFile(value, 'utf8')
      await file.sync()
    } finally {
      await file.close()
    }
    await rename(tmp, path)
  } finally {
    await unlink(tmp).catch(() => {})
  }
}

export async function reconcileTaskCard(root, session, eventId) {
  const id = session?.id
  const cwd = session?.header?.cwd
  if (!localAbsolute(root) || !localAbsolute(cwd) || typeof id !== 'string' ||
      !/^[a-z\d_-]{1,128}$/i.test(id) || /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])$/i.test(id)) return null
  try {
    root = resolve(root)
    const dir = join(root, id)
    if (!await privateDirectory(root) || !await privateDirectory(dir)) return null
    const read = (name) => readRecord(join(dir, name + '.json'), INPUT_LIMIT).catch(() => null)
    const current = await read('current')
    if (!localAbsolute(current?.workspace) || relative(cwd, current.workspace) !== '' ||
        !SCOPE_KEYS.every((key) => present(current.scope?.[key])) ||
        !present(current.target?.version)) return null
    const event = eventId === undefined ? null : { kind: 'compact', id: eventId }
    let filename = 'manual.json'
    let lockPath
    if (event !== null) {
      const key = JSON.stringify([id, ...SCOPE_KEYS.map((key) => current.scope[key]),
        ...TARGET_KEYS.map((key) => current.target[key]), eventId])
      filename = `auto-${createHash('sha256').update(key).digest('hex')}.json`
      const path = join(dir, `.${filename}.lock`)
      const lock = await open(path, 'wx', 0o600)
      lockPath = path
      await lock.close().catch(() => {})
    }
    try {
      if (event !== null && (await readRecord(join(dir, filename), RESULT_LIMIT))?.automatic === 'checked') return null
      const [card, observed, receipts] = await Promise.all(['card', 'observed', 'receipts'].map(read))
      const matches = event === null || (observed?.event?.kind === event.kind && observed.event.id === event.id)
      const result = reconcile(current, card, matches ? observed : null, receipts ?? {})
      const automatic = event === null ? 'unverified-by-manual' : matches ? result.status : 'unverified'
      await writeResult(dir, filename, { event, automatic, result })
      if (event !== null) return null
      return {
        filename,
        counts: result.counts,
        blocked: result.steps.filter((step) => step.state === 'blocked').length,
        needsReview: result.status !== 'checked' || result.steps.some((step) => step.state === 'pending') ||
          result.counts.unverifiable > 0,
      }
    } finally {
      if (lockPath !== undefined) await unlink(lockPath).catch(() => {})
    }
  } catch {
    // A path/parse/permission error must not print private names or task data.
    return null
  }
}
