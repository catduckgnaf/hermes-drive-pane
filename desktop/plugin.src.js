// Source of desktop/plugin.js (built with npm run build, which bundles the pinned preview renderers).
// Drive (plugin id advanced-drive): your drives (a Google Drive mirror, NAS shares, any folder on the gateway host) as their own
// Desktop page. Drives come from this profile's settings; the list on the left picks which ones are shown, and
// the shown ones stack on the right in resizable, collapsible sections, which can also be split into a left
// and a right side. Listings come from this plugin's backend
// (dashboard/plugin_api.py at /api/plugins/advanced-drive/), which confines every path to its drive and refuses
// every write on a drive whose settings do not say mode: write. Write drives get new file and folder, rename,
// move, copy, upload, delete to the drive's trash with restore, and text editing checked against the version
// that was opened. Vault drives render Obsidian notes (ported from Advanced Vault); the Hermes config drive
// edits the profile's YAML and JSON with secrets masked. Opening on this computer, revealing and the clipboard
// go through ctx.os; inserting a path into a chat goes through host.composer.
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
import { secureLinks } from './doclinks.mjs'
import { getDocument as getPdf } from 'pdfjs-dist/build/pdf.min.mjs'
import * as pdfWorker from 'pdfjs-dist/build/pdf.worker.min.mjs'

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
// Opened as text: shown in the viewer, and edited in place on a write drive.
const TEXTUAL = /\.(md|markdown|txt|text|ya?ml|json|jsonc|csv|tsv|ini|toml|conf|cfg|log|xml|html?|css|m?js|ts|py|sh|env\.example)$/i
const NOTE = /\.md$/i
const MAX_PDF_PAGES = 60
const MAX_PREVIEW_SHEETS = 32
const MAX_PREVIEW_ROWS = 1000
const MAX_PREVIEW_COLUMNS = 200
const CONFIG_HINT = 'Drives are set per profile in the plugin settings (Settings ▸ Plugins ▸ Drive, or ' +
  'hermes plugins config advanced-drive), as a list of {label, path} with optional mode (read or write), type ' +
  '(files, vault or hermes-config) and local map.'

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
.adr-mode{white-space:nowrap;font-size:10px;font-weight:500;padding:0 5px;border-radius:4px;border:1px solid var(--ui-stroke-secondary);color:var(--ui-text-tertiary)}
.adr-mode[data-mode=write]{color:var(--ui-accent);border-color:var(--ui-accent)}
.adr-tool{font:inherit;font-size:11.5px;padding:2px 6px;border-radius:5px;border:0;background:transparent;color:var(--ui-text-secondary);cursor:pointer;white-space:nowrap}
.adr-tool:hover{background:var(--ui-bg-secondary);color:var(--ui-text-primary)}
.adr-drop{outline:2px dashed var(--ui-accent);outline-offset:-4px}
.adr-modal-bg{position:fixed;inset:0;z-index:10001;background:rgba(0,0,0,.35);display:flex;align-items:center;justify-content:center}
.adr-modal{width:min(520px,92vw);max-height:86vh;display:flex;flex-direction:column;gap:10px;padding:16px;border-radius:10px;background:var(--ui-bg-elevated,var(--ui-bg-primary,#1b1b1f));border:1px solid var(--ui-stroke-secondary);box-shadow:0 16px 48px rgba(0,0,0,.4)}
.adr-modal[data-wide=true]{width:min(940px,94vw);height:min(720px,86vh)}
.adr-modal h3{margin:0;font-size:14px;font-weight:600}
.adr-modal p{margin:0;font-size:12.5px;line-height:18px;color:var(--ui-text-secondary)}
.adr-input{font:inherit;font-size:13px;padding:6px 8px;border-radius:6px;border:1px solid var(--ui-stroke-secondary);background:transparent;color:inherit;outline:none}
.adr-input:focus{border-color:var(--ui-accent)}
.adr-actions{display:flex;gap:8px;justify-content:flex-end;align-items:center}
.adr-err{font-size:12px;color:var(--ui-destructive,#d9534f)}
.adr-diff{margin:0;overflow:auto;flex:1;min-height:120px;font:11.5px/1.5 ui-monospace,Consolas,monospace;background:var(--ui-bg-secondary);border-radius:6px;padding:8px 10px;white-space:pre}
.adr-diff .a{color:var(--ui-success,#3fa66a)}
.adr-diff .d{color:var(--ui-destructive,#d9534f)}
.adr-diff .h{color:var(--ui-text-tertiary)}
.adr-banner{padding:6px 14px;font-size:12px;line-height:17px;color:var(--ui-text-secondary);background:var(--ui-bg-secondary);border-bottom:1px solid var(--ui-stroke-secondary)}
.adr-banner[data-kind=error]{color:var(--ui-destructive,#d9534f)}
.adr-editor{flex:1;min-height:0;width:100%;resize:none;border:0;outline:none;padding:12px 14px;font:12.5px/1.55 ui-monospace,Consolas,monospace;background:transparent;color:inherit;tab-size:2;white-space:pre;overflow:auto}
.adr-text{margin:0;padding:12px 14px;font:12.5px/1.55 ui-monospace,Consolas,monospace;white-space:pre-wrap;word-break:break-word}
.adr-edit-body{flex:1;min-height:0;display:flex;flex-direction:column}
.adr-pdf{display:flex;flex-direction:column;align-items:center;gap:12px;padding:12px;background:var(--ui-bg-secondary)}
.adr-pdf canvas{max-width:100%;height:auto;background:#fff;box-shadow:0 1px 4px rgba(0,0,0,.25)}
.adr-trash{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 10px;align-items:center;padding:7px 14px;border-bottom:1px solid var(--ui-stroke-secondary)}
.adr-trash small{display:block;font-size:11px;color:var(--ui-text-tertiary)}
.adr-hit{padding:6px 14px;cursor:pointer}
.adr-hit:hover{background:var(--ui-bg-secondary)}
.adr-hit b{font-size:12.5px;display:block}
.adr-hit span{font-size:11.5px;color:var(--ui-text-tertiary);display:block;overflow-wrap:anywhere}
.adn{padding:16px 20px 40px}
.adn-crumbs{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;color:var(--ui-text-tertiary);margin-bottom:6px}
.adn-fill{flex:1}
.adn-h1{font-size:22px;font-weight:700;line-height:1.2;margin:0 0 12px}
.adn-props{display:grid;grid-template-columns:minmax(90px,max-content) 1fr;gap:4px 16px;font-size:12.5px;padding:10px 12px;border-radius:8px;background:var(--ui-bg-secondary);margin:0 0 16px}
.adn-props dt{color:var(--ui-text-tertiary)}
.adn-props dd{margin:0;overflow-wrap:anywhere;display:flex;gap:4px;flex-wrap:wrap}
.adn-pill{font-size:11px;padding:0 6px;border-radius:4px;background:var(--ui-bg-tertiary,var(--ui-stroke-secondary))}
.adn-md{font-size:14px;line-height:1.65}
.adn-md h1,.adn-md h2,.adn-md h3,.adn-md h4,.adn-md h5,.adn-md h6{line-height:1.3;margin:1.3em 0 .5em;font-weight:650}
.adn-md h1{font-size:1.55em}.adn-md h2{font-size:1.3em}.adn-md h3{font-size:1.12em}.adn-md h4,.adn-md h5,.adn-md h6{font-size:1em}
.adn-md p{margin:.6em 0}
.adn-md ul,.adn-md ol{margin:.4em 0;padding-left:1.5em}
.adn-md li{margin:.15em 0}
.adn-md li>p{margin:0}
.adn-md li[data-task]{list-style:none;margin-left:-1.3em}
.adn-check{display:inline-block;width:12px;height:12px;border:1.5px solid var(--ui-text-tertiary);border-radius:3px;margin-right:8px;vertical-align:-1px}
.adn-md li[data-task=true] .adn-check{background:var(--ui-accent);border-color:var(--ui-accent)}
.adn-md li[data-task=true]>p{color:var(--ui-text-tertiary);text-decoration:line-through}
.adn-md code{font-family:ui-monospace,Consolas,monospace;font-size:.88em;padding:1px 5px;border-radius:4px;background:var(--ui-bg-secondary)}
.adn-md pre{background:var(--ui-bg-secondary);border-radius:8px;padding:12px 14px;overflow-x:auto;font-size:12.5px;line-height:1.55;margin:.8em 0}
.adn-md pre code{padding:0;background:none;font-size:inherit}
.adn-md blockquote{margin:.8em 0;padding:2px 14px;border-left:3px solid var(--ui-stroke-primary,var(--ui-stroke-secondary));color:var(--ui-text-secondary)}
.adn-md hr{border:0;border-top:1px solid var(--ui-stroke-secondary);margin:1.6em 0}
.adn-md table{border-collapse:collapse;margin:.8em 0;font-size:13px;display:block;overflow-x:auto}
.adn-md th,.adn-md td{border:1px solid var(--ui-stroke-secondary);padding:5px 10px}
.adn-md th{background:var(--ui-bg-secondary);font-weight:600}
.adn-md mark{background:color-mix(in srgb,var(--ui-accent) 28%,transparent);color:inherit;border-radius:3px;padding:0 2px}
.adn-md img{max-width:100%;border-radius:6px;display:block;margin:.6em 0}
.adn-link{color:var(--ui-accent);cursor:pointer;text-decoration:none}
.adn-link:hover{text-decoration:underline}
.adn-link[data-missing=true]{color:var(--ui-text-tertiary);text-decoration:underline dotted;cursor:default}
.adn-tag{color:var(--ui-accent);font-size:.92em}
.adn-callout{margin:.9em 0;padding:8px 14px 8px 12px;border-radius:8px;border-left:3px solid var(--ui-accent);background:var(--ui-bg-secondary)}
.adn-callout summary,.adn-ctitle{font-weight:600;display:flex;gap:8px;align-items:center}
.adn-callout summary{cursor:pointer}
.adn-callout[data-kind=warning],.adn-callout[data-kind=caution],.adn-callout[data-kind=attention]{border-left-color:var(--ui-warn,var(--ui-accent))}
.adn-callout[data-kind=danger],.adn-callout[data-kind=error],.adn-callout[data-kind=bug],.adn-callout[data-kind=failure]{border-left-color:var(--ui-destructive,var(--ui-accent))}
.adn-callout[data-kind=success],.adn-callout[data-kind=check],.adn-callout[data-kind=done],.adn-callout[data-kind=tip]{border-left-color:var(--ui-success,var(--ui-accent))}
.adn-embed{margin:.6em 0;padding:8px 12px;border:1px dashed var(--ui-stroke-secondary);border-radius:8px;font-size:13px;display:flex;gap:8px;align-items:center}
.adn-back{margin-top:32px;padding-top:12px;border-top:1px solid var(--ui-stroke-secondary)}
.adn-back h3{font-size:11.5px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--ui-text-tertiary);margin:0 0 8px}
.adn-back ul{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:4px;font-size:13px}
.adn-foot{font-size:11px;color:var(--ui-text-quaternary)}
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

/** A write's answer: the backend always answers 200 with {ok}; a refusal becomes an Error carrying its code
 *  ('readonly', 'conflict', 'invalid', 'refused') and, for a conflict, the diff. */
function okOrThrow(res) {
  const r = unwrap(res)
  if (r && r.ok === false) {
    const err = new Error(r.message || 'The drive refused that')
    err.code = r.code
    err.diff = r.diff || ''
    throw err
  }
  return r
}

const query = params => new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null)).toString()
const get = (ctx, path, params) => ctx.rest(`${path}?${query(params)}`).then(unwrap)
const post = (ctx, path, body) => ctx.rest(path, { method: 'POST', body }).then(okOrThrow)
const joinRel = (folder, name) => (folder ? `${folder}/${name}` : name)
const parentOf = rel => (rel.includes('/') ? rel.slice(0, rel.lastIndexOf('/')) : '')
const leafOf = rel => rel.split('/').pop()

// Listings reload when a write lands: every Browser watches this counter.
const $changed = atom(0)
let changes = 0
const changed = () => $changed.set(++changes)

// One dialog at a time, opened from anywhere on the page (Electron has no window.prompt).
const $dialog = atom(null)

/** What the PDF preview does when it cannot draw a file: open the original on this computer when the drive maps
 *  it there, or offer to copy its path. The original is never converted or changed. */
function pdfFallback(error, pages, localPath) {
  if (!error && pages > 0) return null
  const why = error ? `This PDF could not be drawn here (${error}).` : 'This PDF has no pages to draw.'
  return localPath
    ? { action: 'open', message: `${why} Open the original on this computer instead.`, target: localPath }
    : { action: 'copy', message: `${why} This drive has no local path on this computer, so copy its path instead.` }
}

function readFile(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result).replace(/^data:[^,]*,/, ''))
    r.onerror = () => reject(r.error || new Error('could not read the file'))
    r.readAsDataURL(file)
  })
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

// --------------------------------------------------------------------------- dialogs

let currentDialog = null
let dialogs = 0

function DiffView({ diff }) {
  if (!diff) return jsx('pre', { className: 'adr-diff', children: 'No changes.' })
  return jsx('pre', { className: 'adr-diff', children: diff.split('\n').map((l, i) => jsx('div', {
    className: l.startsWith('@@') ? 'h' : l.startsWith('+') && !l.startsWith('+++') ? 'a'
      : l.startsWith('-') && !l.startsWith('---') ? 'd' : undefined, children: l || ' ' }, i)) })
}

/** The page's one dialog: a title, a message, an optional name or path field, an optional diff, and buttons.
 *  A button's run() may be async; an error it throws is shown in the dialog, which then stays open. */
function Dialog({ dlg }) {
  const [value, setValue] = useState(dlg.value ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef(null)
  const close = () => { if (!busy && currentDialog === dlg) { currentDialog = null; $dialog.set(null) } }
  useEffect(() => {
    const el = input.current
    if (!el) return
    el.focus()
    const dot = dlg.select === 'stem' ? el.value.lastIndexOf('.') : -1
    el.setSelectionRange(0, dot > 0 ? dot : el.value.length)
  }, [dlg])
  const buttons = dlg.buttons || [{ label: 'Close', variant: 'ghost' }]
  const press = async b => {
    if (!b.run) return close()
    setBusy(true)
    setError('')
    try {
      await b.run(value)
      setBusy(false)
      if (currentDialog === dlg) { currentDialog = null; $dialog.set(null) }
    } catch (e) {
      setBusy(false)
      setError(String(e?.message || e))
    }
  }
  const primary = buttons.find(b => b.primary)
  return jsx('div', { className: 'adr-modal-bg', onPointerDown: ev => { if (ev.target === ev.currentTarget) close() },
    children: jsxs('div', { className: 'adr-modal', role: 'dialog', 'aria-modal': true, 'aria-label': dlg.title,
      'data-wide': Boolean(dlg.wide), onKeyDown: ev => { if (ev.key === 'Escape') { ev.stopPropagation(); close() } },
      children: [
        jsx('h3', { children: dlg.title }),
        dlg.message && jsx('p', { children: dlg.message }),
        dlg.input && jsx('input', { ref: input, className: 'adr-input', value, spellCheck: false, 'aria-label': dlg.title,
          onChange: ev => setValue(ev.target.value),
          onKeyDown: ev => { if (ev.key === 'Enter' && primary) { ev.preventDefault(); void press(primary) } } }),
        dlg.diff !== undefined && jsx(DiffView, { diff: dlg.diff }),
        error && jsx('div', { role: 'alert', className: 'adr-err', children: error }),
        jsx('div', { className: 'adr-actions', children: buttons.map(b => jsx(Button, { size: 'sm',
          variant: b.danger ? 'destructive' : b.primary ? undefined : b.variant || 'ghost', disabled: busy,
          onClick: () => void press(b), children: b.label }, b.label)) })
      ] }) })
}

function openDialog(dlg) {
  const d = { ...dlg, id: ++dialogs }
  currentDialog = d
  $dialog.set(d)
}

const CANCEL = { label: 'Cancel', variant: 'ghost' }

// --------------------------------------------------------------------------- the viewer beside the browsers

/** The viewer's frame: the file's name, Back when the viewer has followed a link, the caller's tools, Close. */
function Pane({ item, nav, onClose, title, tools = [], children }) {
  return jsxs('aside', { className: 'adr-prev', 'aria-label': `Preview ${item.name}`, children: [
    jsxs('div', { className: 'adr-prev-head', children: [
      nav?.back && jsx(Button, { size: 'sm', variant: 'ghost', onClick: nav.back, children: '← Back' }),
      jsx('strong', { title: item.abs, children: title || item.name }),
      ...tools.filter(Boolean),
      jsx(Button, { size: 'sm', variant: 'ghost', onClick: onClose, children: 'Close' })
    ] }),
    jsx('div', { className: 'adr-prev-body', children })
  ] })
}

function viewerKind(item, drive) {
  if (item.trash) return 'trash'
  if (/\.pdf$/i.test(item.rel)) return 'pdf'
  if (/\.(docx|xlsx)$/i.test(item.rel)) return 'doc'
  if (drive?.type === 'vault' && NOTE.test(item.rel) && !item.edit) return 'note'
  return 'text'
}

/** What opens beside the browsers: a document, a PDF, a rendered note, a text file (view or edit) or a trash.
 *  Following a wikilink or opening the editor stacks a view; Back returns to the one before. */
function Viewer({ ctx, item: first, drive, onClose }) {
  const [stack, setStack] = useState([first])
  const item = stack[stack.length - 1]
  const nav = {
    open: next => setStack(s => [...s, next]),
    back: stack.length > 1 ? () => setStack(s => s.slice(0, -1)) : null
  }
  const props = { ctx, item, drive, nav, onClose }
  const key = `${stack.length}:${item.rel}:${item.edit ? 'e' : ''}`
  switch (viewerKind(item, drive)) {
    case 'trash': return jsx(TrashView, props, key)
    case 'pdf': return jsx(PdfPreview, props, key)
    case 'doc': return jsx(DocumentPreview, props, key)
    case 'note': return jsx(NoteView, props, key)
    default: return jsx(TextView, props, key)
  }
}

/** PDFs drawn page by page with the bundled pdf.js, on this thread (its worker module is bundled too, so there is
 *  no worker file and no CDN). A file pdf.js cannot draw falls back to the original: opened on this computer when
 *  the drive maps it there, otherwise its path is offered for copying. */
function PdfPreview({ ctx, item, drive, nav, onClose }) {
  const pages = useRef(null)
  const [state, setState] = useState({ loading: true })
  const act = useMemo(() => actions(ctx), [ctx])
  useEffect(() => {
    let cancelled = false
    let doc = null
    setState({ loading: true })
    ;(async () => {
      const raw = unwrap(await ctx.rest(`/preview?${query({ root: item.root, path: item.rel })}`))
      if (!raw?.content || typeof raw.content !== 'string') throw new Error('invalid preview response')
      const binary = atob(raw.content)
      const bytes = new Uint8Array(binary.length)
      for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
      if (!globalThis.pdfjsWorker) globalThis.pdfjsWorker = pdfWorker
      doc = await getPdf({ data: bytes, useSystemFonts: true }).promise
      const box = pages.current
      if (cancelled || !box) return
      box.replaceChildren()
      const shown = Math.min(doc.numPages, MAX_PDF_PAGES)
      const width = Math.max(240, box.clientWidth - 24)
      const ratio = window.devicePixelRatio || 1
      for (let n = 1; n <= shown && !cancelled; n++) {
        const page = await doc.getPage(n)
        const viewport = page.getViewport({ scale: (width / page.getViewport({ scale: 1 }).width) * ratio })
        const canvas = document.createElement('canvas')
        canvas.width = Math.floor(viewport.width)
        canvas.height = Math.floor(viewport.height)
        canvas.style.width = `${Math.floor(viewport.width / ratio)}px`
        canvas.setAttribute('aria-label', `Page ${n}`)
        box.append(canvas)
        await page.render({ canvasContext: canvas.getContext('2d'), canvas, viewport }).promise
      }
      if (!cancelled) setState({ loading: false, pages: doc.numPages, shown })
    })().catch(e => { if (!cancelled) setState({ loading: false, error: String(e?.message || e) }) })
    return () => { cancelled = true; if (doc) void doc.destroy() }
  }, [ctx, item.root, item.rel])
  const lp = toLocal(drive?.local, item.rel)
  const fallback = state.loading ? null : pdfFallback(state.error, state.pages || 0, lp)
  return jsx(Pane, { item, nav, onClose, children: [
    state.loading && jsx('div', { className: 'adr-note', children: 'Loading preview…' }, 'l'),
    fallback && jsxs('div', { role: 'alert', className: 'adr-note', children: [
      jsx('p', { children: fallback.message }),
      fallback.action === 'open'
        ? jsx(Button, { size: 'sm', variant: 'outline', onClick: () => act.open(fallback.target), children: 'Open on this computer' })
        : jsx(Button, { size: 'sm', variant: 'outline', onClick: () => act.copy(item.abs), children: 'Copy path' })
    ] }, 'f'),
    state.shown < state.pages && jsx('div', { role: 'status', className: 'adr-note',
      children: `Showing the first ${state.shown} of ${state.pages} pages.` }, 'c'),
    jsx('div', { ref: pages, className: 'adr-pdf', hidden: Boolean(fallback) }, 'p')
  ] })
}

/** A text file: shown as it is, and on a write drive edited in place. Save asks the backend first: a file that
 *  changed since it was opened shows the diff instead of saving; on the Hermes config drive every save shows its
 *  diff first and text that does not parse is refused. */
function TextView({ ctx, item, drive, nav, onClose }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [draft, setDraft] = useState(null)
  const [banner, setBanner] = useState(null)
  const [saving, setSaving] = useState(false)
  const isConfig = drive?.type === 'hermes-config'
  const load = useCallback(async () => {
    setError('')
    try {
      const d = await get(ctx, '/text', { root: item.root, path: item.rel })
      setData(d)
      return d
    } catch (e) {
      setError(String(e?.message || e))
      return null
    }
  }, [ctx, item.root, item.rel])
  useEffect(() => { void load().then(d => { if (d && item.edit && d.editable) setDraft(d.text) }) }, [load, item.edit])
  const dirty = draft !== null && data !== null && draft !== data.text

  const conflict = diff => openDialog({ title: `${item.name} changed on disk`, wide: true, diff,
    message: 'It changed after you opened it, so nothing was saved. The diff is the file on disk now against your text.',
    buttons: [
      { label: 'Keep editing', variant: 'ghost' },
      { label: 'Copy my text', variant: 'outline', run: () => ctx.os.writeClipboard(draft) },
      { label: 'Load the disk version', primary: true, run: async () => { const d = await load(); if (d) setDraft(d.text) } }
    ] })
  const write = async () => {
    try {
      const res = await post(ctx, '/save', { root: item.root, path: item.rel, content: draft, base: data.sha256 })
      setData(d => ({ ...d, text: draft, sha256: res.sha256 }))
      setBanner(null)
      host.notify({ kind: 'info', message: `Saved ${item.name}` })
      changed()
    } catch (e) {
      if (e.code === 'conflict') conflict(e.diff)
      else throw e
    }
  }
  const save = async () => {
    if (!dirty || saving) return
    setSaving(true)
    try {
      const check = await post(ctx, '/check', { root: item.root, path: item.rel, content: draft, base: data.sha256 })
      if (check.changed) return conflict(check.diff)
      if (!check.valid && check.blocking) return setBanner({ kind: 'error', text: check.error })
      if (isConfig || !check.valid) {
        return openDialog({ title: `Save ${item.name}?`, wide: true, diff: check.diff,
          message: check.valid ? 'This is what will be written. Hidden values (__hidden_N__) keep their saved values.'
            : `${check.error} Save it anyway?`,
          buttons: [CANCEL, { label: 'Save', primary: true, run: write }] })
      }
      await write()
    } catch (e) {
      setBanner({ kind: 'error', text: String(e?.message || e) })
    } finally {
      setSaving(false)
    }
  }
  const discard = then => (dirty
    ? openDialog({ title: 'Discard your changes?', message: `${item.name} has edits that are not saved.`,
      buttons: [{ label: 'Keep editing', variant: 'ghost' }, { label: 'Discard', danger: true, run: () => then() }] })
    : then())
  const onKeyDown = ev => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 's') { ev.preventDefault(); void save() }
    if (ev.key === 'Tab' && !ev.shiftKey && !ev.ctrlKey && !ev.altKey) {
      ev.preventDefault()
      const el = ev.currentTarget
      const at = el.selectionStart
      setDraft(`${draft.slice(0, at)}  ${draft.slice(el.selectionEnd)}`)
      requestAnimationFrame(() => el.setSelectionRange(at + 2, at + 2))
    }
  }
  const editing = draft !== null
  let tools = []
  if (data && editing) {
    tools = [
      jsx(Button, { size: 'sm', disabled: !dirty || saving, onClick: () => void save(), children: saving ? 'Saving…' : 'Save' }, 's'),
      jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => discard(() => setDraft(null)), children: 'Done' }, 'd')
    ]
  } else if (data?.editable) {
    tools = [jsx(Button, { size: 'sm', variant: 'outline', onClick: () => setDraft(data.text), children: 'Edit' }, 'e')]
  }
  let body
  if (error) body = jsx('div', { role: 'alert', className: 'adr-note', children: `Could not open this file: ${error}` })
  else if (!data) body = jsx('div', { className: 'adr-note', children: 'Loading…' })
  else {
    body = jsxs('div', { className: 'adr-edit-body', style: { height: '100%' }, children: [
      !data.editable && data.readonly_reason && (drive?.writable || isConfig) &&
        jsx('div', { className: 'adr-banner', children: `Read-only here: ${data.readonly_reason}` }),
      data.hidden > 0 && jsx('div', { className: 'adr-banner', children:
        `${data.hidden} secret value${data.hidden === 1 ? ' is' : 's are'} hidden as __hidden_N__. Leave a placeholder as it is to keep its value, or type a new value to replace it.` }),
      banner && jsx('div', { role: 'alert', className: 'adr-banner', 'data-kind': banner.kind, children: banner.text }),
      editing
        ? jsx('textarea', { className: 'adr-editor', value: draft, spellCheck: false, 'aria-label': `Edit ${item.name}`,
          onChange: ev => setDraft(ev.target.value), onKeyDown, autoFocus: true })
        : jsx('pre', { className: 'adr-text', children: data.text || ' ' })
    ] })
  }
  return jsx(Pane, { item, nav, onClose: () => discard(onClose), tools, children: body })
}

// ------------------------------------------------------------------ Obsidian notes (ported from Advanced Vault)

function Inlines({ nodes, go }) {
  return (nodes || []).map((n, i) => jsx(Inline, { n, go }, i))
}

function Inline({ n, go }) {
  switch (n.t) {
    case 'text': return n.v
    case 'br': return jsx('br', {})
    case 'b': return jsx('strong', { children: jsx(Inlines, { nodes: n.c, go }) })
    case 'i': return jsx('em', { children: jsx(Inlines, { nodes: n.c, go }) })
    case 's': return jsx('del', { children: jsx(Inlines, { nodes: n.c, go }) })
    case 'mark': return jsx('mark', { children: jsx(Inlines, { nodes: n.c, go }) })
    case 'code': return jsx('code', { children: n.v })
    case 'tag': return jsx('span', { className: 'adn-tag', children: `#${n.v}` })
    case 'link':
      return jsx('a', { className: 'adn-link', href: n.href, title: n.href,
        onClick: e => { e.preventDefault(); go.external(n.href) }, children: jsx(Inlines, { nodes: n.c, go }) })
    case 'wikilink':
      return jsx('a', { className: 'adn-link', 'data-missing': Boolean(n.missing), href: '#',
        title: n.missing ? 'Not in this vault' : n.path,
        onClick: e => { e.preventDefault(); if (!n.missing) go.note(n.path, n.anchor) },
        children: jsx(Inlines, { nodes: n.c, go }) })
    case 'image':
      return n.missing
        ? jsx('span', { className: 'adn-link', 'data-missing': true, children: `![[${n.alt}]]` })
        : jsx(VaultImage, { path: n.path, alt: n.alt, width: n.width, go })
    case 'embed':
      return jsxs('span', { className: 'adn-embed', children: [
        n.kind === 'note' ? '▤' : '▢',
        n.missing
          ? jsx('span', { className: 'adn-link', 'data-missing': true, children: n.target })
          : jsx('a', { className: 'adn-link', href: '#', onClick: e => { e.preventDefault(); if (n.kind === 'note') go.note(n.path) },
            children: n.target })
      ] })
    default: return null
  }
}

function Blocks({ blocks, go }) {
  return (blocks || []).map((b, i) => jsx(Block, { b, go }, i))
}

function Block({ b, go }) {
  switch (b.t) {
    case 'h': return jsx(`h${b.level}`, { id: `adn-${b.id}`, children: jsx(Inlines, { nodes: b.c, go }) })
    case 'p': return jsx('p', { children: jsx(Inlines, { nodes: b.c, go }) })
    case 'hr': return jsx('hr', {})
    case 'code': return jsx('pre', { 'data-lang': b.lang || undefined, children: jsx('code', { children: b.text }) })
    case 'quote': return jsx('blockquote', { children: jsx(Blocks, { blocks: b.c, go }) })
    case 'callout': {
      const title = jsx(Inlines, { nodes: b.title, go })
      if (b.folded) {
        return jsxs('details', { className: 'adn-callout', 'data-kind': b.kind, children: [
          jsx('summary', { children: title }), jsx(Blocks, { blocks: b.c, go })] })
      }
      return jsxs('div', { className: 'adn-callout', 'data-kind': b.kind, children: [
        jsx('div', { className: 'adn-ctitle', children: title }), jsx(Blocks, { blocks: b.c, go })] })
    }
    case 'list': {
      const items = b.items.map((it, i) => jsxs('li', { 'data-task': it.task === null || it.task === undefined ? undefined : it.task,
        children: [it.task !== null && it.task !== undefined && jsx('span', { className: 'adn-check' }),
          jsx(Blocks, { blocks: it.c, go })] }, i))
      return b.ordered ? jsx('ol', { start: b.start, children: items }) : jsx('ul', { children: items })
    }
    case 'table':
      return jsxs('table', { children: [
        jsx('thead', { children: jsx('tr', { children: b.head.map((c, i) =>
          jsx('th', { style: b.align[i] ? { textAlign: b.align[i] } : undefined, children: jsx(Inlines, { nodes: c, go }) }, i)) }) }),
        jsx('tbody', { children: b.rows.map((row, r) => jsx('tr', { children: row.map((c, i) =>
          jsx('td', { style: b.align[i] ? { textAlign: b.align[i] } : undefined, children: jsx(Inlines, { nodes: c, go }) }, i)) }, r)) })
      ] })
    default: return null
  }
}

function VaultImage({ path, alt, width, go }) {
  const [state, setState] = useState(null)
  useEffect(() => {
    let cancelled = false
    get(go.ctx, '/image', { root: go.root, path })
      .then(d => { if (!cancelled) setState({ url: d.data_url }) })
      .catch(e => { if (!cancelled) setState({ error: String(e?.message || e) }) })
    return () => { cancelled = true }
  }, [go.ctx, go.root, path])
  if (state?.error) return jsx('span', { className: 'adn-link', 'data-missing': true, title: state.error, children: alt || path })
  if (!state) return jsx(GlyphSpinner, { ariaLabel: 'Loading image' })
  return jsx('img', { src: state.url, alt: alt || path, title: path, style: width ? { width: `${width}px` } : undefined })
}

function Properties({ meta }) {
  const keys = Object.keys(meta || {})
  if (!keys.length) return null
  const show = v => (Array.isArray(v)
    ? v.map((x, i) => jsx('span', { className: 'adn-pill', children: typeof x === 'object' ? JSON.stringify(x) : String(x) }, i))
    : typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v))
  return jsx('dl', { className: 'adn-props', children: keys.flatMap(k => [
    jsx('dt', { children: k }, `${k}-k`), jsx('dd', { children: show(meta[k]) }, `${k}-v`)]) })
}

/** A vault note rendered the way Advanced Vault renders it: properties, Markdown, wikilinks that open in place,
 *  embedded images, backlinks, Open in Obsidian. Edit opens the same file in the text editor on a write drive. */
function NoteView({ ctx, item, drive, nav, onClose }) {
  const [state, setState] = useState(null)
  const top = useRef(null)
  const go = useMemo(() => ({
    ctx,
    root: item.root,
    note: (path, anchor) => nav.open({ root: item.root, rel: path, name: leafOf(path), anchor,
      abs: `${(drive?.root || '').replace(/\/$/, '')}/${path}` }),
    external: url => { void ctx.os.openExternal(url).then(ok => { if (!ok) host.notify({ kind: 'info', message: url }) }) }
  }), [ctx, item.root, drive?.root])
  useEffect(() => {
    let cancelled = false
    get(ctx, '/note', { root: item.root, path: item.rel })
      .then(d => { if (!cancelled) setState({ note: d }) })
      .catch(e => { if (!cancelled) setState({ error: String(e?.message || e) }) })
    return () => { cancelled = true }
  }, [ctx, item.root, item.rel])
  useEffect(() => {
    if (!state?.note) return
    const el = item.anchor ? document.getElementById(`adn-${item.anchor}`) : null
    if (el) el.scrollIntoView({ block: 'start' })
    else top.current?.scrollIntoView({ block: 'start' })
  }, [state, item.anchor])
  const n = state?.note
  const tools = [
    n?.obsidian_url && jsx(Button, { size: 'sm', variant: 'ghost', title: n.obsidian_url, onClick: () => go.external(n.obsidian_url),
      children: 'Open in Obsidian' }, 'o'),
    drive?.writable && jsx(Button, { size: 'sm', variant: 'outline', onClick: () => nav.open({ ...item, edit: true }), children: 'Edit' }, 'e')
  ]
  let body
  if (state?.error) body = jsx('div', { role: 'alert', className: 'adr-note', children: `Could not open this note: ${state.error}` })
  else if (!n) body = jsx('div', { className: 'adr-note', children: 'Loading…' })
  else {
    body = jsxs('article', { className: 'adn', ref: top, children: [
      jsxs('div', { className: 'adn-crumbs', children: [
        jsx('span', { children: n.path.split('/').slice(0, -1).join(' / ') || drive?.label || 'Vault' }),
        jsx('span', { className: 'adn-fill' }),
        n.modified && jsx('span', { children: `edited ${relativeTime(n.modified * 1000)}` })
      ] }),
      jsx('h1', { className: 'adn-h1', children: n.title }),
      jsx(Properties, { meta: n.frontmatter }),
      jsx('div', { className: 'adn-md', children: jsx(Blocks, { blocks: n.blocks, go }) }),
      jsxs('section', { className: 'adn-back', children: [
        jsx('h3', { children: `Backlinks · ${n.backlinks.length}` }),
        n.backlinks.length
          ? jsx('ul', { children: n.backlinks.map(b => jsx('li', { children: jsx('a', { className: 'adn-link', href: '#', title: b.path,
            onClick: e => { e.preventDefault(); go.note(b.path) }, children: b.title }) }, b.path)) })
          : jsx('div', { className: 'adn-foot', children: 'No other note links here.' })
      ] })
    ] })
  }
  return jsx(Pane, { item, nav, onClose, title: n?.title, tools, children: body })
}

/** A drive's trash: what was deleted, from where, and when it is removed for good; Restore puts it back. */
function TrashView({ ctx, item, drive, nav, onClose }) {
  const [state, setState] = useState({ loading: true })
  const tick = useValue($changed)
  const load = useCallback(async () => {
    try {
      setState({ data: await get(ctx, '/trash', { root: item.root }) })
    } catch (e) {
      setState({ error: String(e?.message || e) })
    }
  }, [ctx, item.root])
  useEffect(() => { void load() }, [load, tick])
  const restoreAs = (e, why) => openDialog({ title: `Restore ${e.name}`, input: true, value: e.path,
    message: `${why} Restore it under another path inside ${drive?.label || 'the drive'}:`,
    buttons: [CANCEL, { label: 'Restore', primary: true, run: async to => {
      await post(ctx, '/restore', { root: item.root, id: e.id, to: to.trim() })
      changed()
    } }] })
  const restore = async e => {
    try {
      const r = await post(ctx, '/restore', { root: item.root, id: e.id })
      host.notify({ kind: 'info', message: `Restored ${r.path}` })
      changed()
    } catch (err) {
      if (err.code === 'conflict') restoreAs(e, `${err.message}.`)
      else host.notify({ kind: 'error', message: String(err?.message || err) })
    }
  }
  const purge = e => openDialog({ title: `Delete ${e.name} for good?`, message: 'It leaves the trash and cannot be restored.',
    buttons: [CANCEL, { label: 'Delete for good', danger: true, run: async () => {
      await post(ctx, '/purge', { root: item.root, id: e.id })
      changed()
    } }] })
  let body
  if (state.error) body = jsx('div', { role: 'alert', className: 'adr-note', children: `Could not read the trash: ${state.error}` })
  else if (!state.data) body = jsx('div', { className: 'adr-note', children: 'Loading…' })
  else if (!state.data.entries.length) {
    body = jsx('div', { className: 'adr-note', children: `The trash is empty. Deleted items stay here for ${state.data.days} days.` })
  } else {
    body = jsxs('div', { children: [
      jsx('div', { className: 'adr-note', children: `Deleted items stay here for ${state.data.days} days, then are removed for good.` }),
      ...state.data.entries.map(e => jsxs('div', { className: 'adr-trash', children: [
        jsxs('div', { style: { minWidth: 0 }, children: [
          jsx('div', { className: 'adr-name', title: e.path, children: `${e.dir ? '▸ ' : ''}${e.name}` }),
          jsx('small', { children: `from /${parentOf(e.path)} · deleted ${fmtTime(e.deleted)} · removed ${new Date(e.expires * 1000).toLocaleDateString()}` })
        ] }),
        drive?.writable && jsxs('div', { style: { display: 'flex', gap: '4px' }, children: [
          jsx(Button, { size: 'sm', variant: 'outline', onClick: () => void restore(e), children: 'Restore' }),
          jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => purge(e), children: 'Delete' })
        ] })
      ] }, e.id))
    ] })
  }
  return jsx(Pane, { item, nav, onClose, tools: [jsx(Button, { size: 'sm', variant: 'ghost', title: 'Refresh', onClick: () => void load(), children: '↻' }, 'r')],
    children: body })
}

/** A read-only preview of a .docx or .xlsx file beside the browsers. The backend sends the original bytes
 *  (at most 20 MiB, only from inside the drive); they are rendered here and never written anywhere. */
function DocumentPreview({ ctx, item, nav, onClose }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const docHost = useRef(null)
  const lower = item.name.toLowerCase()
  useEffect(() => {
    let cancelled = false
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
      if (lower.endsWith('.docx')) {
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
    return () => { cancelled = true }
  }, [ctx, item.root, item.rel, lower])
  useEffect(() => {
    if (!data?.docx || !docHost.current) return undefined
    let cancelled = false
    const target = docHost.current
    target.replaceChildren()
    // Rendered off the page and attached only once its links are safe. HTML embedded in the file (altChunk) is
    // never rendered: the library would put it in an iframe without a sandbox.
    const staging = document.createElement('div')
    renderDocx(data.docx, staging, undefined, { inWrapper: false, ignoreWidth: true, ignoreHeight: true,
      renderHeaders: true, renderFooters: true, renderFootnotes: true, renderEndnotes: true, renderAltChunks: false })
      .then(() => {
        if (cancelled) return
        secureLinks(staging, document.baseURI, url => {
          void ctx.os.openExternal(url).then(ok => { if (!ok) host.notify({ kind: 'info', message: url }) })
        })
        target.replaceChildren(...staging.childNodes)
      })
      .catch(e => { if (!cancelled) setError(String(e?.message || e)) })
    return () => { cancelled = true }
  }, [data, ctx])
  const sheet = data?.sheets?.[data.active]
  let body
  if (error) body = jsx('div', { role: 'alert', className: 'adr-note', children: `Could not preview this file: ${error}` })
  else if (!data) body = jsx('div', { className: 'adr-note', children: 'Loading preview…' })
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
  return jsx(Pane, { item, nav, onClose, children: body })
}

/** A copy's default name: "Report copy.pdf" next to "Report.pdf". */
function copyName(name) {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? `${name.slice(0, dot)} copy${name.slice(dot)}` : `${name} copy`
}

/** The write actions of one drive, as dialogs. Every one goes to the backend, which refuses it unless the drive is
 *  set to mode: write; these only decide what the page offers. */
function fileOps(ctx, drive, { onPreview, path, setSel }) {
  const root = drive.key
  const abs = rel => `${drive.root.replace(/\/$/, '')}/${rel}`
  const where = path ? `/${path}` : drive.label
  const ops = {
    newFile: () => openDialog({ title: `New file in ${where}`, input: true, select: 'stem',
      value: drive.type === 'vault' ? 'Untitled.md' : 'untitled.txt',
      buttons: [CANCEL, { label: 'Create', primary: true, run: async name => {
        const rel = joinRel(path, name.trim())
        await post(ctx, '/save', { root, path: rel, content: '', create: true })
        changed()
        if (TEXTUAL.test(rel)) onPreview({ root, rel, abs: abs(rel), name: leafOf(rel), edit: true })
      } }] }),
    newFolder: () => openDialog({ title: `New folder in ${where}`, input: true, value: 'New folder',
      buttons: [CANCEL, { label: 'Create', primary: true, run: async name => {
        await post(ctx, '/mkdir', { root, path: joinRel(path, name.trim()) })
        changed()
      } }] }),
    rename: it => openDialog({ title: `Rename ${leafOf(it.rel)}`, input: true, value: leafOf(it.rel), select: it.dir ? 'all' : 'stem',
      buttons: [CANCEL, { label: 'Rename', primary: true, run: async name => {
        await post(ctx, '/move', { root, path: it.rel, to: joinRel(parentOf(it.rel), name.trim()) })
        setSel(null)
        changed()
      } }] }),
    move: it => openDialog({ title: `Move ${leafOf(it.rel)}`, input: true, value: it.rel,
      message: `Its new path inside ${drive.label}. Folders on the way must exist.`,
      buttons: [CANCEL, { label: 'Move', primary: true, run: async to => {
        await post(ctx, '/move', { root, path: it.rel, to: to.trim() })
        setSel(null)
        changed()
      } }] }),
    copy: it => openDialog({ title: `Copy ${leafOf(it.rel)}`, input: true, value: joinRel(parentOf(it.rel), copyName(leafOf(it.rel))),
      message: `The copy's path inside ${drive.label}.${it.dir ? ' Links inside the folder are not copied.' : ''}`,
      buttons: [CANCEL, { label: 'Copy', primary: true, run: async to => {
        await post(ctx, '/copy', { root, path: it.rel, to: to.trim() })
        changed()
      } }] }),
    remove: it => openDialog({ title: `Move ${leafOf(it.rel)} to the trash?`,
      message: `It goes to ${drive.label}'s trash, where it can be restored for ${drive.trash_days || 30} days.`,
      buttons: [CANCEL, { label: 'Move to trash', danger: true, run: async () => {
        await post(ctx, '/delete', { root, path: it.rel })
        setSel(null)
        changed()
      } }] }),
    upload: async files => {
      let done = 0
      for (const file of Array.from(files || [])) {
        try {
          await post(ctx, '/upload', { root, path, name: file.name, content: await readFile(file) })
          done++
        } catch (e) {
          host.notify({ kind: 'error', message: `${file.name}: ${String(e?.message || e)}` })
        }
      }
      if (done) {
        host.notify({ kind: 'info', message: `Uploaded ${done} file${done === 1 ? '' : 's'} to ${where}` })
        changed()
      }
    },
    trash: () => onPreview({ root, rel: '', abs: drive.root, name: `${drive.label} trash`, trash: true }),
    edit: it => onPreview({ root, rel: it.rel, abs: it.abs, name: leafOf(it.rel), edit: true })
  }
  return ops
}

/** One drive's browser: breadcrumbs, filter, hidden toggle, a listing with size and date, a selection bar. The
 *  header folds the section away, and moves it to the other side of a split view. A write drive adds new file,
 *  new folder, upload (also by dropping files on the listing) and its trash, and rename, move, copy, edit and
 *  delete on each item. A vault drive's filter box searches every note on Enter. */
function Browser({ ctx, drive, style, onPreview, collapsed, onFold, side, onSide }) {
  const pathKey = `path:${drive.key}`
  const [path, setPath] = useState(() => ctx.storage.get(pathKey) || '')
  const [hidden, setHidden] = useState(false)
  const [filter, setFilter] = useState('')
  const [results, setResults] = useState(null)
  const [state, setState] = useState({ loading: true })
  const [sel, setSel] = useState(null)
  const [menu, setMenu] = useState(null)
  const [dropping, setDropping] = useState(false)
  const closeMenu = useCallback(() => setMenu(null), [])
  const act = useMemo(() => actions(ctx), [ctx])
  const tick = useValue($changed)
  const upload = useRef(null)
  // Only the newest request may land, so a slow reply for a folder already left can't overwrite the current one.
  const reqId = useRef(0)
  const writable = Boolean(drive.writable) && drive.type !== 'hermes-config'
  const isVault = drive.type === 'vault'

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
      if (p && /not a folder|outside|not found/i.test(msg)) { setPath(''); return }
      setState({ loading: false, error: msg })
    }
  }, [ctx, drive.key, pathKey, hidden])

  useEffect(() => { void load(path) }, [path, load, tick])
  useEffect(() => { setSel(null); setFilter(''); setResults(null) }, [path])

  const go = p => setPath(p)
  const crumbs = path ? path.split('/') : []
  const base = state.data?.abs || drive.root
  const itemFor = e => ({ rel: path ? `${path}/${e.name}` : e.name, abs: `${base.replace(/\/$/, '')}/${e.name}`, dir: e.dir })
  const ops = useMemo(() => fileOps(ctx, drive, { onPreview, path, setSel }), [ctx, drive, onPreview, path])

  const preview = it => onPreview({ root: drive.key, rel: it.rel, abs: it.abs, name: it.rel.split('/').pop() })
  const viewable = rel => PREVIEWABLE.test(rel) || TEXTUAL.test(rel)
  const activate = it => {
    if (it.dir) return go(it.rel)
    if (viewable(it.rel)) return preview(it)
    const lp = toLocal(drive.local, it.rel)
    if (lp) void act.open(lp)
    else void act.insert(it.abs)
  }

  const menuItems = ({ rel, abs, dir, here }) => {
    const lp = toLocal(drive.local, rel)
    const items = []
    if (dir && !here) items.push({ label: 'Open', run: () => go(rel) })
    if (!dir && viewable(rel)) items.push({ label: isVault && NOTE.test(rel) ? 'Open note' : 'Preview', run: () => preview({ rel, abs, dir }) })
    if (!dir && TEXTUAL.test(rel) && drive.writable) items.push({ label: 'Edit', run: () => ops.edit({ rel, abs }) })
    items.push(
      { label: 'Open on this computer', disabled: !lp, why: NO_LOCAL, hint: lp, run: () => act.open(lp) },
      { label: REVEAL_LABEL, disabled: !lp, why: NO_LOCAL, hint: lp, run: () => act.reveal(lp) },
      '-',
      { label: 'Insert path in chat', hint: abs, run: () => act.insert(abs) },
      { label: 'Copy path', hint: abs, run: () => act.copy(abs) },
      { label: 'Copy local path', disabled: !lp, why: NO_LOCAL, hint: lp, run: () => act.copy(lp) }
    )
    if (writable && !here) {
      const it = { rel, abs, dir }
      items.push('-',
        { label: 'Rename…', hint: 'F2', run: () => ops.rename(it) },
        { label: 'Move…', run: () => ops.move(it) },
        { label: 'Copy…', run: () => ops.copy(it) },
        { label: 'Move to trash', hint: 'Delete', run: () => ops.remove(it) })
    }
    if (here) {
      items.push('-', { label: 'Refresh', run: () => load(path) })
      if (writable) {
        items.push({ label: 'New file…', run: ops.newFile }, { label: 'New folder…', run: ops.newFolder },
          { label: 'Upload files…', run: () => upload.current?.click() }, { label: 'Trash', run: ops.trash })
      }
    }
    return items
  }
  const openMenu = (ev, it) => {
    ev.preventDefault()
    ev.stopPropagation()
    setMenu({ x: ev.clientX, y: ev.clientY, items: menuItems(it) })
  }
  const search = async () => {
    const q = filter.trim()
    if (!isVault || q.length < 2) return
    try {
      setResults({ q, data: await get(ctx, '/search', { root: drive.key, q }) })
    } catch (e) {
      setResults({ q, error: String(e?.message || e) })
    }
  }
  const onKeyDown = ev => {
    if (!sel || !writable || ev.target !== ev.currentTarget) return
    if (ev.key === 'Delete') { ev.preventDefault(); ops.remove(sel) }
    if (ev.key === 'F2') { ev.preventDefault(); ops.rename(sel) }
  }
  const drop = writable ? {
    onDragOver: ev => { if (ev.dataTransfer?.types?.includes('Files')) { ev.preventDefault(); setDropping(true) } },
    onDragLeave: () => setDropping(false),
    onDrop: ev => {
      if (!ev.dataTransfer?.files?.length) return
      ev.preventDefault()
      setDropping(false)
      void ops.upload(ev.dataTransfer.files)
    }
  } : {}

  const modeLabel = drive.mode === 'write' ? 'write' : 'read-only'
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
    jsx('span', { className: 'adr-mode', 'data-mode': drive.mode, title: drive.mode === 'write'
      ? 'This drive can be changed (mode: write)' : 'This drive is read-only (set mode: write in its settings to change files)',
    children: modeLabel }),
    !collapsed && state.loading && jsx(GlyphSpinner, { ariaLabel: 'Loading' }),
    !collapsed && writable && jsx('button', { className: 'adr-tool', title: 'New file', onClick: ops.newFile, children: '+ File' }),
    !collapsed && writable && jsx('button', { className: 'adr-tool', title: 'New folder', onClick: ops.newFolder, children: '+ Folder' }),
    !collapsed && writable && jsx('button', { className: 'adr-tool', title: 'Upload files (or drop them on the list)',
      onClick: () => upload.current?.click(), children: 'Upload' }),
    !collapsed && writable && jsx('button', { className: 'adr-tool', title: `${drive.label}'s trash`, onClick: ops.trash, children: 'Trash' }),
    writable && jsx('input', { ref: upload, type: 'file', multiple: true, hidden: true,
      onChange: ev => { const files = ev.target.files; void ops.upload(files).finally(() => { ev.target.value = '' }) } }),
    !collapsed && jsx('input', { className: 'adr-filter', placeholder: isVault ? 'Filter or search' : 'Filter',
      title: isVault ? 'Filters this folder; Enter searches every note in the vault' : undefined,
      value: filter, spellCheck: false, onChange: ev => { setFilter(ev.target.value); if (!ev.target.value) setResults(null) },
      onKeyDown: ev => {
        if (ev.key === 'Escape') { setFilter(''); setResults(null) }
        if (ev.key === 'Enter') void search()
      } }),
    !collapsed && drive.type !== 'hermes-config' && jsx('span', { className: 'adr-tog', 'data-on': hidden, title: 'Show hidden files',
      onClick: () => setHidden(h => !h), children: '.*' }),
    !collapsed && jsx('span', { className: 'adr-tog', title: 'Refresh', onClick: () => load(path), children: '↻' }),
    onSide && jsx('button', { className: 'adr-side', title: side === 'right' ? `Move ${drive.label} to the left side` : `Move ${drive.label} to the right side`,
      'aria-label': side === 'right' ? `Move ${drive.label} to the left side` : `Move ${drive.label} to the right side`,
      onClick: onSide, children: side === 'right' ? '◧ Left' : 'Right ◨' })
  ] })

  let body
  if (results) {
    const rows = results.data?.results || []
    body = jsxs('div', { children: [
      jsxs('div', { className: 'adr-note', children: [`Notes matching “${results.q}”. `,
        jsx('span', { className: 'adr-crumb', onClick: () => { setResults(null); setFilter('') }, children: 'Back to the folder' })] }),
      results.error && jsx('div', { role: 'alert', className: 'adr-note', children: results.error }),
      ...rows.map(r => jsxs('div', { className: 'adr-hit', title: r.path,
        onClick: () => onPreview({ root: drive.key, rel: r.path, abs: `${drive.root.replace(/\/$/, '')}/${r.path}`, name: leafOf(r.path) }),
        children: [jsx('b', { children: r.title }), jsx('span', { children: r.snippet || r.path })] }, r.path)),
      results.data && !rows.length && jsx('div', { className: 'adr-note', children: 'No note matches.' }),
      results.data?.partial && jsx('div', { className: 'adr-note', children: 'Showing the first matches; narrow the search for more.' })
    ] })
  } else if (state.error) {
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
    !sel.dir && viewable(sel.rel) && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => preview(sel), children: 'Preview' }),
    !sel.dir && TEXTUAL.test(sel.rel) && drive.writable && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => ops.edit(sel), children: 'Edit' }),
    jsx(Button, { size: 'sm', variant: 'ghost', disabled: !selLocal, title: selLocal || NO_LOCAL,
      onClick: () => act.open(selLocal), children: 'Open on this computer' }),
    jsx(Button, { size: 'sm', variant: 'ghost', disabled: !selLocal, title: selLocal || NO_LOCAL,
      onClick: () => act.reveal(selLocal), children: REVEAL_LABEL }),
    jsx(Button, { size: 'sm', variant: 'outline', onClick: () => act.insert(sel.abs), children: 'Insert in chat' }),
    jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => act.copy(sel.abs), children: 'Copy path' }),
    writable && jsx(Button, { size: 'sm', variant: 'ghost', title: 'Rename (F2)', onClick: () => ops.rename(sel), children: 'Rename' }),
    writable && jsx(Button, { size: 'sm', variant: 'ghost', title: 'Move to trash (Delete)', onClick: () => ops.remove(sel), children: 'Delete' })
  ] })

  return jsxs('section', { className: 'adr-sec', 'data-collapsed': Boolean(collapsed), style, children: [
    head,
    !collapsed && jsx('div', { className: `adr-body${dropping ? ' adr-drop' : ''}`, tabIndex: 0, onKeyDown, onScroll: closeMenu,
      ...drop, children: body }),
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
      const next = (Array.isArray(data?.roots) ? data.roots : []).map(r => ({ ...r, trash_days: data.trash_days }))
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
  const dialog = useValue($dialog)
  const [preview, setPreviewRaw] = useState(null)
  // Each open gets a fresh viewer, so opening the same file again reloads it.
  const opened = useRef(0)
  const setPreview = useCallback(item => setPreviewRaw(item ? { ...item, n: ++opened.current } : null), [])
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
              d.label,
              jsx('span', { className: 'adr-mode', 'data-mode': d.mode, title: d.mode === 'write' ? 'Files can be changed' : 'Read-only',
                children: [d.type === 'vault' ? 'vault' : d.type === 'hermes-config' ? 'config' : '', d.mode === 'write' ? 'write' : 'read']
                  .filter(Boolean).join(' · ') })] }),
            jsx('span', { className: 'adr-drive-path', title: d.root, children: d.root })
          ] })
        ] }, d.key)
    }) }),
    jsx('div', { className: 'adr-rail-foot', children: active.length < keys.length
      ? jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => setShown(keys), children: 'Show all drives' })
      : 'Click a drive to show only it; tick drives to stack them. Double-click a file to open it: PDF, Word, Excel, text and notes open here. Drives set to write can be changed; deletes go to each drive\'s trash.' })
  ] })

  return jsxs('div', { className: 'adr', children: [rail,
    jsx('div', { className: 'adr-main', children: jsxs('div', { className: 'adr-work', children: [
      jsx(Panes, { ctx, drives: visible, right, onPreview: setPreview, collapsed, onFold: key => setCollapsed(toggleKey(collapsed, key)),
        onSide: moveSide }),
      preview && visible.some(d => d.key === preview.root) &&
        jsx(Viewer, { ctx, item: preview, drive: drives.find(d => d.key === preview.root), onClose: () => setPreview(null) },
          `${preview.root}:${preview.rel}:${preview.n}`)
    ] }) }),
    dialog && jsx(Dialog, { dlg: dialog }, dialog.id)] })
}

function SettingsPage({ ctx }) {
  const { drives, error } = useDrives(ctx)
  return jsxs('div', { className: 'adr-settings', children: [
    jsx('h3', { children: 'Drives for this profile' }),
    error && jsx('p', { children: `The backend did not answer: ${error}` }),
    drives && !drives.length && jsx('p', { children: 'None configured yet.' }),
    drives && drives.length > 0 && jsx('table', { children: jsxs('tbody', { children: [
      jsxs('tr', { children: [jsx('th', { children: 'Drive' }), jsx('th', { children: 'Type' }), jsx('th', { children: 'Mode' }),
        jsx('th', { children: 'On the gateway' }), jsx('th', { children: 'On this computer' })] }),
      ...drives.map(d => jsxs('tr', { children: [
        jsx('td', { children: d.label }), jsx('td', { children: d.type || 'files' }),
        jsx('td', { children: d.mode === 'write' ? (d.writable ? 'write' : 'write (not on this gateway)') : 'read' }),
        jsx('td', { children: jsx('code', { children: d.root }) }),
        jsx('td', { children: toLocal(d.local, '') ? jsx('code', { children: toLocal(d.local, '') })
          : Object.keys(d.local?.[OS] || {}).length ? `subfolders: ${Object.keys(d.local[OS]).join(', ')}` : 'not mapped' })
      ] }, d.key))
    ] }) }),
    jsx('p', { children: CONFIG_HINT }),
    jsx('h3', { children: 'Read and write' }),
    jsx('p', { children: 'Drives are read-only unless their entry says mode: write, and the backend refuses every change to a ' +
      'read-only drive. A write drive gets new file and folder, rename, move, copy, upload and in-place text editing; ' +
      'Delete moves an item into the drive\'s own trash folder, where it can be restored until trash_days pass. Saves ' +
      'are refused when the file changed since it was opened, and show the difference instead.' }),
    jsx('h3', { children: 'Vault and Hermes config drives' }),
    jsx('p', { children: 'type: vault renders Obsidian notes with wikilinks, backlinks and embedded images (without a path it ' +
      'uses this profile\'s WIKI_PATH). type: hermes-config lists this profile\'s own YAML and JSON files, never .env, auth.json ' +
      'or credential files; secret values show as __hidden_N__ and keep their value when left as they are; a save that does not ' +
      'parse is refused, and generated files such as SOUL.md open read-only.' }),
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
  description: 'Your drives in their own page: browse them side by side, preview and edit files, open them on this computer.',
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
