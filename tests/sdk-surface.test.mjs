import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { applySdkSurface, surfaceFindings } from '../scripts/sdk-surface.mjs'

// Plugin catalog rule 8: a listed desktop/plugin.js stays inside the plugin SDK surface. Hermes'
// admission lint reads every .js under desktop/, so both the bundle and its source are checked.
for (const name of ['plugin.js', 'plugin.src.js']) {
  test(`desktop/${name} has nothing the catalog's Desktop surface lint refuses`, async () => {
    const source = await readFile(new URL(`../desktop/${name}`, import.meta.url), 'utf8')
    assert.deepEqual(surfaceFindings(source), [])
  })
}

test('the lint mirror catches each refused construct', () => {
  const refused = [
    'eval("1")',
    'x = new Function("return 1")',
    'await import(url)',
    'await import("https://example.com/x.js")',
    'import x from "https://example.com/x.js"',
    'document.createElement("script")',
    'el.innerHTML = "<script src=x>"',
    'document.querySelector("[data-slot=sidebar]")',
    'new MutationObserver(f).observe(document.body, { childList: true })',
    'document.createElement("webview")',
  ]
  for (const line of refused) assert.equal(surfaceFindings(line).length > 0, true, line)
  const allowed = [
    'import { jsx } from "react/jsx-runtime"',
    'import * as sdk from "@hermes/plugin-sdk"',
    'await import("@hermes/plugin-sdk")',
    'retrieval("x"); obj.eval("x")',
    'document.createElement("canvas")',
  ]
  for (const line of allowed) assert.deepEqual(surfaceFindings(line), [], line)
})

test('a dependency upgrade that moves a patched fallback fails the build', () => {
  assert.throws(() => applySdkSurface('export const nothing = 1\n'), /SDK surface patch matched 0 time\(s\), expected 1/)
})
