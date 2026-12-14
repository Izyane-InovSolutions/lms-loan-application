// Preloaded (node --import) by tests/golden when recording an exporter's output.
//
// The exporters (backend/**/export*.mjs) write JSON files next to themselves. This hook turns
// every fs.writeFileSync into a capture, so nothing on disk changes, and on exit writes
// {path relative to the repository root: text} to the file named by GOLDEN_WRITES.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { syncBuiltinESMExports } from 'node:module'

const target = process.env.GOLDEN_WRITES
if (!target) throw new Error('GOLDEN_WRITES is not set')
const root = process.cwd()
const realWrite = fs.writeFileSync
const captured = {}
fs.writeFileSync = (file, data) => {
  const absolute = file instanceof URL ? fileURLToPath(file) : path.resolve(String(file))
  const relative = path.relative(root, absolute).split(path.sep).join('/')
  captured[relative] = typeof data === 'string' ? data : Buffer.from(data).toString('utf8')
}
syncBuiltinESMExports()
process.on('exit', () => realWrite(target, JSON.stringify(captured)))
