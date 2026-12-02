// Falla si src/api/schema.d.ts no corresponde a backend/openapi.json (la fuente de verdad de la API).
// Uso: npm run api:check   ·   Para regenerar: npm run api:types
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const out = join(mkdtempSync(join(tmpdir(), 'api-types-')), 'schema.d.ts')
execFileSync(process.execPath, [join(root, 'node_modules/openapi-typescript/bin/cli.js'), join(root, '../backend/openapi.json'), '--empty-objects-unknown', '-o', out], { stdio: 'ignore' })
if (readFileSync(join(root, 'src/api/schema.d.ts'), 'utf8') !== readFileSync(out, 'utf8')) {
  console.error('src/api/schema.d.ts no corresponde a backend/openapi.json. Ejecuta: npm run api:types')
  process.exit(1)
}
console.log('Tipos de la API al día con backend/openapi.json')
