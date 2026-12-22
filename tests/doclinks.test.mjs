import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { docLink, secureLinks } from '../desktop/doclinks.mjs'

const BASE = 'http://localhost:5173/index.html#/drive'

test('only web and email links open, bookmarks stay inside the document', () => {
  assert.deepEqual(docLink('https://example.com/a', BASE), { kind: 'external', url: 'https://example.com/a' })
  assert.deepEqual(docLink('mailto:a@example.com', BASE), { kind: 'external', url: 'mailto:a@example.com' })
  assert.deepEqual(docLink('http://localhost:5173/index.html#Part%201', BASE), { kind: 'anchor', id: 'Part 1' })
  for (const bad of ['javascript:alert(1)', ' JaVaScRiPt:alert(1)', 'java\tscript:alert(1)', 'data:text/html,x', 'file:///etc/passwd',
    'vbscript:x', 'ms-word:ofe|u|x', 'other.docx', '//example.com', '', null]) assert.equal(docLink(bad, BASE), null, String(bad))
})

function anchor(href) {
  const attrs = { href, target: '_blank' }
  const on = {}
  return { attrs, on, style: {}, getAttribute: k => attrs[k] ?? null, setAttribute: (k, v) => { attrs[k] = v },
    removeAttribute: k => { delete attrs[k] }, addEventListener: (k, fn) => { on[k] = fn }, closest: () => null }
}

test('no anchor keeps an href and allowed ones go through the host', () => {
  const good = anchor('https://example.com/')
  const bad = anchor('javascript:alert(1)')
  const opened = []
  secureLinks({ querySelectorAll: () => [good, bad] }, BASE, url => opened.push(url))
  for (const a of [good, bad]) assert.ok(!('href' in a.attrs) && !('target' in a.attrs))
  assert.deepEqual(Object.keys(bad.on), [])
  let prevented = false
  good.on.click({ preventDefault: () => { prevented = true } })
  assert.ok(prevented)
  assert.deepEqual(opened, ['https://example.com/'])
})

test('the built plugin renders Word files without embedded HTML and secures links before attaching', async () => {
  const built = await readFile(new URL('../desktop/plugin.js', import.meta.url), 'utf8')
  const calls = built.match(/renderAsync\(data\.docx,[\s\S]*?target\.replaceChildren\(\.\.\.staging\.childNodes\)/g)
  assert.equal(calls?.length, 1)
  assert.match(calls[0], /renderAltChunks: false/)
  assert.match(calls[0], /secureLinks\(staging,/)
  assert.match(built, /if \(!this\.options\.renderAltChunks\)\s*return null;/)
})

test('the built plugin carries a SheetJS without the known crafted-file flaws', async () => {
  const built = await readFile(new URL('../desktop/plugin.js', import.meta.url), 'utf8')
  const lock = JSON.parse(await readFile(new URL('../package-lock.json', import.meta.url), 'utf8')).packages['node_modules/xlsx']
  assert.equal(lock.version, '0.20.3')
  assert.match(lock.integrity, /^sha512-/)
  assert.ok(built.includes('"0.20.3"') && !built.includes('"0.18.5"'))
})
