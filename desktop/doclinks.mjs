// Links inside a rendered Word file. The file is untrusted, so no anchor keeps its href: web and email links open
// through the host, bookmarks scroll inside the document, and every other kind (javascript:, file:, ...) is inert.
const ALLOWED = new Set(['http:', 'https:', 'mailto:'])

export function docLink(raw, base) {
  const href = String(raw || '').trim()
  if (!href) return null
  const page = String(base || '').split('#')[0]
  const hash = href.indexOf('#')
  // docx-preview writes a bookmark link as the page's own address plus #name.
  if (hash >= 0 && (hash === 0 || href.slice(0, hash) === page)) {
    let id = href.slice(hash + 1)
    try { id = decodeURIComponent(id) } catch { /* keep it as written */ }
    return id ? { kind: 'anchor', id } : null
  }
  let url
  try { url = new URL(href) } catch { return null }
  return ALLOWED.has(url.protocol) ? { kind: 'external', url: url.href } : null
}

export function secureLinks(container, base, openExternal) {
  for (const a of container.querySelectorAll('a')) {
    const link = docLink(a.getAttribute('href'), base)
    a.removeAttribute('href')
    a.removeAttribute('target')
    if (!link) continue
    const go = event => {
      event.preventDefault()
      if (link.kind === 'external') openExternal(link.url)
      else [...a.closest('.adr-doc')?.querySelectorAll('[id]') || []].find(el => el.id === link.id)?.scrollIntoView()
    }
    a.setAttribute('role', 'link')
    a.setAttribute('tabindex', '0')
    if (link.kind === 'external') a.setAttribute('title', link.url)
    a.style.cursor = 'pointer'
    a.addEventListener('click', go)
    a.addEventListener('keydown', event => { if (event.key === 'Enter') go(event) })
  }
}
