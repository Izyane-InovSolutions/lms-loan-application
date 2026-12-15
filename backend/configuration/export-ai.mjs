// UI/server vocabulary only. No database, environment loader, or service requests.
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { AI_CONNECTIONS, AI_MODEL_PROVIDERS, OCR_ENGINES } from '../../frontend/src/domain/aiProviders.js'
const value = { connections: AI_CONNECTIONS, providers: AI_MODEL_PROVIDERS, ocr: OCR_ENGINES }
const file = fileURLToPath(new URL('./ai-vocabulary.json', import.meta.url))
const text = JSON.stringify(value, null, 2) + '\n'
if (process.argv.includes('--check')) {
  if (fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n') !== text) throw new Error('AI vocabulary differs from Node; regenerate it.')
} else fs.writeFileSync(file, text)
