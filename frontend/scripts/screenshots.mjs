// Capturas de escritorio y móvil de cada pantalla contra el mock.
// Uso: npm run dev (en otra terminal) y luego: node scripts/screenshots.mjs [salida] [tema]
import { createRequire } from 'node:module'
const { chromium, devices } = createRequire(import.meta.url)('playwright')
import { mkdirSync } from 'node:fs'

const BASE = process.env.BASE_URL ?? 'http://localhost:5173'
const OUT = process.argv[2] ?? 'shots'
const THEMES = (process.argv[3] ?? 'graphite').split(',')
const SCALE = Number(process.env.SCALE ?? 1)
mkdirSync(OUT, { recursive: true })

const pages = [
  ['login', '/login', null],
  ['nodos', '/nodos', 'table'],
  ['nodo-serie', '/nodos/lab-a-env-001?vista=serie&rango=48h', '.chart canvas'],
  ['nodo-serie-obs', '/nodos/lab-a-env-001?vista=serie&rango=48h&obs=12007311', '.reading'],
  ['nodo-integridad', '/nodos/enose-01?vista=integridad', '.tape'],
  ['nodo-recepciones', '/nodos/lab-a-env-001?vista=recepciones', 'tbody tr:visible, .rows li:visible'],
  ['nodo-exportar', '/nodos/lab-a-env-001?vista=exportar', 'form'],
  ['integridad', '/integridad', '.tape'],
  ['evidencia', '/evidencia', 'tbody tr:visible, .rows li:visible'],
  ['crudo-conflicto', '/evidencia/48029246', '.code'],
  ['crudo-utf8', '/evidencia/9000000000003', '.code'],
  ['nodo-nuevo', '/nodos/nuevo', 'form'],
  ['tipos', '/tipos', '.panel'],
  ['tipo-nuevo', '/tipos/nuevo?de=generic-env', 'textarea'],
  ['nodo-sin-datos', '/nodos/lab-a-env-003', '.notice'],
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
    await page.goto(`${BASE}/login`)
    await page.waitForSelector('#email')
    if (label === 'desktop' || theme === THEMES[0]) await page.screenshot({ path: `${OUT}/${theme}-${label}-login.png`, fullPage: true })
    await page.fill('#email', 'operador@lab-a.example')
    await page.fill('#password', 'demo')
    await page.click('button[type=submit]')
    await page.waitForURL('**/nodos')
    for (const [name, path, sel] of pages.slice(1)) {
      await page.goto(`${BASE}${path}`)
      if (sel) await page.waitForSelector(sel, { timeout: 15000 }).catch(() => errors.push(`${label} ${name}: no apareció ${sel}`))
      await page.waitForTimeout(700)
      if (name === 'nodo-exportar') {
        await page.click('button[type=submit]')
        await page.waitForSelector('.notice--ok, .notice--bad', { timeout: 15000 }).catch(() => errors.push(`${label} export: sin verificación`))
      }
      await page.screenshot({ path: `${OUT}/${theme}-${label}-${name}.png`, fullPage: true })
    }
    await ctx.close()
  }
}
await browser.close()
console.log(errors.length ? `ERRORES:\n${errors.join('\n')}` : 'sin errores de consola')
