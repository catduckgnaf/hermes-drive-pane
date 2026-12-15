// Source of desktop/plugin.js (built with npm run build, which bundles the pinned preview renderers).
// Drive (plugin id advanced-drive): your drives (a Google Drive mirror, NAS shares, any folder on the gateway host) as their own
// Desktop page. Drives come from this profile's settings; the list on the left picks which ones are shown, and
// the shown ones stack on the right in resizable, collapsible sections, which can also be split into a left
// and a right side. Listings come from this plugin's backend
// (dashboard/plugin_api.py at /api/plugins/advanced-drive/), which is read-only and confines every path to its
// drive. Opening on this computer, revealing and the clipboard go through ctx.os; inserting a path into a chat
// goes through host.composer.
import {
  atom, Button, EmptyState, GlyphSpinner, host, PALETTE_AREA, relativeTime, ROUTES_AREA, SIDEBAR_NAV_AREA, useValue
} from '@hermes/plugin-sdk'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import {
  canResize, clampPaneShare, evenWeights, resizePair, sectionFlex, splitPanes, storedWeights, toggleKey
} from './layout.mjs'
// Document renderers, pinned in package.json and bundled into desktop/plugin.js by scripts/build-preview.mjs.
import { renderAsync as renderDocx } from 'docx-preview'
import * as XLSX from 'xlsx'

const ID = 'advanced-drive'
const PATH = '/advanced-drive'
const OS = (() => {
  const ua = typeof navigator === 'undefined' ? '' : navigator.userAgent || ''
  if (/Windows/i.test(ua)) return 'windows'
  if (/Mac/i.test(ua)) return 'macos'
  return 'linux'
})()
const REVEAL_LABEL = { windows: 'Show in Explorer', macos: 'Show in Finder', linux: 'Show in file manager' }[OS]
const NO_LOCAL = 'This drive has no local path on this computer. Add one under the drive\'s "local" setting ' +
  '(Settings ▸ Plugins ▸ Drive).'
const PREVIEWABLE = /\.(docx|xlsx|pdf)$/i
const MAX_PREVIEW_SHEETS = 32
const MAX_PREVIEW_ROWS = 1000
const MAX_PREVIEW_COLUMNS = 200
const CONFIG_HINT = 'Drives are set per profile in the plugin settings (Settings ▸ Plugins ▸ Drive, or ' +
  'hermes plugins config advanced-drive), as a list of {label, path} with an optional local map.'

// Disk plugins are not scanned by Tailwind: layout lives here, colors come from theme variables only.
const CSS = `
.adr{height:100%;display:flex;min-height:0;color:var(--ui-text-primary);font-size:13px}
.adr-rail{width:232px;flex-shrink:0;border-right:1px solid var(--ui-stroke-secondary);display:flex;flex-direction:column;min-height:0}
.adr-rail-head{display:flex;align-items:center;gap:8px;padding:16px 14px 8px}
.adr-rail-head h2{font-size:15px;font-weight:600;margin:0;flex:1}
.adr-drives{flex:1;overflow-y:auto;padding:2px 8px 8px}
.adr-drive{display:flex;align-items:flex-start;gap:8px;padding:7px 8px;border-radius:7px;cursor:pointer}
.adr-drive:hover{background:var(--ui-bg-secondary)}
.adr-drive[data-shown=true]{background:var(--ui-bg-secondary)}
.adr-check{width:14px;height:14px;margin-top:2px;flex-shrink:0;border-radius:4px;border:1px solid var(--ui-stroke-primary,var(--ui-stroke-secondary));display:flex;align-items:center;justify-content:center;font-size:10px;line-height:1}
.adr-drive[data-shown=true] .adr-check{background:var(--ui-accent);border-color:var(--ui-accent);color:var(--ui-bg-primary,#fff)}
.adr-drive-text{min-width:0;flex:1;display:flex;flex-direction:column;gap:2px}
.adr-drive-label{font-weight:600;display:flex;align-items:center;gap:6px}
.adr-drive-path{font-size:11px;color:var(--ui-text-tertiary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.adr-dot{width:6px;height:6px;border-radius:50%;background:var(--ui-text-quaternary);flex-shrink:0}
.adr-dot[data-state=ok]{background:var(--ui-success,#3fa66a)}
.adr-dot[data-state=missing]{background:var(--ui-destructive,#d9534f)}
.adr-rail-foot{padding:10px 14px 14px;font-size:11px;line-height:16px;color:var(--ui-text-quaternary);border-top:1px solid var(--ui-stroke-secondary)}
.adr-main{flex:1;min-width:0;display:flex;flex-direction:column;min-height:0}
.adr-panes{flex:1;min-width:0;min-height:0;display:flex}
.adr-pane{min-width:0;min-height:0;display:flex;flex-direction:column}
.adr-pane-tag{flex-shrink:0;padding:4px 14px;font-size:11px;color:var(--ui-text-quaternary);border-bottom:1px solid var(--ui-stroke-secondary)}
.adr-stack{flex:1;min-width:0;min-height:0;display:flex;flex-direction:column}
.adr-vdiv{flex-shrink:0;width:7px;cursor:col-resize;touch-action:none;display:flex;justify-content:center}
.adr-vdiv>div{height:100%;width:1px;background:var(--ui-stroke-secondary);transition:background 120ms,width 120ms}
.adr-vdiv[data-hot=true]>div{width:2px;background:var(--ui-accent)}
.adr-div[data-fixed=true]{cursor:default}
.adr-sec[data-collapsed=true]{flex:0 0 auto}
.adr-fold{font:inherit;font-size:11px;width:20px;height:20px;padding:0;border-radius:5px;border:0;background:transparent;color:var(--ui-text-secondary);cursor:pointer;flex-shrink:0}
.adr-fold:hover{background:var(--ui-bg-secondary);color:var(--ui-text-primary)}
.adr-side{font:inherit;font-size:11.5px;padding:2px 6px;border-radius:5px;border:0;background:transparent;color:var(--ui-text-quaternary);cursor:pointer;white-space:nowrap}
.adr-side:hover{background:var(--ui-bg-secondary);color:var(--ui-text-primary)}
.adr-sec{display:flex;flex-direction:column;min-height:0;overflow:hidden}
.adr-sec-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:8px 14px;border-bottom:1px solid var(--ui-stroke-secondary);flex-shrink:0}
.adr-sec[data-collapsed=true] .adr-sec-head{border-bottom-color:transparent}
.adr-crumbs{display:flex;align-items:center;flex-wrap:wrap;gap:2px;flex:1;min-width:120px;font-size:12.5px}
.adr-crumb{cursor:pointer;color:var(--ui-text-secondary);padding:1px 3px;border-radius:4px}
.adr-crumb:hover{background:var(--ui-bg-secondary);color:var(--ui-text-primary)}
.adr-crumb[data-root=true]{font-weight:600;color:var(--ui-text-primary)}
.adr-sep{color:var(--ui-text-quaternary)}
.adr-filter{width:150px;font:inherit;font-size:12px;padding:3px 8px;border-radius:6px;border:1px solid var(--ui-stroke-secondary);background:transparent;color:inherit;outline:none}
.adr-filter:focus{border-color:var(--ui-accent)}
.adr-tog{font-size:12px;padding:2px 6px;border-radius:5px;cursor:pointer;color:var(--ui-text-quaternary);user-select:none}
.adr-tog:hover{background:var(--ui-bg-secondary)}
.adr-tog[data-on=true]{color:var(--ui-accent)}
.adr-body{flex:1;min-height:0;overflow:auto}
.adr-row{display:grid;grid-template-columns:18px minmax(0,1fr) 84px 110px;align-items:center;gap:8px;padding:4px 14px;cursor:default;user-select:none;white-space:nowrap}
.adr-row:hover{background:var(--ui-bg-secondary)}
.adr-row[data-sel=true]{background:var(--ui-bg-tertiary,var(--ui-bg-secondary));box-shadow:inset 2px 0 0 var(--ui-accent)}
.adr-row[data-dim=true]{opacity:.5}
.adr-row-head{color:var(--ui-text-quaternary);font-size:11px;padding-top:6px;padding-bottom:4px;position:sticky;top:0;background:var(--ui-bg-primary,transparent);z-index:1}
.adr-row-head:hover{background:var(--ui-bg-primary,transparent)}
.adr-ico{color:var(--ui-text-quaternary);text-align:center}
.adr-ico[data-dir=true]{color:var(--ui-accent)}
.adr-name{overflow:hidden;text-overflow:ellipsis}
.adr-num{text-align:right;color:var(--ui-text-tertiary);font-size:11.5px;font-variant-numeric:tabular-nums}
.adr-note{padding:10px 14px;color:var(--ui-text-tertiary);font-size:12px}
.adr-sel{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:6px 14px;border-top:1px solid var(--ui-stroke-secondary);flex-shrink:0}
.adr-sel-path{flex:1;min-width:120px;font-size:11.5px;color:var(--ui-text-tertiary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:ui-monospace,Consolas,monospace}
.adr-div{flex-shrink:0;height:7px;cursor:row-resize;touch-action:none;display:flex;align-items:center}
.adr-div>div{width:100%;height:1px;background:var(--ui-stroke-secondary);transition:background 120ms,height 120ms}
.adr-div[data-hot=true]>div{height:2px;background:var(--ui-accent)}
.adr-menu{position:fixed;z-index:10000;min-width:200px;padding:4px;border-radius:7px;font-size:12.5px;background:var(--ui-bg-elevated,var(--ui-bg-secondary));border:1px solid var(--ui-stroke-secondary);box-shadow:0 8px 24px rgba(0,0,0,.3)}
.adr-mi{padding:5px 10px;border-radius:4px;white-space:nowrap;cursor:pointer}
.adr-mi:hover{background:var(--ui-stroke-secondary)}
.adr-mi[aria-disabled=true]{cursor:default;color:var(--ui-text-quaternary)}
.adr-mi[aria-disabled=true]:hover{background:transparent}
.adr-msep{height:1px;margin:4px 6px;background:var(--ui-stroke-secondary)}
.adr-work{flex:1;min-height:0;display:flex}
.adr-prev{width:46%;min-width:320px;flex-shrink:0;border-left:1px solid var(--ui-stroke-secondary);display:flex;flex-direction:column;min-height:0}
.adr-prev-head{display:flex;align-items:center;gap:8px;padding:8px 14px;border-bottom:1px solid var(--ui-stroke-secondary)}
.adr-prev-head strong{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12.5px}
.adr-prev-body{flex:1;min-height:0;overflow:auto}
.adr-prev-body iframe{width:100%;height:100%;border:0;display:block}
.adr-doc{padding:16px;background:var(--ui-bg-secondary)}
.adr-tabs{display:flex;gap:4px;flex-wrap:wrap;padding:6px 10px;border-bottom:1px solid var(--ui-stroke-secondary)}
.adr-tab{font:inherit;font-size:12px;padding:2px 8px;border-radius:5px;border:1px solid transparent;background:transparent;color:var(--ui-text-secondary);cursor:pointer}
.adr-tab[aria-selected=true]{border-color:var(--ui-stroke-secondary);color:var(--ui-text-primary);background:var(--ui-bg-secondary)}
.adr-grid{border-collapse:collapse;font-size:12px}
.adr-grid td{border:1px solid var(--ui-stroke-secondary);padding:3px 6px;white-space:pre-wrap;vertical-align:top}
.adr-center{flex:1;display:flex;align-items:center;justify-content:center;padding:24px}
.adr-settings{display:flex;flex-direction:column;gap:10px;max-width:620px;padding:4px 0}
.adr-settings h3{font-size:13px;font-weight:600;margin:6px 0 0}
.adr-settings p{font-size:12px;line-height:18px;color:var(--ui-text-secondary);margin:0}
.adr-settings table{border-collapse:collapse;font-size:12px}
.adr-settings td,.adr-settings th{text-align:left;padding:4px 12px 4px 0;vertical-align:top}
.adr-settings th{color:var(--ui-text-tertiary);font-weight:500}
.adr-settings code{font-size:11.5px}
`

// A palette command asks the page to show one drive.
const $request = atom(null)
// The chat the user was last in, so "Insert path in chat" from this page can find it again.
let lastSession = null

// --------------------------------------------------------------------------- helpers

/** The cells of a sheet to show: at most MAX_PREVIEW_ROWS x MAX_PREVIEW_COLUMNS from the declared range's
 *  start, so a crafted 'A1:XFD1048576' never builds an unbounded grid. */
function previewBounds(ref, decodeRange) {
  const range = decodeRange(ref || 'A1')
  const endRow = Math.min(range.e.r, range.s.r + MAX_PREVIEW_ROWS - 1)
  const endColumn = Math.min(range.e.c, range.s.c + MAX_PREVIEW_COLUMNS - 1)
  return { startRow: range.s.r, endRow, startColumn: range.s.c, endColumn,
    truncated: range.e.r > endRow || range.e.c > endColumn }
}

function fmtSize(n) {
  if (n == null) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(1)} GB`
}

function fmtTime(s) {
  if (!s) return ''
  const d = new Date(s * 1000)
  return Date.now() - d.getTime() < 7 * 864e5 ? relativeTime(d.getTime()) : d.toLocaleDateString()
}

function unwrap(res) {
  // ctx.rest may resolve the JSON body directly or a { ok, data } envelope.
  if (res && typeof res === 'object' && 'data' in res && 'ok' in res) {
    if (!res.ok) throw new Error(res.error || res.message || 'request failed')
    return res.data
  }
  return res
}

// Paths go into the composer quoted when needed: drive and share names are full of spaces and apostrophes.
const quote = p => (/[\s'"`$\\]/.test(p) ? `"${p.replace(/(["\\$`])/g, '\\$1')}"` : p)

/** Where `rel` (a path inside the drive, '' for the drive) lives on this computer, from the drive's
 *  {os: {prefix: localPath}} map; the longest prefix wins. null when nothing maps it. */
function toLocal(local, rel) {
  const map = local && local[OS]
  if (!map) return null
  const segs = rel ? rel.split('/') : []
  let best = null
  let bestLen = -1
  for (const prefix of Object.keys(map)) {
    const p = prefix ? prefix.split('/') : []
    if (p.length > segs.length || p.length <= bestLen) continue
    if (p.every((s, i) => s === segs[i])) { best = prefix; bestLen = p.length }
  }
  if (best === null) return null
  const base = map[best]
  const rest = segs.slice(bestLen)
  if (!rest.length) return base
  const sep = /^(\\\\|[A-Za-z]:)/.test(base) ? '\\' : '/'
  return base.replace(/[\\/]+$/, '') + sep + rest.join(sep)
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))

/** Put a path in a chat's composer. This page replaces the chat on screen, so the active composer is often not
 *  mounted: then the last chat the user was in is opened and the path goes into it. With no chat to go back to,
 *  the path is copied instead. */
async function insertPath(ctx, abs) {
  const text = `${quote(abs)} `
  if (await host.composer.insertText(null, text, { mode: 'inline' })) return
  const sid = lastSession
  if (sid && typeof host.openSession === 'function') {
    try {
      await host.openSession(sid)
      for (let i = 0; i < 12; i++) {
        if (await host.composer.insertText(sid, text, { mode: 'inline' })) return
        await sleep(250)
      }
    } catch {
      // fall through to the clipboard
    }
  }
  const copied = await ctx.os.writeClipboard(abs)
  host.notify({ kind: 'info', message: copied ? `No chat to insert into; copied ${abs}` : abs })
}

function actions(ctx) {
  return {
    open: async lp => {
      if (!(await ctx.os.openExternal(lp))) host.notify({ kind: 'error', message: `Could not open ${lp} on this computer` })
    },
    reveal: async lp => {
      if (!(await ctx.os.revealPath(lp))) host.notify({ kind: 'error', message: `Could not find ${lp} on this computer` })
    },
    copy: async text => {
      const ok = await ctx.os.writeClipboard(text)
      host.notify({ kind: ok ? 'info' : 'error', message: ok ? `Copied ${text}` : 'Could not copy to the clipboard' })
    },
    insert: abs => insertPath(ctx, abs)
  }
}

// --------------------------------------------------------------------------- pieces

function ContextMenu({ menu, onClose }) {
  const ref = useRef(null)
  const [pos, setPos] = useState({ left: menu.x, top: menu.y })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const r = el.getBoundingClientRect()
    setPos({ left: Math.max(4, Math.min(menu.x, window.innerWidth - r.width - 4)),
      top: Math.max(4, Math.min(menu.y, window.innerHeight - r.height - 4)) })
  }, [menu])
  useEffect(() => {
    const away = ev => { if (!ref.current?.contains(ev.target)) onClose() }
    const key = ev => { if (ev.key === 'Escape') onClose() }
    window.addEventListener('pointerdown', away, true)
    window.addEventListener('keydown', key, true)
    window.addEventListener('blur', onClose)
    window.addEventListener('resize', onClose)
    return () => {
      window.removeEventListener('pointerdown', away, true)
      window.removeEventListener('keydown', key, true)
      window.removeEventListener('blur', onClose)
      window.removeEventListener('resize', onClose)
    }
  }, [onClose])
  return jsx('div', { ref, role: 'menu', className: 'adr-menu', style: { left: `${pos.left}px`, top: `${pos.top}px` },
    onContextMenu: ev => ev.preventDefault(),
    children: menu.items.map((it, i) => (it === '-'
      ? jsx('div', { className: 'adr-msep' }, `sep${i}`)
      : jsx('div', { role: 'menuitem', className: 'adr-mi', 'aria-disabled': it.disabled ? 'true' : undefined,
        title: it.disabled ? it.why : it.hint, onClick: () => { if (it.disabled) return; onClose(); it.run() },
        children: it.label }, it.label))) })
}

function Divider({ onDrag, onReset, vertical = false, fixed = false }) {
  const [hot, setHot] = useState(false)
  const pos = e => (vertical ? e.clientX : e.clientY)
  const onPointerDown = ev => {
    ev.preventDefault()
    const bar = ev.currentTarget
    bar.setPointerCapture(ev.pointerId)
    setHot(true)
    const move = e => onDrag(pos(e), false, bar)
    const done = e => {
      bar.releasePointerCapture(e.pointerId)
      bar.removeEventListener('pointermove', move)
      bar.removeEventListener('pointerup', done)
      bar.removeEventListener('pointercancel', done)
      setHot(false)
      onDrag(pos(e), true, bar)
    }
    bar.addEventListener('pointermove', move)
    bar.addEventListener('pointerup', done)
    bar.addEventListener('pointercancel', done)
  }
  // Next to a collapsed section there is nothing to trade space with: a plain rule.
  if (fixed) return jsx('div', { className: 'adr-div', 'data-fixed': true, children: jsx('div', {}) })
  return jsx('div', { className: vertical ? 'adr-vdiv' : 'adr-div', 'data-hot': hot, role: 'separator',
    'aria-orientation': vertical ? 'vertical' : 'horizontal', title: 'Drag to resize, double-click to reset',
    onPointerDown, onDoubleClick: onReset, onMouseEnter: () => setHot(true),
    onMouseLeave: ev => { if (!ev.buttons) setHot(false) }, children: jsx('div', {}) })
}

/** A read-only preview of a .pdf, .docx or .xlsx file beside the browsers. The backend sends the original bytes
 *  (at most 20 MiB, only from inside the drive); they are rendered here and never written anywhere. */
function DocumentPreview({ ctx, item, onClose }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const docHost = useRef(null)
  const lower = item.name.toLowerCase()
  useEffect(() => {
    let cancelled = false
    let url = null
    setData(null)
    setError('')
    const q = `?root=${encodeURIComponent(item.root)}&path=${encodeURIComponent(item.rel)}`
    ctx.rest(`/preview${q}`).then(res => {
      const raw = unwrap(res)
      if (!raw?.content || typeof raw.content !== 'string') throw new Error('invalid preview response')
      const binary = atob(raw.content)
      const bytes = new Uint8Array(binary.length)
      for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
      return bytes.buffer
    }).then(bytes => {
      if (cancelled) return
      if (lower.endsWith('.pdf')) {
        url = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }))
        setData({ url })
      } else if (lower.endsWith('.docx')) {
        setData({ docx: bytes })
      } else {
        const book = XLSX.read(bytes, { type: 'array', cellFormula: true, cellText: true, cellStyles: false, sheetRows: MAX_PREVIEW_ROWS })
        const sheets = book.SheetNames.slice(0, MAX_PREVIEW_SHEETS).map(sheet => {
          const ws = book.Sheets[sheet]
          const bounds = previewBounds(ws['!ref'], XLSX.utils.decode_range)
          const rows = []
          for (let r = bounds.startRow; r <= bounds.endRow; r++) {
            const row = []
            for (let c = bounds.startColumn; c <= bounds.endColumn; c++) {
              const cell = ws[XLSX.utils.encode_cell({ r, c })]
              row.push(cell ? { value: cell.w ?? cell.v ?? '', formula: cell.f || '' } : { value: '', formula: '' })
            }
            rows.push(row)
          }
          return { name: sheet, rows, truncated: bounds.truncated }
        })
        setData({ sheets, active: 0, truncatedSheets: book.SheetNames.length > MAX_PREVIEW_SHEETS })
      }
    }).catch(e => { if (!cancelled) setError(String(e?.message || e)) })
    return () => { cancelled = true; if (url) URL.revokeObjectURL(url) }
  }, [ctx, item.root, item.rel, lower])
  useEffect(() => {
    if (data?.docx && docHost.current) {
      docHost.current.replaceChildren()
      renderDocx(data.docx, docHost.current, undefined, { inWrapper: false, ignoreWidth: true, ignoreHeight: true,
        renderHeaders: true, renderFooters: true, renderFootnotes: true, renderEndnotes: true })
        .catch(e => setError(String(e?.message || e)))
    }
  }, [data])
  const sheet = data?.sheets?.[data.active]
  let body
  if (error) body = jsx('div', { role: 'alert', className: 'adr-note', children: `Could not preview this file: ${error}` })
  else if (!data) body = jsx('div', { className: 'adr-note', children: 'Loading preview…' })
  else if (data.url) body = jsx('iframe', { title: item.name, src: data.url, sandbox: '', referrerPolicy: 'no-referrer' })
  else if (data.docx) body = jsx('div', { ref: docHost, className: 'adr-doc' })
  else if (sheet) {
    body = jsxs('div', { children: [
      data.sheets.length > 1 && jsx('div', { role: 'tablist', className: 'adr-tabs', children: data.sheets.map((s, i) =>
        jsx('button', { role: 'tab', className: 'adr-tab', 'aria-selected': i === data.active,
          onClick: () => setData(d => ({ ...d, active: i })), children: s.name }, s.name)) }),
      (data.truncatedSheets || sheet.truncated) && jsx('div', { role: 'status', className: 'adr-note', children:
        `Preview limited to ${MAX_PREVIEW_SHEETS} sheets, ${MAX_PREVIEW_ROWS} rows and ${MAX_PREVIEW_COLUMNS} columns per sheet.` }),
      jsx('table', { className: 'adr-grid', children: jsx('tbody', { children: sheet.rows.map((row, ri) => jsx('tr', {
        children: row.map((v, ci) => jsx('td', { title: v.formula ? `=${v.formula}` : '', children: String(v.value) }, ci)) }, ri)) }) })
    ] })
  }
  return jsxs('aside', { className: 'adr-prev', 'aria-label': `Preview ${item.name}`, children: [
    jsxs('div', { className: 'adr-prev-head', children: [
      jsx('strong', { title: item.abs, children: item.name }),
      jsx(Button, { size: 'sm', variant: 'ghost', onClick: onClose, children: 'Close' })
    ] }),
    jsx('div', { className: 'adr-prev-body', children: body })
  ] })
}

/** One drive's browser: breadcrumbs, filter, hidden toggle, a listing with size and date, a selection bar. The
 *  header folds the section away, and moves it to the other side of a split view. */
function Browser({ ctx, drive, style, onPreview, collapsed, onFold, side, onSide }) {
  const pathKey = `path:${drive.key}`
  const [path, setPath] = useState(() => ctx.storage.get(pathKey) || '')
  const [hidden, setHidden] = useState(false)
  const [filter, setFilter] = useState('')
  const [state, setState] = useState({ loading: true })
  const [sel, setSel] = useState(null)
  const [menu, setMenu] = useState(null)
  const closeMenu = useCallback(() => setMenu(null), [])
  const act = useMemo(() => actions(ctx), [ctx])
  // Only the newest request may land, so a slow reply for a folder already left can't overwrite the current one.
  const reqId = useRef(0)

  const load = useCallback(async p => {
    const id = ++reqId.current
    setState(s => ({ ...s, loading: true, error: null }))
    try {
      const q = `?root=${encodeURIComponent(drive.key)}&path=${encodeURIComponent(p)}${hidden ? '&hidden=true' : ''}`
      const data = unwrap(await ctx.rest(`/list${q}`))
      if (id !== reqId.current) return
      setState({ loading: false, data })
      ctx.storage.set(pathKey, data.path || '')
    } catch (err) {
      if (id !== reqId.current) return
      const msg = String(err?.message || err)
      // A remembered folder that is gone (renamed, unmounted) falls back to the drive's top.
      if (p && /not a folder|outside/i.test(msg)) { setPath(''); return }
      setState({ loading: false, error: msg })
    }
  }, [ctx, drive.key, pathKey, hidden])

  useEffect(() => { void load(path) }, [path, load])
  useEffect(() => { setSel(null); setFilter('') }, [path])

  const go = p => setPath(p)
  const crumbs = path ? path.split('/') : []
  const base = state.data?.abs || drive.root
  const itemFor = e => ({ rel: path ? `${path}/${e.name}` : e.name, abs: `${base.replace(/\/$/, '')}/${e.name}`, dir: e.dir })

  const preview = it => onPreview({ root: drive.key, rel: it.rel, abs: it.abs, name: it.rel.split('/').pop() })
  const activate = it => {
    if (it.dir) return go(it.rel)
    if (PREVIEWABLE.test(it.rel)) return preview(it)
    const lp = toLocal(drive.local, it.rel)
    if (lp) void act.open(lp)
    else void act.insert(it.abs)
  }

  const menuItems = ({ rel, abs, dir, here }) => {
    const lp = toLocal(drive.local, rel)
    const items = []
    if (dir && !here) items.push({ label: 'Open', run: () => go(rel) })
    if (!dir && PREVIEWABLE.test(rel)) items.push({ label: 'Preview', run: () => preview({ rel, abs, dir }) })
    items.push(
      { label: 'Open on this computer', disabled: !lp, why: NO_LOCAL, hint: lp, run: () => act.open(lp) },
      { label: REVEAL_LABEL, disabled: !lp, why: NO_LOCAL, hint: lp, run: () => act.reveal(lp) },
      '-',
      { label: 'Insert path in chat', hint: abs, run: () => act.insert(abs) },
      { label: 'Copy path', hint: abs, run: () => act.copy(abs) },
      { label: 'Copy local path', disabled: !lp, why: NO_LOCAL, hint: lp, run: () => act.copy(lp) }
    )
    if (here) items.push('-', { label: 'Refresh', run: () => load(path) })
    return items
  }
  const openMenu = (ev, it) => {
    ev.preventDefault()
    ev.stopPropagation()
    setMenu({ x: ev.clientX, y: ev.clientY, items: menuItems(it) })
  }

  const head = jsxs('div', { className: 'adr-sec-head', children: [
    jsx('button', { className: 'adr-fold', 'aria-expanded': !collapsed, 'aria-label': `${collapsed ? 'Expand' : 'Collapse'} ${drive.label}`,
      title: collapsed ? `Expand ${drive.label}` : `Collapse ${drive.label}`, onClick: onFold, children: collapsed ? '▸' : '▾' }),
    jsxs('div', { className: 'adr-crumbs', children: [
      jsx('span', { className: 'adr-crumb', 'data-root': true, title: drive.root, onClick: () => go(''), children: drive.label }),
      ...crumbs.flatMap((c, i) => [
        jsx('span', { className: 'adr-sep', children: '/' }, `s${i}`),
        jsx('span', { className: 'adr-crumb', onClick: () => go(crumbs.slice(0, i + 1).join('/')), children: c }, `c${i}`)
      ])
    ] }),
    !collapsed && state.loading && jsx(GlyphSpinner, { ariaLabel: 'Loading' }),
    !collapsed && jsx('input', { className: 'adr-filter', placeholder: 'Filter', value: filter, spellCheck: false,
      onChange: ev => setFilter(ev.target.value), onKeyDown: ev => { if (ev.key === 'Escape') setFilter('') } }),
    !collapsed && jsx('span', { className: 'adr-tog', 'data-on': hidden, title: 'Show hidden files', onClick: () => setHidden(h => !h), children: '.*' }),
    !collapsed && jsx('span', { className: 'adr-tog', title: 'Refresh', onClick: () => load(path), children: '↻' }),
    onSide && jsx('button', { className: 'adr-side', title: side === 'right' ? `Move ${drive.label} to the left side` : `Move ${drive.label} to the right side`,
      'aria-label': side === 'right' ? `Move ${drive.label} to the left side` : `Move ${drive.label} to the right side`,
      onClick: onSide, children: side === 'right' ? '◧ Left' : 'Right ◨' })
  ] })

  let body
  if (state.error) {
    body = jsx('div', { className: 'adr-note', children: `Could not list this folder: ${state.error}` })
  } else if (!state.data) {
    body = jsx('div', { className: 'adr-note', children: 'Loading…' })
  } else {
    const needle = filter.trim().toLowerCase()
    const entries = needle ? state.data.entries.filter(e => e.name.toLowerCase().includes(needle)) : state.data.entries
    const rows = entries.map(e => {
      const it = itemFor(e)
      const dim = Boolean(e.link)
      const why = e.link === 'outside' ? `${it.abs} (a link to a place outside ${drive.label})` : `${it.abs} (broken link)`
      return jsxs('div', { className: 'adr-row', 'data-sel': sel?.rel === it.rel, 'data-dim': dim, title: dim ? why : it.abs,
        onClick: () => { if (!dim) setSel(it) },
        onDoubleClick: () => { if (!dim) activate(it) },
        onContextMenu: ev => (dim ? ev.preventDefault() : (setSel(it), openMenu(ev, it))),
        children: [
          jsx('span', { className: 'adr-ico', 'data-dir': e.dir, children: e.dir ? '▸' : dim ? '↪' : '·' }),
          jsx('span', { className: 'adr-name', children: e.name }),
          jsx('span', { className: 'adr-num', children: dim ? 'link' : fmtSize(e.size) }),
          jsx('span', { className: 'adr-num', children: fmtTime(e.mtime) })
        ] }, e.name)
    })
    body = jsxs('div', { style: { minHeight: '100%' }, onContextMenu: ev => openMenu(ev, { rel: path, abs: base, dir: true, here: true }),
      children: [
        jsxs('div', { className: 'adr-row adr-row-head', children: [jsx('span', {}), jsx('span', { children: 'Name' }),
          jsx('span', { className: 'adr-num', children: 'Size' }), jsx('span', { className: 'adr-num', children: 'Modified' })] }),
        path && jsxs('div', { className: 'adr-row', onDoubleClick: () => go(crumbs.slice(0, -1).join('/')),
          onClick: () => go(crumbs.slice(0, -1).join('/')), onContextMenu: ev => ev.preventDefault(),
          children: [jsx('span', { className: 'adr-ico', children: '‹' }), jsx('span', { className: 'adr-name', children: '..' })] }),
        ...rows,
        !rows.length && jsx('div', { className: 'adr-note', children: needle ? 'Nothing matches the filter.' : 'Empty folder.' }),
        state.data.truncated && jsx('div', { className: 'adr-note', children: 'List cut off at the per-folder limit (max_entries).' })
      ] })
  }

  const selLocal = sel && toLocal(drive.local, sel.rel)
  const selBar = sel && jsxs('div', { className: 'adr-sel', children: [
    jsx('span', { className: 'adr-sel-path', title: sel.abs, children: sel.abs }),
    sel.dir && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => go(sel.rel), children: 'Open' }),
    !sel.dir && PREVIEWABLE.test(sel.rel) && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => preview(sel), children: 'Preview' }),
    jsx(Button, { size: 'sm', variant: 'ghost', disabled: !selLocal, title: selLocal || NO_LOCAL,
      onClick: () => act.open(selLocal), children: 'Open on this computer' }),
    jsx(Button, { size: 'sm', variant: 'ghost', disabled: !selLocal, title: selLocal || NO_LOCAL,
      onClick: () => act.reveal(selLocal), children: REVEAL_LABEL }),
    jsx(Button, { size: 'sm', variant: 'outline', onClick: () => act.insert(sel.abs), children: 'Insert in chat' }),
    jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => act.copy(sel.abs), children: 'Copy path' })
  ] })

  return jsxs('section', { className: 'adr-sec', 'data-collapsed': Boolean(collapsed), style, children: [
    head,
    !collapsed && jsx('div', { className: 'adr-body', onScroll: closeMenu, children: body }),
    !collapsed && selBar,
    menu && !collapsed && jsx(ContextMenu, { menu, onClose: closeMenu })
  ] })
}

/** One column of drives, stacked, with a divider between each pair of open sections that trades size between those
 *  two only. A collapsed section is just its header. */
function Stack({ ctx, drives, onPreview, collapsed, onFold, side, onSide }) {
  const splitKey = `split:${drives.map(d => d.key).join('|')}`
  const [weights, setWeights] = useState(() => storedWeights(ctx.storage.get(splitKey), drives.length))
  const live = useRef(weights)
  live.current = weights
  useEffect(() => { setWeights(storedWeights(ctx.storage.get(splitKey), drives.length)) }, [ctx, splitKey, drives.length])

  const folded = drives.map(d => collapsed.includes(d.key))
  const flex = sectionFlex(weights, folded)
  const onDrag = (i, y, final, bar) => {
    // The pair's own box (the section above the divider to the one below it), so collapsed headers don't skew it.
    const above = bar?.previousElementSibling?.getBoundingClientRect()
    const below = bar?.nextElementSibling?.getBoundingClientRect()
    if (!above || !below || below.bottom - above.top <= 0) return
    const w = resizePair(live.current, i, (y - above.top) / (below.bottom - above.top))
    setWeights(w)
    if (final) ctx.storage.set(splitKey, w)
  }
  const onReset = () => {
    const w = evenWeights(drives.length)
    setWeights(w)
    ctx.storage.set(splitKey, w)
  }
  const children = []
  drives.forEach((d, i) => {
    if (i > 0) {
      children.push(jsx(Divider, { fixed: !canResize(folded, i - 1), onDrag: (y, final, bar) => onDrag(i - 1, y, final, bar), onReset }, `div:${d.key}`))
    }
    children.push(jsx(Browser, { ctx, drive: d, onPreview, style: { flex: flex[i] }, collapsed: folded[i], onFold: () => onFold(d.key),
      side, onSide: onSide ? () => onSide(d.key) : null }, d.key))
  })
  return jsx('div', { className: 'adr-stack', children })
}

/** The shown drives in one column, or in two side by side when some are moved to the right. */
function Panes({ ctx, drives, right, onPreview, collapsed, onFold, onSide }) {
  const { left: leftKeys, right: rightKeys } = splitPanes(drives.map(d => d.key), right)
  const byKey = new Map(drives.map(d => [d.key, d]))
  const leftDrives = leftKeys.map(k => byKey.get(k))
  const rightDrives = rightKeys.map(k => byKey.get(k))
  const [share, setShare] = useState(() => clampPaneShare(ctx.storage.get('pane', 0.5)))
  const box = useRef(null)
  const split = rightDrives.length > 0
  // Moving a section needs two to be shown, and the left side's last section stays put (Unsplit brings it all back).
  const move = drives.length > 1 ? onSide : null
  const moveLeft = split && leftDrives.length === 1 ? null : move
  const onDrag = (x, final) => {
    const r = box.current?.getBoundingClientRect()
    if (!r || r.width <= 0) return
    const next = clampPaneShare((x - r.left) / r.width)
    setShare(next)
    if (final) ctx.storage.set('pane', next)
  }
  const onReset = () => { setShare(0.5); ctx.storage.set('pane', 0.5) }
  const common = { ctx, onPreview, collapsed, onFold }
  if (!split) {
    return jsx('div', { ref: box, className: 'adr-panes', children: jsx('div', { className: 'adr-pane', style: { flex: '1 1 0' },
      children: jsx(Stack, { ...common, drives: leftDrives, side: 'left', onSide: moveLeft }) }) })
  }
  return jsxs('div', { ref: box, className: 'adr-panes', 'data-split': true, children: [
    jsx('div', { className: 'adr-pane', 'aria-label': 'Left side', style: { flex: `${share} 1 0` },
      children: jsx(Stack, { ...common, drives: leftDrives, side: 'left', onSide: moveLeft }) }),
    jsx(Divider, { vertical: true, onDrag, onReset }),
    jsx('div', { className: 'adr-pane', 'aria-label': 'Right side', style: { flex: `${1 - share} 1 0` },
      children: jsx(Stack, { ...common, drives: rightDrives, side: 'right', onSide: move }) })
  ] })
}

function useDrives(ctx) {
  const [state, setState] = useState({ drives: null, error: null })
  const [status, setStatus] = useState({})
  const load = useCallback(async () => {
    try {
      const data = unwrap(await ctx.rest('/roots'))
      const next = Array.isArray(data?.roots) ? data.roots : []
      setState(cur => (JSON.stringify(cur.drives) === JSON.stringify(next) && !cur.error ? cur : { drives: next, error: null }))
      // Each drive's health on its own, so one dead network mount never holds up the rest.
      for (const d of next) {
        ctx.rest(`/root?root=${encodeURIComponent(d.key)}`).then(unwrap)
          .then(r => setStatus(s => ({ ...s, [d.key]: r?.exists ? 'ok' : 'missing' })))
          .catch(() => setStatus(s => ({ ...s, [d.key]: 'missing' })))
      }
    } catch (err) {
      setState(cur => ({ drives: cur.drives, error: String(err?.message || err) }))
    }
  }, [ctx])
  // Settings edits apply when the window regains focus (coming back from Settings), without a reload.
  useEffect(() => {
    void load()
    return ctx.addEventListener(window, 'focus', () => void load())
  }, [ctx, load])
  return { ...state, status, reload: load }
}

function DrivePage({ ctx }) {
  const { drives, error, status, reload } = useDrives(ctx)
  const [shown, setShownRaw] = useState(() => ctx.storage.get('shown', null))
  const request = useValue($request)
  const [preview, setPreview] = useState(null)
  const [collapsed, setCollapsedRaw] = useState(() => ctx.storage.get('collapsed', []))
  const [right, setRightRaw] = useState(() => ctx.storage.get('right', []))
  const setShown = keys => { setShownRaw(keys); ctx.storage.set('shown', keys) }
  const setCollapsed = keys => { setCollapsedRaw(keys); ctx.storage.set('collapsed', keys) }
  const setRight = keys => { setRightRaw(keys); ctx.storage.set('right', keys) }

  // A palette command for one drive shows just that drive.
  useEffect(() => {
    if (request) { setShown([request]); $request.set(null) }
  }, [request])

  if (!drives) {
    return jsx('div', { className: 'adr', children: jsx('div', { className: 'adr-center', children: error
      ? jsx(EmptyState, { title: 'Drive unavailable', description: 'The backend did not answer for this profile. ' +
          'Enable advanced-drive in it (hermes -p <profile> plugins enable advanced-drive) and restart the gateway once.' })
      : jsx(GlyphSpinner, { ariaLabel: 'Loading' }) }) })
  }
  if (!drives.length) {
    return jsx('div', { className: 'adr', children: jsx('div', { className: 'adr-center', children:
      jsx(EmptyState, { title: 'No drives yet', description: CONFIG_HINT }) }) })
  }

  const keys = drives.map(d => d.key)
  // Nothing chosen yet (or every chosen drive is gone): show them all.
  let active = Array.isArray(shown) ? shown.filter(k => keys.includes(k)) : []
  if (!active.length) active = keys
  const visible = drives.filter(d => active.includes(d.key))
  const toggle = key => {
    const next = active.includes(key) ? active.filter(k => k !== key) : keys.filter(k => k === key || active.includes(k))
    setShown(next.length ? next : [key])
  }
  const panes = splitPanes(visible.map(d => d.key), right)
  const isSplit = panes.right.length > 0
  const sideOf = key => (panes.right.includes(key) ? 'right' : 'left')
  // Move one section to the other side. Emptying the left side leaves a single column again.
  const moveSide = key => setRight(sideOf(key) === 'right' ? panes.right.filter(k => k !== key) : [...panes.right, key])
  // The rail's Split button: the last shown drive goes to the right, or everything comes back to one column.
  const toggleSplit = () => setRight(isSplit ? [] : [visible[visible.length - 1].key])

  const rail = jsxs('aside', { className: 'adr-rail', children: [
    jsxs('div', { className: 'adr-rail-head', children: [
      jsx('h2', { children: 'Drives' }),
      visible.length > 1 && jsx(Button, { size: 'sm', variant: 'ghost', 'aria-pressed': isSplit,
        title: isSplit ? 'Put the shown drives back in one column' : 'Show the last drive in a second column on the right',
        onClick: toggleSplit, children: isSplit ? 'Unsplit' : 'Split' }),
      jsx(Button, { size: 'sm', variant: 'ghost', title: 'Reload the drive list', onClick: () => reload(), children: '↻' })
    ] }),
    jsx('div', { className: 'adr-drives', children: drives.map(d => {
      const on = active.includes(d.key)
      return jsxs('div', { className: 'adr-drive', 'data-shown': on, title: `Click to show only ${d.label}; tick to add it to the view`,
        onClick: () => setShown([d.key]), children: [
          jsx('span', { className: 'adr-check', role: 'checkbox', 'aria-checked': on, 'aria-label': `Show ${d.label}`,
            onClick: ev => { ev.stopPropagation(); toggle(d.key) }, children: on ? '✓' : '' }),
          jsxs('span', { className: 'adr-drive-text', children: [
            jsxs('span', { className: 'adr-drive-label', children: [
              jsx('span', { className: 'adr-dot', 'data-state': status[d.key] || 'unknown',
                title: { ok: 'Reachable', missing: 'Not reachable right now' }[status[d.key]] || 'Checking' }),
              d.label] }),
            jsx('span', { className: 'adr-drive-path', title: d.root, children: d.root })
          ] })
        ] }, d.key)
    }) }),
    jsx('div', { className: 'adr-rail-foot', children: active.length < keys.length
      ? jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => setShown(keys), children: 'Show all drives' })
      : 'Click a drive to show only it; tick drives to stack them. Double-click a file to open it; PDF, Word and Excel files preview here.' })
  ] })

  return jsxs('div', { className: 'adr', children: [rail,
    jsx('div', { className: 'adr-main', children: jsxs('div', { className: 'adr-work', children: [
      jsx(Panes, { ctx, drives: visible, right, onPreview: setPreview, collapsed, onFold: key => setCollapsed(toggleKey(collapsed, key)),
        onSide: moveSide }),
      preview && visible.some(d => d.key === preview.root) &&
        jsx(DocumentPreview, { ctx, item: preview, onClose: () => setPreview(null) }, `${preview.root}:${preview.rel}`)
    ] }) })] })
}

function SettingsPage({ ctx }) {
  const { drives, error } = useDrives(ctx)
  return jsxs('div', { className: 'adr-settings', children: [
    jsx('h3', { children: 'Drives for this profile' }),
    error && jsx('p', { children: `The backend did not answer: ${error}` }),
    drives && !drives.length && jsx('p', { children: 'None configured yet.' }),
    drives && drives.length > 0 && jsx('table', { children: jsxs('tbody', { children: [
      jsxs('tr', { children: [jsx('th', { children: 'Drive' }), jsx('th', { children: 'On the gateway' }),
        jsx('th', { children: 'On this computer' })] }),
      ...drives.map(d => jsxs('tr', { children: [
        jsx('td', { children: d.label }), jsx('td', { children: jsx('code', { children: d.root }) }),
        jsx('td', { children: toLocal(d.local, '') ? jsx('code', { children: toLocal(d.local, '') })
          : Object.keys(d.local?.[OS] || {}).length ? `subfolders: ${Object.keys(d.local[OS]).join(', ')}` : 'not mapped' })
      ] }, d.key))
    ] }) }),
    jsx('p', { children: CONFIG_HINT }),
    jsx('h3', { children: 'Opening files on this computer' }),
    jsx('p', { children: 'Open on this computer and Show in Explorer/Finder need the drive\'s local map: where the same files ' +
      'appear on this machine, usually an SMB share. Without one those menu items are greyed out.' }),
    jsx('h3', { children: 'Insert path in chat' }),
    jsx('p', { children: 'The Drive page takes the chat\'s place on screen. Insert path in chat goes into the chat you were last in ' +
      '(it opens that chat with the path in the composer). With no chat to go back to, the path is copied instead.' })
  ] })
}

export default {
  id: ID,
  name: 'Drive',
  description: 'Your drives in their own page: pick drives on the left, browse them side by side, open files on this computer.',
  defaultEnabled: false,
  register(ctx) {
    const style = document.createElement('style')
    style.textContent = CSS
    document.head.append(style)
    ctx.onDispose(() => style.remove())

    // Remember the chat the user was last in; the Drive page has no composer of its own.
    const remember = id => { if (id) lastSession = id }
    remember(host.state.focusedStoredSessionId.get())
    const unsub = host.state.focusedStoredSessionId.subscribe?.(remember) || (() => {})
    ctx.onDispose(() => unsub())

    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(DrivePage, { ctx }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, order: 54, data: { path: PATH, label: 'Drive', codicon: 'folder' } },
      { id: 'open', area: PALETTE_AREA, data: { id: `${ID}.open`, label: 'Open Drive',
        keywords: ['drive', 'files', 'folders', 'google drive', 'nas', 'share'], run: () => host.navigate(PATH) } }
    ])
    ctx.registerSettingsPage({ id: 'drive', title: 'Drive', icon: 'folder', render: () => jsx(SettingsPage, { ctx }) })

    // One palette command per drive ("Open NAS in Drive"), refreshed when the list changes.
    let disposeDrives = () => {}
    let known = ''
    const syncPalette = async () => {
      let drives
      try {
        drives = unwrap(await ctx.rest('/roots'))?.roots || []
      } catch {
        return
      }
      const sig = drives.map(d => `${d.key}:${d.label}`).join('|')
      if (sig === known) return
      known = sig
      disposeDrives()
      disposeDrives = ctx.registerMany(drives.map(d => ({ id: `open-${d.key}`, area: PALETTE_AREA,
        data: { id: `${ID}.open.${d.key}`, label: `Open ${d.label} in Drive`, keywords: ['drive', d.label.toLowerCase()],
          run: () => { $request.set(d.key); host.navigate(PATH) } } })))
    }
    void syncPalette()
    ctx.addEventListener(window, 'focus', () => void syncPalette())
    ctx.onDispose(() => disposeDrives())
  }
}
