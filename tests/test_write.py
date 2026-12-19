"""Writes: refused on read drives, confined, atomic, conflict-checked, trashed and restored."""
import base64
import os
import sys
import time
from pathlib import Path

import pytest

pkg = sys.modules["advanced_drive"]
core, fsops = pkg.core, pkg.fsops

pytestmark = pytest.mark.skipif(not fsops.CAN_WRITE, reason="writes need POSIX dir_fd and O_NOFOLLOW")


def settings_of(conf):
    return conf["plugins"]["entries"]["advanced-drive"]["settings"]


@pytest.fixture
def drives(tmp_path, monkeypatch):
    """A writable drive and a read-only one, a folder outside both, and settings pointing at them."""
    rw = tmp_path / "rw"
    (rw / "Docs" / "Inner").mkdir(parents=True)
    (rw / "Docs" / "a.txt").write_text("hello\n")
    (rw / "notes.md").write_text("# Notes\n")
    ro = tmp_path / "ro"
    ro.mkdir()
    (ro / "keep.txt").write_text("keep\n")
    outside = tmp_path / "secret"
    outside.mkdir()
    (outside / "key.txt").write_text("nope")
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [
        {"label": "RW", "path": rw.as_posix(), "mode": "write"},
        {"label": "RO", "path": ro.as_posix()},
    ]}}}}}
    monkeypatch.setattr(core, "_profile_config", lambda: conf)
    monkeypatch.setattr(core, "_root_config", lambda: {})
    return {"rw": rw, "ro": ro, "outside": outside, "conf": conf, "tmp": tmp_path}


def status(fn, *args, **kwargs):
    with pytest.raises(core.DriveError) as err:
        fn(*args, **kwargs)
    return err.value.status


def no_temp_files(root: Path):
    return not [p for p in root.rglob("*") if p.name.startswith(fsops.TMP_PREFIX)]


# --------------------------------------------------------------------------- modes

def test_mode_defaults_to_read():
    roots = core.parse_roots([{"path": "/srv/a"}, {"path": "/srv/b", "mode": "WRITE"}, {"path": "/srv/c", "mode": "rw"},
                              "/srv/d"])
    assert [r.mode for r in roots] == ["read", "write", "read", "read"]
    assert [r.kind for r in roots] == ["files"] * 4


def test_payload_reports_mode(drives):
    out = {r["key"]: r for r in core.roots_payload()["roots"]}
    assert out["rw"]["mode"] == "write" and out["rw"]["writable"] is True
    assert out["ro"]["mode"] == "read" and out["ro"]["writable"] is False


def test_write_refused_on_a_read_drive(drives):
    ro = drives["ro"]
    before = {p: p.read_bytes() for p in ro.rglob("*") if p.is_file()}
    base = fsops.read_text("ro", "keep.txt")["sha256"]
    assert fsops.read_text("ro", "keep.txt")["editable"] is False
    calls = [
        (fsops.save_text, ("ro", "keep.txt", "changed", base)),
        (fsops.save_text, ("ro", "new.txt", "x", None, True)),
        (fsops.make_folder, ("ro", "New")),
        (fsops.move, ("ro", "keep.txt", "moved.txt")),
        (fsops.copy, ("ro", "keep.txt", "copy.txt")),
        (fsops.delete, ("ro", "keep.txt")),
        (fsops.upload, ("ro", "", "up.bin", base64.b64encode(b"x").decode())),
        (fsops.restore, ("ro", "1700000000-000000000000")),
        (fsops.purge, ("ro", "1700000000-000000000000")),
    ]
    for fn, args in calls:
        assert status(fn, *args) == 403, fn.__name__
    assert {p: p.read_bytes() for p in ro.rglob("*") if p.is_file()} == before
    assert not (ro / core.TRASH).exists()


def test_read_drive_still_reads(drives):
    assert [e["name"] for e in core.list_dir("ro")["entries"]] == ["keep.txt"]
    assert fsops.read_text("ro", "keep.txt")["text"] == "keep\n"


# --------------------------------------------------------------------------- paths

@pytest.mark.parametrize("bad", ["../secret/x.txt", "Docs/../../secret/x.txt", "a\x00b", "x" * 5000])
def test_path_escape_refused(drives, bad):
    assert status(fsops.save_text, "rw", bad, "x", None, True) == 400
    assert status(fsops.make_folder, "rw", bad) == 400
    assert status(fsops.move, "rw", "notes.md", bad) == 400
    assert status(fsops.copy, "rw", "notes.md", bad) == 400
    assert status(fsops.delete, "rw", bad) == 400
    assert sorted(p.name for p in drives["outside"].iterdir()) == ["key.txt"]


def test_absolute_path_means_the_drive_top(drives):
    fsops.save_text("rw", "/top.txt", "x", None, True)
    assert (drives["rw"] / "top.txt").read_text() == "x"
    assert status(fsops.save_text, "rw", drives["outside"].as_posix() + "/y.txt", "x", None, True) == 404


def test_links_are_not_written_through(drives):
    rw, outside = drives["rw"], drives["outside"]
    os.symlink(outside, rw / "escape")
    os.symlink(rw / "Docs", rw / "docs-link")
    os.symlink(outside / "key.txt", rw / "key-link.txt")
    assert status(fsops.save_text, "rw", "escape/x.txt", "x", None, True) == 400
    assert status(fsops.make_folder, "rw", "escape/New") == 400
    assert status(fsops.move, "rw", "notes.md", "escape/notes.md") == 400
    assert status(fsops.save_text, "rw", "docs-link/x.txt", "x", None, True) == 400   # stricter than reads
    base = fsops.sha256((outside / "key.txt").read_bytes())
    assert status(fsops.save_text, "rw", "key-link.txt", "overwritten", base) == 400
    assert status(fsops.copy, "rw", "key-link.txt", "copy.txt") == 400
    assert (outside / "key.txt").read_text() == "nope"
    assert sorted(p.name for p in outside.iterdir()) == ["key.txt"]
    text = fsops.read_text("rw", "docs-link/a.txt")
    assert text["editable"] is False and "link" in text["readonly_reason"]
    # Deleting the link itself is fine: it goes to the trash, the target stays.
    fsops.delete("rw", "escape")
    assert outside.is_dir() and (outside / "key.txt").exists()


def test_trash_is_not_reachable_by_ordinary_paths(drives):
    fsops.delete("rw", "notes.md")
    trash = core.TRASH
    assert trash not in [e["name"] for e in core.list_dir("rw", hidden=True)["entries"]]
    assert status(core.list_dir, "rw", trash) == 404
    assert status(fsops.read_text, "rw", f"{trash}/x") == 404
    assert status(fsops.save_text, "rw", f"{trash}/x.txt", "x", None, True) == 400
    assert status(fsops.move, "rw", "Docs", f"{trash}/Docs") == 400
    assert status(fsops.make_folder, "rw", trash) == 400


def test_trash_is_not_reachable_through_a_link(drives):
    fsops.delete("rw", "notes.md")
    (drives["rw"] / "into-trash").symlink_to(drives["rw"] / core.TRASH)
    assert "into-trash" not in [e["name"] for e in core.list_dir("rw", hidden=True)["entries"]]
    assert status(core.list_dir, "rw", "into-trash") == 404
    (entry,) = [p for p in (drives["rw"] / core.TRASH).iterdir() if p.is_dir()]
    assert status(fsops.read_text, "rw", f"into-trash/{entry.name}/item") == 404


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b", " pad", "x\ny", "x" * 300])
def test_bad_names_refused(drives, name):
    assert status(fsops.upload, "rw", "", name, base64.b64encode(b"x").decode()) == 400


def test_mount_points_are_not_written(drives, monkeypatch):
    real_fstat = os.fstat
    inner = os.stat(drives["rw"] / "Docs" / "Inner")

    def fstat(fd):
        st = real_fstat(fd)
        if (st.st_ino, st.st_dev) == (inner.st_ino, inner.st_dev):
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev + 1) + tuple(st)[3:])
        return st
    monkeypatch.setattr(fsops.os, "fstat", fstat)
    assert status(fsops.save_text, "rw", "Docs/Inner/x.txt", "x", None, True) == 400
    assert not (drives["rw"] / "Docs" / "Inner" / "x.txt").exists()


# --------------------------------------------------------------------------- atomic writes

def test_save_is_atomic_and_keeps_mode(drives):
    path = drives["rw"] / "Docs" / "a.txt"
    os.chmod(path, 0o640)
    before = path.stat().st_ino
    opened = fsops.read_text("rw", "Docs/a.txt")
    out = fsops.save_text("rw", "Docs/a.txt", "hello world\n", opened["sha256"])
    assert path.read_text() == "hello world\n"
    assert out["sha256"] == fsops.sha256(b"hello world\n")
    assert path.stat().st_ino != before          # a new file renamed into place, not rewritten in place
    assert oct(path.stat().st_mode & 0o777) == oct(0o640)
    assert no_temp_files(drives["rw"])


def test_failed_rename_leaves_the_original(drives, monkeypatch):
    path = drives["rw"] / "Docs" / "a.txt"
    opened = fsops.read_text("rw", "Docs/a.txt")

    def boom(*a, **k):
        raise OSError(5, "disk on fire")
    monkeypatch.setattr(fsops.os, "replace", boom)
    assert status(fsops.save_text, "rw", "Docs/a.txt", "new text", opened["sha256"]) == 500
    assert path.read_text() == "hello\n"
    assert no_temp_files(drives["rw"])


def test_failed_write_leaves_no_new_file(drives, monkeypatch):
    real = fsops.os.fsync

    def boom(fd):
        raise OSError(28, "no space left")
    monkeypatch.setattr(fsops.os, "fsync", boom)
    assert status(fsops.save_text, "rw", "new.txt", "x", None, True) == 500
    monkeypatch.setattr(fsops.os, "fsync", real)
    assert not (drives["rw"] / "new.txt").exists()
    assert no_temp_files(drives["rw"])


def test_crlf_files_stay_crlf(drives):
    path = drives["rw"] / "win.txt"
    path.write_bytes(b"one\r\ntwo\r\n")
    opened = fsops.read_text("rw", "win.txt")
    fsops.save_text("rw", "win.txt", opened["text"].replace("\r\n", "\n") + "three\n", opened["sha256"])
    assert path.read_bytes() == b"one\r\ntwo\r\nthree\r\n"


def test_non_utf8_is_not_editable(drives):
    (drives["rw"] / "latin.txt").write_bytes(b"caf\xe9\n")
    assert fsops.read_text("rw", "latin.txt")["editable"] is False


# --------------------------------------------------------------------------- conflicts

def test_conflict_detected_with_diff(drives):
    path = drives["rw"] / "notes.md"
    opened = fsops.read_text("rw", "notes.md")
    path.write_text("# Notes\nchanged elsewhere\n")
    with pytest.raises(fsops.Conflict) as err:
        fsops.save_text("rw", "notes.md", "# Notes\nmine\n", opened["sha256"])
    assert err.value.status == 409
    assert "-changed elsewhere" in err.value.diff and "+mine" in err.value.diff
    assert path.read_text() == "# Notes\nchanged elsewhere\n"
    assert no_temp_files(drives["rw"])


def test_conflict_when_removed_or_missing_base(drives):
    opened = fsops.read_text("rw", "notes.md")
    (drives["rw"] / "notes.md").unlink()
    assert status(fsops.save_text, "rw", "notes.md", "x", opened["sha256"]) == 409
    assert status(fsops.save_text, "rw", "Docs/a.txt", "x", None) == 400        # no base: refused, not forced
    assert status(fsops.save_text, "rw", "Docs/a.txt", "x", "nothex") == 400


def test_create_never_overwrites(drives):
    assert status(fsops.save_text, "rw", "Docs/a.txt", "x", None, True) == 409
    assert status(fsops.save_text, "rw", "Docs", "x", None, True) == 409
    assert (drives["rw"] / "Docs" / "a.txt").read_text() == "hello\n"


def test_check_shows_diff_without_writing(drives):
    opened = fsops.read_text("rw", "Docs/a.txt")
    out = fsops.check_text("rw", "Docs/a.txt", "bye\n", opened["sha256"])
    assert "-hello" in out["diff"] and "+bye" in out["diff"] and out["changed"] is False
    assert (drives["rw"] / "Docs" / "a.txt").read_text() == "hello\n"
    (drives["rw"] / "bad.yaml").write_text("a: 1\n")
    out = fsops.check_text("rw", "bad.yaml", "a: [\n", None)
    assert out["valid"] is False and out["blocking"] is False    # a warning on an ordinary drive


# --------------------------------------------------------------------------- trash and restore

def test_delete_goes_to_trash_and_restores(drives):
    rw = drives["rw"]
    out = fsops.delete("rw", "Docs/a.txt")
    assert not (rw / "Docs" / "a.txt").exists()
    entries = fsops.trash_list("rw")["entries"]
    assert [(e["id"], e["path"], e["dir"]) for e in entries] == [(out["id"], "Docs/a.txt", False)]
    assert entries[0]["expires"] > time.time()
    fsops.restore("rw", out["id"])
    assert (rw / "Docs" / "a.txt").read_text() == "hello\n"
    assert fsops.trash_list("rw")["entries"] == []


def test_folder_to_trash_and_back_into_a_missing_parent(drives):
    rw = drives["rw"]
    inner = fsops.delete("rw", "Docs/Inner")
    docs = fsops.delete("rw", "Docs")
    assert not (rw / "Docs").exists()
    fsops.restore("rw", inner["id"])               # its parent is gone: made again
    assert (rw / "Docs" / "Inner").is_dir()
    assert status(fsops.restore, "rw", docs["id"]) == 409   # "Docs" exists again: nothing overwritten
    assert [e["id"] for e in fsops.trash_list("rw")["entries"]] == [docs["id"]]
    fsops.restore("rw", docs["id"], "Docs (restored)")
    assert (rw / "Docs (restored)" / "a.txt").read_text() == "hello\n"


def test_restore_refuses_escapes_and_bad_ids(drives):
    out = fsops.delete("rw", "notes.md")
    assert status(fsops.restore, "rw", out["id"], "../secret/notes.md") == 400
    assert status(fsops.restore, "rw", "../../etc") == 400
    assert status(fsops.restore, "rw", "1700000000-abcdefabcdef") == 404
    assert [e["id"] for e in fsops.trash_list("rw")["entries"]] == [out["id"]]


def test_expired_entries_are_purged(drives, monkeypatch):
    rw = drives["rw"]
    out = fsops.delete("rw", "notes.md")
    old_id = f"{int(time.time()) - 40 * 86400:010d}-{out['id'][-12:]}"
    (rw / core.TRASH / out["id"]).rename(rw / core.TRASH / old_id)
    settings_of(drives["conf"])["trash_days"] = 30
    fsops.delete("rw", "Docs/a.txt")
    assert [e["path"] for e in fsops.trash_list("rw")["entries"]] == ["Docs/a.txt"]
    assert not (rw / core.TRASH / old_id).exists()


def test_purge_one_entry(drives):
    out = fsops.delete("rw", "notes.md")
    fsops.purge("rw", out["id"])
    assert fsops.trash_list("rw")["entries"] == []
    assert not (drives["rw"] / "notes.md").exists()


def test_failed_delete_leaves_the_file(drives, monkeypatch):
    real = os.rename

    def boom(src, dst, **kw):
        if dst == "item":
            raise OSError(5, "nope")
        return real(src, dst, **kw)
    monkeypatch.setattr(fsops.os, "rename", boom)
    assert status(fsops.delete, "rw", "notes.md") == 500
    assert (drives["rw"] / "notes.md").read_text() == "# Notes\n"
    monkeypatch.setattr(fsops.os, "rename", real)
    assert fsops.trash_list("rw")["entries"] == []


# --------------------------------------------------------------------------- move, copy, folders, uploads

def test_rename_move_and_refusals(drives):
    rw = drives["rw"]
    fsops.move("rw", "notes.md", "Notes 2.md")
    assert (rw / "Notes 2.md").exists() and not (rw / "notes.md").exists()
    fsops.move("rw", "Notes 2.md", "Docs/Inner/Notes 2.md")
    assert (rw / "Docs" / "Inner" / "Notes 2.md").read_text() == "# Notes\n"
    assert status(fsops.move, "rw", "Docs", "Docs/Inner/Docs") == 400
    assert status(fsops.move, "rw", "Docs/a.txt", "Docs/Inner/Notes 2.md") == 409
    assert (rw / "Docs" / "a.txt").read_text() == "hello\n"
    assert status(fsops.move, "rw", "missing.txt", "x.txt") == 404
    assert status(fsops.move, "rw", "", "x") == 400


def test_copy_file_and_folder(drives):
    rw, outside = drives["rw"], drives["outside"]
    os.symlink(outside, rw / "Docs" / "escape")
    fsops.copy("rw", "Docs/a.txt", "a copy.txt")
    assert (rw / "a copy.txt").read_text() == "hello\n" and (rw / "Docs" / "a.txt").exists()
    fsops.copy("rw", "Docs", "Docs copy")
    assert (rw / "Docs copy" / "a.txt").read_text() == "hello\n"
    assert (rw / "Docs copy" / "Inner").is_dir()
    assert not os.path.lexists(rw / "Docs copy" / "escape")      # links are not copied
    assert status(fsops.copy, "rw", "Docs", "Docs copy") == 409
    assert status(fsops.copy, "rw", "Docs", "Docs/Inner/again") == 400
    assert no_temp_files(rw)


def test_new_folder_and_new_file(drives):
    rw = drives["rw"]
    fsops.make_folder("rw", "Docs/New")
    assert (rw / "Docs" / "New").is_dir()
    assert status(fsops.make_folder, "rw", "Docs/New") == 409
    assert status(fsops.make_folder, "rw", "Missing/New") == 404
    fsops.save_text("rw", "Docs/New/todo.md", "", None, True)
    assert (rw / "Docs" / "New" / "todo.md").read_text() == ""


def test_upload(drives):
    rw = drives["rw"]
    data = bytes(range(256)) * 10
    out = fsops.upload("rw", "Docs", "blob.bin", base64.b64encode(data).decode())
    assert out["path"] == "Docs/blob.bin" and (rw / "Docs" / "blob.bin").read_bytes() == data
    assert status(fsops.upload, "rw", "Docs", "blob.bin", base64.b64encode(b"x").decode()) == 409
    assert (rw / "Docs" / "blob.bin").read_bytes() == data
    assert status(fsops.upload, "rw", "Docs", "x.bin", "not base64!") == 400
    assert no_temp_files(rw)


# --------------------------------------------------------------------------- the HTTP side

def api_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import importlib.util
    spec = importlib.util.spec_from_file_location("adr_api_w", Path(core.__file__).parent / "dashboard" / "plugin_api.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def test_api_writes(drives):
    c = api_client()
    opened = c.get("/text", params={"root": "rw", "path": "Docs/a.txt"}).json()
    assert opened["editable"] is True
    out = c.post("/save", json={"root": "rw", "path": "Docs/a.txt", "content": "api\n", "base": opened["sha256"]}).json()
    assert out["ok"] is True and (drives["rw"] / "Docs" / "a.txt").read_text() == "api\n"
    stale = c.post("/save", json={"root": "rw", "path": "Docs/a.txt", "content": "again\n", "base": opened["sha256"]}).json()
    assert stale["ok"] is False and stale["code"] == "conflict" and "+again" in stale["diff"]
    ro = c.post("/delete", json={"root": "ro", "path": "keep.txt"}).json()
    assert ro == {"ok": False, "status": 403, "code": "readonly", "message": ro["message"]}
    assert c.post("/delete", json={"root": "rw", "path": "../secret/key.txt"}).json()["ok"] is False
    gone = c.post("/delete", json={"root": "rw", "path": "notes.md"}).json()
    assert gone["ok"] and c.get("/trash", params={"root": "rw"}).json()["entries"][0]["path"] == "notes.md"
    assert c.post("/restore", json={"root": "rw", "id": gone["id"]}).json()["ok"]
    assert (drives["rw"] / "notes.md").exists()
