// Harness launcher: record the native PID (Git Bash's $! may refer to a wrapper on Windows).
// The reference server and its working directory remain unchanged.
import fs from 'node:fs'
import { fileURLToPath, pathToFileURL } from 'node:url'

const slot = process.env.PARITY_SLOT || '0'
if (!/^\d+$/.test(slot)) throw new Error('Invalid parity slot')
fs.writeFileSync(fileURLToPath(new URL(`.run/slot-${slot}/node.native.pid`, import.meta.url)), String(process.pid))
await import(pathToFileURL(process.argv[2]).href)
