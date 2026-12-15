# Changelog

## Unreleased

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
