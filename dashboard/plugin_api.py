"""Advanced Drive backend, mounted by Hermes at ``/api/plugins/advanced-drive/``.

Transport only: ``core.py`` does the work. Hermes mounts this file only when the plugin is in the profile's
``plugins.enabled``, and only for authenticated dashboard and Desktop clients. Read-only: nothing here writes;
file contents are read only for a document preview the user asks for.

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

from fastapi import APIRouter, HTTPException

_PKG = Path(__file__).resolve().parent.parent
_NAME = "advanced_drive_backend"
_lock = threading.Lock()

router = APIRouter()


def _core() -> Any:
    """This package's ``core`` module: the live plugin's when Hermes loaded it in this process, else a copy of
    the package loaded by path."""
    target = (_PKG / "core.py").resolve()
    for mod in list(sys.modules.values()):
        try:
            if getattr(mod, "list_dir", None) and getattr(mod, "roots_payload", None) \
                    and Path(mod.__file__).resolve() == target:
                return mod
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
        return importlib.import_module(f"{_NAME}.core")


def _call(fn, *args, **kwargs) -> dict:
    core = _core()
    try:
        return fn(core)(*args, **kwargs)
    except core.DriveError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/roots")
def roots() -> dict:
    return _call(lambda c: c.roots_payload)


@router.get("/root")
def root_status(root: str) -> dict:
    return _call(lambda c: c.root_status, root)


@router.get("/list")
def list_dir(root: str, path: str = "", hidden: bool = False) -> dict:
    return _call(lambda c: c.list_dir, root, path, hidden)


@router.get("/preview")
def preview(root: str, path: str) -> dict:
    return _call(lambda c: c.preview, root, path)
