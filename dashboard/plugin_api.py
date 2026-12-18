"""Advanced Drive backend, mounted by Hermes at ``/api/plugins/advanced-drive/``.

Transport only: ``core.py`` reads, ``fsops.py`` writes, ``configdrive.py`` and ``vault.py`` handle the two
special drive types. Hermes mounts this file only when the plugin is in the profile's ``plugins.enabled``, and
only for authenticated dashboard and Desktop clients.

GET routes answer with the data or an HTTP error. POST routes (the writes) always answer 200 with
``{"ok": true, ...}`` or ``{"ok": false, "status": ..., "code": ..., "message": ...}`` so the page can tell a
conflict (``code: conflict``, with ``diff``) from a refusal. Every write is refused unless the drive is set to
``mode: write``.

Handlers are plain ``def`` on purpose: drives are often network mounts where a cold listing takes seconds,
and FastAPI runs sync handlers in its thread pool instead of on the gateway's event loop.
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

_PKG = Path(__file__).resolve().parent.parent
_NAME = "advanced_drive_backend"
_lock = threading.Lock()

router = APIRouter()


def _package() -> str:
    """The name of this plugin's package in ``sys.modules``: the live plugin's when Hermes loaded it in this
    process, else a copy of the package loaded by path."""
    target = (_PKG / "__init__.py").resolve()
    for name, mod in list(sys.modules.items()):
        try:
            if getattr(mod, "__path__", None) is not None and Path(mod.__file__).resolve() == target:
                return name
        except (TypeError, OSError, AttributeError):
            continue
    with _lock:
        if _NAME not in sys.modules:
            spec = importlib.util.spec_from_file_location(_NAME, _PKG / "__init__.py",
                                                          submodule_search_locations=[str(_PKG)])
            pkg = importlib.util.module_from_spec(spec)
            sys.modules[_NAME] = pkg
            try:
                spec.loader.exec_module(pkg)
            except BaseException:
                sys.modules.pop(_NAME, None)
                raise
        return _NAME


def _mod(name: str) -> Any:
    return importlib.import_module(f"{_package()}.{name}")


def _core() -> Any:
    return _mod("core")


def _call(fn) -> dict:
    core = _core()
    try:
        return fn()
    except core.DriveError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


def _write(fn) -> dict:
    core = _core()
    try:
        return fn()
    except core.DriveError as exc:
        out = {"ok": False, "status": exc.status, "message": exc.message,
               "code": {403: "readonly", 409: "conflict", 422: "invalid"}.get(exc.status, "refused")}
        if getattr(exc, "diff", None):
            out["diff"] = exc.diff
        return out


def _s(body: Any, key: str, default: Any = None) -> Any:
    return body.get(key, default) if isinstance(body, dict) else default


# --------------------------------------------------------------------------- reads

@router.get("/roots")
def roots() -> dict:
    return _call(lambda: _core().roots_payload())


@router.get("/root")
def root_status(root: str) -> dict:
    return _call(lambda: _core().root_status(root))


@router.get("/list")
def list_dir(root: str, path: str = "", hidden: bool = False) -> dict:
    return _call(lambda: _core().list_dir(root, path, hidden))


@router.get("/preview")
def preview(root: str, path: str) -> dict:
    return _call(lambda: _core().preview(root, path))


@router.get("/text")
def text(root: str, path: str) -> dict:
    return _call(lambda: _mod("fsops").read_text(root, path))


@router.get("/note")
def note(root: str, path: str = Query(max_length=1024)) -> dict:
    return _call(lambda: _core().note(root, path))


@router.get("/image")
def image(root: str, path: str = Query(max_length=1024)) -> dict:
    return _call(lambda: _core().image(root, path))


@router.get("/search")
def search(root: str, q: str = Query(default="", max_length=200)) -> dict:
    return _call(lambda: _core().search(root, q))


@router.get("/resolve")
def resolve(root: str, target: str = Query(max_length=1024),
            source: str = Query(default="", max_length=1024)) -> dict:
    return _call(lambda: _core().resolve_link(root, target, source))


@router.get("/trash")
def trash(root: str) -> dict:
    return _call(lambda: _mod("fsops").trash_list(root))


# --------------------------------------------------------------------------- writes

@router.post("/check")
def check(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").check_text(_s(body, "root"), _s(body, "path"), _s(body, "content"),
                                                  _s(body, "base")))


@router.post("/save")
def save(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").save_text(_s(body, "root"), _s(body, "path"), _s(body, "content"),
                                                 _s(body, "base"), _s(body, "create") is True))


@router.post("/mkdir")
def mkdir(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").make_folder(_s(body, "root"), _s(body, "path")))


@router.post("/move")
def move(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").move(_s(body, "root"), _s(body, "path"), _s(body, "to")))


@router.post("/copy")
def copy(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").copy(_s(body, "root"), _s(body, "path"), _s(body, "to")))


@router.post("/delete")
def delete(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").delete(_s(body, "root"), _s(body, "path")))


@router.post("/restore")
def restore(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").restore(_s(body, "root"), _s(body, "id"), _s(body, "to")))


@router.post("/purge")
def purge(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").purge(_s(body, "root"), _s(body, "id")))


@router.post("/upload")
def upload(body: dict = Body(...)) -> dict:
    return _write(lambda: _mod("fsops").upload(_s(body, "root"), _s(body, "path", ""), _s(body, "name"),
                                              _s(body, "content")))
