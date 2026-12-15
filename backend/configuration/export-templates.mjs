// Read immutable template vocabulary/starting wording, without importing any server module.
// The server's starting wording (placeholders, earlierBodies) came from Node's api/_lib/templates.js,
// retired with Node: it is carried over from the committed file, frozen against
// backend/tests/golden/fixtures/test_template_helpers.json. The rest still comes from src/domain.
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { TEMPLATE_KINDS, MERGE_FIELDS, SIGNATURE_FIELD } from '../../frontend/src/domain/templates.js'
const file = fileURLToPath(new URL('./template-vocabulary.json', import.meta.url))
const { placeholders, earlierBodies } = JSON.parse(fs.readFileSync(file, 'utf8'))
const value = { kinds: TEMPLATE_KINDS, fields: MERGE_FIELDS, signatureField: SIGNATURE_FIELD, placeholders, earlierBodies }
const text = JSON.stringify(value, null, 2) + '\n'
if (process.argv.includes('--check')) {
  if (fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n') !== text) throw new Error('Template vocabulary differs from Node; regenerate it.')
} else fs.writeFileSync(file, text)
