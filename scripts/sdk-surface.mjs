// Keeps the built Desktop bundle inside the Hermes plugin SDK surface (plugin catalog rule 8).
//
// The bundled preview libraries (jszip inside docx-preview, pdf.js) carry fallbacks for browsers
// and set-ups this page never runs in: a <script>-tag timer and a string-to-function setImmediate
// for engines without MessageChannel, and dynamic imports of a separate pdf.js worker file and of
// its no-WebAssembly image decoders. Drive draws PDFs with the bundled worker on the page thread
// and names no worker or decoder URL, so none of those paths can run here. Nous's admission lint
// (hermes_cli/plugin_validate_desktop.py) refuses them all the same, and it is right to: a listed
// plugin.js must not be able to inject a script, evaluate a string or import a second file.
//
// applySdkSurface() removes each fallback from the esbuild output. Every patch must match exactly
// the number of times stated; a dependency upgrade that moves the code fails the build instead of
// shipping an unpatched bundle. surfaceFindings() mirrors the lint's refusals for a fast local test;
// the Catalog validate workflow runs the real `hermes plugins validate`.

const PATCHES = [
  {
    name: 'jszip (lie): script-tag timer for engines without MutationObserver or MessageChannel',
    find: /"document" in (\w+) && "onreadystatechange" in \1\.document\.createElement\("script"\) \? function\(\) \{[\s\S]*?\} : (function\(\) \{\s*setTimeout\(\w+, 0\);\s*\})/g,
    replace: '$2',
    count: 1,
  },
  {
    name: 'jszip (setImmediate): script-tag timer for engines without postMessage or MessageChannel',
    find: /(\w+) && "onreadystatechange" in \1\.createElement\("script"\) \? \([\s\S]*?\}\) : (function\(\w+\) \{\s*setTimeout\(\w+, 0, \w+\);\s*\})/g,
    replace: '$2',
    count: 1,
  },
  {
    name: 'jszip (setImmediate): a string callback compiled with the Function constructor',
    find: /"function" != typeof (\w+) && \(\1 = new Function\("" \+ \1\)\);/g,
    replace: 'if ("function" != typeof $1) throw new TypeError("setImmediate needs a function");',
    count: 1,
  },
  {
    name: 'pdf.js: wrapper that imports a cross-origin worker file',
    find: /const (\w+) = `await import\("\$\{new URL\(\w+, window\.location\)\.href\}"\);`;\s*return URL\.createObjectURL\(new Blob\(\[\1\], \{ type: "text\/javascript" \}\)\);/g,
    replace: 'throw new Error("Drive draws PDFs with its bundled pdf.js worker; no worker file is loaded.");',
    count: 1,
  },
  {
    name: 'pdf.js: import of a separate worker file',
    find: /return \(await import\(\s*\/\*webpackIgnore: true\*\/\s*\/\*@vite-ignore\*\/\s*this\.workerSrc\s*\)\)\.WorkerMessageHandler;/g,
    replace: 'throw new Error("Drive draws PDFs with its bundled pdf.js worker; no worker file is loaded.");',
    count: 1,
  },
  {
    name: 'pdf.js: import of a no-WebAssembly image decoder file',
    find: /const \{ default: \w+ \} = await import\(\s*\/\*webpackIgnore: true\*\/\s*\/\*@vite-ignore\*\/\s*`\$\{\w+\.#\w+\}\$\{this\._noWasmFilename\}`\s*\);\s*return \{ exports: \w+\(\w+\) \};/g,
    replace: 'throw new Error("Drive loads no separate pdf.js image decoder.");',
    count: 1,
  },
]

export function applySdkSurface(source) {
  let out = source
  for (const patch of PATCHES) {
    const hits = out.match(patch.find)?.length ?? 0
    if (hits !== patch.count) {
      throw new Error(`SDK surface patch matched ${hits} time(s), expected ${patch.count}: ${patch.name}`)
    }
    out = out.replace(patch.find, patch.replace)
  }
  const left = surfaceFindings(out)
  if (left.length) {
    throw new Error(`Desktop bundle still steps outside the plugin SDK surface: ${left.map((f) => `${f.rule} (line ${f.line})`).join('; ')}`)
  }
  return out
}

// The refusals of hermes_cli/plugin_validate_desktop.py (_FORBIDDEN), applied to the raw source.
// The lint strips comments first; raw text is the stricter reading.
const FORBIDDEN = [
  ['dynamic code evaluation', /(?<![\w$.])eval\(|\bnew\s+Function\(/g],
  ['dynamic import outside the SDK', /\bimport\(\s*(?!['"](?:@hermes\/plugin-sdk|react)(?:\/[\w/-]*)?['"]\s*\))/g],
  ['remote import outside the SDK', /\bimport\s+(?:[^;'"]*?\bfrom\s*)?['"][a-zA-Z][\w+.-]*:/g],
  ['script injection', /createElement\(\s*['"]script['"]\s*\)|<script\b/g],
  ['app DOM reach', /\bdocument\.(?:querySelector(?:All)?|getElementsBy\w+|getElementById)\(\s*[`'"][^`'"]*\[data-(?:slot|tour|sidebar|testid)\b/g],
  ['app DOM reach', /\.observe\(\s*document\.body\s*,\s*\{[^}]*\b(?:childList|subtree)\b/g],
  ['preview guest reach', /\b(?:querySelector(?:All)?|closest|getElementsByTagName|createElement)\(\s*[`'"]webview\b/g],
]

export function surfaceFindings(source) {
  const findings = []
  for (const [rule, pattern] of FORBIDDEN) {
    for (const match of source.matchAll(pattern)) {
      findings.push({ rule, line: source.slice(0, match.index).split('\n').length })
    }
  }
  return findings.sort((a, b) => a.line - b.line)
}
