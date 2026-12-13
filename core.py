"""advanced-drive core: read-only listings of folders ("drives") configured per profile.

A drive is a folder on the gateway host (a Google Drive mirror, an SMB or sshfs mount, any local folder)
named in the active profile's ``plugins.entries.advanced-drive.settings.roots``. Requests name a drive by
key and a path inside it; every path is resolved and confined to that drive's real folder, so ``..``,
absolute paths and symlinks that lead elsewhere never escape it. Nothing here writes. The only file contents
read are a .pdf, .docx or .xlsx the user asks to preview (at most ``MAX_PREVIEW_BYTES``).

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
DEFAULTS: dict[str, Any] = {"roots": [], "max_entries": DEFAULT_MAX_ENTRIES, "shared_settings": False}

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
    Hermes' own YAML policy module when PyYAML is not installed (Hermes 1.0 ships without it)."""
    try:
        import yaml
    except ImportError:
        import hermes_yaml as yaml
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
        for k in ("roots", "max_entries"):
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


def parse_roots(raw: Any) -> list[Root]:
    """Validated drives from the ``roots`` setting. Invalid entries are skipped and logged."""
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
        path = str(item.get("path") or "").strip()
        if not path.startswith("/") or "\x00" in path or ".." in PurePosixPath(path).parts:
            logger.warning("advanced-drive: roots[%d] path %r is not a plain absolute path; skipped", i, path)
            continue
        label = str(item.get("label") or PurePosixPath(path).name or path).strip()[:80]
        key = _slug(str(item.get("key") or label))[:40]
        base, n = key, 2
        while key in seen:
            key, n = f"{base}-{n}", n + 1
        seen.add(key)
        roots.append(Root(key, label, Path(path), _parse_local(item.get("local"), i)))
    return roots


def config() -> tuple[list[Root], int]:
    conf = settings()
    try:
        cap = int(conf.get("max_entries") or DEFAULT_MAX_ENTRIES)
    except (TypeError, ValueError):
        cap = DEFAULT_MAX_ENTRIES
    return parse_roots(conf.get("roots")), max(50, min(cap, 20000))


# --------------------------------------------------------------------------- paths

def find_root(roots: list[Root], key: str) -> Root:
    for r in roots:
        if r.key == key:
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
    result must still be inside the drive's real folder."""
    rel = clean_rel(rel)
    real_root = Path(os.path.realpath(root.path))
    target = Path(os.path.realpath(real_root / rel)) if rel else real_root
    if not _inside(real_root, target):
        raise DriveError(400, "outside the drive")
    return target, rel


# --------------------------------------------------------------------------- answers

def roots_payload() -> dict:
    roots, _cap = config()
    return {"roots": [{"key": r.key, "label": r.label, "root": r.path.as_posix(), "local": r.local}
                      for r in roots]}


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
                link = None
                try:
                    if e.is_symlink():
                        dest = os.path.realpath(e.path)
                        if not os.path.exists(dest):
                            link = "broken"
                        elif not _inside(real_root, Path(dest)):
                            link = "outside"
                except OSError:
                    link = "broken"
                if link:
                    files.append((e, link))
                    continue
                try:
                    is_dir = e.is_dir()
                except OSError:
                    is_dir = False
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
    }



def preview(key: str, rel: str) -> dict:
    """The original bytes of one .pdf, .docx or .xlsx file inside a drive, base64, for the page's preview.
    Resolved and confined like a listing (a symlink leading outside the drive is refused), at most
    ``MAX_PREVIEW_BYTES``. Read only."""
    rel = clean_rel(rel)
    suffix = PurePosixPath(rel).suffix.lower()
    if not rel or suffix not in PREVIEW_TYPES:
        raise DriveError(415, "only .pdf, .docx and .xlsx files preview")
    roots, _cap = config()
    target, rel = resolve(find_root(roots, key), rel)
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
