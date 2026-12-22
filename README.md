![advanced-drive](assets/catalog-banner.png)

# Drive

Your drives as their own page in Hermes Desktop: a Google Drive mirror, a NAS share, an Obsidian vault, any folder on the machine that runs the gateway, and the active profile's own Hermes config files. It sits in the sidebar as **Drive** (route `/advanced-drive`).

The agent can already read those folders. This lets me see them, change them when I say a drive may be changed, and hand the agent a path without typing it.

Every drive is **read-only** unless its settings say `mode: write`. The backend enforces that, not the page.

![The Drive page in Hermes Desktop](assets/screenshot.png)

*Sample data, rendered by `tools/make_screenshot.py`; no real drives.*

## How it works

- **Drives on the left.** Every drive configured for the profile, with its folder and a dot for whether it is reachable right now. Click a drive to show only it; tick several to stack them on the right. Drag a divider between two drives to resize them (double-click resets).
- **Collapse.** Each drive's header has a ▾ button that folds that drive down to its header, so the others get the room; ▸ opens it again. Dividers only move between two open drives. Folds are remembered.
- **Split view.** With two or more drives shown, **Split** in the Drives header puts the last drive in a second column on the right; **Unsplit** brings everything back to one column. **Right ◨** / **◧ Left** in a drive's header moves that one drive to the other side. Drag the vertical divider to resize the columns (double-click resets). The split is remembered.
- **Browse.** Breadcrumbs, a filter box, `.*` for hidden files, refresh. Folders list first, with size and modified date for files. Each drive remembers the folder it was in.
- **Act on an item.** Click selects it and shows a bar with **Open on this computer**, **Show in Explorer** (Finder, file manager), **Insert in chat** and **Copy path**. Double-click opens a folder, or a file on this computer when the drive has a local map (otherwise it inserts the path). Right-click has the same list plus **Copy local path**; right-click empty space for the folder being shown.
- **Links** that point outside their drive (Unraid's relative `docker` or `system` links, for example) show dimmed as `link` and cannot be opened.
- **Insert path in chat.** The Drive page takes the chat's place, so there is no composer on screen. The path goes into the chat you were last in: the page opens it with the path added to the draft. With no chat to go back to, the path is copied instead.
- **Preview.** PDF, Word (`.docx`), Excel (`.xlsx`) and text files (Markdown, YAML, JSON, plain text and similar) open beside the browsers: double-click one, or use Preview in its bar or menu. PDFs are drawn page by page (the first 60 pages) with pdf.js; one it cannot draw falls back to the original, opened on this computer when the drive has a local map, otherwise its path is offered for copying. Spreadsheets show at most 32 sheets of 1000 rows by 200 columns; files over 20 MiB are not previewed. The renderers (`docx-preview` 0.4.1, `xlsx` 0.20.3, `pdfjs-dist` 6.5.438) are pinned in `package.json` and bundled into `desktop/plugin.js`; nothing loads from a CDN.

### Write drives

A drive whose settings say `mode: write` adds, in its header and on right-click:

- **New file, New folder, Upload** (also by dropping files on the listing, up to 25 MiB each), **Rename** (F2), **Move**, **Copy** and **Move to trash** (Delete).
- **Edit** for text files (up to 2 MiB, UTF-8): Save (Ctrl+S) checks that the file is still the one you opened. If anything changed it underneath, nothing is saved and you get the diff, with Load the disk version or Copy my text. Saving a YAML or JSON file that does not parse asks first.
- **Trash.** Delete moves the item into the drive's own `.advanced-drive-trash` folder in one rename. The Trash view lists what was deleted, from where, and when it goes for good (`trash_days`, 30 by default); Restore puts it back, making missing folders on the way, and asks for another path if the name is taken.

How the backend keeps that safe:

- Every write is refused unless the drive says `mode: write`. Existing drives, with no `mode`, stay read-only.
- Paths are cleaned like reads (`..` refused, a leading `/` means the drive's top) and then walked from the drive's real folder one segment at a time without following any symlink, so no write goes through a link, inside the drive or out of it, and none goes into a folder on another filesystem mounted inside the drive. Reads still follow links that stay inside the drive.
- Text and uploads go to a temp file in the target folder, are fsynced, then renamed into place. New names are claimed first, so nothing is overwritten; move, copy and restore refuse a name that is taken. No operation leaves a half-moved state.
- Writes need a POSIX gateway host (Linux, macOS). On another host a write drive shows as read-only.

### Vault drives

`type: vault` makes a drive an Obsidian vault, read the way Advanced Vault reads it (its reader is ported here; Advanced Vault's own tests run against it): Markdown notes render with properties, callouts, tasks, tables, `[[wikilinks]]` and Markdown links that open in place, embedded images, backlinks and an Open in Obsidian link. Enter in the filter box searches every note's name and text. `.obsidian` and other dot folders are never shown; `ignore` hides more. Without a `path`, the drive is this profile's `WIKI_PATH`. With `mode: write`, notes edit as text like any other file.

### The Hermes config drive

`type: hermes-config` (no path) lists the **active profile's** own config files: the YAML and JSON files at the top of its home (`config.yaml`, `profile.yaml` and so on), `SOUL.md`, cron's `jobs.json` and plugin config files under `plugins/`. It never lists or opens `.env`, `auth.json`, keys, Hermes' other credential files (`webhook_subscriptions.json`, `honcho.json`, `mem0.json`, `teams_pipeline_store.json`, `gateway-connections.json` and copies of them) or anything named like a credential, never another profile, sessions, logs or memories.

- **Secrets are masked.** A value under a key that names a secret (`api_key`, `bot_token`, `password`, `Authorization`, ...) shows as `__hidden_1__`, `__hidden_2__`. A placeholder you leave alone keeps its saved value; type a real value to replace it. Environment references like `${OPENAI_API_KEY}` are shown as they are. Secrets are found by parsing the file, so every YAML style counts (flow mappings, lists, block scalars); a file that does not parse is not opened here, since its secrets could not be found reliably.
- **Saves are checked.** Every save shows its diff first. Text that does not parse as YAML or JSON (or a `config.yaml` that is not a mapping) is refused.
- **Generated files open read-only** with a note naming what to edit instead: `SOUL.md`, and in a named profile its copy of `model-fleet-policy.yaml`. Add more with `generated_files`.
- **Only edits in place.** No new files, renames, moves, copies, uploads or deletes here.
- The file is written directly, never through Hermes' `save_config()` (which writes the root home's config, not the active profile's).

## Install

Needs Hermes Agent and Hermes Desktop 1.0 or newer.

1. **Agent half**, on the machine that runs the gateway:

   ```bash
   hermes plugins install catduckgnaf/hermes-drive-pane --enable
   ```

   A gateway serving several profiles mounts each profile's dashboard plugins from that profile's `plugins.enabled`, so enable it in every profile you point Desktop at: `hermes -p <profile> plugins enable advanced-drive`.

2. **Add your drives** (next section), then **restart the gateway** once. The backend mounts only at start-up; later edits to the drive list apply without a restart.

3. **Desktop half.** When Desktop runs on a different machine than the gateway, install the page there too: **Hermes Market → Plugins → Install from Git**, enter `catduckgnaf/hermes-drive-pane`, keep the Desktop target checked, then switch it on under **Plugins** (it ships switched off).

**Drive** appears in the sidebar.

### Updating

- **Agent half:** `hermes plugins update advanced-drive`, then restart the gateway.
- **Desktop half:** Desktop has no Update button for pages installed from Git. Run **Install from Git** again with the same repository and check **force reinstall**.

## Configure

Per profile, under `plugins.entries.advanced-drive.settings` in that profile's `config.yaml`, or `hermes -p <profile> plugins config advanced-drive`:

```yaml
plugins:
  entries:
    advanced-drive:
      settings:
        roots:
          - label: Google Drive
            path: /srv/google-drive
            local:
              windows: '\\nas\CloudBackup\Google'   # the whole drive, on Windows
              macos: /Volumes/Google
          - label: NAS
            path: /srv/nas
            mode: write                             # files here can be changed
            local:
              windows: {media: '\\nas\media'}       # only the media subfolder is shared
          - label: Notes
            type: vault                             # no path: this profile's WIKI_PATH
            ignore: [raw, _archive]
          - type: hermes-config
            mode: write
        max_entries: 2000
        trash_days: 30
```

| Key | Default | Meaning |
| --- | --- | --- |
| `roots` | `[]` | up to 12 drives, top to bottom. `path` is an absolute folder on the gateway host. `label` and `key` are optional (`key` keeps the remembered folder across renames). A bare path string also works. Invalid entries are skipped. |
| `roots[].mode` | `read` | `write` lets the page change files on this drive. Anything else is read-only. |
| `roots[].type` | `files` | `vault` for an Obsidian vault (path defaults to this profile's `WIKI_PATH`), `hermes-config` for this profile's own config files (no path). |
| `roots[].ignore` | none | vault drives: fnmatch patterns to leave out (`raw`, `_archive`, `*.canvas`). |
| `roots[].local` | none | where the same files appear on desktop computers, per OS (`windows`, `macos`, `linux`): a map of subfolder prefix to local path, `""` for the whole drive, longest prefix wins. An OS value can be a plain string (the whole drive); `local` itself can be a string (every OS). Enables Open on this computer and Show in Explorer/Finder. |
| `max_entries` | `2000` | per-folder cap (50 to 20000). Folders always list first; only files are cut off. |
| `trash_days` | `30` | how long deleted items stay restorable in each drive's trash (1 to 365). |
| `generated_files` | `{}` | more files the Hermes config drive opens read-only, as `{file name: what to edit instead}`. |
| `shared_settings` | `false` | `true` uses the root home's `roots` and `max_entries` instead of this profile's, so one list serves every profile that turns it on |

The page picks up changes when the window regains focus or when you press ↻ next to *Drives*.

## Building the page

`desktop/plugin.js` is generated. Edit `desktop/plugin.src.js`, then:

```bash
npm ci
npm run build
```

## Disclosure

- **Network:** none. The page talks only to its own backend; the backend makes no network calls. Drives that are network mounts (SMB, NFS, sshfs) are read through the operating system like any folder.
- **Credentials:** none read, stored or needed.
- **Files read:** directory listings (names, sizes, modified times) of the configured drives, the contents of a `.pdf`, `.docx` or `.xlsx` file (at most 20 MiB) or a text file (at most 2 MiB) when you open it, and on vault drives the vault's notes (for links, backlinks and search) and embedded images (at most 10 MiB). Only inside each drive's real folder: `..` is refused, a leading `/` means the drive's top, and symlinks are resolved and checked against the drive. A files or vault drive whose folder is or contains the Hermes home, or any profile's home, is refused. The Hermes config drive reads only the active profile's config files listed above, never `.env`, `auth.json` or credential files. Settings come from the active profile's config through `hermes_cli.config.load_config_readonly`; with `shared_settings: true`, the root home's `config.yaml` is also read (only this plugin's entry is used). A vault drive without a path reads `WIKI_PATH` through `agent.secret_scope.get_secret`.
- **Files written:** only on drives set to `mode: write`, and only when you act: the file you save, create, upload, rename, move or copy, the folder you create, and the drive's `.advanced-drive-trash` folder (deleted items and a small `meta.json` each, removed after `trash_days`). On the Hermes config drive, only the config file you edit.
- **Backend:** inside Hermes' authenticated dashboard mount at `/api/plugins/advanced-drive/`. Reads: `GET roots`, `root`, `list`, `preview`, `text`, `note`, `image`, `search`, `resolve`, `trash`. Writes: `POST check` (diff and parse check, writes nothing), `save`, `mkdir`, `move`, `copy`, `delete`, `restore`, `purge`, `upload`, each refused unless the drive is `mode: write`. A request names a drive by key, never by path.
- **Desktop page (`desktop/plugin.js`):** built from `desktop/plugin.src.js` by `npm ci && npm run build` (esbuild; SheetJS comes from cdn.sheetjs.com with its integrity hash in the lockfile, so newer npm versions need `npm ci --allow-remote=all`), which bundles the three pinned renderers and then removes the fallbacks they carry that a listed plugin may not have (a script-tag timer, a string-to-function `setImmediate`, dynamic imports of a separate pdf.js worker or image decoder; `scripts/sdk-surface.mjs`), so the bundle has no dynamic code evaluation, no dynamic import and no script injection; CI rebuilds it and fails if the committed file differs. Previews render in the page: PDFs as canvases drawn by pdf.js on the page's own thread (its worker module is bundled; it sets `globalThis.pdfjsWorker` for that), Word documents as page markup (HTML embedded in the file is not rendered; web and email links open with `ctx.os.openExternal`, bookmarks scroll, and any other link does nothing), spreadsheets as a table, notes as React elements from the backend's parsed tree (never raw HTML). At runtime it imports only `@hermes/plugin-sdk`, `react` and `react/jsx-runtime`; talks only to its own backend through `ctx.rest`; opens and reveals local paths with `ctx.os.openExternal` / `ctx.os.revealPath` and copies with `ctx.os.writeClipboard`, only when you click; inserts paths with `host.composer.insertText` and, to reach the chat you were last in, `host.openSession`; reads `host.state.focusedStoredSessionId` for that. Registers one page, one sidebar row, palette commands and one settings page; keeps the shown drives, folders and section sizes in `ctx.storage`.
- **Hooks, tools, commands, background work:** none.
- **Core modules used:** `hermes_constants` (`get_hermes_home`, `get_default_hermes_root`), `hermes_cli.config.load_config_readonly`, `hermes_yaml` (Hermes' YAML loader: config drive validation, note properties, and `shared_settings` when PyYAML is absent) and `agent.secret_scope.get_secret` (a vault drive's `WIKI_PATH`). Never `save_config()`. No private Hermes internals, no core changes.

## Uninstall

`hermes plugins disable advanced-drive` (in each profile), switch its Desktop half off under Plugins, and remove `plugins.entries.advanced-drive` from the configs if you like. A write drive keeps its `.advanced-drive-trash` folder (deleted items not yet purged); delete it once you are sure.

## License

MIT
