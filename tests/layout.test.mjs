import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import {
  canResize, clampPaneShare, MIN_PANE, MIN_SHARE, resizePair, sectionFlex, splitPanes, storedWeights, toggleKey
} from '../desktop/layout.mjs'

const read = rel => readFile(new URL(rel, import.meta.url), 'utf8')

test('collapsing toggles a drive without touching the others or the input', () => {
  const before = ['a']
  assert.deepEqual(toggleKey(before, 'b'), ['a', 'b'])
  assert.deepEqual(before, ['a'])
  assert.deepEqual(toggleKey(['a', 'b'], 'a'), ['b'])
  assert.deepEqual(toggleKey(null, 'a'), ['a'])
})

test('a collapsed section is only its header and the open ones share the rest', () => {
  assert.deepEqual(sectionFlex([0.5, 0.25, 0.25], [false, true, false]), ['0.6666666666666666 1 0', '0 0 auto', '0.3333333333333333 1 0'])
  assert.deepEqual(sectionFlex([0.5, 0.5], [true, true]), ['0 0 auto', '0 0 auto'])
  assert.deepEqual(sectionFlex([0.5, 0.5], [false, false]), ['0.5 1 0', '0.5 1 0'])
})

test('a divider only moves when both neighbours are open', () => {
  assert.equal(canResize([false, false], 0), true)
  assert.equal(canResize([false, true], 0), false)
  assert.equal(canResize([true, false], 0), false)
})

test('dragging a divider trades space only between its two sections and keeps a minimum', () => {
  const w = [0.4, 0.3, 0.3]
  const moved = resizePair(w, 1, 0.5)
  assert.equal(moved[0], 0.4)
  assert.ok(Math.abs(moved[1] + moved[2] - 0.6) < 1e-9)
  assert.ok(Math.abs(moved[1] - 0.3) < 1e-9)
  const pinned = resizePair(w, 0, 0)
  assert.equal(pinned[0], MIN_SHARE)
  assert.ok(Math.abs(pinned[0] + pinned[1] - 0.7) < 1e-9)
  assert.deepEqual(w, [0.4, 0.3, 0.3])
})

test('stored section sizes fall back to even when unusable', () => {
  assert.deepEqual(storedWeights([1, 3], 2), [0.25, 0.75])
  assert.deepEqual(storedWeights([1, 3], 3), [1 / 3, 1 / 3, 1 / 3])
  assert.deepEqual(storedWeights([1, -1], 2), [0.5, 0.5])
  assert.deepEqual(storedWeights('x', 2), [0.5, 0.5])
})

test('split view puts the chosen shown drives on the right, in order', () => {
  assert.deepEqual(splitPanes(['a', 'b', 'c'], ['c']), { left: ['a', 'b'], right: ['c'] })
  assert.deepEqual(splitPanes(['a', 'b', 'c'], ['c', 'a']), { left: ['b'], right: ['a', 'c'] })
})

test('split view ignores drives that are not shown and never leaves the left side empty', () => {
  assert.deepEqual(splitPanes(['a', 'b'], ['gone']), { left: ['a', 'b'], right: [] })
  assert.deepEqual(splitPanes(['a', 'b'], ['a', 'b']), { left: ['a', 'b'], right: [] })
  assert.deepEqual(splitPanes(['a'], ['a']), { left: ['a'], right: [] })
  assert.deepEqual(splitPanes(['a', 'b'], undefined), { left: ['a', 'b'], right: [] })
})

test('the split divider keeps both sides usable', () => {
  assert.equal(clampPaneShare(0), MIN_PANE)
  assert.equal(clampPaneShare(1), 1 - MIN_PANE)
  assert.equal(clampPaneShare(0.4), 0.4)
  assert.equal(clampPaneShare('junk'), 0.5)
  assert.equal(clampPaneShare(undefined), 0.5)
})

test('the page shows Drive but keeps the advanced-drive plugin ID', async () => {
  const src = await read('../desktop/plugin.src.js')
  assert.match(src, /const ID = 'advanced-drive'/)
  assert.match(src, /const PATH = '\/advanced-drive'/)
  assert.match(src, /name: 'Drive',/)
  assert.match(src, /title: 'Drive', icon: 'folder'/)
  assert.match(src, /title: 'Drive unavailable'/)
  assert.ok(!/(name|title|label): 'Advanced Drive'/.test(src), 'no user-facing "Advanced Drive" label is left')
  const yaml = await read('../plugin.yaml')
  assert.match(yaml, /^name: advanced-drive$/m)
  assert.match(yaml, /^label: Drive$/m)
  const manifest = JSON.parse(await read('../dashboard/manifest.json'))
  assert.equal(manifest.name, 'advanced-drive')
  assert.equal(manifest.label, 'Drive')
})

test('the page wires collapse and split controls to the layout helpers', async () => {
  const src = await read('../desktop/plugin.src.js')
  assert.match(src, /from '\.\/layout\.mjs'/)
  assert.match(src, /ctx\.storage\.get\('collapsed', \[\]\)/)
  assert.match(src, /ctx\.storage\.get\('right', \[\]\)/)
  assert.match(src, /'aria-expanded': !collapsed/)
  assert.match(src, /children: isSplit \? 'Unsplit' : 'Split'/)
  assert.match(src, /'aria-orientation': vertical \? 'vertical' : 'horizontal'/)
})

test('the built plugin carries the layout helpers and the Drive name', async () => {
  const built = await read('../desktop/plugin.js')
  assert.match(built, /function splitPanes/)
  assert.match(built, /function sectionFlex/)
  assert.match(built, /name: "Drive"/)
  assert.ok(!built.includes('Advanced Drive'))
})
