# Changelog

## 0.2.4

- **Word previews never render embedded HTML.** `docx-preview` puts it in an iframe without a sandbox, so it is turned off.
- **Links in Word files are checked.** Web and email links open through Hermes, bookmarks scroll inside the preview, and every other kind (`javascript:`, `file:`, ...) does nothing. Links are made safe before the document is attached to the page.
- **SheetJS 0.20.3** from cdn.sheetjs.com replaces 0.18.5 (CVE-2023-30533, CVE-2024-22363), with its integrity hash in the lockfile.
- **The config drive hides more Hermes credential files:** `webhook_subscriptions.json`, `honcho.json`, `mem0.json`, `teams_pipeline_store.json`, `gateway-connections.json` and copies of them are neither listed nor opened.
- **A files or vault drive that is or contains the Hermes home, or a profile's home, is refused,** since it would show `.env` and `auth.json`. A folder inside it still works.

## 0.2.3

- **The Desktop bundle stays inside the plugin SDK surface** (Hermes plugin catalog rule 8). The bundled preview libraries carried fallbacks this page never runs: jszip's script-tag timer and string-to-function `setImmediate`, and pdf.js's dynamic imports of a separate worker file and of its no-WebAssembly image decoders. The build now removes them (`scripts/sdk-surface.mjs`) and fails when a dependency upgrade moves one. Previews are unchanged: PDFs were already drawn with the bundled worker on the page thread, and no worker or decoder URL was ever set. `hermes plugins validate` passes its `desktop surface` check, and a new `Catalog validate` workflow runs it on every pull request.
- Drive settings and vault files are read with Hermes' own YAML loader first, as the config drive already did; PyYAML is only the fallback.

## 0.2.2

- **Read and write** ([#7](https://github.com/catduckgnaf/hermes-drive-pane/issues/7)). Each drive gets `mode: read | write`; drives without one stay read-only, and the backend refuses every write to them. Write drives get new file and folder, rename, move, copy, upload (button or drop), in-place text editing and delete to a per-drive trash with restore (`trash_days`, default 30). Writes are atomic (temp file, fsync, rename), never overwrite a name, never pass through a symlink or into another filesystem, and a save is refused with a diff when the file changed since it was opened.
- **Vault drives** (`type: vault`) replace Advanced Vault: Obsidian notes render with properties, wikilinks, embeds, backlinks, search and Open in Obsidian. The reader is ported from Advanced Vault and its tests run against it here.
- **Hermes config drive** (`type: hermes-config`): the active profile's YAML and JSON files, never `.env`, `auth.json` or credential files. Secrets show as `__hidden_N__` and keep their value when left alone; saves show a diff and are refused when they do not parse; `SOUL.md` and a profile's fleet-policy copy open read-only. Never calls `save_config()`.
- **PDF preview** ([#4](https://github.com/catduckgnaf/hermes-drive-pane/issues/4)): PDFs are drawn with bundled pdf.js instead of a sandboxed frame, which showed a blank page. A PDF that cannot be drawn offers the original on this computer (or its path).
- Text files (Markdown, YAML, JSON, plain text) open in the viewer.

- **Named Drive.** The visible name is now **Drive** (page title, empty states, settings page, plugin label). The plugin ID stays `advanced-drive`, so the route, backend URL and `plugins.entries.advanced-drive` settings do not change.
- **Collapsible drive sections.** Each drive's header folds it down to just the header; the open drives share the room.
- **Split view.** Put drives in a second column on the right (Split in the Drives header, or Right/Left in a drive's header), with a draggable vertical divider. Folds, sides and sizes are remembered.

## 0.2.1

- **Advanced Drive.** The plugin is now `advanced-drive`, a page of its own in Hermes Desktop (sidebar row **Drive**, route `/advanced-drive`) instead of a tab in the right sidebar. The drives are listed on the left: click one to show only it, tick several to stack them on the right in resizable sections.
- **Document previews** (from 0.2.0's preview work) move into the page: PDF, Word and Excel files preview in a panel beside the browsers instead of a floating dialog, with the same bounds (20 MiB, 32 sheets, 1000 rows, 200 columns) and the backend route now confined like listings.
- Each browser gains a filter box, Size and Modified columns, and a selection bar (Open on this computer, Show in Explorer/Finder, Insert in chat, Copy path). Double-click opens a folder, or a file on this computer when the drive has a local map. The right-click menu is unchanged.
- **Insert path in chat** from the page goes into the chat you were last in (it opens that chat); with no chat to go back to, the path is copied.
- A settings page under Settings ▸ Plugins ▸ Advanced Drive shows this profile's drives and their local paths; palette commands *Open Drive* and *Open &lt;drive&gt; in Drive*.
- **Per profile, no built-in drives.** Drives come from the active profile's settings, read through `get_hermes_home()` on every call. `shared_settings: true` opts a profile into the root home's drive list. The shipped default list is empty.
- **Confinement.** Paths with `..` are refused, a leading `/` means the drive's top, and symlinks are resolved: one leading outside its drive shows dimmed as a link and cannot be opened.
- Tests, CI against Hermes v1.0.0 (plus the bundle checks and a rebuild that must match the committed `desktop/plugin.js`), the Version bump workflow, banner and screenshot tools.
- Upgrading from `drive-pane`: disable and remove `drive-pane`, install `advanced-drive`, and move the `roots` list from `plugins.entries.drive-pane.settings` to `plugins.entries.advanced-drive.settings`.

## 0.2.0

- Configurable sections, a second default root, the right-click menu (open on this computer, reveal, insert, copy) and the `local` map.

## 0.1.0

- First version: a read-only Google Drive tab in the right sidebar.
