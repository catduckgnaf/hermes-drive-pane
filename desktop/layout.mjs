// Pure layout helpers for the Drive page: section sizes, collapsed sections and the right-side split.
// Kept free of React and the Hermes SDK so tests/layout.test.mjs can import it directly; desktop/plugin.src.js
// imports it and the build bundles it into desktop/plugin.js.

export const MIN_SHARE = 0.08 // smallest fraction of a stack a section can be dragged to
export const MIN_PANE = 0.2 // smallest fraction of the width either side of the split can be dragged to

export function evenWeights(n) {
  return Array.from({ length: n }, () => 1 / n)
}

export function storedWeights(raw, n) {
  if (!Array.isArray(raw) || raw.length !== n) return evenWeights(n)
  const w = raw.map(Number)
  const sum = w.reduce((a, b) => a + b, 0)
  if (!w.every(x => Number.isFinite(x) && x > 0) || !(sum > 0)) return evenWeights(n)
  return w.map(x => x / sum)
}

/** Add `key` to a list of keys, or remove it when it is already there. Never mutates the list. */
export function toggleKey(list, key) {
  const keys = Array.isArray(list) ? list : []
  return keys.includes(key) ? keys.filter(k => k !== key) : [...keys, key]
}

/** Which of the shown drives go on the left and which on the right. `right` is the remembered list; entries that
 *  are not shown are ignored, and a split that would leave the left side empty is dropped (nothing to split from). */
export function splitPanes(shown, right) {
  const wanted = Array.isArray(right) ? right : []
  const onRight = shown.filter(k => wanted.includes(k))
  if (!onRight.length || onRight.length === shown.length) return { left: shown.slice(), right: [] }
  return { left: shown.filter(k => !wanted.includes(k)), right: onRight }
}

/** The left side's share of the width, kept between MIN_PANE and 1 - MIN_PANE; 0.5 for anything unusable. */
export function clampPaneShare(x) {
  const n = Number(x)
  return Number.isFinite(n) ? Math.min(1 - MIN_PANE, Math.max(MIN_PANE, n)) : 0.5
}

/** CSS `flex` for each section of a stack. A collapsed section is just its header; the open ones share the rest
 *  in proportion to their weights. */
export function sectionFlex(weights, collapsed) {
  const open = weights.map((w, i) => (collapsed[i] ? 0 : w))
  const total = open.reduce((a, b) => a + b, 0)
  const openCount = collapsed.filter(c => !c).length
  return weights.map((w, i) => {
    if (collapsed[i]) return '0 0 auto'
    return `${total > 0 ? w / total : 1 / Math.max(1, openCount)} 1 0`
  })
}

/** A divider between section i and i + 1 only moves when both are open. */
export function canResize(collapsed, i) {
  return !collapsed[i] && !collapsed[i + 1]
}

/** New weights after dragging the divider between sections i and i + 1 to `ratio` (0 to 1) of the way down the
 *  pair. Only those two trade space; each keeps at least MIN_SHARE. */
export function resizePair(weights, i, ratio) {
  const w = weights.slice()
  const pair = w[i] + w[i + 1]
  const at = Number.isFinite(ratio) ? ratio * pair : pair / 2
  w[i] = Math.min(pair - MIN_SHARE, Math.max(MIN_SHARE, at))
  w[i + 1] = pair - w[i]
  return w
}
