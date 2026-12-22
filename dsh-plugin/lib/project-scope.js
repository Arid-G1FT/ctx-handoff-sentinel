import { createHash } from 'node:crypto'
import { closeSync, constants, fstatSync, lstatSync, openSync, readSync, realpathSync } from 'node:fs'
import { basename, dirname, join, relative, resolve } from 'node:path'
import { localAbsolute } from './card-host.js'

function boundedText(path) {
  const before = lstatSync(path, { throwIfNoEntry: false })
  if (!before?.isFile() || before.size > 4096) throw new Error('Invalid Git metadata')
  const fd = openSync(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0))
  try {
    const after = fstatSync(fd)
    if (!after.isFile() || before.ino !== after.ino || before.dev !== after.dev || after.size > 4096) {
      throw new Error('Invalid Git metadata')
    }
    const buffer = Buffer.alloc(4097)
    let size = 0
    while (size < buffer.length) {
      const read = readSync(fd, buffer, size, buffer.length - size, size)
      if (read === 0) break
      size += read
    }
    if (size > 4096) throw new Error('Invalid Git metadata')
    return new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, size)).trim()
  } finally {
    closeSync(fd)
  }
}

export function projectScope(session, { localDirectory = false, withBranch = false } = {}) {
  if (!localAbsolute(session.header?.cwd)) return null
  try {
    const cwd = realpathSync(session.header.cwd)
    let root = cwd
    while (true) {
      const marker = join(root, '.git')
      const stat = lstatSync(marker, { throwIfNoEntry: false })
      if (stat === undefined) {
        if (root === dirname(root)) {
          // Only the live handoff may use a confirmed non-repository cwd.
          // Errors, detached HEAD and malformed Git data never fall back.
          if (!localDirectory) return null
          const dir = lstatSync(cwd, { bigint: true })
          if (!dir.isDirectory() || dir.ino === 0n) return null
          return createHash('sha256').update(JSON.stringify([
            cwd, null, String(dir.dev), String(dir.ino), String(dir.birthtimeNs),
          ])).digest('hex')
        }
        root = dirname(root)
        continue
      }
      let git = marker
      if (stat.isFile()) {
        const pointer = /^gitdir: ([^\r\n]+)$/u.exec(boundedText(marker))?.[1]
        if (pointer === undefined) return null
        git = resolve(root, pointer)
        if (!localAbsolute(git) || relative(git, realpathSync(git)) !== '') return null
        const parent = dirname(git)
        const common = dirname(parent)
        // Only standard, reciprocal Git linked-worktree pointers are recognized.
        if (basename(parent) !== 'worktrees' || basename(common) !== '.git' ||
            relative(common, resolve(git, boundedText(join(git, 'commondir')))) !== '' ||
            relative(marker, resolve(git, boundedText(join(git, 'gitdir')))) !== '') return null
      } else if (!stat.isDirectory() || lstatSync(join(git, 'commondir'), { throwIfNoEntry: false }) !== undefined) {
        return null
      }
      const branch = /^ref: refs\/heads\/([^\r\n]+)$/u.exec(boundedText(join(git, 'HEAD')))?.[1]
      if (branch === undefined) return null
      const identity = lstatSync(git, { bigint: true })
      if (!identity.isDirectory() || identity.ino === 0n) return null
      const scope = createHash('sha256').update(JSON.stringify([
        root, branch, String(identity.dev), String(identity.ino), String(identity.birthtimeNs),
      ])).digest('hex')
      return withBranch ? {scope,branch} : scope
    }
  } catch {
    return null
  }
}
