import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

test('built plugin embeds pinned renderers and keeps only SDK imports external', async () => {
  const source = await readFile(new URL('../desktop/plugin.js', import.meta.url), 'utf8')
  assert.match(source, /renderAsync/)
  assert.match(source, /SheetNames/)
  assert.match(source, /from "@hermes\/plugin-sdk"/)
  assert.match(source, /from "react\/jsx-runtime"/)
  assert.ok(!source.includes("from 'docx-preview'"))
  assert.ok(!source.includes("from 'xlsx'"))
  assert.ok(!source.includes('https://cdnjs.cloudflare.com'))
  assert.ok(!source.includes('https://unpkg.com'))
  assert.ok(!source.includes('https://cdn.jsdelivr.net'))
})

test('XLSX preview bounds expansion of malicious and oversized declared ranges', async () => {
  const source = await readFile(new URL('../desktop/plugin.src.js', import.meta.url), 'utf8')
  assert.match(source, /sheetRows:\s*MAX_PREVIEW_ROWS/)
  assert.match(source, /MAX_PREVIEW_SHEETS = 32/)
  assert.match(source, /MAX_PREVIEW_ROWS = 1000/)
  assert.match(source, /MAX_PREVIEW_COLUMNS = 200/)
  assert.match(source, /const bounds = previewBounds\(ws\['!ref'\], XLSX\.utils\.decode_range\)/)
  assert.match(source, /for \(let r = bounds\.startRow; r <= bounds\.endRow; r\+\+\)/)
  assert.match(source, /for \(let c = bounds\.startColumn; c <= bounds\.endColumn; c\+\+\)/)
  assert.match(source, /Preview limited to/)
})

test('range bounding caps a full-sheet reference without constructing an unbounded grid', async () => {
  const source = await readFile(new URL('../desktop/plugin.src.js', import.meta.url), 'utf8')
  const fnText = source.slice(source.indexOf('function previewBounds'), source.indexOf('\nfunction fmtSize'))
  const { default: vm } = await import('node:vm')
  const previewBounds = vm.runInNewContext(`(() => { const MAX_PREVIEW_ROWS = 1000, MAX_PREVIEW_COLUMNS = 200; return (${fnText.replace('function previewBounds', 'function')}) })()`)
  const b = previewBounds('A1:XFD1048576', () => ({ s: { r: 0, c: 0 }, e: { r: 1048575, c: 16383 } }))
  assert.deepEqual({ startRow: b.startRow, endRow: b.endRow, startColumn: b.startColumn, endColumn: b.endColumn, truncated: b.truncated },
    { startRow: 0, endRow: 999, startColumn: 0, endColumn: 199, truncated: true })
})

test('PDFs render with the bundled pdf.js on the page thread, not a sandboxed frame', async () => {
  const source = await readFile(new URL('../desktop/plugin.src.js', import.meta.url), 'utf8')
  assert.match(source, /from 'pdfjs-dist\/build\/pdf\.min\.mjs'/)
  assert.match(source, /globalThis\.pdfjsWorker = pdfWorker/)
  assert.ok(!/iframe', \{[^}]*application\/pdf|sandbox: ''/.test(source), 'no sandboxed PDF frame (it drew a blank page)')
  const bundle = await readFile(new URL('../desktop/plugin.js', import.meta.url), 'utf8')
  assert.ok(!bundle.includes("from 'pdfjs-dist"), 'pdf.js is bundled, not imported at runtime')
  assert.match(bundle, /WorkerMessageHandler/)
})

test('README names the renderer versions that package.json pins', async () => {
  const readme = await readFile(new URL('../README.md', import.meta.url), 'utf8')
  const { dependencies } = JSON.parse(await readFile(new URL('../package.json', import.meta.url), 'utf8'))
  for (const [name, spec] of Object.entries(dependencies)) {
    const version = spec.match(/(\d+\.\d+\.\d+)(?:\.tgz)?$/)[1]
    assert.ok(readme.includes(`\`${name}\` ${version}`), `README must name ${name} ${version}`)
  }
})

async function loadFallback() {
  const source = await readFile(new URL('../desktop/plugin.src.js', import.meta.url), 'utf8')
  const fnText = source.slice(source.indexOf('function pdfFallback'), source.indexOf('\nfunction readFile'))
  const { default: vm } = await import('node:vm')
  return vm.runInNewContext(`(${fnText.replace('function pdfFallback', 'function')})`)
}

test('a PDF that cannot be drawn falls back to the original on this computer', async () => {
  const pdfFallback = await loadFallback()
  assert.equal(pdfFallback('', 3, 'C:\\share\\a.pdf'), null)
  const opened = pdfFallback('Invalid PDF structure.', 0, 'C:\\share\\a.pdf')
  assert.equal(opened.action, 'open')
  assert.equal(opened.target, 'C:\\share\\a.pdf')
  assert.match(opened.message, /Invalid PDF structure/)
  const empty = pdfFallback('', 0, '/Volumes/share/a.pdf')
  assert.equal(empty.action, 'open')
  assert.match(empty.message, /no pages/)
})

test('without a local path the fallback offers the path instead', async () => {
  const pdfFallback = await loadFallback()
  const copy = pdfFallback('Password required', 0, null)
  assert.equal(copy.action, 'copy')
  assert.equal(copy.target, undefined)
  assert.match(copy.message, /no local path/)
})
