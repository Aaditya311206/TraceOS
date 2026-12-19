// Observe the production page without changing the application bundle.
import { chromium } from '@playwright/test'
import { writeFileSync, readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { once } from 'node:events'

const [url, sid, mode, out, seconds] = process.argv.slice(2)
const browser = await chromium.launch({ executablePath: process.env.TRACEOS_CHROME || '/usr/bin/google-chrome' })
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } })
  page.setDefaultTimeout(15000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(id => {
    localStorage.setItem('traceos:source', id)
    const audit = window.audit = { opens: [], samples: [], cursors: [], draws: [], urls: [] }
    const now = () => performance.now()
    window.EventSource = class extends EventSource {
      constructor(...args) {
        super(...args)
        window.stream = this
        audit.urls.push(args[0])
        this.addEventListener('open', () => audit.opens.push(now()))
        this.addEventListener('telemetry', e => {
          audit.cursors.push(Number(e.lastEventId))
          const r = JSON.parse(e.data)
          if (r.type === 'sample' && r.scope === 'process') audit.samples.push([now(), r.ts_ns])
        })
      }
    }
    const clear = CanvasRenderingContext2D.prototype.clearRect
    CanvasRenderingContext2D.prototype.clearRect = function (...args) {
      const label = this.canvas.closest?.('[role="img"]')?.ariaLabel
      if (label && document.visibilityState === 'visible' && this.canvas.getBoundingClientRect().top < innerHeight)
        audit.draws.push([now(), label, audit.samples.length])
      return clear.apply(this, args)
    }
  }, sid)
  await page.goto(url + (mode === 'timeline' ? '/#timeline' : '/#live'))
  if (mode === 'timeline') {
    const preview = page.getByText(/5,000 plotted events of .*matching.*narrow/)
    await preview.waitFor()
    await page.waitForFunction(() => audit.draws.some(r => r[1].includes('timeline')))
    const ms = await page.evaluate(() => new Promise(resolve =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve(performance.now())))))
    const download = page.waitForEvent('download')
    await page.getByRole('link', { name: 'Raw capture' }).click()
    const bytes = readFileSync(await (await download).path())
    writeFileSync(out, JSON.stringify({ ms, preview: await preview.textContent(), bytes: bytes.length,
      sha256: createHash('sha256').update(bytes).digest('hex'), errors }))
  } else {
    await page.waitForFunction(() => audit.samples.length && audit.draws.some(d => d[1].includes('memory')))
    console.log('ready')
    if (mode === 'resume') {
      await page.waitForTimeout(1400)
      await page.evaluate(() => {
        audit.cut = performance.now()
        audit.before = audit.samples.length
        // Close the real connection. Notify the app using the browser's CLOSED error path.
        stream.close()
        stream.dispatchEvent(new Event('error'))
      })
      await page.waitForFunction(() => audit.opens.length >= 2 && audit.samples.length > audit.before)
      await page.waitForTimeout(Number(seconds)*1000)
      await page.screenshot({ path: out + '.png' })
    } else {
      await once(process.stdin, 'data')
      process.stdin.pause()
    }
    const data = await page.evaluate(() => ({...audit, origin: performance.timeOrigin, end: performance.now()}))
    writeFileSync(out, JSON.stringify({...data, errors, version: browser.version()}))
  }
  if (errors.length) throw Error(errors.join(', '))
} finally { await browser.close() }
