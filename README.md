![advanced-drive](assets/catalog-banner.png)

# Drive

Your drives as their own page in Hermes Desktop: a Google Drive mirror, a NAS share, a media library, any folder on the machine that runs the gateway. It sits in the sidebar as **Drive** (route `/advanced-drive`).

The agent can already read those folders. This lets me see them, and hand the agent a path without typing it.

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
- **Preview.** PDF, Word (`.docx`) and Excel (`.xlsx`) files preview beside the browsers: double-click one, or use Preview in its bar or menu. Spreadsheets show at most 32 sheets of 1000 rows by 200 columns; files over 20 MiB are not previewed. The renderers (`docx-preview` 0.4.1, `xlsx` 0.18.5) are pinned in `package.json` and bundled into `desktop/plugin.js`; nothing loads from a CDN.
- **Read-only.** The backend lists folders and, for a preview you ask for, reads that one file. It never writes, renames or deletes.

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
            local:
              windows: {media: '\\nas\media'}       # only the media subfolder is shared
        max_entries: 2000
```

| Key | Default | Meaning |
| --- | --- | --- |
| `roots` | `[]` | up to 12 drives, top to bottom. `path` is an absolute folder on the gateway host. `label` and `key` are optional (`key` keeps the remembered folder across renames). A bare path string also works. Invalid entries are skipped. |
| `roots[].local` | none | where the same files appear on desktop computers, per OS (`windows`, `macos`, `linux`): a map of subfolder prefix to local path, `""` for the whole drive, longest prefix wins. An OS value can be a plain string (the whole drive); `local` itself can be a string (every OS). Enables Open on this computer and Show in Explorer/Finder. |
| `max_entries` | `2000` | per-folder cap (50 to 20000). Folders always list first; only files are cut off. |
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
- **Files read:** directory listings (names, sizes, modified times) of the configured drives, and the contents of a `.pdf`, `.docx` or `.xlsx` file (at most 20 MiB) when you open its preview. Only inside each drive's real folder: `..` is refused, a leading `/` means the drive's top, and symlinks are resolved and checked against the drive. Settings come from the active profile's config through `hermes_cli.config.load_config_readonly`; with `shared_settings: true`, the root home's `config.yaml` is also read (only this plugin's entry is used).
- **Files written:** none.
- **Backend:** `GET /api/plugins/advanced-drive/roots`, `/root?root=<key>`, `/list?root=<key>&path=...&hidden=...`, `/preview?root=<key>&path=...`, inside Hermes' authenticated dashboard mount. A request names a drive by key, never by path.
- **Desktop page (`desktop/plugin.js`):** built from `desktop/plugin.src.js` by `npm ci && npm run build` (esbuild), which bundles the two pinned renderers; CI rebuilds it and fails if the committed file differs. Previews render in the page: PDFs in a sandboxed frame from a local blob, Word documents as page markup, spreadsheets as a table. At runtime it imports only `@hermes/plugin-sdk`, `react` and `react/jsx-runtime`; talks only to its own backend through `ctx.rest`; opens and reveals local paths with `ctx.os.openExternal` / `ctx.os.revealPath` and copies with `ctx.os.writeClipboard`, only when you click; inserts paths with `host.composer.insertText` and, to reach the chat you were last in, `host.openSession`; reads `host.state.focusedStoredSessionId` for that. Registers one page, one sidebar row, palette commands and one settings page; keeps the shown drives, folders and section sizes in `ctx.storage`.
- **Hooks, tools, commands, background work:** none.
- **Core modules used:** `hermes_constants` (`get_hermes_home`, `get_default_hermes_root`) and `hermes_cli.config.load_config_readonly`; `hermes_yaml` (Hermes' YAML loader) only when PyYAML is absent and a profile sets `shared_settings`. No private Hermes internals.

## Uninstall

`hermes plugins disable advanced-drive` (in each profile), switch its Desktop half off under Plugins, and remove `plugins.entries.advanced-drive` from the configs if you like. It leaves no data behind.

## License

MIT
