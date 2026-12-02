// Capturas de escritorio y móvil de cada pantalla contra la API real (la demo de infra/demo).
// Uso: docker compose -f infra/demo/docker-compose.demo.yml up -d --build
//      node scripts/screenshots.mjs [salida] [temas]       (temas: graphite,paper)
// Variables: BASE_URL (http://localhost:8080), DEMO_EMAIL, DEMO_PASSWORD, SCALE.
import { createRequire } from 'node:module'
import { mkdirSync } from 'node:fs'
const { chromium, devices } = createRequire(import.meta.url)('playwright')

const BASE = process.env.BASE_URL ?? 'http://localhost:8080'
const EMAIL = process.env.DEMO_EMAIL ?? 'demo@lab.example.org'
const PASSWORD = process.env.DEMO_PASSWORD ?? 'demo-metrologia'
const OUT = process.argv[2] ?? 'shots'
const THEMES = (process.argv[3] ?? 'graphite').split(',')
const SCALE = Number(process.env.SCALE ?? 1)
mkdirSync(OUT, { recursive: true })

// Los identificadores salen de la propia API: las capturas muestran evidencia real, no inventada.
async function api(path, token) {
  const res = await fetch(`${BASE}/api/v1${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) throw new Error(`${path}: ${res.status}`)
  return res.json()
}
const login = await fetch(`${BASE}/api/v1/auth/login`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: EMAIL, password: PASSWORD }),
}).then((r) => r.json())
const token = login.access_token
const raw = async (q) => (await api(`/raw-messages?limit=1&${q}`, token)).items[0]?.raw_message_id
const conflict = await raw('classification=IDENTITY_CONFLICT')
const badUtf8 = (await api('/raw-messages?limit=50&validation_status=REJECTED', token)).items.find((r) => r.rejection_code === 'INVALID_UTF8')?.raw_message_id
const obs = (await api('/nodes/sim-env-01/observations?limit=1&order=asc&boot_counter=0&from_sequence=49', token)).items[0]?.observation_id

const pages = [
  ['nodos', '/nodos', 'table:visible, .rows li:visible'],
  ['nodo-serie', '/nodos/sim-env-01?vista=serie&rango=1h', '.chart canvas'],
  ['nodo-serie-obs', `/nodos/sim-env-01?vista=serie&rango=1h&obs=${obs}`, '.reading'],
  ['nodo-integridad', '/nodos/sim-env-04?vista=integridad', '.tape'],
  ['nodo-integridad-hueco', '/nodos/sim-env-01?vista=integridad', '.tape'],
  ['nodo-recepciones', '/nodos/sim-env-01?vista=recepciones', 'tbody tr:visible, .rows li:visible'],
  ['nodo-exportar', '/nodos/sim-env-02?vista=exportar', 'form'],
  ['integridad', '/integridad', '.tape'],
  ['evidencia', '/evidencia', 'tbody tr:visible, .rows li:visible'],
  ['crudo-conflicto', `/evidencia/${conflict}`, '.code'],
  ['crudo-utf8', `/evidencia/${badUtf8}`, '.code'],
  ['nodo-nuevo', '/nodos/nuevo', 'form'],
  ['tipos', '/tipos', '.panel'],
  ['tipo-nuevo', '/tipos/nuevo?de=generic-env', 'textarea'],
  ['nodo-sin-datos', '/nodos/sim-env-05', '.notice'],
]

const browser = await chromium.launch()
const errors = []
for (const theme of THEMES) {
  for (const [label, ctxOpts] of [
    ['desktop', { viewport: { width: 1440, height: 900 }, deviceScaleFactor: SCALE }],
    ['mobile', { ...devices['iPhone 13'] }],
  ]) {
    const ctx = await browser.newContext({ ...ctxOpts, colorScheme: theme === 'paper' ? 'light' : 'dark' })
    await ctx.addInitScript((t) => localStorage.setItem('theme', t), theme)
    const page = await ctx.newPage()
    page.on('console', (m) => m.type() === 'error' && errors.push(`${label} ${page.url()}: ${m.text()}`))
    page.on('pageerror', (e) => errors.push(`${label} ${page.url()}: ${e.message}`))
    page.on('response', (r) => r.url().includes('/api/') && r.status() >= 400 && errors.push(`${label} ${r.status()} ${r.url()}`))
    await page.goto(`${BASE}/login`)
    await page.waitForSelector('#email')
    await page.screenshot({ path: `${OUT}/${theme}-${label}-login.png`, fullPage: true })
    await page.fill('#email', EMAIL)
    await page.fill('#password', PASSWORD)
    await page.click('button[type=submit]')
    await page.waitForURL('**/nodos')
    for (const [name, path, sel] of pages) {
      await page.goto(`${BASE}${path}`)
      if (sel) await page.waitForSelector(sel, { timeout: 15000 }).catch(() => errors.push(`${label} ${name}: no apareció ${sel}`))
      await page.waitForTimeout(900)
      if (name === 'nodo-exportar') {
        await page.click('button[type=submit]')
        await page.waitForSelector('.notice--ok, .notice--bad', { timeout: 30000 }).catch(() => errors.push(`${label} export: sin verificación`))
      }
      await page.screenshot({ path: `${OUT}/${theme}-${label}-${name}.png`, fullPage: true })
    }
    await ctx.close()
  }
}
await browser.close()
console.log(errors.length ? `ERRORES:\n${errors.join('\n')}` : 'sin errores de consola ni respuestas 4xx/5xx')
