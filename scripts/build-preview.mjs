import { readFile, writeFile } from 'node:fs/promises'
import { build } from 'esbuild'
import { applySdkSurface } from './sdk-surface.mjs'

const outfile = 'desktop/plugin.js'

await build({
  entryPoints: ['desktop/plugin.src.js'],
  outfile,
  bundle: true,
  format: 'esm',
  platform: 'browser',
  target: ['chrome120'],
  external: ['@hermes/plugin-sdk', 'react', 'react/jsx-runtime'],
  legalComments: 'none',
  sourcemap: false,
  minify: false,
})
// Drop the bundled libraries' script-tag, string-eval and dynamic-import fallbacks (catalog rule 8).
await writeFile(outfile, applySdkSurface(await readFile(outfile, 'utf8')))
console.log('Built desktop/plugin.js with pinned local renderer dependencies')
