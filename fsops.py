"""File operations for drives set to ``mode: write``: new file, new folder, rename, move, copy, delete to the
drive's trash and restore, upload, and saving text in place.

Every operation is refused unless the drive's settings say ``mode: write``; the page hiding a button is not the
guard, this module is. Paths are cleaned like reads (no ``..``, no NUL), and then walked from the drive's real
folder one segment at a time with ``O_NOFOLLOW`` directory descriptors: a write never passes through a symlink,
inside the drive or out of it, and never into a folder on another filesystem (a mount point the drive does not
own). The drive's trash folder is never a source or target of an ordinary operation.

No operation leaves a half-done state:

- Text and uploads go to a temp file in the target folder, are fsynced and then renamed into place.
- A save carries the SHA-256 of the bytes the editor opened; a file that changed since is refused with a diff.
- A new name is claimed first (an empty file or folder made with ``O_EXCL`` / ``mkdir``, which fails if the name
  exists) and the item is then renamed over that claim, so nothing is ever overwritten.
- Delete is one rename into ``<drive>/.advanced-drive-trash/<id>/``, restore one rename back; entries older than
  ``trash_days`` are purged.

Writes need a POSIX gateway (``O_NOFOLLOW`` and ``dir_fd`` support). Without it every write is refused.
"""
from __future__ import annotations

import base64
import difflib
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import stat as stat_mod
import threading
import time
from pathlib import Path
from typing import Any, Optional

from . import core
from .core import DriveError, Root

CAN_WRITE = (hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
             and all(fn in os.supports_dir_fd for fn in (os.open, os.mkdir, os.stat, os.unlink, os.rmdir)))
TMP_PREFIX = ".adr-tmp-"
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_NAME_BYTES = 255
MAX_DIFF_LINES = 4000
BAD_NAME = re.compile(r"[/\\\x00-\x1f\x7f]")
TRASH_ID = re.compile(r"^\d{10}-[0-9a-f]{12}$")
_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_lock = threading.RLock()


class Conflict(DriveError):
    """The file changed since the editor opened it. Nothing was written; ``diff`` shows what is on disk now
    against the text that was going to be saved."""

    def __init__(self, message: str, diff: str = ""):
        super().__init__(409, message)
        self.diff = diff


# --------------------------------------------------------------------------- walking

def _writable(key: str) -> Root:
    roots, _cap = core.config()
    root = core.find_root(roots, key)
    if not root.writable:
        raise DriveError(403, f"{root.label} is read-only (its mode is read)")
    if not CAN_WRITE:
        raise DriveError(501, "writing needs a gateway host with POSIX file APIs")
    return root


def _parts(rel: Any, allow_root: bool = False) -> list[str]:
    rel = core.clean_rel(rel)
    parts = rel.split("/") if rel else []
    if not parts and not allow_root:
        raise DriveError(400, "that is the drive itself")
    if parts and parts[0] == core.TRASH:
        raise DriveError(400, "the trash is changed only through delete and restore")
    return parts


def check_name(name: Any) -> str:
    """A single file or folder name a write may create."""
    name = "" if name is None else str(name)
    if name in ("", ".", "..") or BAD_NAME.search(name) or name != name.strip():
        raise DriveError(400, "not a usable name")
    if len(name.encode("utf-8", "replace")) > MAX_NAME_BYTES:
        raise DriveError(400, "that name is too long")
    if name == core.TRASH or name.startswith(TMP_PREFIX):
        raise DriveError(400, "that name is reserved")
    return name


class Folder:
    """An open directory descriptor for a folder inside a drive, reached without following any symlink and
    without leaving the drive's filesystem. Use as a context manager."""

    def __init__(self, root: Root, parts: list[str], create: bool = False):
        self.root = root
        self.real_root = Path(os.path.realpath(root.path))
        self.parts = list(parts)
        self.fd = -1
        try:
            fd = os.open(self.real_root, _DIR)
        except OSError:
            raise DriveError(503, "the drive's folder is not reachable")
        try:
            self.dev = os.fstat(fd).st_dev
            for name in self.parts:
                try:
                    nxt = os.open(name, _DIR | _NOFOLLOW, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        raise DriveError(404, "no such folder")
                    os.mkdir(check_name(name), dir_fd=fd)
                    nxt = os.open(name, _DIR | _NOFOLLOW, dir_fd=fd)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR, getattr(errno, "EMLINK", -1)):
                        raise DriveError(400, "a folder on that path is a link or not a folder; links are not written through")
                    raise
                os.close(fd)
                fd = nxt
                if os.fstat(fd).st_dev != self.dev:
                    raise DriveError(400, "another filesystem is mounted on that path; the drive does not write into it")
            self.fd = fd
        except BaseException:
            os.close(fd)
            raise

    @property
    def path(self) -> Path:
        """The folder's real path (literal: no symlink lies on it)."""
        return self.real_root.joinpath(*self.parts)

    def lstat(self, name: str) -> Optional[os.stat_result]:
        try:
            return os.stat(name, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    def __enter__(self) -> "Folder":
        return self

    def __exit__(self, *exc) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


def _target(root: Root, rel: Any, create_parents: bool = False) -> tuple[Folder, str]:
    parts = _parts(rel)
    return Folder(root, parts[:-1], create=create_parents), parts[-1]


def _fsync_dir(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError:
        pass  # some network filesystems refuse fsync on a directory


def _tmp_name() -> str:
    return f"{TMP_PREFIX}{secrets.token_hex(8)}"


def _write_tmp(folder: Folder, data: bytes, mode: int = 0o644) -> str:
    tmp = _tmp_name()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0), mode,
                 dir_fd=folder.fd)
    try:
        with os.fdopen(fd, "wb", closefd=False) as fh:
            fh.write(data)
            fh.flush()
            os.fchmod(fd, mode)
            os.fsync(fd)
    except BaseException:
        _unlink_quiet(folder, tmp)
        raise
    finally:
        os.close(fd)
    return tmp


def _unlink_quiet(folder: Folder, name: str) -> None:
    try:
        os.unlink(name, dir_fd=folder.fd)
    except OSError:
        pass


def _claim(folder: Folder, name: str, is_dir: bool) -> None:
    """Take ``name`` in ``folder`` with an empty placeholder; fails if anything already has the name."""
    try:
        if is_dir:
            os.mkdir(name, 0o755, dir_fd=folder.fd)
        else:
            os.close(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600, dir_fd=folder.fd))
    except FileExistsError:
        raise DriveError(409, f"something named {name} is already there")


def _unclaim(folder: Folder, name: str, is_dir: bool) -> None:
    try:
        if is_dir:
            os.rmdir(name, dir_fd=folder.fd)
        else:
            st = folder.lstat(name)
            if st is not None and stat_mod.S_ISREG(st.st_mode) and st.st_size == 0:
                os.unlink(name, dir_fd=folder.fd)
    except OSError:
        pass


def _place(src: Folder, src_name: str, dst: Folder, dst_name: str, is_dir: bool) -> None:
    """Rename ``src_name`` to ``dst_name`` without overwriting anything: claim the name, rename over the claim."""
    _claim(dst, dst_name, is_dir)
    try:
        os.rename(src_name, dst_name, src_dir_fd=src.fd, dst_dir_fd=dst.fd)
    except OSError as exc:
        _unclaim(dst, dst_name, is_dir)
        if exc.errno == errno.EXDEV:
            raise DriveError(400, "that crosses into another filesystem")
        if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
            raise DriveError(409, f"something named {dst_name} appeared meanwhile")
        raise
    _fsync_dir(dst.fd)
    if src.fd != dst.fd:
        _fsync_dir(src.fd)


def _is_dir(st: os.stat_result) -> bool:
    return stat_mod.S_ISDIR(st.st_mode)


def _existing(folder: Folder, name: str) -> os.stat_result:
    st = folder.lstat(name)
    if st is None:
        raise DriveError(404, "not found")
    if _is_dir(st) and st.st_dev != folder.dev:
        raise DriveError(400, "that folder is another filesystem's mount point; the drive does not change it")
    return st


def _guard(fn):
    def run(*args, **kwargs):
        with _lock:
            try:
                return fn(*args, **kwargs)
            except DriveError:
                raise
            except PermissionError:
                raise DriveError(403, "permission denied on the gateway host")
            except OSError as exc:
                raise DriveError(500, f"the operation failed: {exc.strerror or exc}")
    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


def _config_drive_refuses(root: Root, what: str) -> None:
    if root.kind == "hermes-config":
        raise DriveError(403, f"the Hermes config drive only edits files in place; it does not {what}")


# --------------------------------------------------------------------------- text

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def diff(old: str, new: str, name: str) -> str:
    lines = list(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                      fromfile=f"{name} (on disk)", tofile=f"{name} (yours)"))
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"... {len(lines) - MAX_DIFF_LINES} more lines\n"]
    return "".join(l if l.endswith("\n") else l + "\n" for l in lines)


def _decode(raw: bytes) -> tuple[str, bool]:
    try:
        return raw.decode("utf-8"), True
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), False


def _real_rel(root: Root, target: Path) -> str:
    """``target`` (already resolved and confined) as a path inside the drive's real folder."""
    real_root = Path(os.path.realpath(root.path))
    return "" if target == real_root else target.relative_to(real_root).as_posix()


def read_text(key: str, rel: Any) -> dict:
    """A text file to show or edit: its text (masked on the config drive), the SHA-256 of its bytes (the
    conflict check's base) and whether this drive lets it be saved, with the reason when not."""
    root, target, rel = core.locate(key, rel)
    try:
        st = target.stat()
    except OSError:
        raise DriveError(404, "file not found")
    if not stat_mod.S_ISREG(st.st_mode):
        raise DriveError(404, "not a file")
    if st.st_size > MAX_TEXT_BYTES:
        raise DriveError(413, "file exceeds the 2 MiB text limit")
    try:
        with open(target, "rb") as fh:
            raw = fh.read(MAX_TEXT_BYTES + 1)
    except PermissionError:
        raise DriveError(403, "permission denied")
    if b"\x00" in raw[:8192]:
        raise DriveError(415, "not a text file")
    text, clean = _decode(raw)
    reason = None
    if not root.writable:
        reason = f"{root.label} is read-only"
    elif not CAN_WRITE:
        reason = "writing needs a gateway host with POSIX file APIs"
    elif not clean:
        reason = "not valid UTF-8, so it is not edited here"
    elif str(target) != str(Path(os.path.realpath(root.path)).joinpath(*rel.split("/"))):
        reason = "reached through a link; links are not written through"
    hidden = 0
    if root.kind == "hermes-config":
        from . import configdrive
        # A link to a generated file names that file's source, which says more than "a link".
        reason = configdrive.generated_note(_real_rel(root, target)) or reason or configdrive.generated_note(rel)
        text, hidden = configdrive.mask(text, rel)
    return {"root": root.key, "path": rel, "text": text, "sha256": sha256(raw), "size": st.st_size,
            "mtime": st.st_mtime, "editable": reason is None, "readonly_reason": reason, "hidden": hidden,
            "type": root.kind}


def _read_leaf(folder: Folder, name: str) -> Optional[tuple[bytes, os.stat_result]]:
    try:
        fd = os.open(name, os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0),
                     dir_fd=folder.fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, getattr(errno, "EMLINK", -1)):
            raise DriveError(400, "that file is a link; links are not written through")
        raise
    try:
        st = os.fstat(fd)
        if not stat_mod.S_ISREG(st.st_mode):
            raise DriveError(400, "not a file")
        if st.st_size > MAX_TEXT_BYTES:
            raise DriveError(413, "file exceeds the 2 MiB text limit")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            return fh.read(MAX_TEXT_BYTES + 1), st
    finally:
        os.close(fd)


def _conflict(root: Root, rel: str, current: Optional[bytes], text: str, message: str) -> Conflict:
    """A Conflict whose diff is the file on disk now (masked on the config drive) against the editor's text."""
    now = _decode(current)[0] if current is not None else ""
    if root.kind == "hermes-config":
        from . import configdrive
        now, _n = configdrive.mask(now, rel)
    return Conflict(message, diff(now, text, rel))


def _prepare(root: Root, rel: str, text: Any, base: Optional[str], current: Optional[bytes]) -> bytes:
    """The bytes to write, after the conflict check and (on the config drive) unmasking and validation."""
    if not isinstance(text, str) or "\x00" in text:
        raise DriveError(400, "not text")
    if base is not None:
        if current is None:
            raise Conflict("the file was moved or removed since you opened it")
        if sha256(current) != base:
            raise _conflict(root, rel, current, text, "the file changed on disk since you opened it; nothing was saved")
    if root.kind == "hermes-config":
        from . import configdrive
        text = configdrive.check_write(rel, None if current is None else _decode(current)[0], text)
    if current is not None:
        old, clean = _decode(current)
        if not clean:
            raise DriveError(415, "the file is not valid UTF-8, so it is not edited here")
        if b"\r\n" in current and "\r\n" not in text:
            text = text.replace("\n", "\r\n")  # keep a Windows-style file Windows-style
    data = text.encode("utf-8")
    if len(data) > MAX_TEXT_BYTES:
        raise DriveError(413, "the text exceeds the 2 MiB limit")
    return data


@_guard
def save_text(key: str, rel: Any, text: Any, base: Optional[str] = None, create: bool = False) -> dict:
    """Write ``text`` to ``rel``. ``create=True`` makes a new file and refuses an existing name. Otherwise
    ``base`` (the ``sha256`` ``read_text`` returned) must still match the file, or ``Conflict`` is raised and
    nothing is written. Temp file in the same folder, fsync, rename."""
    root = _writable(key)
    if create:
        _config_drive_refuses(root, "create files")
    elif not (isinstance(base, str) and re.fullmatch(r"[0-9a-f]{64}", base)):
        raise DriveError(400, "missing the file's version; reload it first")
    rel = core.clean_rel(rel)
    if root.kind == "hermes-config":
        from . import configdrive
        if not rel or not configdrive.visible(rel, False):
            raise DriveError(404, "not found")
        if not create:
            _r, target, _rel = core.locate(key, rel)   # what a link reaches: a generated file stays read-only
            note = configdrive.generated_note(_real_rel(root, target))
            if note:
                raise DriveError(403, note)
    folder, name = _target(root, rel)
    check_name(name)
    with folder:
        if create:
            if folder.lstat(name) is not None:
                raise DriveError(409, f"something named {name} is already there")
            current, before = None, None
        else:
            found = _read_leaf(folder, name)
            current, before = found if found else (None, None)
        data = _prepare(root, rel, text, None if create else base, current)
        mode = stat_mod.S_IMODE(before.st_mode) if before is not None else 0o644
        tmp = _write_tmp(folder, data, mode)
        try:
            if create:
                _place(folder, tmp, folder, name, False)
            else:
                again = _read_leaf(folder, name)   # last look, right before the swap
                if again is None or sha256(again[0]) != base:
                    raise _conflict(root, rel, again[0] if again else None, text,
                                    "the file changed on disk while saving; nothing was saved")
                os.replace(tmp, name, src_dir_fd=folder.fd, dst_dir_fd=folder.fd)
                _fsync_dir(folder.fd)
        finally:
            _unlink_quiet(folder, tmp)
        st = folder.lstat(name)
    return {"ok": True, "path": rel, "sha256": sha256(data), "size": len(data), "mtime": st.st_mtime if st else None}


def check_text(key: str, rel: Any, text: Any, base: Optional[str] = None) -> dict:
    """What a save would do, without writing: the diff against the file on disk (masked on the config drive),
    whether the text parses (YAML and JSON), and whether the file changed since ``base``."""
    root, target, rel = core.locate(key, rel)
    if not isinstance(text, str):
        raise DriveError(400, "not text")
    try:
        with open(target, "rb") as fh:
            raw = fh.read(MAX_TEXT_BYTES + 1)
    except FileNotFoundError:
        raw = None
    except OSError:
        raise DriveError(404, "file not readable")
    from . import configdrive
    now = _decode(raw)[0] if raw is not None else ""
    error = None
    if root.kind == "hermes-config":
        now, _n = configdrive.mask(now, rel)
        try:
            configdrive.check_write(rel, _decode(raw)[0] if raw is not None else None, text)
        except DriveError as exc:
            error = exc.message
    else:
        error = configdrive.parse_error(text, rel)
    return {"ok": True, "path": rel, "diff": diff(now, text, rel), "valid": error is None, "error": error,
            "changed": raw is not None and base is not None and sha256(raw) != base,
            "blocking": root.kind == "hermes-config" and error is not None}


# --------------------------------------------------------------------------- folders, names, copies

@_guard
def make_folder(key: str, rel: Any) -> dict:
    root = _writable(key)
    _config_drive_refuses(root, "make folders")
    folder, name = _target(root, rel)
    check_name(name)
    with folder:
        try:
            os.mkdir(name, 0o755, dir_fd=folder.fd)
        except FileExistsError:
            raise DriveError(409, f"something named {name} is already there")
        _fsync_dir(folder.fd)
    return {"ok": True, "path": core.clean_rel(rel)}


@_guard
def move(key: str, rel: Any, to: Any) -> dict:
    """Move or rename ``rel`` to the full path ``to``. Refuses an existing target and a folder moved into
    itself."""
    root = _writable(key)
    _config_drive_refuses(root, "move or rename files")
    src_parts, dst_parts = _parts(rel), _parts(to)
    check_name(dst_parts[-1])
    if dst_parts[:len(src_parts)] == src_parts:
        raise DriveError(400, "a folder cannot go inside itself")
    with Folder(root, src_parts[:-1]) as src, Folder(root, dst_parts[:-1]) as dst:
        st = _existing(src, src_parts[-1])
        _place(src, src_parts[-1], dst, dst_parts[-1], _is_dir(st))
    return {"ok": True, "path": "/".join(dst_parts)}


def _copy_ignore(dev: int):
    def ignore(folder: str, names: list[str]) -> set[str]:
        skip = set()
        for n in names:
            p = os.path.join(folder, n)
            try:
                st = os.lstat(p)
            except OSError:
                skip.add(n)
                continue
            if stat_mod.S_ISLNK(st.st_mode) or st.st_dev != dev or n == core.TRASH or n.startswith(TMP_PREFIX):
                skip.add(n)   # links and other filesystems are not copied
        return skip
    return ignore


@_guard
def copy(key: str, rel: Any, to: Any) -> dict:
    """Copy ``rel`` to the full path ``to``. A folder is copied whole, leaving out links and anything on another
    filesystem, into a temp folder first and then renamed into place."""
    root = _writable(key)
    _config_drive_refuses(root, "copy files")
    src_parts, dst_parts = _parts(rel), _parts(to)
    check_name(dst_parts[-1])
    if dst_parts[:len(src_parts)] == src_parts:
        raise DriveError(400, "a folder cannot be copied into itself")
    with Folder(root, src_parts[:-1]) as src, Folder(root, dst_parts[:-1]) as dst:
        st = _existing(src, src_parts[-1])
        if stat_mod.S_ISLNK(st.st_mode):
            raise DriveError(400, "links are not copied")
        tmp = _tmp_name()
        if _is_dir(st):
            try:
                shutil.copytree(src.path / src_parts[-1], dst.path / tmp, symlinks=True,
                                ignore=_copy_ignore(src.dev))
                _place(dst, tmp, dst, dst_parts[-1], True)
            finally:
                if (dst.path / tmp).exists():
                    shutil.rmtree(dst.path / tmp, ignore_errors=True)
        else:
            fd = os.open(src_parts[-1], os.O_RDONLY | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0), dir_fd=src.fd)
            try:
                out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, stat_mod.S_IMODE(st.st_mode),
                              dir_fd=dst.fd)
                try:
                    with os.fdopen(fd, "rb", closefd=False) as fin, os.fdopen(out, "wb", closefd=False) as fout:
                        shutil.copyfileobj(fin, fout, 1024 * 1024)
                        fout.flush()
                        os.fsync(out)
                finally:
                    os.close(out)
            finally:
                os.close(fd)
            try:
                _place(dst, tmp, dst, dst_parts[-1], False)
            finally:
                _unlink_quiet(dst, tmp)
    return {"ok": True, "path": "/".join(dst_parts)}


@_guard
def upload(key: str, folder_rel: Any, name: Any, content_b64: Any) -> dict:
    """Store an uploaded file (base64) as ``folder_rel/name``. Refuses an existing name."""
    root = _writable(key)
    _config_drive_refuses(root, "take uploads")
    name = check_name(name)
    if not isinstance(content_b64, str) or len(content_b64) > (MAX_UPLOAD_BYTES * 4) // 3 + 8:
        raise DriveError(413, "uploads are limited to 25 MiB")
    try:
        data = base64.b64decode(content_b64, validate=True)
    except ValueError:
        raise DriveError(400, "the upload is not valid base64")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DriveError(413, "uploads are limited to 25 MiB")
    parts = _parts(folder_rel, allow_root=True)
    with Folder(root, parts) as folder:
        tmp = _write_tmp(folder, data)
        try:
            _place(folder, tmp, folder, name, False)
        finally:
            _unlink_quiet(folder, tmp)
    return {"ok": True, "path": "/".join(parts + [name]), "size": len(data)}


# --------------------------------------------------------------------------- trash

def _trash(root: Root) -> Folder:
    folder = Folder(root, [])
    try:
        try:
            os.mkdir(core.TRASH, 0o700, dir_fd=folder.fd)
        except FileExistsError:
            pass
        fd = os.open(core.TRASH, _DIR | _NOFOLLOW, dir_fd=folder.fd)
    except OSError:
        folder.__exit__()
        raise DriveError(500, "the drive's trash folder could not be opened")
    if os.fstat(fd).st_dev != folder.dev:
        os.close(fd)
        folder.__exit__()
        raise DriveError(400, "the trash folder is on another filesystem")
    os.close(folder.fd)
    folder.fd, folder.parts = fd, [core.TRASH]
    return folder


def _entry(trash: Folder, entry_id: Any) -> tuple[Folder, dict]:
    if not isinstance(entry_id, str) or not TRASH_ID.match(entry_id):
        raise DriveError(400, "not a trash entry")
    try:
        fd = os.open(entry_id, _DIR | _NOFOLLOW, dir_fd=trash.fd)
    except FileNotFoundError:
        raise DriveError(404, "that entry is no longer in the trash")
    entry = Folder.__new__(Folder)
    entry.root, entry.real_root, entry.parts, entry.fd, entry.dev = (
        trash.root, trash.real_root, trash.parts + [entry_id], fd, trash.dev)
    meta = _read_meta(entry)
    if meta is None:
        entry.__exit__()
        raise DriveError(404, "that trash entry is incomplete")
    return entry, meta


def _read_meta(entry: Folder) -> Optional[dict]:
    try:
        fd = os.open("meta.json", os.O_RDONLY | _NOFOLLOW, dir_fd=entry.fd)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb", closefd=False) as fh:
            meta = json.loads(fh.read(65536).decode("utf-8"))
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)
    return meta if isinstance(meta, dict) and isinstance(meta.get("path"), str) else None


def _purge_expired(trash: Folder, days: int, now: float) -> None:
    limit = now - days * 86400
    for entry_id in os.listdir(trash.fd):
        m = TRASH_ID.match(entry_id)
        if m and int(entry_id[:10]) < limit:
            shutil.rmtree(entry_id, dir_fd=trash.fd, ignore_errors=True)


@_guard
def delete(key: str, rel: Any) -> dict:
    """Move ``rel`` into the drive's trash (one rename); returns the trash entry's id."""
    root = _writable(key)
    _config_drive_refuses(root, "delete files")
    parts = _parts(rel)
    now = time.time()
    with Folder(root, parts[:-1]) as parent, _trash(root) as trash:
        st = _existing(parent, parts[-1])
        entry_id = f"{int(now):010d}-{secrets.token_hex(6)}"
        os.mkdir(entry_id, 0o700, dir_fd=trash.fd)
        efd = os.open(entry_id, _DIR | _NOFOLLOW, dir_fd=trash.fd)
        try:
            meta = {"path": "/".join(parts), "deleted": now, "dir": _is_dir(st),
                    "size": None if _is_dir(st) else st.st_size}
            mfd = os.open("meta.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=efd)
            with os.fdopen(mfd, "w", encoding="utf-8") as fh:
                json.dump(meta, fh)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.rename(parts[-1], "item", src_dir_fd=parent.fd, dst_dir_fd=efd)
            except OSError:
                shutil.rmtree(entry_id, dir_fd=trash.fd, ignore_errors=True)
                raise
            _fsync_dir(efd)
            _fsync_dir(parent.fd)
        finally:
            os.close(efd)
        _purge_expired(trash, core.trash_days(), now)
    return {"ok": True, "id": entry_id, "path": "/".join(parts)}


@_guard
def trash_list(key: str) -> dict:
    """What is in the drive's trash, newest first, with when each entry is purged."""
    roots, _cap = core.config()
    root = core.find_root(roots, key)
    days = core.trash_days()
    out: list[dict] = []
    real = Path(os.path.realpath(root.path)) / core.TRASH
    if not real.is_dir() or real.is_symlink():
        return {"ok": True, "entries": [], "days": days}
    if root.writable and CAN_WRITE:
        with _trash(root) as trash:
            _purge_expired(trash, days, time.time())
    for entry_id in sorted(os.listdir(real), reverse=True):
        if not TRASH_ID.match(entry_id):
            continue
        try:
            meta = json.loads((real / entry_id / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or not isinstance(meta.get("path"), str):
            continue
        deleted = float(meta.get("deleted") or int(entry_id[:10]))
        out.append({"id": entry_id, "path": meta["path"], "name": meta["path"].rsplit("/", 1)[-1],
                    "dir": bool(meta.get("dir")), "size": meta.get("size"), "deleted": deleted,
                    "expires": int(entry_id[:10]) + days * 86400})
    return {"ok": True, "entries": out, "days": days}


@_guard
def restore(key: str, entry_id: Any, to: Any = None) -> dict:
    """Put a trash entry back where it was (or at ``to``), making missing folders on the way. Refuses when
    something already has that name, so nothing is overwritten."""
    root = _writable(key)
    with _trash(root) as trash:
        entry, meta = _entry(trash, entry_id)
        with entry:
            st = entry.lstat("item")
            if st is None:
                raise DriveError(404, "that trash entry is empty")
            dest = _parts(to if to else meta["path"])
            check_name(dest[-1])
            with Folder(root, dest[:-1], create=True) as parent:
                _place(entry, "item", parent, dest[-1], _is_dir(st))
            _unlink_quiet(entry, "meta.json")
        try:
            os.rmdir(entry_id, dir_fd=trash.fd)
        except OSError:
            pass
    return {"ok": True, "path": "/".join(dest)}


@_guard
def purge(key: str, entry_id: Any) -> dict:
    """Delete one trash entry for good."""
    root = _writable(key)
    with _trash(root) as trash:
        entry, _meta = _entry(trash, entry_id)
        entry.__exit__()
        shutil.rmtree(entry_id, dir_fd=trash.fd)
    return {"ok": True, "id": entry_id}
