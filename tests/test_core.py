"""Drive listing, path confinement and per-profile settings, against temporary folders."""
import os
import sys
from pathlib import Path

import pytest

core = sys.modules["advanced_drive"].core


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """A drive at tmp/drive with a few files, a sibling folder outside it, and settings pointing at it."""
    root = tmp_path / "drive"
    (root / "Docs" / "Inner").mkdir(parents=True)
    (root / "Docs" / "a.txt").write_text("hello")
    (root / "b.pdf").write_bytes(b"x" * 2048)
    (root / ".hidden").write_text("h")
    outside = tmp_path / "secret"
    outside.mkdir()
    (outside / "key.txt").write_text("nope")
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {
        "roots": [{"label": "My Drive", "path": root.as_posix(), "local": {"windows": {"": r"\\nas\share"}}}],
        "max_entries": 2000}}}}}
    monkeypatch.setattr(core, "_profile_config", lambda: conf)
    monkeypatch.setattr(core, "_root_config", lambda: {})
    return {"root": root, "outside": outside, "conf": conf}


def names(listing):
    return [e["name"] for e in listing["entries"]]


def test_lists_folders_first_without_hidden(drive):
    out = core.list_dir("my-drive")
    assert names(out) == ["Docs", "b.pdf"]
    assert out["entries"][1]["size"] == 2048 and out["entries"][1]["mtime"]
    assert out["path"] == "" and out["abs"] == drive["root"].as_posix()


def test_hidden_on_request(drive):
    assert ".hidden" in names(core.list_dir("my-drive", "", hidden=True))


def test_subfolder_and_abs(drive):
    out = core.list_dir("my-drive", "/Docs/")
    assert out["path"] == "Docs"
    assert out["abs"] == f"{drive['root'].as_posix()}/Docs"
    assert names(out) == ["Inner", "a.txt"]


@pytest.mark.parametrize("bad", ["..", "../secret", "Docs/../../secret", "Docs/..", "a\x00b", "x" * 5000])
def test_dotdot_and_garbage_refused(drive, bad):
    with pytest.raises(core.DriveError) as err:
        core.list_dir("my-drive", bad)
    assert err.value.status == 400


def test_absolute_path_stays_inside(drive):
    # A leading slash means the drive's top, never the host's root.
    with pytest.raises(core.DriveError) as err:
        core.list_dir("my-drive", drive["outside"].as_posix())
    assert err.value.status == 404


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_symlink_escape_is_refused_and_dimmed(drive):
    os.symlink(drive["outside"], drive["root"] / "escape")
    os.symlink(drive["outside"] / "key.txt", drive["root"] / "key-link")
    os.symlink(drive["root"] / "Docs", drive["root"] / "docs-link")
    os.symlink(drive["root"] / "missing", drive["root"] / "dead")
    out = {e["name"]: e for e in core.list_dir("my-drive")["entries"]}
    assert out["escape"]["link"] == "outside" and out["escape"]["dir"] is False
    assert out["key-link"]["link"] == "outside" and out["key-link"]["size"] is None
    assert out["dead"]["link"] == "broken"
    assert out["docs-link"]["dir"] is True and "link" not in out["docs-link"]
    with pytest.raises(core.DriveError) as err:
        core.list_dir("my-drive", "escape")
    assert err.value.status == 400
    assert names(core.list_dir("my-drive", "docs-link")) == ["Inner", "a.txt"]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_drive_itself_a_symlink(drive, tmp_path, monkeypatch):
    link = tmp_path / "mount"
    os.symlink(drive["root"], link)
    drive["conf"]["plugins"]["entries"]["advanced-drive"]["settings"]["roots"] = [{"label": "M", "path": link.as_posix()}]
    out = core.list_dir("m", "Docs")
    assert out["abs"] == f"{link.as_posix()}/Docs"


def test_unknown_drive(drive):
    with pytest.raises(core.DriveError) as err:
        core.list_dir("nope")
    assert err.value.status == 404


def test_truncation_keeps_folders(drive):
    for i in range(60):
        (drive["root"] / f"f{i:03}.txt").write_text("x")
    for i in range(55):
        (drive["root"] / f"d{i:03}").mkdir()
    drive["conf"]["plugins"]["entries"]["advanced-drive"]["settings"]["max_entries"] = 50
    out = core.list_dir("my-drive")
    assert out["truncated"] is True
    assert all(e["dir"] for e in out["entries"]) and len(out["entries"]) == 50


def test_parse_roots_validation():
    roots = core.parse_roots([
        {"label": "Google Drive", "path": "/mnt/g", "local": {"windows": {"": r"\\nas\g", "../x": "y"}, "amiga": "z"}},
        "/mnt/plain",
        {"label": "Google Drive", "path": "/mnt/g2"},
        {"label": "rel", "path": "relative/path"},
        {"label": "dots", "path": "/mnt/../etc"},
        42,
    ])
    assert [r.key for r in roots] == ["google-drive", "plain", "google-drive-2"]
    assert roots[0].local == {"windows": {"": r"\\nas\g"}}
    assert roots[1].label == "plain"
    assert core.parse_roots("nope") == [] and core.parse_roots(None) == []


def test_local_string_maps_every_os():
    (r,) = core.parse_roots([{"path": "/mnt/x", "local": "/Volumes/x"}])
    assert set(r.local) == {"windows", "macos", "linux"}


def test_no_settings_means_no_drives(monkeypatch):
    monkeypatch.setattr(core, "_profile_config", lambda: {})
    assert core.roots_payload() == {"roots": []}


def test_settings_survive_a_config_error(monkeypatch):
    def boom():
        raise RuntimeError("no config")
    monkeypatch.setattr(core, "_profile_config", boom)
    assert core.settings()["roots"] == []


def test_shared_settings_is_opt_in(drive, monkeypatch):
    shared = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [{"label": "Shared", "path": "/srv/x"}]}}}}}
    monkeypatch.setattr(core, "_root_config", lambda: shared)
    assert [r["label"] for r in core.roots_payload()["roots"]] == ["My Drive"]
    drive["conf"]["plugins"]["entries"]["advanced-drive"]["settings"]["shared_settings"] = True
    assert [r["label"] for r in core.roots_payload()["roots"]] == ["Shared"]


def test_settings_follow_the_active_home(tmp_path, monkeypatch):
    """The real loaders: each call reads the home ``get_hermes_home()`` names at that moment."""
    import hermes_constants
    a, b = tmp_path / "a", tmp_path / "b"
    for home, label in ((a, "A"), (b, "B")):
        home.mkdir()
        (home / "config.yaml").write_text(
            f"plugins:\n  entries:\n    advanced-drive:\n      settings:\n        roots:\n          - {{label: {label}, path: /mnt/{label}}}\n")
    monkeypatch.setattr(core, "_profile_config", lambda: core.yaml_load(hermes_constants.get_hermes_home() / "config.yaml"))
    monkeypatch.setenv("HERMES_HOME", str(a))
    assert core.roots_payload()["roots"][0]["label"] == "A"
    monkeypatch.setenv("HERMES_HOME", str(b))
    assert core.roots_payload()["roots"][0]["label"] == "B"


def test_root_status(drive, tmp_path):
    assert core.root_status("my-drive")["exists"] is True
    drive["conf"]["plugins"]["entries"]["advanced-drive"]["settings"]["roots"] = [{"label": "Gone", "path": (tmp_path / "gone").as_posix()}]
    assert core.root_status("gone")["exists"] is False


def test_api_routes(drive):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import importlib.util
    spec = importlib.util.spec_from_file_location("adr_api", Path(core.__file__).parent / "dashboard" / "plugin_api.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    app = FastAPI()
    app.include_router(api.router)
    c = TestClient(app)
    assert c.get("/roots").json()["roots"][0]["key"] == "my-drive"
    assert [e["name"] for e in c.get("/list", params={"root": "my-drive", "path": "Docs"}).json()["entries"]] == ["Inner", "a.txt"]
    assert c.get("/list", params={"root": "my-drive", "path": "../secret"}).status_code == 400
    assert c.get("/list", params={"root": "nope"}).status_code == 404


@pytest.mark.parametrize("name,media_type", [
    ("sample.pdf", "application/pdf"),
    ("sample.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("sample.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
])
def test_preview_returns_original_bytes(drive, name, media_type):
    import base64
    original = b"synthetic fixture: " + name.encode()
    (drive["root"] / "Docs" / name).write_bytes(original)
    out = core.preview("my-drive", f"Docs/{name}")
    assert out == {"content": base64.b64encode(original).decode("ascii"), "media_type": media_type}
    assert (drive["root"] / "Docs" / name).read_bytes() == original


@pytest.mark.parametrize("rel,status", [("Docs/a.txt", 415), ("", 415), ("Docs", 415), ("../secret/x.pdf", 400),
                                        ("missing.pdf", 404)])
def test_preview_refusals(drive, rel, status):
    with pytest.raises(core.DriveError) as err:
        core.preview("my-drive", rel)
    assert err.value.status == status


def test_preview_size_limit(drive):
    (drive["root"] / "large.pdf").write_bytes(b"x" * (core.MAX_PREVIEW_BYTES + 1))
    with pytest.raises(core.DriveError) as err:
        core.preview("my-drive", "large.pdf")
    assert err.value.status == 413


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_preview_symlink_escape(drive):
    (drive["outside"] / "secret.pdf").write_bytes(b"not through the drive")
    os.symlink(drive["outside"] / "secret.pdf", drive["root"] / "escape.pdf")
    with pytest.raises(core.DriveError) as err:
        core.preview("my-drive", "escape.pdf")
    assert err.value.status == 400
