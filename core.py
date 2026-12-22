"""advanced-drive core: settings, drives and the read side (listings and previews).

A drive is a folder on the gateway host (a Google Drive mirror, an SMB or sshfs mount, any local folder)
named in the active profile's ``plugins.entries.advanced-drive.settings.roots``. Requests name a drive by
key and a path inside it; every path is resolved and confined to that drive's real folder, so ``..``,
absolute paths and symlinks that lead elsewhere never escape it. Nothing in this module writes: writes live in
``fsops`` and are refused unless the drive says ``mode: write``.

A drive has a ``type``: ``files`` (the default), ``vault`` (an Obsidian vault, rendered by ``vault``) or
``hermes-config`` (the active profile's own YAML and JSON files, filtered and masked by ``configdrive``).

Settings are per profile, read on every call through ``get_hermes_home()`` / ``load_config_readonly``.
``shared_settings: true`` in a profile opts it into the root home's drive list instead (read-only).
"""
from __future__ import annotations

import base64
import logging
import os
import re
import stat as stat_mod
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

PLUGIN = "advanced-drive"
LOCAL_OSES = ("windows", "macos", "linux")
MAX_ROOTS = 12
DEFAULT_MAX_ENTRIES = 2000
MAX_PATH = 4096
MAX_PREVIEW_BYTES = 20 * 1024 * 1024
PREVIEW_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
DEFAULT_TRASH_DAYS = 30
DEFAULTS: dict[str, Any] = {"roots": [], "max_entries": DEFAULT_MAX_ENTRIES, "shared_settings": False,
                            "trash_days": DEFAULT_TRASH_DAYS, "generated_files": {}}
MODES = ("read", "write")
TYPES = ("files", "vault", "hermes-config")
TYPE_ALIASES = {"": "files", "folder": "files", "obsidian": "vault", "config": "hermes-config",
                "hermes_config": "hermes-config"}
TRASH = ".advanced-drive-trash"
WIKI_ENV = "WIKI_PATH"

logger = logging.getLogger(__name__)


class DriveError(Exception):
    """A request the drive cannot answer; ``status`` is the HTTP status the transport should use."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Root(NamedTuple):
    key: str
    label: str
    path: Path
    local: dict[str, dict[str, str]]
    mode: str = "read"          # "write" only when the drive's settings say so
    kind: str = "files"         # files | vault | hermes-config
    ignore: tuple = ()          # vault drives: fnmatch patterns left out

    @property
    def writable(self) -> bool:
        return self.mode == "write"


# --------------------------------------------------------------------------- settings

def profile_home() -> Path:
    """The active profile's home, resolved on every call."""
    from hermes_constants import get_hermes_home
    return Path(get_hermes_home()).expanduser()


def root_home() -> Path:
    """The Hermes root home, derived from the active profile's home."""
    from hermes_constants import get_default_hermes_root
    return Path(get_default_hermes_root(home=profile_home())).expanduser()


def _entry_settings(config: Any) -> dict:
    plugins = config.get("plugins") if isinstance(config, dict) else None
    entries = plugins.get("entries") if isinstance(plugins, dict) else None
    entry = entries.get(PLUGIN) if isinstance(entries, dict) else None
    given = entry.get("settings") if isinstance(entry, dict) else None
    return dict(given) if isinstance(given, dict) else {}


def _profile_config() -> dict:
    """The active profile's config (Hermes' read-only, profile-scoped loader)."""
    from hermes_cli.config import load_config_readonly
    return load_config_readonly() or {}


def yaml_load(path: Path) -> dict:
    """A YAML mapping from ``path``, read-only; ``{}`` when the file is missing or not a mapping. Uses
    the loader Hermes reads its own config with (Hermes 1.0 ships without PyYAML)."""
    try:
        import hermes_yaml as yaml
    except ImportError:
        import yaml
    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def _root_config() -> dict:
    """The root home's config.yaml. Only read for a profile that opts in with ``shared_settings``."""
    return yaml_load(root_home() / "config.yaml")


def settings() -> dict:
    """This plugin's settings for the active profile, over the defaults. With ``shared_settings: true`` the
    drive list and entry cap come from the root home's settings instead."""
    out = dict(DEFAULTS)
    try:
        mine = _entry_settings(_profile_config())
    except Exception as exc:  # no config access: the defaults still answer
        logger.debug("advanced-drive: cannot read settings: %s", exc)
        mine = {}
    out.update({k: v for k, v in mine.items() if k in DEFAULTS and v is not None})
    if mine.get("shared_settings") is True:
        try:
            shared = _entry_settings(_root_config())
        except Exception as exc:
            logger.warning("advanced-drive: cannot read the root home's settings: %s", exc)
            shared = {}
        for k in ("roots", "max_entries", "trash_days"):
            if shared.get(k) is not None:
                out[k] = shared[k]
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "drive"


def _parse_local(raw: Any, i: int) -> dict[str, dict[str, str]]:
    """``{os: {prefix: local path}}``. A string maps the whole drive on every OS; an OS value may itself be
    a string (the whole drive)."""
    if raw in (None, "", {}):
        return {}
    if isinstance(raw, str):
        raw = {os_name: raw for os_name in LOCAL_OSES}
    if not isinstance(raw, dict):
        logger.warning("advanced-drive: roots[%d] local is not a mapping or string; ignored", i)
        return {}
    out: dict[str, dict[str, str]] = {}
    for os_name, value in raw.items():
        os_name = str(os_name).lower()
        if os_name not in LOCAL_OSES:
            continue
        if isinstance(value, str):
            value = {"": value}
        if not isinstance(value, dict):
            continue
        prefixes = {}
        for k, v in value.items():
            prefix = str(k).strip("/")
            if ".." in prefix.split("/") or not str(v).strip():
                continue
            prefixes[prefix] = str(v)
        if prefixes:
            out[os_name] = prefixes
    return out


def _kind(raw: Any) -> Optional[str]:
    kind = str(raw or "").strip().lower()
    kind = TYPE_ALIASES.get(kind, kind)
    return kind if kind in TYPES else None


def active_wiki_path() -> str:
    """``WIKI_PATH`` for the active profile, through Hermes' scoped secret lookup (as Advanced Vault reads it)."""
    try:
        from agent.secret_scope import get_secret
        return (get_secret(WIKI_ENV) or "").strip()
    except Exception:
        return ""


def parse_roots(raw: Any) -> list[Root]:
    """Validated drives from the ``roots`` setting. Invalid entries are skipped and logged. ``mode`` is
    ``read`` unless the entry says exactly ``write``. A ``hermes-config`` drive needs no path (it is always the
    active profile's home); a ``vault`` drive without one uses the profile's ``WIKI_PATH``."""
    if not isinstance(raw, list):
        return []
    roots: list[Root] = []
    seen: set[str] = set()
    for i, item in enumerate(raw[:MAX_ROOTS]):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            logger.warning("advanced-drive: roots[%d] is not a mapping; skipped", i)
            continue
        kind = _kind(item.get("type"))
        if kind is None:
            logger.warning("advanced-drive: roots[%d] type %r is not one of %s; skipped", i, item.get("type"), TYPES)
            continue
        path = str(item.get("path") or "").strip()
        if kind == "hermes-config":
            path = profile_home().as_posix()
        elif kind == "vault" and not path:
            path = active_wiki_path()
        if not path.startswith("/") or "\x00" in path or ".." in PurePosixPath(path).parts:
            logger.warning("advanced-drive: roots[%d] path %r is not a plain absolute path; skipped", i, path)
            continue
        default_label = "Hermes config" if kind == "hermes-config" else (PurePosixPath(path).name or path)
        label = str(item.get("label") or default_label).strip()[:80]
        key = _slug(str(item.get("key") or label))[:40]
        base, n = key, 2
        while key in seen:
            key, n = f"{base}-{n}", n + 1
        seen.add(key)
        mode = "write" if str(item.get("mode") or "").strip().lower() == "write" else "read"
        ignore = item.get("ignore") or []
        if isinstance(ignore, str):
            ignore = re.split(r"[\n;]", ignore)
        ignore = tuple(str(p).strip().strip("/") for p in ignore if isinstance(p, (str, int)) and str(p).strip().strip("/"))
        roots.append(Root(key, label, Path(path), _parse_local(item.get("local"), i), mode, kind, ignore))
    return roots


def trash_days() -> int:
    try:
        days = int(settings().get("trash_days") or DEFAULT_TRASH_DAYS)
    except (TypeError, ValueError):
        days = DEFAULT_TRASH_DAYS
    return max(1, min(days, 365))


def config() -> tuple[list[Root], int]:
    conf = settings()
    try:
        cap = int(conf.get("max_entries") or DEFAULT_MAX_ENTRIES)
    except (TypeError, ValueError):
        cap = DEFAULT_MAX_ENTRIES
    return parse_roots(conf.get("roots")), max(50, min(cap, 20000))


# --------------------------------------------------------------------------- paths

def _holds_hermes_home(root: Root) -> bool:
    """Whether a drive's real folder is, or contains, the Hermes home or any profile's home."""
    real = Path(os.path.realpath(root.path))
    top = root_home()
    homes = [top, profile_home()]
    try:
        homes += [p for p in (top / "profiles").iterdir() if p.is_dir()]
    except OSError:
        pass   # no profiles folder
    return any(_inside(real, Path(os.path.realpath(h))) for h in homes)


def find_root(roots: list[Root], key: str) -> Root:
    """The drive named ``key``. Every request goes through here, so a files or vault drive that would show a
    Hermes home (``.env``, ``auth.json``) is refused here; the Hermes config drive is the way to those files."""
    for r in roots:
        if r.key == key:
            if r.kind != "hermes-config" and _holds_hermes_home(r):
                raise DriveError(403, "this drive contains the Hermes home folder, which holds credentials; "
                                      "choose a folder without it, or use a Hermes config drive")
            return r
    raise DriveError(404, "unknown drive")


def clean_rel(rel: Any) -> str:
    """A path inside a drive as ``a/b/c``: no ``..``, no NUL, leading slashes and ``.`` dropped."""
    rel = "" if rel is None else str(rel)
    if len(rel) > MAX_PATH or "\x00" in rel:
        raise DriveError(400, "bad path")
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts:
        raise DriveError(400, "outside the drive")
    return "/".join(parts)


def _inside(real_root: Path, target: Path) -> bool:
    return target == real_root or real_root in target.parents


def resolve(root: Root, rel: str) -> tuple[Path, str]:
    """The real folder for ``rel`` inside ``root``, and the cleaned ``rel``. Symlinks are followed and the
    result must still be inside the drive's real folder. The drive's trash and, on the Hermes config drive,
    anything that is not a listed config file are refused as if they were not there."""
    rel = clean_rel(rel)
    if rel.split("/", 1)[0] == TRASH:
        raise DriveError(404, "not found")
    if root.kind == "hermes-config":
        from . import configdrive
        if rel and not configdrive.visible_path(rel):
            raise DriveError(404, "not found")
    real_root = Path(os.path.realpath(root.path))
    target = Path(os.path.realpath(real_root / rel)) if rel else real_root
    if not _inside(real_root, target):
        raise DriveError(400, "outside the drive")
    if target != real_root and target.relative_to(real_root).parts[0] == TRASH:
        raise DriveError(404, "not found")   # nor through a link into the trash
    if root.kind == "hermes-config" and target != real_root and not _config_target_ok(real_root, target):
        # A visible name (config.yaml) may be a link to a hidden file (.env) inside the profile home.
        raise DriveError(404, "not found")
    return target, rel


def _config_target_ok(real_root: Path, target: Path) -> bool:
    """On the Hermes config drive, whether the real file a request reaches is itself one the drive lists."""
    from . import configdrive
    try:
        is_dir = target.is_dir()
    except OSError:
        is_dir = False
    return configdrive.visible(target.relative_to(real_root).as_posix(), is_dir)


def locate(key: str, rel: Any) -> tuple[Root, Path, str]:
    """``(drive, real path, cleaned rel)`` for a request naming drive ``key``."""
    roots, _cap = config()
    root = find_root(roots, key)
    target, rel = resolve(root, rel)
    return root, target, rel


def _shown(root: Root, rel: str, name: str, is_dir: bool) -> bool:
    """Whether a listing shows ``name`` in folder ``rel``: never the trash, on a vault drive nothing its
    ``ignore`` patterns name, on the Hermes config drive only config files and the folders that hold them."""
    child = f"{rel}/{name}" if rel else name
    if not rel and name == TRASH:
        return False
    if root.kind == "vault" and root.ignore:
        import fnmatch
        if any(fnmatch.fnmatch(child, p) or fnmatch.fnmatch(name, p) for p in root.ignore):
            return False
    if root.kind == "hermes-config":
        from . import configdrive
        return configdrive.visible(child, is_dir)
    return True


# --------------------------------------------------------------------------- answers

def roots_payload() -> dict:
    roots, _cap = config()
    from . import fsops
    return {"roots": [{"key": r.key, "label": r.label, "root": r.path.as_posix(), "local": r.local,
                       "type": r.kind, "mode": r.mode, "writable": r.writable and fsops.CAN_WRITE}
                      for r in roots],
            "trash_days": trash_days(), "can_write": fsops.CAN_WRITE}


def root_status(key: str) -> dict:
    """Whether a drive's folder is there right now (a dead network mount says no)."""
    roots, _cap = config()
    r = find_root(roots, key)
    try:
        ok = r.path.is_dir() and os.access(r.path, os.R_OK | os.X_OK)
    except OSError:
        ok = False
    return {"key": r.key, "root": r.path.as_posix(), "exists": ok}


def list_dir(key: str, rel: str = "", hidden: bool = False) -> dict:
    """One folder of a drive: folders first, then files, capped at ``max_entries`` (only files are cut).
    Symlinks whose target is missing are ``link: broken``; ones leading outside the drive are
    ``link: outside`` and carry no size or type, so the page shows them dimmed and never opens them."""
    roots, cap = config()
    root = find_root(roots, key)
    target, rel = resolve(root, rel)
    if root.kind == "hermes-config":
        hidden = False   # never dotfiles (.env) on the config drive
    if not target.is_dir():
        raise DriveError(404, "not a folder")
    real_root = Path(os.path.realpath(root.path))
    dirs: list[dict] = []
    files: list[tuple[os.DirEntry, Optional[str]]] = []
    try:
        with os.scandir(target) as it:
            for e in it:
                if not hidden and e.name.startswith("."):
                    continue
                if not rel and e.name == TRASH:
                    continue
                link = None
                try:
                    if e.is_symlink():
                        dest = os.path.realpath(e.path)
                        if not os.path.exists(dest):
                            link = "broken"
                        elif not _inside(real_root, Path(dest)):
                            link = "outside"
                        elif Path(dest) != real_root and Path(dest).relative_to(real_root).parts[0] == TRASH:
                            continue   # nor a link into the trash
                        elif root.kind == "hermes-config" and not _config_target_ok(real_root, Path(dest)):
                            continue   # a listed-looking name that leads to a hidden file is not shown
                except OSError:
                    link = "broken"
                if link:
                    if root.kind != "hermes-config":
                        files.append((e, link))
                    continue
                try:
                    is_dir = e.is_dir()
                except OSError:
                    is_dir = False
                if not _shown(root, rel, e.name, is_dir):
                    continue
                if is_dir:
                    dirs.append({"name": e.name, "dir": True, "size": None, "mtime": None})
                else:
                    files.append((e, None))
    except PermissionError:
        raise DriveError(403, "permission denied")
    except OSError as exc:
        raise DriveError(503, f"cannot read the folder: {exc.strerror or exc}")

    dirs.sort(key=lambda d: d["name"].lower())
    files.sort(key=lambda f: f[0].name.lower())
    truncated = len(dirs) + len(files) > cap
    entries = dirs[:cap]
    for e, link in files[:max(cap - len(entries), 0)]:
        if link:
            entries.append({"name": e.name, "dir": False, "size": None, "mtime": None, "link": link})
            continue
        try:
            st = e.stat()
            size = st.st_size if stat_mod.S_ISREG(st.st_mode) else None
            mtime = st.st_mtime
        except OSError:
            size = mtime = None
        entries.append({"name": e.name, "dir": False, "size": size, "mtime": mtime})

    base = root.path.as_posix().rstrip("/") or "/"
    return {
        "root": root.key,
        "path": rel,
        # Built from the configured folder, not the resolved one, so paths stay under the mount point.
        "abs": f"{base.rstrip('/')}/{rel}" if rel else base,
        "entries": entries,
        "truncated": truncated,
        "type": root.kind,
        "mode": root.mode,
    }



def preview(key: str, rel: str) -> dict:
    """The original bytes of one .pdf, .docx or .xlsx file inside a drive, base64, for the page's preview.
    Resolved and confined like a listing (a symlink leading outside the drive is refused), at most
    ``MAX_PREVIEW_BYTES``. Read only."""
    rel = clean_rel(rel)
    suffix = PurePosixPath(rel).suffix.lower()
    if not rel or suffix not in PREVIEW_TYPES:
        raise DriveError(415, "only .pdf, .docx and .xlsx files preview")
    _root, target, rel = locate(key, rel)
    try:
        info = target.stat()
    except OSError:
        raise DriveError(404, "file not found")
    if not stat_mod.S_ISREG(info.st_mode):
        raise DriveError(404, "not a file")
    if info.st_size > MAX_PREVIEW_BYTES:
        raise DriveError(413, "file exceeds the 20 MiB preview limit")
    try:
        with open(target, "rb") as fh:
            content = fh.read(MAX_PREVIEW_BYTES + 1)
    except PermissionError:
        raise DriveError(403, "permission denied")
    except OSError:
        raise DriveError(404, "file not readable")
    if len(content) > MAX_PREVIEW_BYTES:
        raise DriveError(413, "file exceeds the 20 MiB preview limit")
    return {"content": base64.b64encode(content).decode("ascii"), "media_type": PREVIEW_TYPES[suffix]}


# --------------------------------------------------------------------------- vault drives

def open_vault(key: str):
    """The ``vault.Vault`` for a drive with ``type: vault``."""
    from . import vault
    roots, _cap = config()
    root = find_root(roots, key)
    if root.kind != "vault":
        raise DriveError(415, "notes render on vault drives only")
    try:
        return vault.Vault(str(root.path), ignore=list(root.ignore), vault_id=root.key)
    except vault.VaultError as exc:
        raise DriveError(404, str(exc))


def _vault_call(key: str, fn) -> dict:
    from . import vault
    v = open_vault(key)
    try:
        return {"root": key, **fn(v)}
    except vault.VaultError as exc:
        raise DriveError(400, str(exc))


def note(key: str, rel: str) -> dict:
    """A rendered note: properties, blocks (wikilinks resolved), backlinks, an Open in Obsidian link."""
    return _vault_call(key, lambda v: v.note(rel))


def image(key: str, rel: str) -> dict:
    return _vault_call(key, lambda v: v.image(rel))


def search(key: str, query: str) -> dict:
    return _vault_call(key, lambda v: v.search(query))


def resolve_link(key: str, target: str, source: str = "") -> dict:
    return _vault_call(key, lambda v: {"path": v.link_target(target, source)})
